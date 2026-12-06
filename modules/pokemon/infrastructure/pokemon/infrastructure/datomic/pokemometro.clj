(ns pokemon.infrastructure.datomic.pokemometro
  "A6: aggregate-only snapshot from one immutable Datomic value. No queries
   on request threads, no transactions, no storage duplicates."
  (:require [clojure.edn :as edn]
            [clojure.string :as str]
            [datomic.client.api :as d]
            [pokemon.domain.gym :as gym]
            [pokemon.domain.rarity :as rarity]
            [pokemon.infrastructure.datomic.gym-store :as gym-store])
  (:import [java.time Instant]
           [java.util.concurrent Executors RejectedExecutionException ThreadFactory]))

(def path "/v1/pokemometro/snapshot")
(def ^:private row-limit 25000)
(def ^:private allowed-types
  #{"normal" "fire" "water" "electric" "grass" "ice" "fighting" "poison"
    "ground" "flying" "psychic" "bug" "rock" "ghost" "dragon" "dark" "steel" "fairy"})

(defn- q [db query & args]
  (let [rows (d/q {:query query :args (into [db] args) :timeout 3000 :limit (inc row-limit)})]
    ;; Never present a truncated exact count.
    (when (> (count rows) row-limit)
      (throw (ex-info "pokemometro_snapshot_row_limit" {})))
    rows))

(defn- rows [db attr pattern]
  (mapv first (q db '[:find (pull ?e pattern) :in $ ?attr pattern :where [?e ?attr]]
                 attr pattern)))

