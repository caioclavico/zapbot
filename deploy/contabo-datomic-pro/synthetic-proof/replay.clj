;; Isolated SYNTHETIC proof only. Never accepts a database URI, host, or credentials.
(require '[clojure.edn :as edn] '[clojure.set :as set])
(import '[java.util Date UUID] '[java.security MessageDigest])
(defn need [ok code] (when-not ok (throw (ex-info code {:fixture-static-code code}))))
(defn sha [value]
  (format "%064x" (BigInteger. 1 (.digest (MessageDigest/getInstance "SHA-256")
                                         (.getBytes (pr-str value) "UTF-8")))))
(defn f [ns sym] (requiring-resolve (symbol ns sym)))
(defn row [datom]
  ;; Client API can encode attribute IDs as Integer, Peer as Long. Logical
  ;; IDs are exact integer numbers; never coerce opaque scalar values.
  (let [[e a v tx added] (mapv #(nth datom %) (range 5))]
    (need (every? integer? [e a tx]) "invalid-datom-id")
    [(long e) (long a) v (long tx) added]))
(defn sorted-rows [xs]
  (need (= (count xs) (count (set xs))) "duplicate-datom")
  (vec (sort-by pr-str xs)))
(defn scalar? [typ v]
  (case typ
    :db.type/ref (and (integer? v) (<= 0 v))
    :db.type/long (instance? Long v)
    :db.type/double (and (instance? Double v) (Double/isFinite v))
    :db.type/string (string? v)
    :db.type/keyword (keyword? v)
    :db.type/boolean (instance? Boolean v)
    :db.type/instant (instance? Date v)
    :db.type/uuid (instance? UUID v)
    false))
(defn datom-valid? [types [e a v tx added :as d]]
  (and (= 5 (count d)) (every? #(and (instance? Long %) (<= 0 %)) [e a tx])
       (scalar? (types a) v) (instance? Boolean added)))
(def schema
  (mapv (fn [[ident type card]]
          (cond-> {:db/ident ident :db/valueType type :db/cardinality card}
            (= ident :fixture/id) (assoc :db/unique :db.unique/identity)))
        [[:fixture/id :db.type/string :db.cardinality/one]
         [:fixture/value :db.type/long :db.cardinality/one]
         [:fixture/text :db.type/string :db.cardinality/one]
         [:fixture/link :db.type/ref :db.cardinality/many]
         [:fixture/occurred :db.type/instant :db.cardinality/one]
         [:fixture/receipt :db.type/string :db.cardinality/one]
         [:fixture/flag :db.type/boolean :db.cardinality/one]
         [:fixture/uuid :db.type/uuid :db.cardinality/one]
         [:fixture/weight :db.type/double :db.cardinality/one]]))
(def old-ms 1577836800000)
(def seed-txs
  [schema
   [{:db/id "a" :fixture/id "alpha" :fixture/value 1 :fixture/link ["b" "datomic.tx"] :fixture/weight 1.25
     :fixture/text "{:opaque-eid 123456 :ref :beta}" :fixture/flag true
     :fixture/occurred (Date. (+ old-ms 17)) :fixture/uuid #uuid "00000000-0000-0000-0000-000000000042"}
    {:db/id "b" :fixture/id "beta" :fixture/link ["a"] :fixture/value 2}
    {:db/id "datomic.tx" :fixture/receipt "compensation/synthetic-a"}]
   [[:db/add [:fixture/id "alpha"] :fixture/value 3]
    [:db/retract [:fixture/id "beta"] :fixture/link [:fixture/id "alpha"]]]
   [{:db/id "extinct" :fixture/id "extinct" :fixture/value 11}
    [:db/add [:fixture/id "alpha"] :fixture/link "extinct"]]
   [[:db/retractEntity [:fixture/id "extinct"]]]
   [[:db/add [:fixture/id "alpha"] :fixture/flag false]
    {:db/id "datomic.tx" :fixture/receipt "compensation/synthetic-b"}]
   [[:db/retract [:fixture/id "alpha"] :fixture/text "{:opaque-eid 123456 :ref :beta}"]]
   [[:db/add [:fixture/id "beta"] :fixture/link [:fixture/id "alpha"]]]
   [[:db/add [:fixture/id "alpha"] :fixture/value 7]]])
;; Equal old timestamps deliberately occur: ordering must use t, not wall time.
(defn seed [transact]
  (mapv (fn [i tx]
          (let [report (transact (conj tx {:db/id "datomic.tx"
                                          :db/txInstant (Date. (+ old-ms (quot i 2)))}))
                rows (mapv row (:tx-data report))
                ids (set (map #(nth % 3) rows))]
            (need (= 1 (count ids)) "seed-tx-identity")
            (first ids)))
        (range) seed-txs))
(defn idents-and-types [all]
  ;; Engine-owned and user schema IDs are observed from actual database values.
  (let [ident-attr (some (fn [[e _ v _ _]] (when (= v :db/ident) e)) all)
        idents (into {} (for [[e a v _ _] all :when (= a ident-attr)] [e v]))
        type-attr (some (fn [[e ident]] (when (= ident :db/valueType) e)) idents)
        types (into {} (for [[e a v _ _] all :when (= a type-attr)] [e (idents v)]))]
    (need (and ident-attr type-attr (= :db/ident (idents ident-attr))) "schema-ident-observation")
    [idents types]))
(defn scope [rows txids]
  (sorted-rows (filterv #(contains? txids (nth % 3)) rows)))
(defn pack-source [adapter engine]
  (let [{:keys [db transact log-page all history as-of]} adapter
        genesis (vec (log-page nil nil -1))
        ids (seed transact) txids (set ids)
        rows (all (db))
        [idents types] (idents-and-types rows)
        ;; Independent full synthetic query and bounded three-row pages.
        full (vec (log-page nil nil -1))
        _ (need (and (>= (count full) (count genesis))
                     (= genesis (subvec full 0 (count genesis)))) "source-bootstrap-drift")
        log (subvec full (count genesis))
        _ (need (= ids (mapv #(nth (first (:data %)) 3) log)) "source-log-seed-order")
        start (:t (first log)) end (inc (:t (last log)))
        pages (loop [cursor start result [] page-count 0]
                (let [page (vec (log-page cursor end 3))]
                  (need (<= (count page) 3) "source-page-overflow")
                  (if (empty? page) [result page-count]
                    (let [times (mapv :t page)]
                      (need (and (<= cursor (first times)) (< (last times) end)
                                 (or (= 1 (count times)) (apply < times))) "source-page-order")
                      (recur (inc (last times)) (into result page) (inc page-count))))))
        _ (need (and (= log (first pages)) (> (second pages) 1)) "source-page-completeness")
        txs (mapv #(update % :data sorted-rows) log)
        snapshots (mapv (fn [{:keys [t]}] [t (scope (all (as-of (db) t)) txids)]) txs)
        current (scope rows txids) hist (scope (all (history (db))) txids)]
    (doseq [d (mapcat :data txs)] (need (datom-valid? types d) "unsupported-source-datom"))
    (need (= (sorted-rows (mapcat :data txs)) hist) "source-history-log-difference")
    {:engine engine :bootstrap-transactions (count genesis)
     :transaction-count (count ids) :page-count (second pages)
     :txs txs :idents idents :types types :current current :history hist :snapshots snapshots}))
(defn client-source []
  (let [ns "datomic.client.api" client ((f ns "client")
           {:server-type :datomic-local :system (str "synthetic-" (UUID/randomUUID)) :storage-dir :mem})
        _ ((f ns "create-database") client {:db-name "fixture"})
        conn ((f ns "connect") client {:db-name "fixture"})]
    (pack-source
      {:db #((f ns "db") conn)
       :transact #((f ns "transact") conn {:tx-data %})
       :log-page (fn [start end limit]
                   (mapv #(update (select-keys % [:t :data]) :data (fn [rows] (mapv row rows)))
                         ((f ns "tx-range") conn {:start start :end end :limit limit})))
       :all #(mapv row ((f ns "datoms") % {:index :eavt :limit -1}))
       :history (f ns "history") :as-of (f ns "as-of")}
      "local-1.0.301")))
(defn peer-adapter [conn]
  (let [ns "datomic.api"]
    {:db #((f ns "db") conn)
     :transact #(deref ((f ns "transact") conn %))
     :log-page (fn [start end limit]
                 (let [result ((f ns "tx-range") ((f ns "log") conn) start end)]
                   (mapv #(update (select-keys % [:t :data]) :data (fn [rows] (mapv row rows)))
                         (if (= limit -1) result (take limit result)))))
     :all #(mapv row ((f ns "datoms") % :eavt))
     :history (f ns "history") :as-of (f ns "as-of")}))
(defn with-peer [callback]
  (let [ns "datomic.api" uri (str "datomic:mem://synthetic-replay-" (UUID/randomUUID))]
    (need ((f ns "create-database") uri) "synthetic-peer-create")
    (try (callback ((f ns "connect") uri)) (finally ((f ns "delete-database") uri)))))
(defn check-source [source commitment]
  (need (= commitment (sha source)) "source-commitment-drift")
  (need (= "local-1.0.301" (:engine source)) "source-engine-refused")
  (let [{:keys [txs types transaction-count history current snapshots page-count idents]} source
        ids (mapv #(nth (first (:data %)) 3) txs)
        instants (mapv (fn [{:keys [data]}]
                         (let [rows (filter #(= :db/txInstant (idents (nth % 1))) data)]
                           (need (and (= 1 (count rows)) (= (ffirst rows) (nth (first rows) 3))
                                      (last (first rows))) "source-tx-instant")
                           (.getTime ^Date (nth (first rows) 2)))) txs)]
    (need (and (= (count txs) transaction-count (count seed-txs) (count snapshots))
               (> page-count 1) (apply < (map :t txs))
               (= (count ids) (count (set ids)))
               (= (mapv :t txs) (mapv first snapshots))
               (every? (fn [{:keys [data]}] (= 1 (count (set (map #(nth % 3) data))))) txs)
               (= instants (mapv #(+ old-ms (quot % 2)) (range (count txs)))))
          "source-shape")
    (doseq [d (mapcat :data txs)] (need (datom-valid? types d) "source-datom-type"))
    (need (= history (sorted-rows (mapcat :data txs))) "source-history-log-difference")
    (need (= current (second (last snapshots))) "source-current-drift"))
  true)
(defn replay [source commitment]
  (check-source source commitment)
  (with-peer
    (fn [conn]
      (let [{:keys [db transact log-page all history as-of]} (peer-adapter conn)
            {:keys [txs idents types snapshots current] source-history :history} source
            target-genesis (vec (log-page nil nil -1))
            tx-id #(nth (first (:data %)) 3)
            one-cardinality (set (for [[e a v _ added] (mapcat :data txs)
                                       :when (and added (= :db/cardinality (idents a))
                                                  (= :db.cardinality/one (idents v)))] e))
            needed (set (mapcat (fn [[e a v tx _]]
                                  (cond-> [e a tx] (= :db.type/ref (types a)) (conj v)))
                                (mapcat :data txs)))
            ;; Existing system identities are discovered by ident, not by
            ;; numeric coincidence. Newly installed schema maps via tempids.
            mapping (atom (into {} (for [id needed :let [ident (idents id)]
                                          :when (and ident (not= "fixture" (namespace ident)))
                                          :let [target ((f "datomic.api" "entid") (db) ident)]]
                                      (do (need (some? target) "missing-target-system-ident") [id target]))))
            target-ts (atom [])
            inverse #(set/map-invert @mapping)
            inv-id (fn [id] (let [old ((inverse) id)] (need (some? old) "unmapped-target-eid") old))
            normalize (fn [rows]
                        (sorted-rows (mapv (fn [[e a v tx add]]
                                            (let [old-a (inv-id a)
                                                  old-v (if (= :db.type/ref (types old-a)) (inv-id v) v)
                                                  normalized [(inv-id e) old-a old-v (inv-id tx) add]]
                                              (need (datom-valid? types normalized) "target-datom-type")
                                              normalized)) rows)))]
        (need (= (count @mapping) (count (inverse))) "system-map-not-injective")
        (doseq [{:keys [t data] :as transaction} txs]
          (let [source-tx (tx-id transaction)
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
                inputs (remove (fn [[e a _ _ added]] (and (not added) (replacements [e a]))) data)
                forms (mapv (fn [[e a v _ added]]
                              (let [attr (idents a)]
                                (need (some? attr) "unknown-source-attribute")
                                [(if added :db/add :db/retract) (translate e) attr
                                 (if (= :db.type/ref (types a)) (translate v) v)])) inputs)
                report (transact forms)
                report-data (mapv row (:tx-data report))
                target-tx (nth (first report-data) 3)
                temp-map (:tempids report)
                new-map (into {source-tx target-tx}
                              (for [[id name] @tempids]
                                (let [target (temp-map name)]
                                  (need (some? target) "unresolved-target-tempid") [id target])))
                _ (need (empty? (set/intersection (set (keys @mapping)) (set (keys new-map)))) "source-id-reused")]
            (swap! mapping merge new-map)
            (need (= (count @mapping) (count (inverse))) "target-map-not-injective")
            (need (= data (normalize report-data)) "target-transaction-drift")
            (swap! target-ts conj ((f "datomic.api" "tx->t") target-tx))))
        (let [target-ids (set (map (fn [tx] (@mapping (tx-id tx))) txs))
              read-scope #(normalize (filterv (fn [d] (target-ids (nth d 3))) %))
              target-log (log-page (first @target-ts) (inc (last @target-ts)) -1)
              complete-target (log-page nil nil -1)]
          (need (= complete-target (into target-genesis target-log)) "target-unexpected-transaction")
          (need (= @target-ts (mapv :t target-log)) "target-log-order")
          (need (= (mapv :data txs) (mapv #(normalize (:data %)) target-log)) "target-log-drift")
          (need (= current (read-scope (all (db)))) "target-current-drift")
          (need (= source-history (read-scope (all (history (db))))) "target-history-drift")
          (need (= (mapv second snapshots) (mapv #(read-scope (all (as-of (db) %))) @target-ts)) "target-as-of-drift")
          (need (every? #(contains? @mapping %) needed) "mapping-incomplete")
          {:transactions (count txs) :mapping (count @mapping) :history (count source-history)
           :current (count current) :as-of (count snapshots)})))))
(defn negative-tests [source commitment]
  (let [text-attr (some (fn [[id ident]] (when (= ident :fixture/text) id)) (:idents source))
        text-index (first (keep-indexed #(when (= text-attr (nth %2 1)) %1)
                                       (get-in source [:txs 1 :data])))
        opaque-change (update-in source [:txs 1 :data text-index 2] (constantly "altered-opaque-payload"))
        reordered (update source :txs #(assoc % 0 (nth % 1) 1 (nth % 0)))
        missing (update source :txs pop)
        duplicate (update-in source [:txs 1 :data] #(conj % (first %)))
        mods [missing reordered duplicate opaque-change (update source :snapshots pop)]
        rehashed [missing reordered duplicate opaque-change
                  (update source :history pop)
                  (update source :current pop)
                  (assoc-in source [:snapshots 0 0] -1)]]
    (doseq [bad mods]
      (need (try (check-source bad commitment) false (catch Exception _ true)) "negative-admitted"))
    (doseq [bad rehashed]
      (need (try (check-source bad (sha bad)) false (catch Exception _ true)) "rehashed-negative-admitted"))
    (+ (count mods) (count rehashed))))
(defn run-main [[mode path & extra]]
  (need (and (empty? extra) path ( #{"source-local" "target"} mode)) "usage")
  (let [file (java.io.File. path)]
    (case mode
      "source-local" (let [source (client-source)]
                       (need (not (.exists file)) "source-output-exists")
                       (spit file (pr-str {:commitment (sha source) :source source}))
                       (println "SOURCE_LOCAL_SYNTHETIC" (:transaction-count source) (:page-count source)))
      "target" (let [{:keys [source commitment]} (edn/read-string (slurp file))]
                 (println "SYNTHETIC_REPLAY_VERIFIED" (:engine source) (replay source commitment)
                          :negative (negative-tests source commitment))))))
(try (run-main *command-line-args*) (shutdown-agents) (System/exit 0)
     (catch Throwable e
       (binding [*out* *err*] (println "SYNTHETIC_PROOF_REFUSED" (if (and (instance? clojure.lang.ExceptionInfo e)
                                                (= (.getMessage e) (:fixture-static-code (ex-data e))))
                                         (:fixture-static-code (ex-data e)) (.getName (class e)))))
       (shutdown-agents) (System/exit 2)))
