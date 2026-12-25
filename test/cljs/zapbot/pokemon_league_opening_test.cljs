(ns zapbot.pokemon-league-opening-test
  (:require [cljs.test :refer-macros [async deftest is]]
            [promesa.core :as p]
            [zapbot.pokemon.whatsapp.adapter :as http]
            [zapbot.armazenamento :as armazenamento]
            [zapbot.rank :as rank]))

(deftest desafio-da-liga-entrega-arena-na-primeira-resposta
  (async done
    (let [cliente-original @http/cliente-jvm
          jvm-original http/jvm-configurado?
          entregas-originais @http/entregas
          salvar-original armazenamento/salvar-confirmado!
          efeito-original rank/aplicar-efeito!
          time-original (.-buildGymNpcTeam http/pokeapi)
          render-original (.-renderHuntArena http/jvm-media)
          modo (atom "elite")
          falhar? (atom false)
          chamadas (atom [])
          envios (atom [])
          ;; URL inválida/recusada pelo renderer, sem rede (fallback de arte
          ;; local existente). Mesmo caminho real de composição PNG.
          meu #js {:species "charizard" :nome "Charizard" :hp 180
                   :imagem "http://127.0.0.1:1/nunca.png"}
          npc #js {:species "lapras" :nome "Lapras" :hp 200
                   :imagem "http://127.0.0.1:1/nunca.png"}
          battle (fn [m]
                   #js {:kind "gym" :modo m :battleId (str "liga-" m)
                        :gymId (if (= m "elite") "lorelei" "campeao")
                        :liderNome (if (= m "elite") "Lorelei" "Campeão")
                        :pokemonX meu :pokemonO npc
                        :hp #js {:x 120 :o 200}
                        :reservaX 2 :reservaO 2 :turnIndex 0 :active true})
          executar (fn [id]
                     (http/executar
                      #js {:id #js {:_serialized id} :from "grupo@g.us"
                           :author "ash@lid" :mentionedIds #js []
                           :reply (fn [payload _ opts]
                                    (swap! chamadas conj [:reply @modo])
                                    (swap! envios conj
                                           {:arquivo (when-not (string? payload) (.-filename payload))
                                            :mime (when-not (string? payload) (.-mimetype payload))
                                            :base64 (when-not (string? payload) (.-data payload))
                                            :texto (if (string? payload) payload (.-caption opts))})
                                    (p/resolved nil))}
                      "pk" (str @modo " desafiar")))]
      (set! http/jvm-configurado? (constantly true))
      (reset! http/entregas {})
      (set! armazenamento/salvar-confirmado! (fn [& _] (p/resolved nil)))
      (set! rank/aplicar-efeito! (fn [& _] (p/resolved nil)))
      (set! (.-buildGymNpcTeam http/pokeapi)
            (fn [species] (p/resolved species)))
      (set! (.-renderHuntArena http/jvm-media)
            (fn [opts]
              (swap! chamadas conj [:render @modo (.-gymId opts)
                                    (.-species (.-pokemonX opts)) (.-species (.-pokemonO opts))])
              (if @falhar?
                (p/rejected (js/Error. "renderer indisponível"))
                (render-original opts))))
      (reset! http/cliente-jvm
              #js {:getLeagueStatus (fn [_]
                                      (p/resolved #js {:badges 8
                                                       :proximoElite #js {:id "lorelei" :nome "Lorelei"}
                                                       :eliteSpecies #js ["lapras" "dewgong" "cloyster"]
                                                       :championSpecies #js ["lapras" "pidgeot" "alakazam"]}))
                   :getActiveSave (fn [_]
                                    (p/resolved #js {:activeSaveId "a" :fenceGeneration 7}))
                   :startGymChallenge (fn [req]
                                        (swap! chamadas conj [:start (.-modo req) (.-gymId req)])
                                        (p/resolved #js {:battle (battle (.-modo req))}))})
      (-> (p/let [_ (executar "elite-abertura")
                  _ (reset! modo "campeao")
                  _ (executar "campeao-abertura")
                  _ (reset! modo "elite")
                  _ (reset! falhar? true)
                  _ (executar "elite-fallback")]
            (is (= [[:start "elite" "lorelei"] [:render "elite" "lorelei" "charizard" "lapras"] [:reply "elite"]
                    [:start "campeao" "campeao"] [:render "campeao" "campeao" "charizard" "lapras"] [:reply "campeao"]
                    [:start "elite" "lorelei"] [:render "elite" "lorelei" "charizard" "lapras"] [:reply "elite"]]
                   @chamadas))
            (is (= 3 (count @envios)))
            (doseq [[envio modo-esperado] (map vector (take 2 @envios) ["elite" "campeao"])]
              (is (= "batalha-selvagem.png" (:arquivo envio)))
              (is (= "image/png" (:mime envio)))
              (is (and (string? (:base64 envio)) (.startsWith (:base64 envio) "iVBORw0KGgo")))
              (is (re-find #"Charizard" (:texto envio)))
              (is (re-find #"Lapras" (:texto envio)))
              (is (.includes (:texto envio) (str " " modo-esperado " atk 1"))))
            (is (nil? (:arquivo (last @envios))))
            (is (re-find #"Lorelei" (:texto (last @envios))))
            (is (re-find #"elite atk 1" (:texto (last @envios)))))
          (p/catch (fn [erro] (is false (str erro))))
          (p/finally (fn []
                       (set! http/jvm-configurado? jvm-original)
                       (reset! http/cliente-jvm cliente-original)
                       (reset! http/entregas entregas-originais)
                       (set! armazenamento/salvar-confirmado! salvar-original)
                       (set! rank/aplicar-efeito! efeito-original)
                       (set! (.-buildGymNpcTeam http/pokeapi) time-original)
                       (set! (.-renderHuntArena http/jvm-media) render-original)
                       (done)))))))
