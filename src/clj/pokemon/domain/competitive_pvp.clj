(ns pokemon.domain.competitive-pvp
  "Fundação V1, sem concessão de recompensas; flag desligada por padrão.")

(def ^:dynamic *enabled-override* nil)

(defn enabled? []
  (if (some? *enabled-override*)
    (true? *enabled-override*)
    (= "true" (System/getenv "PVP_COMPETITIVE_FOUNDATION"))))

(defn mark-challenge [state]
  (if (enabled?)
    (assoc state :competitive-v1 {:damaging-actions {:x 0 :o 0}})
    state))

(defn track-turn
  "Somente ação ofensiva canônica com dano positivo ao oponente; não
  interpretar pedido HTTP, troca, defesa ou dano passivo como engajamento."
  [before after side action]
  (let [last-action (:last-action after)]
    (if (and (enabled?) (:competitive-v1 before)
             (= :attack action) (= :attack (:action last-action))
             (= side (:side last-action))
             (number? (:dano last-action)) (pos? (:dano last-action))
             (> (long (:turn-index after 0)) (long (:turn-index before 0))))
      (update-in after [:competitive-v1 :damaging-actions side] (fnil inc 0))
      after)))

(defn engaged? [state]
  (every? #(pos? (long (get-in state [:competitive-v1 :damaging-actions %] 0)))
          [:x :o]))

(defn completion-source [battle-id]
  ["pvp-competitive-completion-v1" battle-id])

(defn pair-source [chat day x o]
  ["pvp-competitive-pair-v1" chat day (vec (sort [x o]))])

(defn result-source [chat pid save week battle-id]
  ["pvp-competitive-result-v1" chat pid save week battle-id])

(defn summarize
  "Conta somente resultados elegíveis. Não expõe IDs de adversários nem
  promete resgate; derrota legítima também avança participação."
  [events day week]
  (let [counts (fn [periods]
                 (let [eligible (filter :eligible? periods)]
                   {:completed (count periods)
                    :eligible-battles (count eligible)
                    :eligible-wins (count (filter #(= :win (:result %)) eligible))
                    :distinct-opponents (count (set (map :opponent-id eligible)))}))]
    {:version 1 :rewards-enabled false
     :daily (assoc (counts (filter #(= day (:day %)) events)) :period day)
     :weekly (assoc (counts (filter #(= week (:week %)) events)) :period week)}))
