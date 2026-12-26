;; Test-only cross-language wire fixture, never accepts a DB/path/real contract.
(load-file "deploy/contabo-datomic-pro/rehearsal-foundation/export_plan.clj")
(load-file "deploy/contabo-datomic-pro/rehearsal-foundation/import_frames.clj")
(require '[odisseu.rehearsal.export-plan :as source]
         '[odisseu.rehearsal.import-frames :as target])
(import '[java.io ByteArrayOutputStream ByteArrayInputStream DataOutputStream]
        '[java.util Date] '[java.security MessageDigest] '[java.util Arrays])
(def bootstrap
  {:idents {1 :db/ident 2 :db/valueType 3 :db/cardinality 4 :db/txInstant 5 :fixture/name}
   :types {1 :db.type/keyword 2 :db.type/ref 3 :db.type/ref 4 :db.type/instant 5 :db.type/string}
   :cards {1 :db.cardinality/one 2 :db.cardinality/one 3 :db.cardinality/one
           4 :db.cardinality/one 5 :db.cardinality/one}})
(def txs [{:t 10 :data [[100 4 (Date. 1577836800000) 100 true] [200 5 "alpha" 100 true]]}
          {:t 15 :data [[101 4 (Date. 1577836801000) 101 true] [200 5 "alpha" 101 false] [200 5 "beta" 101 true]]}])
(def records (mapv (fn [tx] (:raw (#'source/bounded-tx! tx bootstrap nil))) txs))
(def framed
  (let [out (ByteArrayOutputStream.)]
    (with-open [d (DataOutputStream. out)]
      (doseq [^bytes raw records] (.writeLong d (alength raw)) (.write d raw)))
    (.toByteArray out)))
(def expected
  {:mode :synthetic-only :first-t 10 :end-exclusive 16 :transaction-count 2
   :canonical-bytes (reduce + (map alength records)) :native-datoms 5 :projected-history-count 5
   :bootstrap-sha256 (target/bootstrap-sha256 bootstrap)
   :log-sha256 (format "%064x" (BigInteger. 1 (.digest (MessageDigest/getInstance "SHA-256") framed)))})
(let [[mode & extra] *command-line-args*]
  (assert (empty? extra))
  (case mode
    "emit" (do (.write System/out framed) (.flush System/out))
    "emit-metadata"
    (doseq [k [:first-t :end-exclusive :transaction-count :canonical-bytes :native-datoms
               :projected-history-count :bootstrap-sha256 :log-sha256]]
      (println (name k) (get expected k)))
    "verify"
    (let [received (.readNBytes System/in (inc (alength framed)))]
      (assert (Arrays/equals framed received))
      (assert (= :synthetic-typed-frames-verified-no-authority
                 (:status (target/verify-stream! (ByteArrayInputStream. received) expected bootstrap))))
      (println "SYNTHETIC_WIRE_AUTHENTICATED_TYPED_PASS"))
    (assert false))
  (shutdown-agents))
