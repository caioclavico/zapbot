(ns pokemon.domain.mission-catalog
  "Catálogo e projeção de leitura A4.3.1 / Fase 12.8 / 12.8.1. Sem concessão de recompensas."
  (:require [pokemon.domain.mundo :as mundo]
            [pokemon.domain.mission-suggest :as suggest]
            [pokemon.domain.event-missions :as event-missions]
            [pokemon.domain.event-schedule :as event-schedule]
            [pokemon.domain.events :as events])
  (:import [java.time Instant LocalDate ZoneId]))

;; Recompensas diversificadas (Fase 12.8). Campos:
;; :pokebolas :grandes :ultras :frutas :presentes-item :catalisadores :xp :moedas
;; :dificuldade — easy|medium|hard (ranqueamento)
(def daily
  [{:id "selvagens" :nome "Explorador" :objetivo "Derrotar selvagens"
    :meta 3 :xp 2 :pokebolas 2 :frutas 1 :dificuldade "easy"}
   {:id "capturas" :nome "Colecionador" :objetivo "Capturar Pokémon selvagens"
    :meta 2 :xp 3 :grandes 2 :frutas 1 :dificuldade "medium"}
   {:id "vitorias" :nome "Desafiante" :objetivo "Vencer batalhas PvP"
    :meta 1 :xp 3 :ultras 1 :presentes-item 1 :dificuldade "hard"}
   {:id "presentes" :nome "Amigo generoso" :objetivo "Enviar presentes aos amigos"
    :meta 2 :xp 2 :pokebolas 2 :frutas 1 :dificuldade "easy"}])

(def weekly
  [{:id "ginasios" :objetivo "Vencer em 2 ginásios diferentes" :meta 2
    :moedas 60 :grandes 3 :frutas 2 :dificuldade "medium"}
   {:id "tipos" :objetivo "Capturar Pokémon de 5 tipos diferentes" :meta 5
    :moedas 50 :ultras 2 :presentes-item 1 :dificuldade "hard"}
   {:id "pvp" :objetivo "Vencer 3 batalhas PvP" :meta 3
    :moedas 60 :ultras 2 :presentes-item 1 :dificuldade "hard"}
   {:id "presentes" :objetivo "Enviar 10 presentes aos amigos" :meta 10
    :moedas 50 :grandes 3 :frutas 2 :dificuldade "easy"}])

(def new-beginning
  {:id "novo-recomeco-2026-09" :nome "Novo Recomeço"
   :inicio "2026-09-27T03:00:00Z" :fim "2026-10-04T03:00:00Z"
   :objetivos [{:id "selvagens" :nome "Vencer selvagens" :meta 3
                :recompensas {"pokebola" 10}}
               {:id "capturas" :nome "Capturar Pokémon" :meta 3
                :recompensas {"grande-bola" 5 "reviver" 2}}]})

(def reward-rules
  {:daily {:ball-bonus {:ultra-bola 10 :grande-bola 25 :none 65}
           :reviver-percent 20 :trade-evolution-percent 20
           :scope "per_completed_mission"}
   :weekly {:trade-evolution-items 1 :scope "per_claim_with_positive_coins"}
   :trade-evolution-pool ["revestimento-metalico" "escama-dragao" "upgrade" "protetor" "pedra-rei"
                          "eletrizador" "magmarizador" "tecido-ceifador" "escama-prisma"
                          "chicote-doce" "sache-perfumado"]})

(defn periods [instant timezone]
  (let [day (mundo/dia-atual instant timezone)
        date (LocalDate/parse day)]
    {:day day :week (str (.minusDays date (dec (.getValue (.getDayOfWeek date)))))}))

;; Effective catalog version for periods starting on/after this date.
;; Existing stored periods always keep their original definitions.
(def rotation-start "2026-12-23")
(defn rotation-enabled? [period]
  (and period (not (neg? (compare period rotation-start)))))

(defn scaled-daily [level]
  (let [scale (inc (quot (dec (max 1 level)) 5))]
    (mapv #(reduce (fn [m k] (assoc m k (* scale (get m k 0))))
                   % [:meta :xp :pokebolas :grandes :ultras :frutas :presentes-item])
          daily)))

(defn- choose [period slot choices]
  (nth choices (mod (+ (.toEpochDay (LocalDate/parse period)) slot) (count choices))))

(defn- variant [base [id nome objetivo meta difficulty] scale optional?]
  (assoc base :id id :nome nome :objetivo objetivo :meta (* meta scale)
         :dificuldade difficulty :optional optional?))

