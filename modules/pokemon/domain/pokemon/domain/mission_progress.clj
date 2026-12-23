(ns pokemon.domain.mission-progress
  "Regras de progresso da master; sem RNG, economia ou resgate."
  (:require [pokemon.domain.mission-catalog :as catalog]
            [pokemon.domain.errors :as err]))

(def rules
  {:wild-defeated {:daily "selvagens"}
   :wild-captured {:daily "capturas" :weekly "tipos"}
   :pvp-won {:daily "vitorias" :weekly "pvp"}
   :gym-won {:weekly "ginasios"}
   :gift-sent {:daily "presentes" :weekly "presentes"}})

(defn- apply-legacy-event
  "Aplica apenas o tipo de evento confirmado pelo produtor canônico.
  Coleções semanais são distintas e não truncadas (regra original)."
  [daily weekly level {:keys [type values day week instant timezone]}]
  (when-let [{daily-id :daily weekly-id :weekly} (get rules type)]
    (when (or (and daily-id (pos? (compare (get daily "dia" day) day)))
              (and weekly-id (pos? (compare (get weekly "semana" week) week))))
      ;; Nunca rebobinar estado ou transferir ação antiga ao período novo.
      ;; A transação inteira da ação falha; nenhum efeito fica confirmado.
      (throw (err/error :mission_period_conflict {:day day :week week})))
    (let [ds (catalog/daily-state daily day level instant timezone)
          ws (catalog/weekly-state weekly week instant timezone)
          daily-meta (:meta (some #(when (= daily-id (:id %)) %)
                                  (catalog/scaled-daily (get ds "nivel"))))
          ds (when daily-id
               (update-in ds ["progresso" daily-id]
                          #(min daily-meta (inc (or % 0)))))
          ws (when weekly-id
               (if (#{"pvp" "presentes"} weekly-id)
                 (let [meta (:meta (some #(when (= weekly-id (:id %)) %) catalog/weekly))]
                   (update ws weekly-id #(min meta (inc (or % 0)))))
                 (update ws weekly-id #(vec (distinct (concat % values))))))]
      {:daily ds :weekly ws})))

(def event-targets
  {:wild-defeated #{"selvagens"}
   :wild-captured #{"capturas" "tipos"}
   :pvp-won #{"vitorias" "pvp"}
   :gym-won #{"ginasios"}
   :gift-sent #{"presentes"}
   :evolved #{"evolucoes"}
   :egg-hatched #{"ovos"}
   :raid-joined #{"raids-entrada"}
   :raid-won #{"raids-vitoria"}})

(defn- apply-rotated [kind state {:keys [type values source]}]
  (reduce
   (fn [s m]
     (let [id (:id m) cur (catalog/progress-value kind s m)]
       (if (or (not (contains? (get event-targets type #{}) id))
               (>= cur (:meta m)))
         s
         (if (#{"tipos" "ginasios" "raids-entrada" "raids-vitoria"} id)
           (let [seen (vec (distinct (concat (get-in s ["distinct" id] [])
                                            (remove nil? (if (seq values) values (if (= id "tipos") [] [(second source)]))))))
                 seen (vec (take (:meta m) seen))]
             (-> s (assoc-in ["distinct" id] seen) (assoc-in ["progresso" id] (count seen))))
           (update-in s ["progresso" id] (fnil inc 0))))))
   state (catalog/definitions kind state)))

(defn apply-event [daily weekly level {:keys [type day week instant timezone] :as event}]
  (when (and day week (get event-targets type)
             (or (catalog/rotation-enabled? day) (catalog/rotation-enabled? week) (get rules type)))
    (when (or (pos? (compare (get daily "dia" day) day))
              (pos? (compare (get weekly "semana" week) week)))
      (throw (err/error :mission_period_conflict {:day day :week week})))
    (let [ds (catalog/daily-state daily day level instant timezone)
          ws (catalog/weekly-state weekly week instant timezone)
          legacy (apply-legacy-event daily weekly level event)]
      {:daily (if (= 2 (get ds "version")) (apply-rotated :daily ds event) (:daily legacy))
       :weekly (if (= 2 (get ws "version")) (apply-rotated :weekly ws event) (:weekly legacy))})))
