(ns pokemon.infrastructure.datomic.thematic-event-progress
  "Estoura o histórico de eventos sem quebrar o mapa EDN lido pelo rollback.
   Ocorrências ativas e legados de nível superior continuam no formato anterior."
  (:require [pokemon.domain.battle :as battle]
            [pokemon.domain.errors :as err]))

(def ^:private attr :save/missoes-eventos-edn)
(def ^:private archive-key "odisseu.thematic-archive/v1")
(def ^:private string-limit 4000)

(defn read-state [raw]
  (let [plain (or (battle/decode-compact-edn raw) {})]
    (if-let [encoded (get plain archive-key)]
      (assoc (dissoc plain archive-key)
             "thematic" (merge (battle/decode-compact-edn encoded)
                               (get plain "thematic")))
      plain)))

(defn write-state [state keep-ids]
  (let [plain (pr-str state)]
    (if (<= (count plain) string-limit)
      plain
      (let [entries (get state "thematic")
            active (select-keys entries (map str keep-ids))
            history (apply dissoc entries (keys active))
            stored (pr-str (assoc state "thematic" active
                                  archive-key (battle/encode-gzip-edn attr history)))]
        (if (<= (count stored) string-limit)
          stored
          (throw (err/error :datomic_value_too_large
                            {:attr attr :limit string-limit :length (count stored)})))))))