(defn rotated-daily [period level]
  (let [scale (min 3 (inc (quot (dec (max 1 level)) 10)))
        budget (scaled-daily (+ 1 (* 5 (dec scale))))
        pools [[["selvagens" "Explorador" "Derrotar selvagens" 3 "easy"]
                ["selvagens" "Explorador" "Derrotar selvagens" 3 "easy"]]
               [["capturas" "Colecionador" "Capturar Pokémon selvagens" 2 "medium"]
                ["tipos" "Diversidade" "Capturar tipos diferentes" 2 "medium"]]
               [["evolucoes" "Evolução" "Evoluir Pokémon" 1 "medium"]
                ["ovos" "Incubador" "Chocar ovos" 1 "medium"]
                ["raids-entrada" "Expedição" "Participar de raids diferentes" 1 "medium"]
                ["raids-vitoria" "Herói da raid" "Vencer raids diferentes" 1 "medium"]]
               [["vitorias" "Desafiante" "Vencer batalhas PvP" 1 "hard"]
                ["presentes" "Amigo generoso" "Enviar presentes aos amigos" 2 "easy"]
                ["ginasios" "Desafiante de ginásio" "Vencer ginásios diferentes" 1 "medium"]]]]
    (mapv (fn [slot base pool]
            (variant base (choose period slot pool) scale (>= slot 2)))
          (range) budget pools)))

(defn rotated-weekly [period]
  (let [week period
        ;; epoch week rather than epoch day: adjacent weeks rotate deterministically.
        pick (fn [slot choices] (nth choices (mod (+ (quot (.toEpochDay (LocalDate/parse week)) 7) slot)
                                                   (count choices))))
        pools [[["selvagens" "Exploração" "Derrotar selvagens" 12 "easy"]
                ["capturas" "Coleção" "Capturar Pokémon selvagens" 8 "medium"]]
               [["tipos" "Diversidade" "Capturar tipos diferentes" 5 "medium"]
                ["tipos" "Diversidade" "Capturar tipos diferentes" 5 "medium"]]
               [["ginasios" "Ginásios" "Vencer ginásios diferentes" 2 "medium"]
                ["raids-vitoria" "Herói da raid" "Vencer raids diferentes" 3 "hard"]
                ["evolucoes" "Evolução" "Evoluir Pokémon" 3 "medium"]
                ["ovos" "Incubador" "Chocar ovos" 3 "medium"]]
               [["pvp" "Desafiante" "Vencer batalhas PvP" 3 "hard"]
                ["presentes" "Amigo generoso" "Enviar presentes aos amigos" 10 "easy"]
                ["raids-entrada" "Expedição" "Participar de raids diferentes" 3 "medium"]]]]
    (mapv (fn [slot base pool] (variant base (pick slot pool) 1 (>= slot 2)))
          (range) weekly pools)))

(defn definitions [kind state]
  (or (get state "catalog")
      (if (= kind :daily) (scaled-daily (get state "nivel" 1)) weekly)))

