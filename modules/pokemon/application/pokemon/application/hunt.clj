(ns pokemon.application.hunt
  "Caça selvagem — plano (leitura) + start com fence/operation-id."
  (:require [pokemon.application.ports :as ports]
            [pokemon.application.writer :as writer]
            [pokemon.domain.capacity :as capacity]
            [pokemon.domain.events :as events]
            [pokemon.domain.hunt :as hunt]
            [pokemon.domain.ops :as ops]
            [pokemon.domain.outbreak :as outbreak]
            [pokemon.domain.xp :as xp]))

(defprotocol OutbreakCaptures
  (outbreak-capture-counts [store window-start-ms]
    "Contagem agregada de capturas selvagens confirmadas até o início da janela."))

(defn- trainer-level
  [store chat-id player-id]
  (let [slot (ports/active-save-id store chat-id player-id)
        save (when slot (ports/get-save store chat-id player-id slot))]
    (long (or (:trainer-level save)
              (:nivel (xp/perfil-treinador save))
              1))))

(defn plan
  "Plano de caça (RNG de tipos/surto no servidor, injetável só em testes)."
  [store chat-id player-id {:keys [area-id agora-ms timezone-id roll-tipos roll-surto]}]
  (let [player (ports/get-player store chat-id player-id)
        slot (:active-save-id player)
        save (when slot (ports/get-save store chat-id player-id slot))
        nivel (trainer-level store chat-id player-id)
        clock (System/currentTimeMillis)
        agora (long (or agora-ms clock))
        outbreak-window (outbreak/window-start agora)
        ultima (long (:ultima-cacada-at save 0))
        restante (hunt/cooldown-restante-ms ultima agora)
        battle (ports/active-battle store chat-id player-id)
        group (ports/get-group store chat-id)
        colecao (when slot (ports/list-collection store chat-id player-id slot))
        ativo-idx (long (:ativo-index save 0))
        ativo (when (and colecao (seq colecao) (< ativo-idx (count colecao)))
                (nth colecao ativo-idx))
        thematic (when (events/thematic-events-enabled?)
                   (ports/thematic-active-events store chat-id agora))
        plano (hunt/montar-plano
               {:area-pedida area-id
                :agora-ms agora
                :timezone-id timezone-id
                :trainer-level nivel
                :pokemon-level (:nivel ativo)
                :roll-tipos roll-tipos
                :roll-surto roll-surto
                :active-events thematic
                :outbreak-counts (when (and (satisfies? OutbreakCaptures store)
                                            (= outbreak-window (outbreak/window-start clock)))
                                   (outbreak-capture-counts store outbreak-window))})
        storage (when save (capacity/resumo-armazenamento-pokemon (count colecao) save))
        cabe? (and storage (not (:cheio? storage)))]
    (merge plano
           {:chat-id chat-id
            :player-id player-id
            :active-save-id slot
            :fence-generation (:fence-generation player 0)
            :eligibilidade
            (cond-> {:tem-treinador (some? player)
                     :tem-pokemon (boolean (seq colecao))
                     :ativo-vivo (boolean (and ativo (pos? (long (:hp-atual ativo 0)))))
                     :cooldown-ok (hunt/pode-cacar? ultima agora)
                     :cooldown-restante-s (long (Math/ceil (/ restante 1000.0)))
                     :sem-batalha-propria (nil? battle)
                     :chat-livre (or (nil? group)
                                     (nil? (:active-wild-battle-id group))
                                     (= (:active-wild-player-id group) player-id))
                     :somente-batalha (not cabe?)}
              storage (assoc :ocupacao-pokemon (:ocupacao storage)
                             :capacidade-pokemon (:capacidade storage)
                             :excesso-pokemon (:excesso storage)
                             :colecao-cheia (:cheio? storage)))
            :ativo (when ativo
                     (select-keys ativo [:collection-index :nome :species :nivel
                                         :hp :hp-atual :status]))})))

(defn start-hunt!
  "Inicia caça no save congelado."
  ([store chat-id player-id request]
   (start-hunt! store (writer/freeze-writer store chat-id player-id) request))
  ([store writer-ctx request]
   (let [full (merge request
                     (select-keys writer-ctx
                                  [:chat-id :player-id :save-id :fence-generation]))]
     (ops/validate-mutation! full)
     (ports/start-hunt! store writer-ctx full))))
