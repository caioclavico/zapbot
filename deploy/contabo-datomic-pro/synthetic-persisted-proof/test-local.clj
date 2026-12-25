;; Local synthetic test only: all SQL API calls are routed to in-memory Pro or
;; immutable static mock sibling metadata. Does not test SQL durability or RO.
(load-file "deploy/contabo-datomic-pro/synthetic-persisted-proof/persisted.clj")
(load-kernel! "deploy/contabo-datomic-pro/synthetic-history-proof/history.clj")
(def passed (atom 0))
(defn ok [value] (static-need value "local-test-failure") (swap! passed inc))
(defn refused [f] (try (f) false (catch Throwable _ true)))
(defn temp-private []
  (Files/createTempDirectory "synthetic-persisted-test-" (into-array FileAttribute
    [(PosixFilePermissions/asFileAttribute (PosixFilePermissions/fromString "rwx------"))])))
(defn prepare-input! [raw uid]
  (let [dir (temp-private) p (.resolve dir "source.edn")
        doc (parse-edn raw)]
    (Files/write p raw (into-array OpenOption [StandardOpenOption/CREATE_NEW StandardOpenOption/WRITE]))
    (Files/setPosixFilePermissions p (PosixFilePermissions/fromString "rw-------"))
    (write-once! dir "source-approval.edn" uid
                 {:format "odisseu-synthetic-source-approved-v1"
                  :file-sha256 (bytes-sha raw) :commitment (:commitment doc)
                  :kernel-sha256 kernel-sha :source-revision source-revision})
    dir))
