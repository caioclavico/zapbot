;; Synthetic-only fixed SQL staging rehearsal. No external DB input.
(require '[clojure.edn :as edn] '[clojure.set :as set] '[clojure.string :as str])
(import '[java.util Date UUID] '[java.security MessageDigest]
        '[java.nio.file Files Paths LinkOption OpenOption StandardOpenOption]
        '[java.nio.file.attribute PosixFilePermissions FileAttribute]
        '[java.nio.channels FileChannel]
        '[java.nio ByteBuffer]
        '[java.io PushbackReader StringReader])
(def kernel-sha "f114ae9633b031266d3c895e462b89f40898b4d89f36c2c930d27a54d388fb7b")
(def target-name "odisseu-synthetic-history-replay")
(def sibling-names #{"odisseu-synthetic-staging" "odisseu-synthetic-app"})
(def runtime-uid 10001)
(def proof-format "odisseu-synthetic-history-persisted-v1")
(def source-revision "f82fa097c5f0b7df181fbeef3093626a8af2810c")
(def ^:dynamic *helper-sha* nil)
(defn bytes-sha [^bytes raw]
  (format "%064x" (BigInteger. 1 (.digest (MessageDigest/getInstance "SHA-256") raw))))
(defn static-need [ok code] (when-not ok (throw (ex-info code {:fixture-static-code code}))))
(def kernel-fns
  '[need sha f row sorted-rows scalar? datom-valid? schema-view schema-step sorted-tx
    history-projection scope snapshot-proof peer-adapter check-source])
(declare need sha f row sorted-rows scalar? datom-valid? schema-view schema-step sorted-tx
         history-projection snapshot-proof peer-adapter check-source)
(defn load-kernel! [path]
  ;; The previous reviewed fixture runs its CLI at file end. Read only the
  ;; exact immutable source hash, and load the explicitly listed definitions.
  ;; Never evaluate the source EDN payload or its CLI/connection constructors.
  (let [raw (Files/readAllBytes (Paths/get path (make-array String 0)))]
    (static-need (and (<= (alength raw) 262144) (= kernel-sha (bytes-sha raw))) "kernel-hash-refused")
    (let [reader (PushbackReader. (StringReader. (String. raw "UTF-8")))
          forms (binding [*read-eval* false]
                  (loop [out []]
                    (let [form (read {:eof ::eof} reader)]
                      (if (= form ::eof) out (recur (conj out form))))))
          defs (filterv #(and (seq? %) (= 'defn (first %)) (some #{(second %)} kernel-fns)) forms)]
      (static-need (= kernel-fns (mapv second defs)) "kernel-definitions-refused")
      (doseq [form defs] (eval form)))))
(def nofollow (into-array LinkOption [LinkOption/NOFOLLOW_LINKS]))
(defn path [s] (Paths/get s (make-array String 0)))
(defn private-dir! [p uid]
  (static-need (and (Files/isDirectory p nofollow) (= uid (Files/getAttribute p "unix:uid" nofollow))
                    (= "rwx------" (PosixFilePermissions/toString (Files/getPosixFilePermissions p nofollow))))
               "private-directory-refused"))
(defn file-facts [p]
  [(Files/getAttribute p "unix:uid" nofollow) (Files/getAttribute p "unix:nlink" nofollow)
   (Files/getAttribute p "unix:ino" nofollow) (Files/getAttribute p "unix:dev" nofollow)
   (Files/getLastModifiedTime p nofollow) (Files/size p)
   (PosixFilePermissions/toString (Files/getPosixFilePermissions p nofollow))])
(defn read-private! [dir name uid limit]
  (private-dir! dir uid)
  (let [p (.resolve dir name)]
    (static-need (Files/isRegularFile p nofollow) "private-file-refused")
    (let [[owner links _ _ _ size mode :as before] (file-facts p)]
      (static-need (and (= uid owner) (= 1 links) (= "rw-------" mode) (<= 1 size limit)) "private-file-refused")
      (with-open [ch (FileChannel/open p (into-array OpenOption [StandardOpenOption/READ LinkOption/NOFOLLOW_LINKS]))]
        (let [buf (ByteBuffer/allocate (int size))]
          (loop [] (when (.hasRemaining buf)
                     (static-need (pos? (.read ch buf)) "private-short-read")
                     (recur)))
          (static-need (= -1 (.read ch (ByteBuffer/allocate 1))) "private-file-grew")
          (static-need (= before (file-facts p)) "private-file-changed")
          (.array buf))))))
(defn write-once! [dir name uid value]
  (private-dir! dir uid)
  (let [p (.resolve dir name)
        raw (.getBytes (pr-str value) "UTF-8")]
    (with-open [ch (FileChannel/open p (set [StandardOpenOption/CREATE_NEW StandardOpenOption/WRITE LinkOption/NOFOLLOW_LINKS])
                                   (into-array FileAttribute [(PosixFilePermissions/asFileAttribute (PosixFilePermissions/fromString "rw-------"))]))]
      (let [buf (ByteBuffer/wrap raw)]
        (while (.hasRemaining buf) (static-need (pos? (.write ch buf)) "private-write-refused")))
      (.force ch true))
    ;; Directory fsync before a caller may create the target database.
    (with-open [ch (FileChannel/open dir (into-array OpenOption [StandardOpenOption/READ]))] (.force ch true))
    (static-need (= (seq raw) (seq (read-private! dir name uid (* 16 1024 1024)))) "private-readback-refused")
    (bytes-sha raw)))
(defn parse-edn [^bytes raw]
  (let [r (PushbackReader. (StringReader. (String. raw "UTF-8")))
        v (edn/read {:eof ::eof} r)]
    (static-need (and (map? v) (= ::eof (edn/read {:eof ::eof} r))) "fixture-edn-refused") v))
(def expected-source-keys
  #{:engine :scale :bootstrap-transactions :app-transactions :native-duplicate-count
    :transaction-count :page-count :initial-schema :txs :current :history :opaque-app-audit :opaque-control-audit})
(defn asserted-values [source attr]
  (set (for [{:keys [schema data]} (:txs source)
             [_ a v _ added] data
             :when (and added (= attr (get-in schema [:idents a])))] v)))
(defn validate-exact-source! [source commitment]
  (check-source source commitment)
  (static-need (and (= expected-source-keys (set (keys source)))
               (= [30 98 100 6 1] (mapv source [:scale :app-transactions :transaction-count :page-count :native-duplicate-count]))
               (= 2296 (count (:history source))) (= 1958 (count (:current source)))
               (= {:strings 298 :structured 15 :unparsed 0 :eid-like-keys 0 :numeric-id-matches 0 :numeric-string-id-matches 0}
                  (:opaque-app-audit source))
               (= {:strings 2 :structured 2 :unparsed 0 :eid-like-keys 2 :numeric-id-matches 2 :numeric-string-id-matches 2}
                  (:opaque-control-audit source))
               (= #{"abb8955f-7ebe-4084-a634-fd74cfa9bf62" "p1" "synthetic-history-target"}
                  (asserted-values source :pokemon/id-pokemon))
               (= 2 (count (asserted-values source :synthetic-history/opaque))))
               "synthetic-fixture-shape-refused")
  true)
(defn read-source! [dir uid]
  (let [raw (read-private! dir "source.edn" uid (* 8 1024 1024))
        {:keys [source commitment] :as doc} (parse-edn raw)
        approval (parse-edn (read-private! dir "source-approval.edn" uid 1024))
        raw-sha (bytes-sha raw)]
    (static-need (and (= #{:source :commitment} (set (keys doc)))
                      (= {:format "odisseu-synthetic-source-approved-v1"
                          :file-sha256 raw-sha :commitment commitment :kernel-sha256 kernel-sha
                          :source-revision source-revision} approval)
                      (string? commitment) (re-matches #"[0-9a-f]{64}" commitment)) "source-approval-refused")
    (validate-exact-source! source commitment)
    {:source source :binding {:file-sha256 raw-sha :commitment commitment :kernel-sha256 kernel-sha
                               :source-revision source-revision}}))
(defn tx-id [tx] (nth (first (:data tx)) 3))
(defn needed-ids [source]
  (set (mapcat (fn [{:keys [schema data]}]
                 (for [[e a v tx _] data]
                   (cond-> [e a tx] (= :db.type/ref (get-in schema [:types a])) (conj v)))) (:txs source))))
;; Flatten the vectors of exact logical ids.
(defn needed [source] (set (mapcat identity (needed-ids source))))
(defn normalizer [mapping]
  (let [inverse (set/map-invert mapping)]
    (static-need (= (count inverse) (count mapping)) "target-map-not-injective")
    (fn [schema rows log?]
      (let [inv (fn [id] (let [v (inverse id)] (static-need (some? v) "unmapped-target-eid") v))]
        ((if log? #(sorted-tx schema %) sorted-rows)
         (mapv (fn [[e a v tx added]]
                 (let [a0 (inv a) v0 (if (= :db.type/ref (get-in schema [:types a0])) (inv v) v)
                       d [(inv e) a0 v0 (inv tx) added]]
                   (static-need (datom-valid? (:types schema) d) "target-datom-type") d)) rows))))))
(defn raw-snapshot [rows] [(count rows) (sha (vec (sort-by pr-str rows)))])
(defn log-proof [log] [(count log) (sha (mapv #(update % :data (fn [rows] (vec (sort-by pr-str rows)))) log))])
(defn db-basis [db] ((f "datomic.api" "basis-t") db))
(defn pristine! [conn]
  (let [{:keys [db all log-page]} (peer-adapter conn)
        initial (db) rows (all initial) native-log (log-page nil nil -1)
        idents (vals (:idents (schema-view rows)))]
    ;; Exact bootstrap shape observed on pinned Pro 1.0.7745 mem.
    ;; If a pristine SQL DB has different engine bootstrap metadata, refuse
    ;; rather than widening this gate without separately reviewed evidence.
    (static-need (and (empty? native-log) (= 272 (count rows))
                      (= {"db.tuple" 1 "db.part" 3 "db.type" 16 "db.cardinality" 2 "db.excise" 3
                          "fressian" 1 "db.lang" 2 "db.alter" 1 "db.sys" 2 "db.unique" 2 "db.fn" 2
                          "db" 21 "db.attr" 1 "db.install" 4 "db.bootstrap" 1 "db.entity" 2}
                         (frequencies (map namespace idents))))
                 "target-pristine-refused")
    {:basis (db-basis initial) :log (log-proof native-log) :current (raw-snapshot rows)}))
(defn independently-verify! [conn source mapping target-ts genesis]
  (let [{:keys [db all history as-of log-page]} (peer-adapter conn)
        final-db (db) txs (:txs source) final-schema (:schema (last txs))
        exact-needed (needed source)
        _ (static-need (and (= exact-needed (set (keys mapping))) (= (count mapping) (count (set (vals mapping))))
                             (= (count txs) (count target-ts)) (apply < target-ts)) "target-map-shape")
        _ (static-need (every? (fn [[source-tx target-t]]
                                (= (mapping (tx-id source-tx)) ((f "datomic.api" "t->tx") target-t)))
                              (map vector txs target-ts)) "target-tx-map-drift")
        normalize (normalizer mapping)
        target-ids (set (map #(mapping (tx-id %)) txs))
        read-scope #(normalize final-schema (filterv (fn [d] (target-ids (nth d 3))) %) false)
        target-log (log-page (first target-ts) (inc (last target-ts)) -1)
        full-log (log-page nil nil -1)
        prefix-count (- (count full-log) (count target-log))
        _ (static-need (and (<= 0 prefix-count) (= (log-proof (subvec full-log 0 prefix-count)) (:log genesis))
                             (= full-log (into (subvec full-log 0 prefix-count) target-log))
                             (= (raw-snapshot (all (as-of final-db (:basis genesis)))) (:current genesis)))
                        "target-bootstrap-or-unexpected-transaction")
        _ (static-need (and (= target-ts (mapv :t target-log))
                             (= (:data (first txs)) (normalize (:schema (first txs)) (:data (first target-log)) true)))
                        "target-log-order")
        _ (static-need (= (mapv :data txs)
                         (mapv (fn [tx observed] (normalize (:schema tx) (:data observed) true)) txs target-log))
                        "target-log-drift")
        c (read-scope (all final-db)) h (read-scope (all (history final-db)))
        snaps (mapv #(snapshot-proof (read-scope (all (as-of final-db %)))) target-ts)]
    (static-need (and (if (contains? source :current-proof)
                        (and (= (:current-proof source) (snapshot-proof c)) (= (:history-proof source) (snapshot-proof h)))
                        (and (= c (:current source)) (= h (:history source))))
                      (= snaps (mapv :as-of txs))) "target-index-drift")
    (static-need (= (last target-ts) (db-basis final-db)) "target-basis-drift")
    {:target-basis (db-basis final-db) :native-log (log-proof full-log)
     :current (snapshot-proof c) :history (snapshot-proof h) :as-of snaps
     :transaction-count (count txs) :mapping-count (count mapping)}))

(defn replay-connection!
  ([conn source genesis] (replay-connection! conn source genesis nil))
  ([conn source genesis journal]
  (static-need (= genesis (pristine! conn)) "target-bootstrap-changed")
  (let [{:keys [db transact log-page]} (peer-adapter conn)
        txs (:txs source) initial-schema (:initial-schema source)
        needed (needed source)
        mapping (atom (into {} (for [id needed :let [ident (get-in initial-schema [:idents id])]
                                     :when ident
                                     :let [target ((f "datomic.api" "entid") (db) ident)]]
                                 (do (static-need (some? target) "missing-target-system-ident") [id target]))))
        target-ts (atom []) inverse (atom (set/map-invert @mapping))
        normalize (fn [schema rows log?] ((normalizer @mapping) schema rows log?))]
        (static-need (= (count @mapping) (count @inverse)) "system-map-not-injective")
        (doseq [{:keys [t data schema] :as transaction} txs]
          (let [{:keys [idents types cards]} schema
                one-cardinality #(= :db.cardinality/one (cards %))
                source-tx (tx-id transaction)
                tempids (atom {})
                translate (fn [id]
                            (cond (= id source-tx) "datomic.tx"
                                  (contains? @mapping id) (@mapping id)
                                  :else (or (@tempids id)
                                            (let [name (str "fixture-eid-" id)]
                                              (swap! tempids assoc id name) name))))
                ;; For a cardinality-one replacement Pro generates the old
                ;; retract automatically. Supplying both expanded input datoms
                ;; duplicates that retract in the report. Omit only redundant
                ;; input retract (never any output) with exact same e/a single
                ;; replacement and verify the complete resulting native log.
                replacements (set (for [[[e a] changes] (group-by #(subvec % 0 2) data)
                                        :when (and (one-cardinality a) (= 2 (count changes))
                                                   (= #{true false} (set (map last changes)))
                                                   (not= (nth (first changes) 2) (nth (second changes) 2)))] [e a]))
                ;; Original migration019 supplied exactly one explicit retract
                ;; + add; its two identical native retracts are preserved by
                ;; replaying that input, never by synthesizing output.
                inputs (remove (fn [[e a _ _ added]] (and (not added) (replacements [e a]))) (distinct data))
                forms (mapv (fn [[e a v _ added]]
                              (let [attr (idents a)]
                                (static-need (some? attr) "unknown-source-attribute")
                                [(if added :db/add :db/retract) (translate e) attr
                                 (if (= :db.type/ref (types a)) (translate v) v)])) inputs)
                before-t (when journal (db-basis (db)))
                pending (when journal ((:pending! journal) {:source-t t :source-tx source-tx
                               :frame-sha256 (:frame-sha256 transaction) :expected-datoms-sha256 (sha data)
                               :expected-allocations (vec (sort (conj (set (keys @tempids)) source-tx)))
                               :before-target-t before-t}))
                report (transact forms)
                report-data (mapv row (:tx-data report))
                target-tx (nth (first report-data) 3)
                temp-map (:tempids report)
                new-map (into {source-tx target-tx}
                              (for [[id name] @tempids]
                                (let [target (temp-map name)]
                                  (static-need (some? target) "unresolved-target-tempid") [id target])))
                _ (static-need (empty? (set/intersection (set (keys @mapping)) (set (keys new-map)))) "source-id-reused")]
            (swap! mapping merge new-map)
            (reset! inverse (set/map-invert @mapping))
            (static-need (= (count @mapping) (count @inverse)) "target-map-not-injective")
            (static-need (= data (normalize schema report-data true)) "target-transaction-drift")
            (let [target-t ((f "datomic.api" "tx->t") target-tx)]
              (when journal
                (let [native (log-page target-t (inc target-t) 2)]
                  (static-need (and (< before-t target-t) (= target-t (db-basis (db)))
                                    (= 1 (count native)) (= target-t (:t (first native)))
                                    (= data (normalize schema (:data (first native)) true)))
                               "durable-native-transaction-refused")
                  ((:accepted! journal) pending {:source-t t :source-tx source-tx
                    :target-t target-t :target-tx target-tx :allocations new-map
                    :normalized-datoms-sha256 (sha (normalize schema report-data true))})))
              (swap! target-ts conj target-t))))
        (let [result (independently-verify! conn source @mapping @target-ts genesis)]
          {:mapping @mapping :target-ts @target-ts :genesis genesis :native-proof result}))))
(defn fixed-sql-uri [name secret read-only?]
  ;; The only variable is the enumerated fixture database name or wildcard
  ;; for read-only listing, not any CLI URL, host, credential, or path.
  (static-need (contains? (conj sibling-names target-name "*") name) "database-name-refused")
  (static-need (and (string? secret) (re-matches #"[0-9a-f]{64}" secret)) "database-secret-refused")
  (static-need (if read-only? (not= "*" name) (contains? #{target-name "*"} name)) "database-mode-refused")
  (str "datomic:sql://" name (if read-only? "?read-only=true#" "?")
       "jdbc:postgresql://postgres:5432/odisseu_staging?user=datomic_staging&password=" secret
       "&sslmode=verify-full&sslrootcert=/run/secrets/pg_ca"))
(defn runtime-secret! []
  (doseq [name ["datomic_password" "pg_ca"]]
    (let [p (path (str "/run/secrets/" name))]
      (static-need (and (Files/isRegularFile p nofollow) (<= 1 (Files/size p) 65536)) "staging-secret-file-refused")))
  (let [secret (str/trim (slurp "/run/secrets/datomic_password"))]
    (static-need (re-matches #"[0-9a-f]{64}" secret) "staging-secret-refused") secret))
(defn list-names! [secret expected]
  (let [names (vec ((f "datomic.api" "get-database-names") (fixed-sql-uri "*" secret false)))]
    (static-need (and (= expected (set names)) (= (count names) (count expected))) "staging-database-list-refused")))
(defn with-sql-readonly [name secret callback]
  (static-need (contains? (conj sibling-names target-name) name) "database-name-refused")
  (let [conn ((f "datomic.api" "connect") (fixed-sql-uri name secret true))]
    (try (callback conn) (finally ((f "datomic.api" "release") conn)))))
(defn sibling-bases [secret]
  ;; Only immutable basis metadata from each specifically authorized synthetic
  ;; sibling, not records/logs, no transaction or data disclosure.
  (into (sorted-map)
        (for [name sibling-names]
          [name (with-sql-readonly name secret #(db-basis ((f "datomic.api" "db") %)))])))
(defn artifact! [input output uid secret]
  (let [{:keys [source binding]} (read-source! input uid)]
    (static-need (and (string? *helper-sha*) (re-matches #"[0-9a-f]{64}" *helper-sha*)) "helper-hash-refused")
    (private-dir! output uid)
    (static-need (and (not (Files/exists (.resolve output "attempt.edn") nofollow))
                      (not (Files/exists (.resolve output "proof.edn") nofollow))
                      (empty? (with-open [ds (Files/newDirectoryStream output)] (vec (iterator-seq (.iterator ds))))))
                 "prior-attempt-or-output-refused")
    (list-names! secret sibling-names)
    (let [siblings (sibling-bases secret)
          attempt {:format proof-format :target target-name :source binding :helper-sha256 *helper-sha*
                   :sibling-bases siblings :authority false}
          attempt-sha (write-once! output "attempt.edn" uid attempt)]
      ;; Durable claim exists before any create. Recheck read-only prerequisites
      ;; immediately after the claim; no retry or removal on ANY failure.
      (list-names! secret sibling-names)
      (static-need (= siblings (sibling-bases secret)) "sibling-changed")
      (static-need (= binding (:binding (read-source! input uid))) "source-changed")
      (static-need (true? ((f "datomic.api" "create-database") (fixed-sql-uri target-name secret false))) "target-create-refused")
      (list-names! secret (conj sibling-names target-name))
      (let [conn ((f "datomic.api" "connect") (fixed-sql-uri target-name secret false))]
        (try
          (let [genesis (pristine! conn)
                result (replay-connection! conn source genesis)
                _ (static-need (= siblings (sibling-bases secret)) "sibling-changed")
                _ (list-names! secret (conj sibling-names target-name))
                _ (static-need (= binding (:binding (read-source! input uid))) "source-changed")
                proof {:format proof-format :target target-name :source binding :helper-sha256 *helper-sha*
                       :attempt-sha256 attempt-sha :sibling-bases siblings
                       :authority false :result result}]
            (write-once! output "proof.edn" uid proof)
            true)
          (finally ((f "datomic.api" "release") conn)))))))
(defn verify-artifact! [input output uid secret]
  (let [{:keys [source binding]} (read-source! input uid)
        attempt-raw (read-private! output "attempt.edn" uid 65536)
        attempt (parse-edn attempt-raw)
        proof (parse-edn (read-private! output "proof.edn" uid (* 16 1024 1024)))
        siblings (:sibling-bases attempt)
        result (:result proof)]
    (static-need (= attempt {:format proof-format :target target-name :source binding :helper-sha256 *helper-sha*
                             :sibling-bases siblings :authority false}) "attempt-proof-refused")
    (static-need (and (= proof {:format proof-format :target target-name :source binding :helper-sha256 *helper-sha*
                                :attempt-sha256 (bytes-sha attempt-raw) :sibling-bases siblings
                                :authority false :result result})
                      (= sibling-names (set (keys siblings)))
                      (= #{:mapping :target-ts :genesis :native-proof} (set (keys result))))
                 "manifest-proof-refused")
    (list-names! secret (conj sibling-names target-name))
    (static-need (= siblings (sibling-bases secret)) "sibling-changed")
    (with-sql-readonly target-name secret
      (fn [conn]
        (static-need (= (:native-proof result)
                        (independently-verify! conn source (:mapping result) (:target-ts result) (:genesis result)))
                     "persisted-native-proof-drift")))
    (static-need (= siblings (sibling-bases secret)) "sibling-changed")
    (list-names! secret (conj sibling-names target-name))
    (with-sql-readonly target-name secret
      (fn [conn] (static-need (= (get-in result [:native-proof :target-basis])
                                 (db-basis ((f "datomic.api" "db") conn))) "target-changed-during-verification")))
    (static-need (= binding (:binding (read-source! input uid))) "source-changed")
    true))
(defn run-main [[mode & extra]]
  (static-need (and (empty? extra) (#{"replay" "verify"} mode)) "fixed-mode-refused")
  (static-need (= "authorized-synthetic-history-only-v1" (System/getenv "ODISSEU_SYNTHETIC_HISTORY_ONLY")) "explicit-synthetic-guard-refused")
  (static-need (= runtime-uid (Files/getAttribute (path "/proof-output") "unix:uid" nofollow)) "proof-uid-refused")
  (load-kernel! "/proof-kernel/history.clj")
  (let [secret (runtime-secret!)
        input (path "/proof-input") output (path "/proof-output")]
    (binding [*helper-sha* (bytes-sha (Files/readAllBytes (path "/proof-code/persisted.clj")))]
      (case mode
        "replay" (artifact! input output runtime-uid secret)
        "verify" (verify-artifact! input output runtime-uid secret)))))
