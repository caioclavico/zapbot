;; Isolated SYNTHETIC proof only. Never accepts a database URI, host, or credentials.
(require '[clojure.edn :as edn] '[clojure.set :as set] '[clojure.string :as str])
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
    :db.type/long (and (or (instance? Long v) (instance? Integer v)) (<= Long/MIN_VALUE v Long/MAX_VALUE))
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
(defn schema-view [rows]
  (let [ident-id (some (fn [[e _ v _ _]] (when (= v :db/ident) e)) rows)
        idents (into {} (for [[e a v _ _] rows :when (= a ident-id)] [e v]))
        by-ident (set/map-invert idents)
        types (into {} (for [[e a v _ _] rows :when (= a (by-ident :db/valueType))] [e (idents v)]))
        cards (into {} (for [[e a v _ _] rows :when (= a (by-ident :db/cardinality))] [e (idents v)]))]
    (need (and ident-id (= :db/ident (idents ident-id)) (= (count idents) (count by-ident))) "schema-observation")
    {:idents idents :types types :cards cards}))
(defn schema-step [prev next]
  ;; New schema may appear at every tx. Changes in existing attribute type,
  ;; cardinality or ident require their own migration semantics; refuse.
  (doseq [k [:idents :types :cards], [id value] (get prev k)]
    (need (= value (get-in next [k id])) "unsupported-schema-transformation"))
  next)
(defn sorted-tx [schema rows]
  ;; Native Local migration019 actually reports one retraction twice.
  ;; Preserve the complete multiset; only this exact known schema-log shape
  ;; is admitted, and its native index projection is verified independently.
  (let [idents (:idents schema)
        repeated (filterv #(> (second %) 1) (frequencies rows))]
    (when (seq repeated)
      (need (= 1 (count repeated)) "unsupported-native-duplicate")
      (let [[[e a v tx added :as d] n] (first repeated)]
        (need (and (= n 2) (false? added)
                   (= :operation-receipt/id (idents e))
                   (= :db/unique (idents a))
                   (= :db.unique/identity (idents v))
                   (= 1 (count (filter (fn [[_ a2 v2 tx2 add2]]
                                         (and (= tx tx2) add2 (= :odisseu.schema/migration-id (idents a2))
                                              (= "pokemon/019-operation-receipt-unique-value" v2))) rows)))
                   (= 1 (count (filter (fn [[e2 a2 v2 tx2 add2]]
                                         (and (= e e2) (= a a2) (= tx tx2) add2
                                              (= :db.unique/value (idents v2)))) rows))))
              "unsupported-native-duplicate")))
    (vec (sort-by pr-str rows))))
(defn history-projection [txs]
  ;; The native EAVT history indexes the repeated logical fact once, unlike
  ;; tx-range's exact multiset. Validate the singular known repeated shape.
  (sorted-rows (mapcat (fn [{:keys [schema data]}] (distinct (sorted-tx schema data))) txs)))
(defn scope [rows ids] (sorted-rows (filterv #(contains? ids (nth % 3)) rows)))
(defn snapshot-proof [rows] [(count rows) (sha rows)])
(defn app-seed! [conn client n]
  (doseq [ns '[pokemon.tests.xp-reconciliation-cas-a6-test pokemon.tests.professor-a64-test
               pokemon.domain.growth pokemon.infrastructure.datomic.xp-reconciliation
               pokemon.infrastructure.datomic.store pokemon.infrastructure.datomic.profile-store
               pokemon.application.ports odisseu.persistence.datomic]] (require ns))
  (let [recon-ns 'pokemon.tests.xp-reconciliation-cas-a6-test
        prof-ns 'pokemon.tests.professor-a64-test
        historical-id (var-get (ns-resolve recon-ns 'id))
        call-prof #(ns-resolve prof-ns %)
        client-var (ns-resolve 'odisseu.persistence.datomic 'client)
        ensure-var (ns-resolve 'odisseu.persistence.datomic 'ensure-db!)
        growth-var (ns-resolve 'pokemon.domain.growth 'progressive-enabled?)]
    ;; Constructor seam only: existing app fixture code cannot open disk or
    ;; external database. It runs against the one disposable Local connection.
    (with-redefs-fn {client-var (constantly client) ensure-var (fn [_ _] conn)
                     growth-var (constantly true)}
      (fn []
        (need (identical? conn ((ns-resolve recon-ns 'seeded))) "app-seed-connection-drift")
        (let [preview ((f "pokemon.infrastructure.datomic.xp-reconciliation" "preview") conn historical-id historical-id)
              reconciliation ((f "pokemon.infrastructure.datomic.xp-reconciliation" "reconcile!") conn historical-id historical-id (:snapshot-sha256 preview))
              s ((f "pokemon.infrastructure.datomic.store" "make-store") conn)
              ctx0 ((call-prof 'boot!) s "synthetic-history-chat" "synthetic-history-user")
              pidgey (var-get (call-prof 'pidgey))
              ctx1 ((call-prof 'add!) s ctx0 pidgey)
              ctx ((call-prof 'add!) s ctx1 (assoc pidgey :id-pokemon "synthetic-history-target"))
              sent ((f "pokemon.infrastructure.datomic.profile-store" "professor-send!") conn (assoc ctx :operation-id "synthetic-history-send") 0 1000)
              confirmed ((f "pokemon.infrastructure.datomic.profile-store" "professor-confirm!") conn (assoc ctx :operation-id "synthetic-history-confirm") (:token sent) 1001)
              used ((f "pokemon.infrastructure.datomic.profile-store" "professor-use!") conn (assoc ctx :operation-id "synthetic-history-use") 0)]
          (need (= :applied (:status reconciliation)) "historical-compensation-refused")
          (need (true? (:confirmed confirmed)) "professor-donation-refused")
          (need (true? (:used used)) "professor-use-refused")
          ;; Moderate actual application transaction workload. All ids are
          ;; synthetic and unique; no gameplay state leaves this process.
          (dotimes [i n]
            ((f "pokemon.application.ports" "register-trainer-victory!") s
             (assoc ctx :operation-id (str "synthetic-history-victory-" i))))
          true)))))
(defn opaque-audit [rows schema known]
  ;; Static detector only. Values are never rewritten or printed. Numeric
  ;; candidates are exact known synthetic application/tx EIDs, not all numbers.
  (let [json-read (f "clojure.data.json" "read-str")
        known (set (filter #(and (integer? %) (> % 1000000)) known))
        counts (atom {:strings 0 :structured 0 :unparsed 0 :eid-like-keys 0
                      :numeric-id-matches 0 :numeric-string-id-matches 0})
        visit (fn visit [value]
                (cond
                  (map? value) (doseq [[k v] value]
                                 (when (re-find #"(?i)(^|[/_-])(eid|entity[-_]id|db/id|tx[-_]id|datomic[-_]id)$" (str/replace (str k) #"^:" ""))
                                   (swap! counts update :eid-like-keys inc))
                                 (visit v))
                  (sequential? value) (doseq [v value] (visit v))
                  (set? value) (doseq [v value] (visit v))
                  (and (integer? value) (contains? known value)) (swap! counts update :numeric-id-matches inc)
                  (and (string? value) (re-matches #"[0-9]{7,19}" value))
                  (when (try (contains? known (Long/parseLong value)) (catch Exception _ false))
                    (swap! counts update :numeric-string-id-matches inc))))]
    (doseq [[_ a v _ _] rows :when (= :db.type/string (get-in schema [:types a]))]
      (swap! counts update :strings inc)
      (let [text (str/trim v)]
        (when (re-matches #"[0-9]{7,19}" text) (visit text))
        (when (or (str/starts-with? text "{") (str/starts-with? text "[")
                  (str/starts-with? text "odisseu.gz;"))
          (let [parsed (try (if (str/starts-with? text "odisseu.gz;")
                               ((f "pokemon.domain.battle" "decode-compact-edn") text)
                               (json-read text))
                            (catch Exception _
                              (try
                                (let [r (java.io.PushbackReader. (java.io.StringReader. text))
                                      value (edn/read {:eof ::eof} r)]
                                  (if (= ::eof (edn/read {:eof ::eof} r)) value ::unparsed))
                                (catch Exception _ ::unparsed))))]
            (if (= parsed ::unparsed)
              (swap! counts update :unparsed inc)
              (do (swap! counts update :structured inc) (visit parsed)))))))
    @counts))
(defn client-source [n]
  (let [ns "datomic.client.api" client ((f ns "client")
           {:server-type :datomic-local :system (str "synthetic-history-" (UUID/randomUUID)) :storage-dir :mem})
        _ ((f ns "create-database") client {:db-name "fixture"})
        conn ((f ns "connect") client {:db-name "fixture"})
        db #((f ns "db") conn)
        transact #((f ns "transact") conn {:tx-data %})
        all #(mapv row ((f ns "datoms") % {:index :eavt :limit -1}))
        history (f ns "history") as-of (f ns "as-of")
        log-page (fn [start end limit]
                   (mapv #(update (select-keys % [:t :data]) :data (fn [rows] (mapv row rows)))
                         ((f ns "tx-range") conn {:start start :end end :limit limit})))
        genesis (vec (log-page nil nil -1))
        initial-schema (schema-view (all (db)))
        _ (app-seed! conn client n)
        app-log (subvec (vec (log-page nil nil -1)) (count genesis))
        app-tids (set (map #(nth (first (:data %)) 3) app-log))
        app-schema (schema-view (all (db)))
        app-rows (scope (all (history (db))) app-tids)
        app-known (set (mapcat (fn [[e a v tx _]]
                                (cond-> [e tx] (= :db.type/ref (get-in app-schema [:types a])) (conj v))) app-rows))
        app-audit (opaque-audit app-rows app-schema app-known)
        ;; Separately labelled detector control and dynamic schema introduced
        ;; after application writes; never counted as an app-produced payload.
        _ (transact [{:db/ident :synthetic-history/opaque
                      :db/valueType :db.type/string :db/cardinality :db.cardinality/one}
                     {:db/ident :synthetic-history/ref
                      :db/valueType :db.type/ref :db/cardinality :db.cardinality/one}])
        existing (first (filter #(and (integer? %) (> % 1000000)) (sort app-known)))
        _ (need (some? existing) "detector-control-id-missing")
        _ (transact [{:db/id "synthetic-history-control"
                      :synthetic-history/opaque (pr-str {:entity-id existing :numeric-string (str existing)})
                      :synthetic-history/ref existing}
                     {:db/id "synthetic-history-compact-control"
                      :synthetic-history/opaque ((f "pokemon.domain.battle" "encode-gzip-edn")
                        :synthetic-history/opaque {:db/id existing :numeric-string (str existing)})}])
        full (vec (log-page nil nil -1))
        _ (need (= genesis (subvec full 0 (count genesis))) "source-bootstrap-drift")
        log (subvec full (count genesis))
        start (:t (first log)) end (inc (:t (last log)))
        pages (loop [cursor start result [] page-count 0]
                (let [page (vec (log-page cursor end 17))]
                  (need (<= (count page) 17) "source-page-overflow")
                  (if (empty? page) [result page-count]
                    (let [times (mapv :t page)]
                      (need (and (<= cursor (first times)) (< (last times) end)
                                 (or (= 1 (count times)) (apply < times))) "source-page-order")
                      (recur (inc (last times)) (into result page) (inc page-count))))))
        _ (need (and (= log (first pages)) (> (second pages) 1)) "source-page-completeness")
        ids (set (map #(nth (first (:data %)) 3) log))
        final-db (db)
        txs (loop [prev initial-schema remaining log result []]
              (if (empty? remaining) result
                (let [{:keys [t data]} (first remaining)
                      current (all (as-of final-db t))
                      schema (schema-step prev (schema-view current))]
                  (doseq [[_ a v _ _ :as d] data]
                    (need (not (contains? #{:db/tupleAttrs :db/tupleType :db/tupleTypes :db/fn}
                                          (get-in schema [:idents a]))) "unsupported-schema-feature")
                    (need (not (and (= :db/noHistory (get-in schema [:idents a])) (true? v))) "unsupported-no-history")
                    (need (datom-valid? (:types schema) d) "unsupported-source-datom"))
                  (recur schema (rest remaining)
                         (conj result {:t t :data (sorted-tx schema data)
                                       :schema schema :as-of (snapshot-proof (scope current ids))})))))
        final-schema (:schema (last txs))
        current (scope (all final-db) ids)
        hist (scope (all (history final-db)) ids)
        control-rows (filterv #(= :synthetic-history/opaque (get-in final-schema [:idents (nth % 1)])) hist)
        control-audit (opaque-audit control-rows final-schema app-known)]
    (need (= (history-projection txs) hist) "source-history-log-difference")
    (need (= 1 (- (count (mapcat :data txs)) (count hist))) "native-duplicate-count-drift")
    (need (and (pos? (:eid-like-keys control-audit)) (pos? (:numeric-id-matches control-audit))
               (pos? (:numeric-string-id-matches control-audit))) "opaque-detector-control-refused")
    {:engine "local-1.0.301-odisseu-fixture" :scale n :bootstrap-transactions (count genesis)
     :app-transactions (count app-log) :native-duplicate-count (- (count (mapcat :data txs)) (count hist))
     :transaction-count (count txs) :page-count (second pages)
     :initial-schema initial-schema :txs txs :current current :history hist
     :opaque-app-audit app-audit :opaque-control-audit control-audit}))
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
  (need (= "local-1.0.301-odisseu-fixture" (:engine source)) "source-engine-refused")
  (let [{:keys [txs transaction-count page-count history current initial-schema]} source
        ids (mapv #(nth (first (:data %)) 3) txs)
        instants (mapv (fn [{:keys [schema data]}]
                         (let [rows (filter #(= :db/txInstant (get-in schema [:idents (nth % 1)])) data)]
                           (need (and (= 1 (count rows)) (= (ffirst rows) (nth (first rows) 3))
                                      (instance? Date (nth (first rows) 2)) (last (first rows))) "source-tx-instant")
                           (.getTime ^Date (nth (first rows) 2)))) txs)]
    (need (apply <= instants) "source-tx-time-order")
    (need (= 1 (:native-duplicate-count source) (- (count (mapcat :data txs)) (count history))) "native-duplicate-count-drift")
    (need (and (= transaction-count (count txs) (count (set ids)))
               (> page-count 1) (apply < (map :t txs))) "source-shape")
    (loop [previous initial-schema remaining txs]
      (when-let [{:keys [schema data]} (first remaining)]
        (schema-step previous schema)
        (need (= 1 (count (set (map #(nth % 3) data)))) "source-tx-identity")
        (need (= data (sorted-tx schema data)) "source-tx-order")
        (doseq [d data] (need (datom-valid? (:types schema) d) "source-datom-type"))
        (recur schema (next remaining))))
    (need (= history (history-projection txs)) "source-history-log-difference")
    (need (= (snapshot-proof current) (:as-of (last txs))) "source-current-drift"))
  true)
(defn replay [source commitment]
  (check-source source commitment)
  (with-peer
    (fn [conn]
      (let [{:keys [db transact log-page all history as-of]} (peer-adapter conn)
            {:keys [txs current initial-schema] source-history :history} source
            final-schema (:schema (last txs))
            types (:types final-schema)
            target-genesis (vec (log-page nil nil -1))
            tx-id #(nth (first (:data %)) 3)
            needed (set (mapcat (fn [[e a v tx _]]
                                  (cond-> [e a tx] (= :db.type/ref (types a)) (conj v)))
                                (mapcat :data txs)))
            ;; Existing system identities are discovered by ident, not by
            ;; numeric coincidence. Newly installed schema maps via tempids.
            mapping (atom (into {} (for [id needed :let [ident (get-in initial-schema [:idents id])]
                                          :when ident
                                          :let [target ((f "datomic.api" "entid") (db) ident)]]
                                      (do (need (some? target) "missing-target-system-ident") [id target]))))
            target-ts (atom [])
            inverse (atom (set/map-invert @mapping))
            inv-id (fn [id] (let [old (@inverse id)] (need (some? old) "unmapped-target-eid") old))
            normalize (fn [schema rows log?]
                        ((if log? #(sorted-tx schema %) sorted-rows) (mapv (fn [[e a v tx add]]
                                            (let [types (:types schema)
                                                  old-a (inv-id a)
                                                  old-v (if (= :db.type/ref (types old-a)) (inv-id v) v)
                                                  normalized [(inv-id e) old-a old-v (inv-id tx) add]]
                                              (need (datom-valid? types normalized) "target-datom-type")
                                              normalized)) rows)))]
        (need (= (count @mapping) (count @inverse)) "system-map-not-injective")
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
            (reset! inverse (set/map-invert @mapping))
            (need (= (count @mapping) (count @inverse)) "target-map-not-injective")
            (need (= data (normalize schema report-data true)) "target-transaction-drift")
            (swap! target-ts conj ((f "datomic.api" "tx->t") target-tx))))
        (let [target-ids (set (map (fn [tx] (@mapping (tx-id tx))) txs))
              read-scope #(normalize final-schema (filterv (fn [d] (target-ids (nth d 3))) %) false)
              target-log (log-page (first @target-ts) (inc (last @target-ts)) -1)
              complete-target (log-page nil nil -1)]
          (need (= complete-target (into target-genesis target-log)) "target-unexpected-transaction")
          (need (= @target-ts (mapv :t target-log)) "target-log-order")
          (need (= (mapv :data txs) (mapv (fn [tx observed] (normalize (:schema tx) (:data observed) true)) txs target-log)) "target-log-drift")
          (need (= current (read-scope (all (db)))) "target-current-drift")
          (need (= source-history (read-scope (all (history (db))))) "target-history-drift")
          (need (= (mapv :as-of txs) (mapv #(snapshot-proof (read-scope (all (as-of (db) %)))) @target-ts)) "target-as-of-drift")
          (need (every? #(contains? @mapping %) needed) "mapping-incomplete")
          {:transactions (count txs) :mapping (count @mapping) :history (count source-history)
           :current (count current) :as-of (count txs)})))))
(defn negative-tests [source commitment]
  (let [final-index (dec (count (:txs source)))
        last-tx (get-in source [:txs final-index])
        opaque-index (first (keep-indexed (fn [i d] (when (= :synthetic-history/opaque (get-in last-tx [:schema :idents (nth d 1)])) i)) (:data last-tx)))
        _ (need (some? opaque-index) "opaque-negative-fixture-missing")
        mods [(update source :txs pop)
              (update source :txs #(assoc % 0 (nth % 1) 1 (nth % 0)))
              (update-in source [:txs 0 :data] #(conj % (first %)))
              (update source :history pop)
              (update source :current pop)
              (assoc-in source [:txs 1 :schema :types] {})
              (assoc-in source [:txs final-index :data opaque-index 2] "altered-opaque")
              (assoc source :native-duplicate-count 0)]]
    (doseq [bad mods]
      (need (try (check-source bad commitment) false (catch Exception _ true)) "negative-admitted")
      (need (try (check-source bad (sha bad)) false (catch Exception _ true)) "rehashed-negative-admitted"))
    (* 2 (count mods))))
(defn approx-heap-peak-mib []
  ;; Sum of heap memory-pool peaks, not simultaneous RSS; local benchmark only.
  (quot (reduce + (for [pool (java.lang.management.ManagementFactory/getMemoryPoolMXBeans)
                         :when (= java.lang.management.MemoryType/HEAP (.getType pool))]
                     (.getUsed (.getPeakUsage pool)))) (* 1024 1024)))
(defn run-main [[mode path scale & extra]]
  (need (and (empty? extra) path (#{"source" "target"} mode)) "usage")
  (let [file (java.io.File. path) start (System/nanoTime)]
    (case mode
      "source" (let [n (Long/parseLong (or scale "30"))
                     _ (need (<= 0 n 100) "fixture-scale-refused")
                     source (client-source n)]
                 (need (not (.exists file)) "source-output-exists")
                 (spit file (pr-str {:commitment (sha source) :source source}))
                 (println "ODISSEU_SYNTHETIC_SOURCE" (select-keys source [:scale :transaction-count :app-transactions :page-count :native-duplicate-count :opaque-app-audit :opaque-control-audit])
                          :elapsed-ms (quot (- (System/nanoTime) start) 1000000)
                          :bundle-bytes (.length file) :heap-pool-peak-sum-mib (approx-heap-peak-mib)))
      "target" (let [_ (need (nil? scale) "target-scale-refused")
                     {:keys [source commitment]} (edn/read-string (slurp file))
                     result (replay source commitment)]
                 (println "ODISSEU_SYNTHETIC_REPLAY_VERIFIED" result :negative (negative-tests source commitment)
                          :elapsed-ms (quot (- (System/nanoTime) start) 1000000) :heap-pool-peak-sum-mib (approx-heap-peak-mib))))))
(try (run-main *command-line-args*) (shutdown-agents) (System/exit 0)
     (catch Throwable e
       (binding [*out* *err*] (println "ODISSEU_SYNTHETIC_REFUSED"
                                      (or (:fixture-static-code (ex-data e)) (.getName (class e)))))
       (shutdown-agents) (System/exit 2)))