(defn tests! [source-file]
  (let [uid (Files/getAttribute (path "/proc/self") "unix:uid" (make-array LinkOption 0))
        raw (Files/readAllBytes (path source-file))
        in (prepare-input! raw uid)
        out (temp-private) partial (temp-private)
        {:keys [source binding]} (read-source! in uid)
        secret (apply str (repeat 64 "a"))
        bases (into (sorted-map) (map #(vector % 1234) sibling-names))
        mem-uri (str "datomic:mem://synthetic-persisted-test-" (UUID/randomUUID))
        native-f f
        created (atom false) creates (atom 0) writable-connects (atom 0) readonly-connects (atom 0)
        fake-f (fn [ns sym]
                 (case [ns sym]
                   ["datomic.api" "create-database"]
                   (fn [uri]
                     (ok (= uri (fixed-sql-uri target-name secret false)))
                     (swap! creates inc)
                     (let [result ((native-f ns sym) mem-uri)] (reset! created result) result))
                   ["datomic.api" "connect"]
                   (fn [uri]
                     (cond
                       (= uri (fixed-sql-uri target-name secret false)) (swap! writable-connects inc)
                       (= uri (fixed-sql-uri target-name secret true)) (swap! readonly-connects inc)
                       :else (throw (ex-info "unexpected-route" {})))
                     ((native-f ns sym) mem-uri))
                   ;; Ephemeral mem DB vanishes on releasing its only
                   ;; connection. Keep it alive for the readback test; this
                   ;; does not simulate independent RO persistence.
                   ["datomic.api" "release"] (fn [_] nil)
                   (native-f ns sym)))]
    (ok (validate-exact-source! source (:commitment binding)))
    (ok (refused #(validate-exact-source! (assoc source :scale 29) (sha (assoc source :scale 29)))))
    (ok (refused #(fixed-sql-uri "not-allowed" secret false)))
    (ok (refused #(fixed-sql-uri "odisseu-synthetic-app" secret false)))
    (ok (refused #(fixed-sql-uri "*" secret true)))
    (ok (str/includes? (fixed-sql-uri target-name secret true) "?read-only=true#jdbc:postgresql://postgres:5432/odisseu_staging?"))
    (with-redefs [f fake-f
                  list-names! (fn [_ expected] (static-need (= expected (cond-> sibling-names @created (conj target-name))) "mock-list-refused"))
                  sibling-bases (constantly bases)]
      (ok (artifact! in out uid secret))
      (let [before (read-private! out "proof.edn" uid (* 16 1024 1024))
            result (:result (parse-edn before))
            mapping (:mapping result)]
        (ok (= 541 (count mapping)))
        (ok (= 100 (get-in result [:native-proof :transaction-count])))
        (ok (verify-artifact! in out uid secret))
        (ok (and (= 1 @creates @writable-connects) (= 2 @readonly-connects)))
        (ok (refused #(artifact! in out uid secret)))
        (ok (= 1 @creates))
        (ok (= (seq before) (seq (read-private! out "proof.edn" uid (* 16 1024 1024)))))
        (ok (refused #(write-once! out "proof.edn" uid {})))
        (let [bad (temp-private)
              attempt (parse-edn (read-private! out "attempt.edn" uid 65536))
              proof (parse-edn before)]
          (write-once! bad "attempt.edn" uid attempt)
          (write-once! bad "proof.edn" uid
                       (assoc-in proof [:result :mapping (ffirst mapping)] -1))
          (ok (refused #(verify-artifact! in bad uid secret))))
        (write-once! partial "attempt.edn" uid {:format proof-format :target target-name :source binding :helper-sha256 *helper-sha*
                                               :sibling-bases bases :authority false})
        (ok (refused #(verify-artifact! in partial uid secret)))
        (ok (refused #(artifact! in partial uid secret)))
        (ok (= 1 @creates))))
    ;; A false create result consumes the claim without a proof and forbids
    ;; subsequent retries. No actual remote API is called in this test.
    (let [failout (temp-private) calls (atom 0)]
      (with-redefs [f (fn [ns sym]
                        (if (= [ns sym] ["datomic.api" "create-database"])
                          (fn [_] (swap! calls inc) false)
                          (native-f ns sym)))
                    list-names! (fn [_ expected] (static-need (= expected sibling-names) "mock-list-refused"))
                    sibling-bases (constantly bases)]
        (ok (refused #(artifact! in failout uid secret)))
        (ok (Files/isRegularFile (.resolve failout "attempt.edn") nofollow))
        (ok (not (Files/exists (.resolve failout "proof.edn") nofollow)))
        (ok (refused #(artifact! in failout uid secret)))
        (ok (= 1 @calls))))
    ;; Existing target, sibling drift after durable claim, and hash/ACL
    ;; mismatch are independently refused before any create call.
    (let [existing (temp-private) drift (temp-private) calls (atom 0)]
      (with-redefs [f (fn [ns sym]
                        (if (= [ns sym] ["datomic.api" "create-database"])
                          (fn [_] (swap! calls inc) false) (native-f ns sym)))
                    list-names! (fn [_ _] (throw (ex-info "mock-existing-target" {})))
                    sibling-bases (constantly bases)]
        (ok (refused #(artifact! in existing uid secret)))
        (ok (not (Files/exists (.resolve existing "attempt.edn") nofollow)))
        (ok (= 0 @calls)))
      (let [observations (atom 0)]
        (with-redefs [f (fn [ns sym]
                          (if (= [ns sym] ["datomic.api" "create-database"])
                            (fn [_] (swap! calls inc) false) (native-f ns sym)))
                      list-names! (fn [_ _] true)
                      sibling-bases (fn [_] (if (= 1 (swap! observations inc)) bases (update bases "odisseu-synthetic-app" inc)))]
          (ok (refused #(artifact! in drift uid secret)))
          (ok (Files/isRegularFile (.resolve drift "attempt.edn") nofollow))
          (ok (not (Files/exists (.resolve drift "proof.edn") nofollow)))
          (ok (= 0 @calls)))))
    (let [tampered (prepare-input! raw uid)
          source-path (.resolve tampered "source.edn")]
      (Files/write source-path (.getBytes " " "UTF-8") (into-array OpenOption [StandardOpenOption/APPEND]))
      (ok (refused #(read-source! tampered uid))))
    (let [badmode (prepare-input! raw uid)]
      (Files/setPosixFilePermissions (.resolve badmode "source.edn") (PosixFilePermissions/fromString "rw-r--r--"))
      (ok (refused #(read-source! badmode uid))))
    (println "SYNTHETIC_LOCAL_MEM_AND_GUARDS_PASS" @passed)))
(try (static-need (= 1 (count *command-line-args*)) "test-usage")
     (binding [*helper-sha* (bytes-sha (Files/readAllBytes (path "deploy/contabo-datomic-pro/synthetic-persisted-proof/persisted.clj")))]
       (tests! (first *command-line-args*)))
     (shutdown-agents) (System/exit 0)
     (catch Throwable e
       (println "SYNTHETIC_LOCAL_REFUSED" (or (:fixture-static-code (ex-data e)) (.getName (class e))) :after @passed)
       (shutdown-agents) (System/exit 2)))
