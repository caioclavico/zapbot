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
(def token "ci-protected-handoff-synthetic")
(def target-db "odisseu-synthetic-scaled-core")
(def scale 24)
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
        anchor (get-in (transact [{:db/id "anchor" :scale-fixture/name "{:synthetic-slot 200}"}]) [:tempids "anchor"])
        _ (doseq [i (range scale)]
            (when (= i 12) (transact [{:db/ident :scale-fixture/counter :db/valueType :db.type/long :db/cardinality :db.cardinality/one}]))
            (transact [(cond-> {:db/id "entity" :scale-fixture/name (str "scale-fixture-entity-" i) :scale-fixture/ref anchor}
                         (>= i 12) (assoc :scale-fixture/counter (long i)))
                       [:db/add anchor :scale-fixture/name (str "{:synthetic-slot " (inc i) "}")]]))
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
    (emit {:seed {:startT start :basis basis :bootstrapSha256 (:sha bootstrap) :transactionCount (+ scale 3) :firstTx lo :lastTx hi :current current :history hist :schemaB64 (.encodeToString (java.util.Base64/getEncoder) (#'src/utf8 (#'src/canonical-schema boot))) :schemaSha256 schema-sha}}) (.flush out)
    (let [result ((ns-resolve 'a6.rehearsal-native-frames 'produce) conn final ref-conn ref-db
                  {:basis basis :startT start :resume nil} 64
                  (fn [m frame] (emit m) (.write out ^bytes frame) (.flush out)))]
      (req (= (+ scale 3) (:emitted result)))
      (emit {:terminal (:terminal result)}) (.flush out))))

(let [[dir uid & extra] *command-line-args* out (DataOutputStream. (BufferedOutputStream. System/out)) err System/err]
  (System/setOut (java.io.PrintStream. (java.io.OutputStream/nullOutputStream)))
  (System/setErr (java.io.PrintStream. (java.io.OutputStream/nullOutputStream)))
  (try (req (and (empty? extra) (= "true" (System/getenv "GITHUB_ACTIONS")) (= "github-hosted" (System/getenv "RUNNER_ENVIRONMENT"))))
       (binding [*out* (java.io.PrintWriter. (java.io.Writer/nullWriter)) *err* (java.io.PrintWriter. (java.io.Writer/nullWriter))]
         (source! (path dir) (Long/parseLong uid) out))
       (shutdown-agents) (System/exit 0)
       (catch Throwable _ (.println err "SYNTHETIC_PROTECTED_SOURCE_REFUSED") (shutdown-agents) (System/exit 2))))
