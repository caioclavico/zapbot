(ns pokemon.infrastructure.datomic.outbreak-captures
  "Somente capturas selvagens confirmadas e retidas. Retorna espécie e total,
   nunca jogador, save ou grupo. A consulta roda uma vez por janela."
  (:require [clojure.edn :as edn]
            [datomic.client.api :as d]
            [pokemon.domain.rarity :as rarity])
  (:import [java.util Date]))

(def ^:private row-limit 12000)
(def ^:private lookback-ms (* 30 24 60 60 1000))
(defonce ^:private snapshot (atom nil))

(defn summarize-rows [rows]
  (if (<= (count rows) row-limit)
    (->> rows
         (keep (fn [[_ raw]]
                 (when (and (string? raw) (<= (count raw) 4096))
                   (try
                     (let [{:keys [type species]} (edn/read-string raw)]
                       (when (and (= :wild-captured type) (string? species))
                         (:species (rarity/lookup-species species))))
                     (catch Exception _ nil)
                     (catch StackOverflowError _ nil)))))
         frequencies)
    {}))

(defn- load-counts [conn cutoff]
  (let [from (Date. (long (- cutoff lookback-ms)))
        until (Date. (long cutoff))]
    (summarize-rows
     (d/q {:query '[:find ?e ?data
                    :in $ ?from ?until [?kind ...]
                    :where [?tx :db/txInstant ?instant]
                           [(compare ?instant ?from) ?after-start]
                           [(>= ?after-start 0)]
                           [(compare ?instant ?until) ?before-end]
                           [(< ?before-end 0)]
                           [?e :mission-event/key _ ?tx]
                           [?e :mission-event/operation ?operation]
                           [?operation :operation-receipt/kind ?kind]
                           [?e :mission-event/data-edn ?data]]
           :args [(d/db conn) from until ["capture" "encounter-capture"]]
           :timeout 900
           :limit (inc row-limit)}))))

(defn counts-for-window [conn cutoff]
  (let [cached @snapshot]
    (if (and (identical? conn (:conn cached)) (= cutoff (:cutoff cached)))
      (:counts cached)
      (locking snapshot
        (let [cached @snapshot]
          (if (and (identical? conn (:conn cached)) (= cutoff (:cutoff cached)))
            (:counts cached)
            (let [counts (try (load-counts conn cutoff)
                              ;; Não troca o elenco no meio da janela.
                              (catch Exception _ {}))]
              (reset! snapshot {:conn conn :cutoff cutoff :counts counts})
              counts)))))))
