(ns pokemon.infrastructure.datomic.raid-capture-reference
  "Ordinais imutáveis para a coorte de capturas pendentes. Sem backfill."
  (:require [datomic.client.api :as d]
            [pokemon.domain.raid :as raid]))

(defn installed? [db]
  ;; Compatibilidade com o schema anterior: o token longo continua válido.
  (boolean (:db/ident (d/pull db '[:db/ident] :raid-capture-ref/key))))

(defn- scope [chat pid slot fence] [chat pid slot (long fence)])
(defn- key-of [scope rid] (pr-str [scope rid]))

(defn- lookup [db scope rid]
  (let [k (key-of scope rid)
        row (d/pull db '[:raid-capture-ref/key :raid-capture-ref/cohort
                         :raid-capture-ref/slot-key :raid-capture-ref/ordinal]
                    [:raid-capture-ref/key k])
        cohort (:raid-capture-ref/cohort row)
        ordinal (:raid-capture-ref/ordinal row)]
    (when (and (= k (:raid-capture-ref/key row)) (string? cohort)
               (integer? ordinal) (pos? ordinal)
               (= (pr-str [cohort ordinal]) (:raid-capture-ref/slot-key row)))
      row)))

(defn ordinal [db chat pid slot fence rid]
  (when (installed? db)
    (:raid-capture-ref/ordinal (lookup db (scope chat pid slot fence) rid))))

(defn victory-txs
  "Called exclusively from canonical winning turn, inside its existing TX.
   Reward bundles CAS every eligible save; closure also CASes that same save.
   Unique/value keys independently reject competing allocations."
  [db won agora pending-db]
  (when (and (installed? db) pending-db)
    (into []
          (keep
           (fn [[pid part]]
             (let [chat (:chat-id won) slot (:save-id part)
                   fence (:fence-generation part)
                   rid (:raid-id won)]
               (when (and (string? slot) (some? fence)
                          (raid/captura-pendente? won pid agora))
                 (let [sc (scope chat pid slot fence)
                       open (pending-db db chat pid slot fence agora)
                       refs (mapv #(lookup db sc (:raid-id %)) open)
                       cohorts (set (map :raid-capture-ref/cohort refs))
                       ;; An old pending with no reference remains legacy. Never
                       ;; silently invent/backfill ordinals to mix cohorts.
                       compatible? (or (empty? open)
                                       (and (every? some? refs) (= 1 (count cohorts))))]
                   (when (and compatible? (nil? (lookup db sc rid)))
                     (let [cohort (if (empty? open)
                                    (pr-str [sc rid])
                                    (first cohorts))
                           maximum (when (seq open)
                                     (ffirst (d/q '[:find (max ?ordinal)
                                                    :in $ ?cohort
                                                    :where [?e :raid-capture-ref/cohort ?cohort]
                                                           [?e :raid-capture-ref/ordinal ?ordinal]]
                                                  db cohort)))
                           ordinal (if (empty? open) 1 (when maximum (inc (long maximum))))]
                       (when (and ordinal (pos? ordinal))
                         {:raid-capture-ref/key (key-of sc rid)
                          :raid-capture-ref/slot-key (pr-str [cohort ordinal])
                          :raid-capture-ref/cohort cohort
                          :raid-capture-ref/ordinal ordinal})))))))
           (raid/participantes-elegiveis won)))))
