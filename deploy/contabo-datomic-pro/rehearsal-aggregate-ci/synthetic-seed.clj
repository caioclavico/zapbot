;; Synthetic hosted CI only. No real data or arbitrary paths.
(require '[datomic.client.api :as d])
(defn kw [n] (keyword "fixture" (str "f" n)))
(defn seed! [client name n]
  (assert (true? (d/create-database client {:db-name name})))
  (let [conn (d/connect client {:db-name name})
        _ (d/transact conn {:tx-data
                             (vec (concat [{:db/ident :fixture/id :db/valueType :db.type/long :db/cardinality :db.cardinality/one :db/unique :db.unique/identity}
                                           {:db/ident :fixture/text :db/valueType :db.type/string :db/cardinality :db.cardinality/one}]
                                          (for [i (range 96)]
                                            {:db/ident (kw i) :db/valueType :db.type/long :db/cardinality :db.cardinality/one})))})
        _ (d/transact conn {:tx-data (mapv (fn [i] {:fixture/id i :fixture/text "synthetic-profile"
                                                   :fixture/f0 0 :fixture/f1 0 :fixture/f2 0 :fixture/f3 0})
                                                 (range 128))})]
    (doseq [i (range n)]
      (d/transact conn {:tx-data
                        (vec (concat (for [a (range 4)]
                                       [:db/add [:fixture/id (mod i 128)] (kw (+ a (* 4 (mod (quot i 128) 24)))) (+ i 1 a)])
                                     [[:db/add [:fixture/id (mod i 128)] :fixture/text (str "synthetic-step-" i)]]))}))
    conn))
(try
  (let [path (java.io.File. "/audit-storage")]
    (assert (and (.isDirectory path) (= "/audit-storage" (.getCanonicalPath path))
                 (empty? (.listFiles path))))
    (let [client (d/client {:server-type :datomic-local :system "synthetic-image-ci" :storage-dir "/audit-storage"})]
      (assert (empty? (d/list-databases client {})))
      (mapv #(seed! client % 512) ["core" "platform"])
      (assert (= #{"core" "platform"} (set (d/list-databases client {}))))
      (println "SYNTHETIC_IMAGE_TWO_BANK_SEED_READY")))
  (catch Throwable _ (println "SYNTHETIC_IMAGE_SEED_REFUSED") (shutdown-agents) (System/exit 2)))
(shutdown-agents)
(System/exit 0)
