(load-file "deploy/contabo-datomic-pro/rehearsal-foundation/export_plan.clj")
(load-file "deploy/contabo-datomic-pro/rehearsal-foundation/import_frames.clj")
(load-file "deploy/contabo-datomic-pro/rehearsal-streaming-target/index_commitment.clj")
(load-file "deploy/contabo-datomic-pro/rehearsal-streaming-target/streaming_peer.clj")
(require '[clojure.test :refer [deftest is run-tests]] '[odisseu.rehearsal.export-plan :as src]
         '[odisseu.rehearsal.import-frames :as frames] '[odisseu.rehearsal.index-commitment :as idx]
         '[odisseu.rehearsal.streaming-peer :as peer])
(import '[java.util Date] '[java.nio ByteBuffer] '[java.security MessageDigest])
(def bootstrap {:idents {0 :db.part/db 1 :db/ident 2 :db/valueType 3 :db/cardinality 4 :db/txInstant 5 :scale-fixture/name 6 :scale-fixture/ref}
                :types {1 :db.type/keyword 2 :db.type/ref 3 :db.type/ref 4 :db.type/instant 5 :db.type/string 6 :db.type/ref}
                :cards {1 :db.cardinality/one 2 :db.cardinality/one 3 :db.cardinality/one 4 :db.cardinality/one 5 :db.cardinality/one 6 :db.cardinality/one}})
(defn framed [t rows]
  (let [raw (:raw (#'src/bounded-tx! {:t t :data rows} bootstrap nil))]
    (.array (doto (ByteBuffer/allocate (+ 8 (alength raw))) (.putLong (alength raw)) (.put raw)))))
(defn expected [raw] {:first-t 10 :end-exclusive 11 :transaction-count 1 :framed-bytes (alength raw)
                     :log-sha256 (peer/sha raw) :bootstrap-sha256 (frames/bootstrap-sha256 bootstrap)})
(deftest typed-plan-and-no-physical-scalar-rewrite
  (let [rows [[100 4 (Date. 1577836800000) 100 true] [200 5 "scale-fixture-name-1" 100 true]
              [201 5 "scale-fixture-name-2" 100 true] [201 6 200 100 true]]
        raw (framed 10 rows) {:keys [state tx]} (peer/inspect-frame! (peer/open-stream bootstrap (expected raw)) raw)
        p (peer/plan tx {4 40 5 50 6 60} 1000)]
    (is (peer/complete-stream! state))
    (is (= [100 200 201] (:allocation-ids p)))
    (is (= 4 (count (:forms p))))
    (is (some #{[:db/add "fixture-eid-201" :scale-fixture/ref "fixture-eid-200"]} (:forms p)))
    (is (thrown? Exception (peer/plan tx {4 40 5 50} 1000)))
    (is (thrown? Exception (peer/plan tx {4 40 5 50 6 50} 1000)))
    (is (thrown? Exception (peer/plan tx {4 40 5 50 6 60 100 900} 1000)))))
(deftest typed-opaque-and-frame-drift-refusal
  (let [rows [[100 4 (Date. 1577836800000) 100 true] [200 5 "{:db/id 200}" 100 true]] raw (framed 10 rows)]
    (is (thrown? Exception (peer/inspect-frame! (peer/open-stream bootstrap (expected raw)) raw))))
  (let [rows [[100 4 (Date. 1577836800000) 100 true] [200 5 "scale-fixture-name-1" 100 true]] raw (framed 10 rows)
        exp (assoc (expected raw) :log-sha256 (apply str (repeat 64 "0")))
        state (:state (peer/inspect-frame! (peer/open-stream bootstrap exp) raw))]
    (is (thrown? Exception (peer/complete-stream! state)))))
(deftest normative-source-ordered-index
  (let [rows [[0 1 :db.part/db 100 true] [2 6 9 104 false] [2 5 "scale-fixture-name-1" 101 true] [10 6 2 102 true]]
        md (MessageDigest/getInstance "SHA-256")
        _ (.update md (.getBytes "odisseu-index-source-order-v1\u0000" "UTF-8"))
        _ (doseq [row (sort-by (juxt first pr-str) rows)]
            (let [raw (.getBytes (pr-str row) "UTF-8")]
              (.update md (.array (doto (ByteBuffer/allocate 8) (.putLong (alength raw))))) (.update md raw)))
        exp {:format "odisseu-index-source-order-v1" :count 4 :sha256 (format "%064x" (BigInteger. 1 (.digest md)))}]
    (is (= exp (idx/observe rows)))
    (is (= exp (idx/observe [(nth rows 0) (nth rows 2) (nth rows 1) (nth rows 3)])))
    (is (thrown? Exception (idx/observe (reverse rows))))
    (is (not= exp (idx/observe (conj rows (last rows)))))))
(let [r (run-tests)] (shutdown-agents) (System/exit (+ (:fail r) (:error r))))
