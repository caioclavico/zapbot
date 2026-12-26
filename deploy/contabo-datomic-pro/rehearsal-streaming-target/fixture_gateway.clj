;; Hosted CI-only streaming Peer gateway. Fixed synthetic SQL database, no
;; real DB URI/credentials/path selection. Numeric RPC mapping and frames only
;; through private stdio; controller uses disk_map durable pending handshake.
(require '[clojure.string :as str] '[clojure.set :as set])
(import '[java.io DataInputStream DataOutputStream BufferedInputStream BufferedOutputStream ByteArrayOutputStream]
        '[java.nio.file Files] '[java.util UUID])
(def code (or (System/getenv "SYNTHETIC_FIXTURE_CODE") "deploy/contabo-datomic-pro"))
(load-file (str code "/synthetic-persisted-proof/persisted.clj"))
(load-kernel! (str code "/synthetic-history-proof/history.clj"))
(load-file (str code "/rehearsal-foundation/export_plan.clj"))
(load-file (str code "/rehearsal-foundation/import_frames.clj"))
(load-file (str code "/rehearsal-streaming-target/index_commitment.clj"))
(load-file (str code "/rehearsal-streaming-target/streaming_peer.clj"))
(require '[odisseu.rehearsal.export-plan :as src] '[odisseu.rehearsal.import-frames :as frames]
         '[odisseu.rehearsal.index-commitment :as idx] '[odisseu.rehearsal.streaming-peer :as peer])
(def token "ci-scaled-streaming-peer-v1")
(def target-db "odisseu-synthetic-scaled-core")
(def scale 1000)
(defn req [ok] (static-need ok "scaled-fixture-refused"))
(defn schema-native [db]
  (src/schema-view (vec (mapcat (fn [a] (map src/row ((f "datomic.client.api" "datoms") db {:index :aevt :components [a] :limit 16385})))
                               [:db/ident :db/valueType :db/cardinality]))))