(defn- count-current [db attr]
  (or (ffirst (q db '[:find (count ?e) :in $ ?attr :where [?e ?attr]] attr)) 0))

(defn- read-record [s]
  (when (and (string? s) (<= (count s) 65536))
    (try (edn/read-string s)
         (catch Exception _ nil)
         (catch StackOverflowError _ nil))))

(defn- slug [x]
  (when (string? x) (-> x str/trim str/lower-case (str/replace #"\s+" "-"))))

(defn- canonical-type [x]
  (when (string? x)
    (let [t (gym/tipo-canonico x)]
      (when (allowed-types t) t))))

(defn- pokemon-row [row]
  {:id (or (:pokemon/id-pokemon row) (:pokemon/key row))
   :species (:pokemon/species row)
   :shiny (:pokemon/shiny row)
   :types (:pokemon/tipos row)
   :rarity (:pokemon/raridade row)})

(defn- custody-row [row]
  ;; Never take :nome or :nickname: imported/custom values aren't public labels.
  {:id (or (:id-pokemon row) (get row "id-pokemon"))
   :species (or (:species row) (get row "species"))
   :shiny (get row :shiny (get row "shiny"))
   :types (or (:tipos row) (get row "tipos"))
   :rarity (or (:raridade row) (get row "raridade"))})

(defn- valid-id? [x] (and (string? x) (not (str/blank? x))))

(defn reconcile-ownership
  "Joy beds are custody. Marked gym defender snapshots never own a Pokémon.
   The canonical collection wins over duplicate custody mirrors."
  [collection beds legacy]
  (reduce (fn [{:keys [owned] :as acc} {:keys [id] :as row}]
            (cond
              (not (valid-id? id)) (update acc :unresolved inc)
              (contains? owned id) acc
              :else (assoc-in acc [:owned id] row)))
          {:owned {} :unresolved 0}
          (concat collection beds legacy)))

(defn capture-observations
  "Count only success receipts for wild encounters/direct capture and the
   unique canonical raid ledger. Transfer/import/hatch cannot enter either."
  [wild raid-success-count]
  (let [ks (into #{}
                 (keep (fn [[kind id s]]
                         (let [r (read-record s)
                               id (case kind
                                    "encounter-capture" (:battle-id r)
                                    "capture" id
                                    nil)]
                           (when (and (true? (:capturou? r)) (valid-id? id))
                             [kind id]))))
                 wild)
        n (count ks)]
    {:captures (+ n raid-success-count)
     :captures-wild n
     :captures-raid raid-success-count}))

(defn species-summary
  "Only versioned catalog labels and fixed enums can cross this boundary."
  [owned species-catalog]
  (let [rows (vals owned)
        seen (keep #(get species-catalog (slug (:species %))) rows)
        ranked (fn [key-freq t n]
                 (->> key-freq (sort-by (juxt (comp - val) key)) (take n)
                      (mapv (fn [[label count]] {t label :count count}))))
        types (mapcat (fn [row]
                        (when (coll? (:types row))
                          (distinct (keep canonical-type (:types row)))))
                      rows)
        rarities (keep #(let [r (slug (:rarity %))]
                          (when (rarity/raridades-validas r) r)) rows)
        by-species (frequencies (map :species seen))]
    {:pokemon-owned (count rows)
     :species (count by-species)
     :shiny (count (filter #(true? (:shiny %)) rows))
     :legendary (count (filter :lendario-api? seen))
     :mythical (count (filter :mitico-api? seen))
     :top-species (ranked by-species :species 12)
     :types (ranked (frequencies types) :type 18)
     :rarity (ranked (frequencies rarities) :rarity 6)
     :species-resolved (count seen)
     :shiny-resolved (count (filter #(boolean? (:shiny %)) rows))
     :type-resolved (count (filter #(and (coll? (:types %)) (some canonical-type (:types %))) rows))
     :rarity-resolved (count rarities)}))

(defn- legacy-gym-rows [db occupations save-keys pokemon-ids]
  (reduce
   (fn [acc e]
     (if (= "snapshot" (:gym-occupation/custodia e))
       acc
       (let [occupation (gym-store/occupation->map e read-record some?)
             sk (when occupation (str (:player-key occupation) "|" (:save-id occupation)))
             team (:time occupation)]
         (if (and (contains? save-keys sk) (vector? team) (<= 1 (count team) 3))
           (let [identified (mapv custody-row team)]
             (if (every? (comp valid-id? :id) identified)
               (into acc identified)
               ;; Reuse the game's authoritative historical matching. If
               ;; history is ambiguous, emit unresolved, never guess a count.
               (let [plan (gym-store/decidir-reconciliacao db occupation pokemon-ids)]
                 (case (:acao plan)
                   :restaurar (into acc (map pokemon-row (:entidades plan)))
                   :marcar-snapshot acc
                   (into acc (repeat (count team) {}))))))
           (conj acc {})))))
   [] occupations))

(defn summarize [db]
  (let [save-rows (rows db :save/key [:save/key :save/ginasios-edn])
        save-keys (set (map :save/key save-rows))
        trainer-ids (q db '[:find ?id :where [?s :save/player ?p] [?p :player/player-id ?id]])
        collection (mapv (comp pokemon-row first)
                         (q db '[:find (pull ?e [:pokemon/key :pokemon/id-pokemon :pokemon/species
                                                 :pokemon/shiny :pokemon/tipos :pokemon/raridade])
                                 :where [?e :pokemon/save ?s] [?s :save/key]]))
        bed-rows (rows db :enfermaria-bed/key
                       [:enfermaria-bed/save-key :enfermaria-bed/pokemon-edn])
        beds (mapv (fn [r]
                     (if (contains? save-keys (:enfermaria-bed/save-key r))
                       (custody-row (read-record (:enfermaria-bed/pokemon-edn r)))
                       {}))
                   bed-rows)
        occupations (rows db :gym-occupation/key
                          [:gym-occupation/key :gym-occupation/player-key :gym-occupation/save-id
                           :gym-occupation/team-edn :gym-occupation/custodia])
        ; Avoid an unbounded Datomic-history fanout for pre-migration occupations.
        legacy (filter #(and (:gym-occupation/player-key %)
                             (not= "snapshot" (:gym-occupation/custodia %))) occupations)
        gym-rows (if (<= (count legacy) 20)
                   (legacy-gym-rows db legacy save-keys (set (map :id collection)))
                   [{}])
        {:keys [owned unresolved]} (reconcile-ownership collection beds gym-rows)
        selection (species-summary owned (:by-species (rarity/catalog)))
        wild (q db '[:find ?kind ?id ?s
                     :in $ [?kind ...]
                     :where [?e :operation-receipt/kind ?kind]
                            [?e :operation-receipt/id ?id]
                            [?e :operation-receipt/summary ?s]]
                ["capture" "encounter-capture"])
        raid-captures (or (ffirst (q db '[:find (count ?e)
                                         :where [?e :raid-capture/key]
                                                [?e :raid-capture/capturou true]])) 0)
        hatched (or (ffirst (q db '[:find (count ?e)
                                    :where [?e :egg/id] [?e :egg/state "hatched"]])) 0)
        badge-maps (map #(if-let [raw (:save/ginasios-edn %)] (read-record raw) {}) save-rows)
        known-badges (filter map? badge-maps)
        owner-coverage (if (zero? unresolved) "current" "partial")
        total (:pokemon-owned selection)
        complete? #(if (and (zero? unresolved) (= total %)) "current" "partial")
        species-coverage (complete? (:species-resolved selection))]
    (merge {:trainers (count trainer-ids)
            :saves (count save-rows)
            :eggs (- (count-current db :egg/id) hatched)
            :eggs-hatched hatched
            :raids (count-current db :raid/id)
            :badges (reduce + 0 (map count known-badges))
            :battles (count-current db :battle/id)
            :coverage {:captures "confirmed-retained-only"
                       :captures-all-time nil
                       :capture-history "confirmed-retained-only"
                       :captures-wild "confirmed-retained-only"
                       :captures-raid "confirmed-retained-only"
                       :eggs "current"
                       :eggs-hatched "observed"
                       :raids "observed"
                       :battles "observed"
                       :battle-history "observed"
                       :trainers "canonical-observed"
                       :saves "current"
                       :pokemon-owned owner-coverage
                       :ownership owner-coverage
                       :species species-coverage
                       :top-species species-coverage
                       :legendary species-coverage
                       :mythical species-coverage
                       :shiny (complete? (:shiny-resolved selection))
                       :types (complete? (:type-resolved selection))
                       :rarity (complete? (:rarity-resolved selection))
                       :badges (if (= (count known-badges) (count save-rows)) "current" "partial")
                       :unresolved-custody (pos? unresolved)
                       :badge-saves-covered (count known-badges)
                       :species-resolved (:species-resolved selection)
                       :shiny-resolved (:shiny-resolved selection)
                       :type-resolved (:type-resolved selection)
                       :rarity-resolved (:rarity-resolved selection)}}
           (dissoc selection :species-resolved :shiny-resolved :type-resolved :rarity-resolved)
           (capture-observations wild raid-captures))))

(defn make-cache
  "Lazy one-worker refresh. No request blocks on Datomic and the CAS prevents
   an executor queue from growing. TTL and retry are independent of reader traffic."
  [sample! {:keys [ttl-ms stale-ms retry-ms refresh-grace-ms clock]
            :or {ttl-ms 300000 stale-ms 1800000 retry-ms 60000 refresh-grace-ms 120000
                 clock #(System/currentTimeMillis)}}]
  (let [executor (Executors/newSingleThreadExecutor
                   (reify ThreadFactory
                     (newThread [_ r]
                       (doto (Thread. ^Runnable r "pokemometro-snapshot")
                         (.setDaemon true)
                         (.setPriority Thread/MIN_PRIORITY)))))
        state (atom {:running? false :next-at Long/MIN_VALUE})]
    {:read! (fn []
              (let [now (long (clock))
                    {:keys [running? next-at sampled-at snapshot refresh-failed?] :as old} @state]
                (when (and (not running?) (>= now next-at)
                           (compare-and-set! state old (assoc old :running? true)))
                  (try (.execute executor
                                 ^Runnable
                                 (fn []
                                   (let [started-at (long (clock))
                                         data (try (sample!)
                                                   (catch Exception _ nil)
                                                   (catch StackOverflowError _ nil))
                                         t (long (clock))]
                                     (swap! state #(cond-> (assoc % :running? false
                                                                  :next-at (+ t (if data ttl-ms retry-ms))
                                                                  :refresh-failed? (nil? data))
                                                     data (assoc :snapshot data :sampled-at started-at))))))
                       (catch RejectedExecutionException _
                         (swap! state assoc :running? false :next-at Long/MAX_VALUE))))
                (when (and snapshot (<= (- now sampled-at) stale-ms))
                  (assoc snapshot :last-updated (str (Instant/ofEpochMilli sampled-at))
                         :stale (boolean (or refresh-failed?
                                             (>= (- now sampled-at) (+ ttl-ms refresh-grace-ms))))))))
     :close! (fn [] (.shutdownNow executor))}))
