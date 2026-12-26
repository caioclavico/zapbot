;; Test-only fixture. No arbitrary URI, source DB, caller-supplied transaction,
;; production flags, or runtime adapter. CI isolated compose only.
(require '[clojure.edn :as edn] '[clojure.set :as set])
(import '[java.io ByteArrayInputStream ByteArrayOutputStream DataInputStream DataOutputStream]
        '[java.nio.file Files OpenOption StandardOpenOption]
        '[java.util UUID])
(def code (or (System/getenv "SYNTHETIC_FIXTURE_CODE") "deploy/contabo-datomic-pro"))
(load-file (str code "/synthetic-persisted-proof/persisted.clj"))
(load-kernel! (str code "/synthetic-history-proof/history.clj"))
(load-file (str code "/rehearsal-foundation/export_plan.clj"))
(load-file (str code "/rehearsal-foundation/import_frames.clj"))
(require '[odisseu.rehearsal.export-plan :as src] '[odisseu.rehearsal.import-frames :as frames])
(def fixture-name "odisseu-synthetic-rehearsal-core")
(def fixture-token "ci-framed-fixture-only-v1")
(defn fixture-uri [secret read-only?]
  ;; Reuse the exact TLS URI already verified by #333, only a fixed new
  ;; synthetic name. No arbitrary destination or external caller selection.
  (str/replace (fixed-sql-uri target-name secret read-only?) target-name fixture-name))
(defn expected-schema [db]
  (let [rows (mapcat (fn [a] (map src/row ((f "datomic.client.api" "datoms") db {:index :aevt :components [a] :limit 16385})))
                     [:db/ident :db/valueType :db/cardinality])]
    (src/schema-view (vec rows))))
(defn build-fixture! []
  (let [n "datomic.client.api" client ((f n "client") {:server-type :datomic-local :system (str "synthetic-frames-" (UUID/randomUUID)) :storage-dir :mem})
        _ ((f n "create-database") client {:db-name "fixture"})
        conn ((f n "connect") client {:db-name "fixture"})
        db #((f n "db") conn) transact #((f n "transact") conn {:tx-data %})
        all #(mapv src/row ((f n "datoms") % {:index :eavt :limit -1}))
        history (f n "history") asof (f n "as-of")
        boot (expected-schema (db))
        _ (transact [{:db/ident :frame-fixture/name :db/valueType :db.type/string :db/cardinality :db.cardinality/one}
                     {:db/ident :frame-fixture/ref :db/valueType :db.type/ref :db/cardinality :db.cardinality/one}])
        first-t (:t (db))
        {:keys [tempids]} (transact [{:db/id "a" :frame-fixture/name "alpha"}
                                     {:db/id "b" :frame-fixture/name "beta" :frame-fixture/ref "a"}])
        _ (transact [[:db/add (tempids "a") :frame-fixture/name "gamma"]])
        _ (transact [[:db/retract (tempids "b") :frame-fixture/ref (tempids "a")]])
        _ (transact [{:db/ident :frame-fixture/score :db/valueType :db.type/long :db/cardinality :db.cardinality/one}])
        _ (transact [[:db/add (tempids "a") :frame-fixture/score 42]])
        final (db) end (inc (:t final))
        native (mapv #(update (select-keys % [:t :data]) :data (fn [ds] (mapv src/row ds))) ((f n "tx-range") conn {:start first-t :end end :limit 128}))
        ids (set (map #(nth (first (:data %)) 3) native))
        txs (mapv (fn [{:keys [t data]}] {:t t :data data :schema (expected-schema (asof final t))
                                         :as-of (snapshot-proof (scope (all (asof final t)) ids))}) native)
        current (scope (all final) ids) hist (scope (all (history final)) ids)
        records (mapv (fn [{:keys [t data schema]}] (:raw (#'src/bounded-tx! {:t t :data data} schema nil))) txs)
        out (ByteArrayOutputStream.)
        _ (with-open [d (DataOutputStream. out)] (doseq [^bytes r records] (.writeLong d (alength r)) (.write d r)))
        raw (.toByteArray out)
        expected {:mode :synthetic-only :first-t first-t :end-exclusive end :transaction-count (count txs)
                  :canonical-bytes (reduce + (map alength records)) :native-datoms (reduce + (map #(count (:data %)) txs))
                  :projected-history-count (count hist) :log-sha256 (bytes-sha raw) :bootstrap-sha256 (frames/bootstrap-sha256 boot)}
        proof {:format fixture-token :bootstrap boot :expected expected :current current :history hist
               :as-of (mapv #(select-keys % [:t :as-of]) txs)}]
    (static-need (= 6 (:transaction-count expected)) "fixture-transaction-count")
    (static-need (= :synthetic-typed-frames-verified-no-authority (:status (frames/verify-stream! (ByteArrayInputStream. raw) expected boot))) "fixture-frame-refused")
    {:conn conn :db final :proof proof :raw raw}))
(defn generator! [dir uid]
  (private-dir! dir uid)
  (let [{:keys [proof raw]} (build-fixture!)
        {:keys [expected current history]} proof]
    (write-once! dir "source-proof.edn" uid proof)
    (let [p (.resolve dir "source-frames.bin")]
      (Files/write p raw (into-array OpenOption [StandardOpenOption/CREATE_NEW StandardOpenOption/WRITE]))
      (Files/setPosixFilePermissions p (java.nio.file.attribute.PosixFilePermissions/fromString "rw-------")))
    (doseq [k [:first-t :end-exclusive :transaction-count :canonical-bytes :native-datoms :projected-history-count :log-sha256 :bootstrap-sha256]]
      (println (name k) (expected k)))
    (println "current-sha256" (sha current))
    (println "history-sha256" (sha history))))
(def ^:dynamic *v2-framed-input* nil)
(defn load-framed-source! [dir uid]
  (let [proof-raw (read-private! dir "source-proof.edn" uid (* 16 1024 1024))
        raw (or *v2-framed-input* (read-private! dir "authenticated-frames.bin" uid (* 16 1024 1024)))
        {:keys [format bootstrap expected current history current-proof history-proof native-bootstrap-sha256 as-of] :as proof} (parse-edn proof-raw)
        receipt (parse-edn (read-private! dir "envelope-proof.edn" uid 1024))
        v2? (some? *v2-framed-input*)
        wanted-format (if v2? "ci-framed-fixture-only-v2" fixture-token)
        _ (static-need (and (= wanted-format format) (= (if v2? #{:format :bootstrap :expected :current-proof :history-proof :native-bootstrap-sha256 :as-of}
                                                                         #{:format :bootstrap :expected :current :history :as-of}) (set (keys proof)))
                           (= (if v2? #{:format :proof-sha256 :stream-sha256 :target :manifest-sha256 :checkpoint-sha256 :native-bootstrap-sha256 :index-parity-pending}
                                       #{:format :proof-sha256 :stream-sha256 :target}) (set (keys receipt)))
                           (or (not v2?) (and (= native-bootstrap-sha256 (:native-bootstrap-sha256 receipt))
                                              (true? (:index-parity-pending receipt))
                                              (every? #(and (string? %) (re-matches #"[a-f0-9]{64}" %))
                                                      [native-bootstrap-sha256 (:manifest-sha256 receipt) (:checkpoint-sha256 receipt)])))
                           (= wanted-format (:format receipt)) (= fixture-name (:target receipt))
                           (= (:proof-sha256 receipt) (bytes-sha proof-raw)) (= (:stream-sha256 receipt) (bytes-sha raw))
                           (= 6 (:transaction-count expected))) "fixture-binding-refused")
        _ (static-need (= :synthetic-typed-frames-verified-no-authority (:status (frames/verify-stream! (ByteArrayInputStream. raw) expected bootstrap))) "fixture-frame-refused")
        txs (with-open [d (DataInputStream. (ByteArrayInputStream. raw))]
              (mapv (fn [{expected-t :t snapshot :as-of}]
                      (let [len (.readLong d) bytes (byte-array (int len)) _ (.readFully d bytes)
                            [t schema data] (#'frames/parse-one! bytes)]
                        (static-need (= expected-t t) "fixture-as-of-order")
                        ;; Fixed synthetic fixture only; no encoded/opaque data
                        ;; or unfamiliar application attributes permitted.
                        (doseq [[_ a v _ _] data]
                          (static-need (contains? #{:db/ident :db/valueType :db/cardinality :db/txInstant :db.install/attribute
                                                    :db/index :frame-fixture/name :frame-fixture/ref :frame-fixture/score}
                                                   (get-in schema [:idents a])) "fixture-attr-refused")
                          (when (= :db.type/string (get-in schema [:types a]))
                            (static-need (contains? #{"alpha" "beta" "gamma"} v) "fixture-string-refused")))
                        {:t t :schema schema :data (sorted-tx schema data) :as-of snapshot :frame-sha256 (bytes-sha bytes)})) as-of))]
    (static-need (and (= 6 (count txs))
                      (if v2? (and (= history-proof (snapshot-proof (history-projection txs)))
                                   (= current-proof (:as-of (last txs))))
                              (and (= history (history-projection txs)) (= (snapshot-proof current) (:as-of (last txs)))))) "fixture-source-parity")
    (cond-> {:source (merge {:initial-schema bootstrap :txs txs}
                              (if v2? {:current-proof current-proof :history-proof history-proof}
                                      {:current current :history history}))
              :proof-sha256 (bytes-sha proof-raw) :stream-sha256 (bytes-sha raw)}
      v2? (assoc :manifest-sha256 (:manifest-sha256 receipt) :checkpoint-sha256 (:checkpoint-sha256 receipt)
                  :native-bootstrap-sha256 native-bootstrap-sha256))))
(defn journal! [output uid]
  (let [seqno (atom 0) pending-local (atom nil)]
    {:pending! (fn [entry]
                 (static-need (nil? @pending-local) "prior-pending-refused")
                 (let [seq @seqno name (format "pending-%03d.edn" seq)
                       record (assoc entry :seq seq :authority false)
                       digest (write-once! output name uid record)]
                   (reset! pending-local [name record digest]) digest))
     :accepted! (fn [digest entry]
                  (let [[name pending sha] @pending-local]
                    (static-need (and (= digest sha (bytes-sha (read-private! output name uid 65536)))
                                      (= [(:source-t pending) (:source-tx pending)] [(:source-t entry) (:source-tx entry)])
                                      (= (:expected-datoms-sha256 pending) (:normalized-datoms-sha256 entry))
                                      (= (:expected-allocations pending) (vec (sort (keys (:allocations entry)))))
                                      (< (:before-target-t pending) (:target-t entry))) "fixture-journal-drift")
                    (write-once! output (format "accepted-%03d.edn" @seqno) uid
                                 (assoc entry :pending-sha256 sha :seq @seqno :authority false))
                    (swap! seqno inc) (reset! pending-local nil)))}))
(defn journal-negative-test! [output uid]
  (let [journal (journal! output uid)
        digest (apply str (repeat 64 "a"))
        entry {:source-t 10 :source-tx 100 :frame-sha256 digest
               :expected-datoms-sha256 digest :expected-allocations [100 200] :before-target-t 999}
        report {:source-t 10 :source-tx 100 :target-t 1000 :target-tx 300
                :allocations {100 300 200 400} :normalized-datoms-sha256 digest}
        pending ((:pending! journal) entry)
        refused? (fn [f] (try (f) false (catch Exception _ true)))]
    (static-need (refused? #((:pending! journal) entry)) "journal-duplicate-pending-admitted")
    (static-need (refused? #((:accepted! journal) pending (assoc report :normalized-datoms-sha256 (apply str (repeat 64 "b"))))) "journal-wrong-report-admitted")
    (static-need (not (Files/exists (.resolve output "accepted-000.edn") nofollow)) "journal-invalid-commit-recorded")
    ;; Simulated process restart cannot overwrite an unresolved durable intent.
    (let [fresh (journal! output uid)]
      (static-need (refused? #((:pending! fresh) entry)) "journal-reopened-pending-admitted"))
    ((:accepted! journal) pending report)
    (static-need (Files/isRegularFile (.resolve output "accepted-000.edn") nofollow) "journal-commit-missing")
    (println "SYNTHETIC_FRAME_JOURNAL_NEGATIVES_PASS")))
(defn only-synthetic-sql! [mode input output uid]
  (static-need (= (if *v2-framed-input* "ci-framed-fixture-only-v2" fixture-token)
                  (System/getenv "ODISSEU_SYNTHETIC_FRAMED_CI")) "ci-token-refused")
  (let [{:keys [source] :as binding} (load-framed-source! input uid)
        binding (dissoc binding :source) secret (runtime-secret!)
        names #(set ((f "datomic.api" "get-database-names") (fixed-sql-uri "*" secret false)))
        create (f "datomic.api" "create-database") connect (f "datomic.api" "connect") release (f "datomic.api" "release")
        sibling-basis (fn [] (with-sql-readonly "odisseu-synthetic-staging" secret #(db-basis ((f "datomic.api" "db") %))))
        baseline (sibling-basis)
        attempt-binding (assoc binding :target fixture-name :sibling-basis baseline :authority false)]
    (case mode
      "replay" (do
                 (static-need (= #{"odisseu-synthetic-staging"} (names)) "ci-fresh-storage-refused")
                 (static-need (empty? (with-open [ds (Files/newDirectoryStream output)] (vec (iterator-seq (.iterator ds))))) "prior-ci-attempt-refused")
                 (write-once! output "attempt.edn" uid attempt-binding)
                 (static-need (and (= #{"odisseu-synthetic-staging"} (names)) (= baseline (sibling-basis))
                                   (= binding (dissoc (load-framed-source! input uid) :source))) "ci-admission-drift")
                 (static-need (true? (create (fixture-uri secret false))) "ci-create-refused")
                 (let [conn (connect (fixture-uri secret false))]
                   (try
                     (let [result (replay-connection! conn source (pristine! conn) (journal! output uid))]
                       (static-need (= 6 (get-in result [:native-proof :transaction-count])) "ci-replay-count")
                       (static-need (and (= baseline (sibling-basis)) (= #{"odisseu-synthetic-staging" fixture-name} (names))
                                         (= binding (dissoc (load-framed-source! input uid) :source))) "ci-source-or-sibling-drift")
                       (write-once! output "proof.edn" uid (assoc attempt-binding :result result)))
                     (finally (release conn))))
                 (println "SYNTHETIC_ENCRYPTED_FRAME_SQL_REPLAY_PASS"))
      "verify" (do
                 (static-need (= #{"odisseu-synthetic-staging" fixture-name} (names)) "ci-target-list-refused")
                 (let [attempt (parse-edn (read-private! output "attempt.edn" uid 1024))
                       proof (parse-edn (read-private! output "proof.edn" uid (* 16 1024 1024)))
                       result (:result proof)
                       _ (static-need (= (set (concat ["attempt.edn" "proof.edn"]
                                                     (mapcat #(vector (format "pending-%03d.edn" %) (format "accepted-%03d.edn" %)) (range 6))))
                                         (with-open [ds (Files/newDirectoryStream output)]
                                           (set (map #(str (.getFileName %)) (iterator-seq (.iterator ds)))))) "ci-journal-inventory")
                       mapped (atom #{})
                       _ (static-need (= attempt attempt-binding) "ci-attempt-drift")
                       _ (static-need (= (dissoc proof :result) attempt) "ci-proof-drift")
                       _ (doseq [i (range 6)]
                           (let [raw (read-private! output (format "pending-%03d.edn" i) uid 65536)
                                 pending (parse-edn raw)
                                 accepted (parse-edn (read-private! output (format "accepted-%03d.edn" i) uid 65536))
                                 tx (nth (:txs source) i)]
                             (static-need (and (= #{:source-t :source-tx :frame-sha256 :expected-datoms-sha256 :expected-allocations :before-target-t :seq :authority} (set (keys pending)))
                                               (= #{:source-t :source-tx :target-t :target-tx :allocations :normalized-datoms-sha256 :pending-sha256 :seq :authority} (set (keys accepted)))
                                               (false? (:authority pending)) (false? (:authority accepted))
                                               (= i (:seq pending) (:seq accepted)) (= (bytes-sha raw) (:pending-sha256 accepted))
                                               (= (:t tx) (:source-t pending) (:source-t accepted))
                                               (= (tx-id tx) (:source-tx pending) (:source-tx accepted))
                                               (= (:before-target-t pending) (if (zero? i) (get-in result [:genesis :basis]) (nth (:target-ts result) (dec i))))
                                               (= (:expected-allocations pending) (vec (sort (keys (:allocations accepted)))))
                                               (= (:target-tx accepted) (get-in accepted [:allocations (tx-id tx)]))
                                               (empty? (set/intersection @mapped (set (keys (:allocations accepted)))))
                                               (= (:frame-sha256 tx) (:frame-sha256 pending))
                                               (= (sha (:data tx)) (:expected-datoms-sha256 pending) (:normalized-datoms-sha256 accepted))
                                               (= (nth (:target-ts result) i) (:target-t accepted))
                                               (every? (fn [[k v]] (= v (get-in result [:mapping k]))) (:allocations accepted))) "ci-journal-drift")
                             (swap! mapped into (keys (:allocations accepted)))))
                       conn (connect (fixture-uri secret true))]
                   (try
                     (static-need (= (:native-proof result) (independently-verify! conn source (:mapping result) (:target-ts result) (:genesis result))) "ci-independent-read-drift")
                     (finally (release conn)))
                   (let [fresh (connect (fixture-uri secret true))]
                     (try (static-need (= (get-in result [:native-proof :target-basis]) (db-basis ((f "datomic.api" "db") fresh))) "ci-target-basis-drift")
                          (finally (release fresh)))))
                 (static-need (and (= baseline (sibling-basis)) (= #{"odisseu-synthetic-staging" fixture-name} (names))
                                   (= binding (dissoc (load-framed-source! input uid) :source))) "ci-source-or-sibling-drift")
                 (println "SYNTHETIC_ENCRYPTED_FRAME_SQL_READONLY_VERIFY_PASS")))))
(defn generate-v2! [dir uid out]
  (private-dir! dir uid)
  (let [{:keys [conn db proof]} (build-fixture!)
        n "datomic.client.api" client ((f n "client") {:server-type :datomic-local :system (str "framed-ref-" (UUID/randomUUID)) :storage-dir :mem})
        _ ((f n "create-database") client {:db-name "fixture"})
        ref-conn ((f n "connect") client {:db-name "fixture"}) ref-db ((f n "db") ref-conn)
        _ (load-file (str code "/rehearsal-aggregate-ci/a6_rehearsal_export_plan.clj"))
        _ (load-file (str code "/rehearsal-aggregate-ci/a6_rehearsal_aggregate.clj"))
        _ (load-file (str code "/rehearsal-streaming-export/a6_rehearsal_native_frames.clj"))
        native-bootstrap (ns-resolve 'odisseu.rehearsal.aggregate 'native-bootstrap)
        produce (ns-resolve 'a6.rehearsal-native-frames 'produce)
        bootstrap (native-bootstrap ref-conn ref-db (:t ref-db))
        expected (:expected proof)
        witness (-> proof (dissoc :current :history)
                    (assoc :format "ci-framed-fixture-only-v2" :current-proof (snapshot-proof (:current proof))
                           :history-proof (snapshot-proof (:history proof)) :native-bootstrap-sha256 (:sha bootstrap)))
        write-json (f "clojure.data.json" "write-str")
        emit-meta (fn [value] (let [raw (.getBytes (write-json value) "UTF-8")]
                                (static-need (<= 1 (alength raw) 65536) "v2-meta-bounds")
                                (.writeInt ^DataOutputStream out (alength raw)) (.write ^DataOutputStream out raw)))]
    (write-once! dir "source-proof.edn" uid witness)
    (emit-meta {:seed {:basis (:t db) :startT (:first-t expected) :bootstrapSha256 (:sha bootstrap)
                       :expectedLogSha256 (:log-sha256 expected) :transactions (:transaction-count expected)}})
    (.flush ^DataOutputStream out)
    (let [result (produce conn db ref-conn ref-db {:basis (:t db) :startT (:first-t expected) :resume nil} 64
                          (fn [meta framed] (emit-meta meta) (.write ^DataOutputStream out ^bytes framed) (.flush ^DataOutputStream out)))]
      (static-need (= 6 (:emitted result)) "v2-emitted-count")
      (emit-meta {:terminal (:terminal result)}) (.flush ^DataOutputStream out))))
(try
  (let [[mode & args] *command-line-args*]
    (cond
      (= mode "generate-v2")
      (let [[dir uid & extra] args out (DataOutputStream. System/out) err System/err
            sink (java.io.PrintStream. (java.io.OutputStream/nullOutputStream))
            null-writer (java.io.PrintWriter. (java.io.Writer/nullWriter))]
        (static-need (empty? extra) "fixture-args")
        (System/setOut sink) (System/setErr sink)
        (try
          (binding [*out* null-writer *err* null-writer] (generate-v2! (path dir) (Long/parseLong uid) out))
          (catch Throwable e
            (let [reason (or (:fixture-static-code (ex-data e)) (:reason (ex-data e)) (.getName (class e)))
                  reason (if (keyword? reason) (name reason) reason)]
              (.println ^java.io.PrintStream err (str "SYNTHETIC_V2_SOURCE_REFUSED "
                 (if (and (string? reason) (re-matches #"[a-zA-Z0-9_.-]{1,100}" reason)) reason "unclassified"))))
            (throw (ex-info "v2-source-refused" {})))))
      (#{"replay-v2" "verify-v2"} mode)
      (let [raw (.readNBytes System/in (inc (* 16 1024 1024)))]
        (static-need (and (empty? args) (<= 1 (alength raw) (* 16 1024 1024))) "v2-bounded-input")
        (binding [*v2-framed-input* raw]
          (only-synthetic-sql! (if (= mode "replay-v2") "replay" "verify") (path "/proof-input") (path "/proof-output") 10001)))
      (#{"generate" "journal-test"} mode)
      (let [[dir uid & extra] args] (static-need (empty? extra) "fixture-args")
        ((if (= mode "generate") generator! journal-negative-test!) (path dir) (Long/parseLong uid)))
      :else (do (static-need (and (empty? args) (#{"replay" "verify"} mode)) "fixture-mode")
          (only-synthetic-sql! mode (path "/proof-input") (path "/proof-output") 10001))))
  (shutdown-agents) (System/exit 0)
  (catch Throwable e
    (println "SYNTHETIC_FRAME_FIXTURE_REFUSED" (or (:fixture-static-code (ex-data e)) (.getName (class e))))
    (shutdown-agents) (System/exit 2)))