(defn progress-value [kind state mission]
  (let [id (:id mission)]
    (if (or (= kind :daily) (= 2 (get state "version")))
      (get-in state ["progresso" id] 0)
      (if (#{"pvp" "presentes"} id)
        (get state id 0)
        (count (distinct (get state id [])))))))

(defn ready? [kind state definition]
  (and (>= (progress-value kind state definition) (:meta definition))
       (not (some #{(:id definition)} (get state "resgatadas")))))

(defn reset-instant [kind period timezone]
  (-> (LocalDate/parse period)
      (.plusDays (if (= kind :daily) 1 7))
      (.atStartOfDay (ZoneId/of timezone))
      (.toInstant)))

(defn grace-deadline [kind period timezone]
  (.plusSeconds (reset-instant kind period timezone) 86400))

(defn grace-states
  "Keep all still-valid periods (a 23h DST day can briefly overlap two)."
  [kind state period instant timezone]
  (let [period-key (if (= kind :daily) "dia" "semana")
        candidates (concat (when (get state period-key) [state])
                           (get state "grace-periods" []))]
    (->> candidates
         (filter (fn [old]
                   (let [prior (get old period-key)]
                     (and prior (neg? (compare prior period))
                          (not (.isBefore ^Instant instant (reset-instant kind prior timezone)))
                          (.isBefore ^Instant instant (grace-deadline kind prior timezone))
                          (some #(ready? kind old %) (definitions kind old))))))
         (sort-by #(get % period-key))
         (mapv #(dissoc % "grace-periods" "distinct")))))

(defn grace-state
  ([kind state period instant timezone]
   (first (grace-states kind state period instant timezone)))
  ([kind state period instant timezone requested]
   (some #(when (= requested (get % (if (= kind :daily) "dia" "semana"))) %)
         (grace-states kind state period instant timezone))))

(defn daily-state
  ([stored day level] (daily-state stored day level nil nil))
  ([stored day level instant timezone]
   (if (= day (get stored "dia")) stored
       (cond-> {"dia" day "nivel" level "progresso" {} "resgatadas" []}
         (rotation-enabled? day) (assoc "version" 2 "catalog" (rotated-daily day level))
         (and instant timezone (seq (grace-states :daily stored day instant timezone)))
         (assoc "grace-periods" (grace-states :daily stored day instant timezone))))))

(defn weekly-state
  ([stored week] (weekly-state stored week nil nil))
  ([stored week instant timezone]
   (if (= week (get stored "semana")) stored
       (cond-> {"semana" week "ginasios" [] "tipos" [] "pvp" 0 "presentes" 0 "resgatadas" []}
         (rotation-enabled? week) (assoc "version" 2 "catalog" (rotated-weekly week) "progresso" {})
         (and instant timezone (seq (grace-states :weekly stored week instant timezone)))
         (assoc "grace-periods" (grace-states :weekly stored week instant timezone))))))

(defn- mission [definition progress rewarded?]
  (assoc definition :progresso progress
         :estado (cond rewarded? "rewarded"
                       (>= progress (:meta definition)) "completed"
                       (pos? progress) "in_progress"
                       :else "available")))

(defn- thematic-event-views
  "Ocorrências ativas (opts :thematic-occurrences) + legado Novo Recomeço."
  [events-edn instant thematic-occurrences]
  (let [start (Instant/parse (:inicio new-beginning))
        end (Instant/parse (:fim new-beginning))
        event-state (get events-edn (:id new-beginning) {})
        legacy [(assoc (dissoc new-beginning :objetivos)
                       :status (cond (.isBefore instant start) "upcoming"
                                     (.isBefore instant end) "active"
                                     :else "ended")
                       :available (and (not (.isBefore instant start)) (.isBefore instant end))
                       :missions (mapv #(mission % (get-in event-state ["progresso" (:id %)] 0)
                                                 (boolean (some #{(:id %)} (get event-state "premiados"))))
                                       (:objetivos new-beginning)))]
        agora-ms (.toEpochMilli instant)
        thematic
        (for [occ (or thematic-occurrences [])
              :let [view (events/occurrence->event-view occ)
                    st (event-missions/occurrence-state events-edn (:occurrence-id occ))
                    rem (event-schedule/remaining-ms occ agora-ms)
                    status (events/status-at view instant)
                    seasonal? (events/seasonal? (:catalog-id occ))
                    ready? (seq (event-missions/claim-ready (:catalog-id occ) st))
                    grace? (and seasonal? ready? (event-schedule/seasonal-claimable? occ agora-ms))]
              :when (and view (or (not seasonal?) (= "active" status) grace?))]
          (-> view
              (assoc :status status
                     :available (= "active" status)
                     :remaining-ms rem
                     :remaining-label (event-schedule/format-remaining rem)
                     :missions (event-missions/project-missions (:catalog-id occ) st))
              (cond-> seasonal?
                (assoc :claimable (boolean grace?)
                       :claim-until (str (Instant/ofEpochMilli (event-schedule/seasonal-resgate-deadline occ)))))))]
    (vec (concat thematic legacy))))

(defn snapshot
  ([daily-stored weekly-stored events level instant timezone]
   (snapshot daily-stored weekly-stored events level instant timezone nil))
  ([daily-stored weekly-stored events level instant timezone thematic-occurrences]
   (let [{:keys [day week]} (periods instant timezone)
         ds (daily-state daily-stored day level instant timezone)
         ws (weekly-state weekly-stored week instant timezone)
         base {:timezone timezone :claims-enabled false :progress-integration-enabled false
               :reward-rules (cond-> reward-rules
                               (= 2 (get ws "version")) (assoc-in [:weekly :scope] "per_period"))
               :daily {:period day :initialized (= day (get daily-stored "dia"))
                       :level (get ds "nivel")
                       :missions (mapv #(mission % (progress-value :daily ds %)
                                                 (boolean (some #{(:id %)} (get ds "resgatadas"))))
                                       (definitions :daily ds))}
               :weekly {:period week :initialized (= week (get weekly-stored "semana"))
                        :missions (mapv #(mission %
                                                 (progress-value :weekly ws %)
                                                 (boolean (some #{(:id %)} (get ws "resgatadas")))) (definitions :weekly ws))}
               :events (thematic-event-views events instant thematic-occurrences)}]
     (let [base (reduce (fn [b [kind period state]]
                          (let [old (grace-state kind state period instant timezone)
                                p (if (= kind :daily) "dia" "semana")]
                            (cond-> (assoc-in b [kind :reset-at] (str (reset-instant kind period timezone)))
                              old (assoc-in [kind :grace]
                                            {:period (get old p)
                                             :deadline (str (grace-deadline kind (get old p) timezone))
                                             :ready (count (filter #(ready? kind old %) (definitions kind old)))}))))
                        base [[:daily day ds] [:weekly week ws]])]
       (assoc base :summary (suggest/summary-projection base))))))
