(load-file "deploy/contabo-datomic-pro/rehearsal-foundation/export_plan.clj")
(load-file "deploy/contabo-datomic-pro/rehearsal-foundation/import_frames.clj")
(require '[clojure.test :refer [deftest is run-tests]]
         '[datomic.client.api :as d]
         '[odisseu.rehearsal.export-plan :as source]
         '[odisseu.rehearsal.import-frames :as target])
(import '[java.io ByteArrayInputStream ByteArrayOutputStream DataOutputStream]
        '[java.security MessageDigest])
(defn fixture []
  (let [client (d/client {:server-type :datomic-local :system (str "import-frames-" (random-uuid)) :storage-dir :mem})
        _ (d/create-database client {:db-name "fixture"})
        conn (d/connect client {:db-name "fixture"})
        boot (:t (d/db conn))
        _ (d/transact conn {:tx-data [{:db/ident :fixture/name :db/valueType :db.type/string :db/cardinality :db.cardinality/one}
                                       {:db/ident :fixture/ref :db/valueType :db.type/ref :db/cardinality :db.cardinality/one}]})
        start (:t (d/db conn))
        {:keys [tempids]} (d/transact conn {:tx-data [{:db/id "a" :fixture/name "alpha"}
                                                       {:db/id "b" :fixture/name "beta" :fixture/ref "a"}]})
        _ (d/transact conn {:tx-data [[:db/add (tempids "a") :fixture/name "gamma"]]})
        _ (d/transact conn {:tx-data [[:db/retract (tempids "b") :fixture/ref (tempids "a")]]})
        final (d/db conn) basis (:t final)
        schema-at (fn [t] (let [db (d/as-of final t)
                                rows (mapcat (fn [attr] (map source/row (d/datoms db {:index :aevt :components [attr] :limit 16385})))
                                             [:db/ident :db/valueType :db/cardinality])]
                            (source/schema-view (vec rows))))
        page (fn [from to size] (mapv #(select-keys % [:t :data])
                                      (d/tx-range conn {:start from :end to :limit size})))
        aggregate (source/dry-run {:page page :schema-at schema-at :latest-basis #(:t (d/db conn))}
                                  start basis 2)
        txs (page start (inc basis) 128)
        frames (mapv (fn [tx] (:raw (#'source/bounded-tx! tx (schema-at (:t tx)) nil))) txs)
        out (ByteArrayOutputStream.)]
    (with-open [stream (DataOutputStream. out)]
      (doseq [^bytes raw frames] (.writeLong stream (alength raw)) (.write stream raw)))
    {:conn conn :basis basis :raw (.toByteArray out) :bootstrap (schema-at boot)
     :expected {:mode :synthetic-only :first-t start :end-exclusive (inc basis)
                :transaction-count (:transactions aggregate) :canonical-bytes (:canonical-bytes aggregate)
                :native-datoms (:native-datoms aggregate) :projected-history-count (:projected-history-count aggregate)
                :log-sha256 (:commitment aggregate) :bootstrap-sha256 (target/bootstrap-sha256 (schema-at boot))}}))
(deftest exact-native-framed-source-and-no-authority
  (let [{:keys [raw expected bootstrap conn basis]} (fixture)
        z (target/verify-stream! (ByteArrayInputStream. raw) expected bootstrap)]
    (is (= :synthetic-typed-frames-verified-no-authority (:status z)))
    (is (= (:transaction-count expected) (:transactions z)))
    (is (= (:native-datoms expected) (:native-datoms z)))
    (is (= basis (:t (d/db conn))))
    (is (every? false? (map z [:source-identity-verified :index-equivalence-verified
                                :opaque-semantics-verified :replay-authority :release-authority])))))
(deftest refuses-drift-before-claim
  (let [{:keys [raw expected bootstrap]} (fixture)
        changed (aclone raw)]
    (aset-byte changed (dec (alength changed)) (unchecked-byte 0))
    (doseq [[data contract] [[changed expected]
                            [(java.util.Arrays/copyOf raw (dec (alength raw))) expected]
                            [(byte-array (concat raw [0])) expected]
                            [raw (update expected :transaction-count inc)]
                            [raw (assoc expected :bootstrap-sha256 (apply str (repeat 64 "0")))]
                            [raw (assoc expected :mode :production)]]]
      (is (thrown? clojure.lang.ExceptionInfo (target/verify-stream! (ByteArrayInputStream. data) contract bootstrap))))))
(deftest refuses-noncanonical-and-unknown-tags
  ;; Safe EDN reader rejects unrecognized tagged literals and trailing forms,
  ;; before typed schema comparison.
  (doseq [s ["[10 {} #unsafe/x 1]" "[10 {} []] 7"]]
    (is (thrown? Exception (#'target/parse-one! (.getBytes s "UTF-8"))))))
(let [r (run-tests)] (shutdown-agents) (System/exit (+ (:fail r) (:error r))))
