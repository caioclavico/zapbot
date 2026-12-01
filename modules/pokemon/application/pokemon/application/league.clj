(ns pokemon.application.league
  "Operações da Liga que não cabem no protocolo TrainerStore (limite de bytecode)."
  (:require [pokemon.domain.ops :as ops]))

(defprotocol LeagueStore
  (abandon-gym! [this writer-ctx request])
  (resign-championship! [this writer-ctx request])
  (tick-gym-seasons! [this agora-ms])
  (get-gym-champion [this chat-id])
  (get-gym-season [this chat-id agora-ms])
  (reconcile-gym-custody! [this chat-id]))

(defn abandon!
  [store writer-ctx request]
  (let [full (merge request
                    (select-keys writer-ctx
                                 [:chat-id :player-id :save-id :fence-generation]))]
    (ops/validate-mutation! full)
    (abandon-gym! store writer-ctx full)))

(defn resign!
  [store writer-ctx request]
  (let [full (merge request
                    (select-keys writer-ctx
                                 [:chat-id :player-id :save-id :fence-generation]))]
    (ops/validate-mutation! full)
    (resign-championship! store writer-ctx full)))

(defn tick!
  [store agora-ms]
  (tick-gym-seasons! store (or agora-ms (System/currentTimeMillis))))

(defn champion
  [store chat-id]
  (get-gym-champion store chat-id))

(defn season
  [store chat-id agora-ms]
  (get-gym-season store chat-id (or agora-ms (System/currentTimeMillis))))

(defn reconcile!
  [store chat-id]
  (reconcile-gym-custody! store chat-id))
