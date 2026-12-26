;; Hosted synthetic fixture only; fixed disposable copy, no real storage path.
(require '[datomic.client.api :as d])
(defn need [ok]
  (when-not ok (throw (ex-info "synthetic native migration019 observation refused" {}))))
(defn row [datom] (mapv #(nth datom %) (range 5)))
(defn eid [db ident]
  (let [id (:db/id (d/pull db [:db/id] ident))]
    (need (integer? id))
    id))
(try
  (let [dir (java.io.File. "/synthetic-observer")
        _ (need (and (.isDirectory dir) (= "/synthetic-observer" (.getCanonicalPath dir))))
        client (d/client {:server-type :datomic-local :system "odisseu-m90-core"
                          :storage-dir "/synthetic-observer"})
        _ (need (= ["core"] (vec (d/list-databases client {}))))
        conn (d/connect client {:db-name "core"})
        db (d/db conn)
        basis (:t db)
        _ (need (and (integer? basis) (<= 1 basis 511)))
        migration (eid db :odisseu.schema/migration-id)
        attribute (eid db :operation-receipt/id)
        unique-id (eid db :db/unique)
        identity-id (eid db :db.unique/identity)
        value-id (eid db :db.unique/value)
        ;; Independent native scan, bounded to this small actual fixture.
        txs (vec (d/tx-range conn {:start 0 :end (inc basis) :limit 512}))
        _ (need (= (mapv :t txs) (vec (range (inc basis)))))
        marker? (fn [[_ a v _ add?]]
                  (and (= a migration) (= v "pokemon/019-operation-receipt-unique-value") (true? add?)))
        rows (mapv (fn [{:keys [data]}]
                     (let [page (mapv row (take 100001 data))]
                       (need (<= (count page) 100000))
                       page)) txs)
        _ (need (<= (reduce + (map count rows)) 100000))
        hits (filterv #(some marker? %) rows)
        _ (need (= 1 (count hits)))
        migration-rows (first hits)
        markers (filterv marker? migration-rows)
        _ (need (= 1 (count markers)))
        tx (nth (first markers) 3)
        _ (need (every? #(= tx (nth % 3)) migration-rows))
        retract [attribute unique-id identity-id tx false]
        add [attribute unique-id value-id tx true]
        frequencies (frequencies migration-rows)
        n (get frequencies retract 0)
        repeated (into {} (filter #(> (val %) 1) frequencies))
        _ (need (and (#{1 2} n) (= 1 (get frequencies add))
                     (= repeated (if (= n 2) {retract 2} {}))))
        historical (vec (d/datoms (d/history db) {:index :eavt
                                                  :components [attribute unique-id identity-id] :limit 64}))
        _ (need (and (< (count historical) 64)
                     (= 1 (count (filter #(= retract (row %)) historical)))))
        _ (need (= db (d/db conn)))]
    (println (str "SYNTHETIC_NATIVE_MIGRATION019_DUPLICATE_COUNT=" (dec n))))
  (catch Throwable _
    (println "SYNTHETIC_NATIVE_MIGRATION019_OBSERVER_REFUSED")
    (shutdown-agents)
    (System/exit 1)))
(shutdown-agents)
(System/exit 0)