(defn within? [row lo hi] (<= lo (nth row 3) hi))
(defn source! [input uid ^DataOutputStream out]
  (private-dir! input uid)
  (let [n "datomic.client.api" client ((f n "client") {:server-type :datomic-local :system (str "scale-src-" (UUID/randomUUID)) :storage-dir :mem})
        ref-client ((f n "client") {:server-type :datomic-local :system (str "scale-ref-" (UUID/randomUUID)) :storage-dir :mem})
        _ (req ((f n "create-database") client {:db-name "fixture"}))
        _ (req ((f n "create-database") ref-client {:db-name "fixture"}))
        conn ((f n "connect") client {:db-name "fixture"}) ref-conn ((f n "connect") ref-client {:db-name "fixture"})
        db #((f n "db") conn) ref-db ((f n "db") ref-conn) boot (schema-native (db))
        transact #((f n "transact") conn {:tx-data %})
        _ (transact [{:db/ident :scale-fixture/name :db/valueType :db.type/string :db/cardinality :db.cardinality/one}
                     {:db/ident :scale-fixture/ref :db/valueType :db.type/ref :db/cardinality :db.cardinality/one}])
        start (:t (db))
        anchor (get-in (transact [{:db/id "anchor" :scale-fixture/name "scale-fixture-anchor-0"}]) [:tempids "anchor"])
        _ (doseq [i (range scale)]
            (when (= i 500) (transact [{:db/ident :scale-fixture/counter :db/valueType :db.type/long :db/cardinality :db.cardinality/one}]))
            (transact [(cond-> {:db/id "entity" :scale-fixture/name (str "scale-fixture-entity-" i) :scale-fixture/ref anchor}
                         (>= i 500) (assoc :scale-fixture/counter (long i)))
                       [:db/add anchor :scale-fixture/name (str "scale-fixture-anchor-" (inc i))]]))
        final (db) basis (:t final)
        tx-range (f n "tx-range")
        lo (nth (first (:data (first (tx-range conn {:start start :end (inc start) :limit 1})))) 3)
        hi (nth (first (:data (first (tx-range conn {:start basis :end (inc basis) :limit 1})))) 3)
        read-index (fn [d] (idx/observe (filter #(within? % lo hi) (map src/row ((f n "datoms") d {:index :eavt :limit -1})))))
        current (read-index final) hist (read-index ((f n "history") final))
        schema-sha (frames/bootstrap-sha256 boot)
        _ (load-file (str code "/rehearsal-aggregate-ci/a6_rehearsal_export_plan.clj"))
        _ (load-file (str code "/rehearsal-aggregate-ci/a6_rehearsal_aggregate.clj"))
        _ (load-file (str code "/rehearsal-streaming-export/a6_rehearsal_native_frames.clj"))
        bootstrap ((ns-resolve 'odisseu.rehearsal.aggregate 'native-bootstrap) ref-conn ref-db (:t ref-db))
        witness {:format token :bootstrap boot :schema-sha256 schema-sha :native-bootstrap-sha256 (:sha bootstrap)
                 :first-t start :basis basis :current current :history hist :scale scale}
        json (f "clojure.data.json" "write-str")
        emit (fn [meta] (let [raw (.getBytes (json meta) "UTF-8")] (req (<= 1 (alength raw) 65536))
                          (.writeInt out (alength raw)) (.write out raw)))]
    (write-once! input "source-proof.edn" uid witness)
    (emit {:seed {:startT start :basis basis :bootstrapSha256 (:sha bootstrap) :transactionCount (+ scale 3)}}) (.flush out)
    (let [result ((ns-resolve 'a6.rehearsal-native-frames 'produce) conn final ref-conn ref-db
                  {:basis basis :startT start :resume nil} 64
                  (fn [m frame] (emit m) (.write out ^bytes frame) (.flush out)))]
      (req (= (+ scale 3) (:emitted result)))
      (emit {:terminal (:terminal result)}) (.flush out))))
(defn load-contract! [input uid]
  (let [raw (read-private! input "source-proof.edn" uid (* 1024 1024))
        witness (parse-edn raw) receipt (parse-edn (read-private! input "envelope-proof.edn" uid 65536))
        _ (req (and (= #{:format :bootstrap :schema-sha256 :native-bootstrap-sha256 :first-t :basis :current :history :scale} (set (keys witness)))
                    (= token (:format witness)) (= scale (:scale witness))
                    (= #{:format :source-sha256 :scope-sha256 :manifest-sha256 :checkpoint-sha256 :target-identity-sha256 :native-bootstrap-sha256
                         :first-t :last-t :transaction-count :framed-bytes :log-sha256 :index-parity-pending} (set (keys receipt)))
                    (= token (:format receipt)) (= (bytes-sha raw) (:source-sha256 receipt))
                    (= (:native-bootstrap-sha256 witness) (:native-bootstrap-sha256 receipt))
                    (= (:first-t witness) (:first-t receipt)) (= (:basis witness) (:last-t receipt))
                    (= (+ scale 3) (:transaction-count receipt)) (true? (:index-parity-pending receipt))
                    (every? peer/hex? (map receipt [:source-sha256 :scope-sha256 :manifest-sha256 :checkpoint-sha256 :target-identity-sha256 :log-sha256]))))]
    {:witness witness :receipt receipt
     :expected {:first-t (:first-t receipt) :end-exclusive (inc (:last-t receipt)) :transaction-count (:transaction-count receipt)
                :framed-bytes (:framed-bytes receipt) :log-sha256 (:log-sha256 receipt) :bootstrap-sha256 (:schema-sha256 witness)}}))
(defn read-line! [^DataInputStream in]
  (let [buf (ByteArrayOutputStream.)]
    (loop [] (let [b (.read in)]
               (req (and (<= 0 b 127) (< (.size buf) (* 8 1024 1024))))
               (if (= b 10) (.toString buf "US-ASCII") (do (.write buf b) (recur)))))))
(defn emit! [^DataOutputStream out & fields]
  (let [line (str (str/join "\t" fields) "\n") raw (.getBytes line "US-ASCII")]
    (req (<= 1 (alength raw) (* 8 1024 1024))) (.write out raw) (.flush out)))
(defn number [s] (req (re-matches #"0|[1-9][0-9]{0,18}" s)) (Long/parseLong s))
(defn pairs [s]
  (if (= "-" s) {} (let [rows (mapv #(let [[a b & extra] (str/split % #":" -1)] (req (and (empty? extra) b)) [(number a) (number b)]) (str/split s #"," -1))
                            _ (req (<= 1 (count rows) 100000)) m (into {} rows)]
                        (req (= (count rows) (count m) (count (set (vals m))))) m)))
(defn pair-text [m] (if (empty? m) "-" (str/join "," (map (fn [[k v]] (str k ":" v)) (sort-by key m)))))
(defn ids-text [ids] (if (empty? ids) "-" (str/join "," (sort ids))))
(defn reply [in command fields]
  (let [parts (str/split (read-line! in) #"\t" -1)] (req (and (= (inc fields) (count parts)) (= command (first parts)))) (vec (rest parts))))
(defn sql-uri [secret ro?] (str/replace (fixed-sql-uri target-name secret ro?) target-name target-db))
(defn db-names [secret] (set ((f "datomic.api" "get-database-names") (fixed-sql-uri "*" secret false))))
(defn sibling-basis [secret] (with-sql-readonly "odisseu-synthetic-staging" secret #(db-basis ((f "datomic.api" "db") %))))
(defn system-map [conn bootstrap]
  (let [db ((f "datomic.api" "db") conn) target-schema (schema-view ((:all (peer-adapter conn)) db))
        by-ident (set/map-invert (:idents target-schema))
        mapping (into {} (for [[id ident] (:idents bootstrap) :let [t (by-ident ident)] :when (some? t)]
                           (do (req (= (get-in bootstrap [:types id]) (get-in target-schema [:types t])))
                               (req (= (get-in bootstrap [:cards id]) (get-in target-schema [:cards t]))) [id t])))]
    (req (and (seq mapping) (= (count mapping) (count (set (vals mapping)))))) mapping))
(defn stream-only! [contract in out]
  (loop [state (peer/open-stream (get-in contract [:witness :bootstrap]) (:expected contract))]
    (if (= (:count state) (get-in contract [:expected :transaction-count]))
      (do (req (= -1 (.read ^DataInputStream in))) (req (peer/complete-stream! state)) (emit! out "TYPED_PASS"))
      (let [{next-state :state} (peer/inspect-frame! state (peer/read-frame in))] (recur next-state)))))
(defn replay! [contract in out secret]
  (req (= #{"odisseu-synthetic-staging"} (db-names secret)))
  ;; Controller writes an exclusive attempt before process starts. Target is
  ;; new, no retry on any uncertain create/transaction result.
  (req ((f "datomic.api" "create-database") (sql-uri secret false)))
  (let [conn ((f "datomic.api" "connect") (sql-uri secret false)) sibling (sibling-basis secret)]
    (try
      (let [genesis (pristine! conn) system (system-map conn (get-in contract [:witness :bootstrap]))]
        (emit! out "INIT" (:basis genesis) (sha genesis) sibling (pair-text system))
        (req (= ["ready"] (reply in "MAP_READY" 1)))
        (loop [state (peer/open-stream (get-in contract [:witness :bootstrap]) (:expected contract))]
          (if (= (:count state) (get-in contract [:expected :transaction-count]))
            (do (req (= -1 (.read ^DataInputStream in))) (req (peer/complete-stream! state))
                (req (and (= sibling (sibling-basis secret)) (= #{"odisseu-synthetic-staging" target-db} (db-names secret))))
                (emit! out "REPLAY_DONE" (db-basis ((f "datomic.api" "db") conn))))
            (let [{next-state :state tx :tx} (peer/inspect-frame! state (peer/read-frame in))
                  _ (emit! out "LOOKUP" (ids-text (:needed tx)))
                  known (pairs (first (reply in "MAP" 1)))
                  plan (peer/plan tx known (db-basis ((f "datomic.api" "db") conn)))
                  _ (emit! out "PENDING" (:count state) (:t tx) (:source-tx tx) (:frame-sha256 tx) (:report-sha256 plan)
                           (ids-text (:allocation-ids plan)) (:before-target-t plan))
                  pending (first (reply in "GO" 1))
                  result (peer/apply-native! conn plan pending)
                  _ (emit! out "ACCEPT" (:pending-sha256 result) (:target-t result) (:target-tx result) (:report-sha256 result) (pair-text (:allocations result)))
                  _ (req (peer/hex? (first (reply in "ACK" 1))))]
              (recur next-state)))))
      (finally ((f "datomic.api" "release") conn)))))
(defn verify-index! [db schema tx-lo tx-hi in out expected label]
  (let [datoms (f "datomic.api" "datoms")
        normalize-rows (fn [rows reverse]
                         ;; Reverse target→source mapping only for rows in the
                         ;; replayed transaction range. No plaintext files.
                         (mapv (fn [[e a v t added]]
                                 (let [a0 (reverse a) e0 (reverse e) t0 (reverse t)
                                       v0 (if (= :db.type/ref (get-in schema [:types a0])) (reverse v) v)]
                                   (req (and (some? a0) (some? e0) (some? t0) (some? v0))) [e0 a0 v0 t0 added])) rows))]
    (loop [state (idx/begin)]
      (emit! out "INDEX_NEXT" label)
      (let [[pair] (reply in "ENTITY" 1)]
        (if (= pair "end")
          (let [observed (idx/complete state)
                count-native (reduce (fn [n d] (if (within? (src/row d) tx-lo tx-hi) (inc n) n)) 0 (datoms db :eavt))]
            (req (and (= observed expected) (= count-native (:count observed))))
            (emit! out "INDEX_PASS" label (:count observed) (:sha256 observed)))
          (let [m (pairs pair) _ (req (= 1 (count m))) [e target] (first m)
                [rows _] (reduce (fn [[acc bytes] row]
                                   (let [n (alength (.getBytes (pr-str row) "UTF-8"))]
                                     (req (and (< (count acc) 100000) (<= 1 n (* 16 1024 1024)) (<= (+ bytes n) (* 64 1024 1024))))
                                     [(conj acc row) (+ bytes n)])) [[] 0]
                                 (filter #(within? % tx-lo tx-hi) (map src/row (datoms db :eavt target))))]
            (if (empty? rows) (recur state)
              (let [;; need reverse attr/e/tx plus any potential value-ref; refs
                    ;; are distinguished after attr resolved. Include every
                    ;; nonnegative numeric value as optional lookup, never
                    ;; reinterpret scalar values as refs.
                    ids (set (mapcat (fn [[e a v t _]] (cond-> [e a t] (peer/eid? v) (conj v))) rows))
                    _ (emit! out "REVERSE" (ids-text ids)) reverse (pairs (first (reply in "MAP" 1)))
                    normalized (normalize-rows rows reverse)
                    _ (req (every? #(= e (first %)) normalized))]
                (recur (idx/add-entity state normalized))))))))))
(defn verify! [contract in out secret]
  (req (= #{"odisseu-synthetic-staging" target-db} (db-names secret)))
  (let [conn ((f "datomic.api" "connect") (sql-uri secret true))]
    (try
      (let [db ((f "datomic.api" "db") conn) expected (:expected contract)
            [genesis-basis genesis-sha target-basis sibling] (reply in "VERIFY_INIT" 4)
            genesis-basis (number genesis-basis) target-basis (number target-basis) sibling (number sibling)
            genesis-db ((f "datomic.api" "as-of") db genesis-basis)
            adapter (peer-adapter conn)
            genesis {:basis genesis-basis :log (log-proof ((:log-page adapter) nil (inc genesis-basis) -1)) :current (raw-snapshot ((:all adapter) genesis-db))}
            _ (req (and (= genesis-sha (sha genesis)) (= target-basis (db-basis db)) (= sibling (sibling-basis secret))))
            result (loop [state (peer/open-stream (get-in contract [:witness :bootstrap]) expected) first-tx nil last-tx nil target-first nil target-last nil]
                     (if (= (:count state) (:transaction-count expected))
                       (do (req (peer/complete-stream! state)) {:schema (:schema state) :first-tx first-tx :last-tx last-tx :target-first target-first :target-last target-last})
                       (let [{next-state :state tx :tx} (peer/inspect-frame! state (peer/read-frame in))
                             _ (emit! out "VERIFY_LOOKUP" (:count state) (:t tx) (:source-tx tx) (:frame-sha256 tx) (peer/digest (:data tx)) (ids-text (:needed tx)))
                             [tt txid map-text] (reply in "VERIFY_MAP" 3) tt (number tt) txid (number txid) mapping (pairs map-text)
                             native ((:log-page adapter) tt (inc tt) 2)
                             _ (req (and (= 1 (count native)) (= tt (:t (first native))) (= txid (mapping (:source-tx tx)))
                                         (= txid (nth (first (:data (first native))) 3))
                                         (= (:data tx) (peer/normalize (:schema tx) mapping (:data (first native))))
                                         (or (nil? target-last) (< target-last tt))))]
                         (emit! out "VERIFY_T" tt)
                         (recur next-state (or first-tx txid) txid (or target-first tt) tt))))
            _ (req (= target-basis (:target-last result)))
            ;; Independent native log count confirms no extra txs between target genesis and final basis.
            actual-count (reduce (fn [n _] (inc n)) 0 ((f "datomic.api" "tx-range") ((f "datomic.api" "log") conn) (inc genesis-basis) (inc target-basis)))]
        (req (= actual-count (:transaction-count expected)))
        (verify-index! db (:schema result) (:first-tx result) (:last-tx result) in out (get-in contract [:witness :current]) "current")
        (verify-index! ((f "datomic.api" "history") db) (:schema result) (:first-tx result) (:last-tx result) in out (get-in contract [:witness :history]) "history")
        (req (= -1 (.read ^DataInputStream in)))
        (req (and (= target-basis (db-basis ((f "datomic.api" "db") conn))) (= sibling (sibling-basis secret))
                  (= #{"odisseu-synthetic-staging" target-db} (db-names secret))))
        (emit! out "VERIFY_DONE" target-basis))
      (finally ((f "datomic.api" "release") conn)))))
(let [[mode & args] *command-line-args* out (DataOutputStream. (BufferedOutputStream. System/out)) err System/err
      in (DataInputStream. (BufferedInputStream. System/in)) sink (java.io.PrintStream. (java.io.OutputStream/nullOutputStream))
      null-writer (java.io.PrintWriter. (java.io.Writer/nullWriter))]
  (System/setOut sink) (System/setErr sink)
  (try (binding [*out* null-writer *err* null-writer]
         (if (= mode "source")
           (do (req (= 2 (count args))) (source! (path (first args)) (number (second args)) out))
           (do (req (and (empty? args) (= token (System/getenv "ODISSEU_SYNTHETIC_SCALED_CI"))))
               (let [contract (load-contract! (path "/proof-input") 10001)]
                 (case mode "typed" (stream-only! contract in out)
                            "replay" (replay! contract in out (runtime-secret!))
                            "verify" (verify! contract in out (runtime-secret!)) (req false))))))
       (shutdown-agents) (System/exit 0)
       (catch Throwable e
         (let [s (or (:fixture-static-code (ex-data e)) (:reason (ex-data e)) (.getName (class e))) s (if (keyword? s) (name s) s)]
           (.println err (str "SYNTHETIC_SCALED_GATEWAY_REFUSED " (if (and (string? s) (re-matches #"[a-zA-Z0-9_.-]{1,100}" s)) s "unclassified"))))
         (shutdown-agents) (System/exit 2))))
