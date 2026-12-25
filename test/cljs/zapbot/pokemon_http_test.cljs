(ns zapbot.pokemon-http-test
  (:require [cljs.test :refer-macros [async deftest is]]
            [promesa.core :as p]
            [zapbot.pokemon.whatsapp.adapter :as http]
            [zapbot.armazenamento :as armazenamento]
            [zapbot.config :as config]
            [zapbot.rank :as rank]
            [zapbot.bloqueio :as bloqueio]))

(defn- isolado! [executar]
  (let [originais @http/entregas
        salvar armazenamento/salvar-confirmado!
        efeito rank/aplicar-efeito!]
    (reset! http/entregas {})
    (set! armazenamento/salvar-confirmado! (fn [& _] (p/resolved nil)))
    (-> (p/resolved nil)
        (p/then (fn [_] (executar)))
        (p/finally (fn []
                     (reset! http/entregas originais)
                     (set! armazenamento/salvar-confirmado! salvar)
                     (set! rank/aplicar-efeito! efeito))))))

(deftest contexto-http-preserva-identidade-e-prioridade-da-mencao
  (async done
    (let [citacoes (atom 0)
          message #js {:id #js {:_serialized "mensagem-estavel"}
                       :from "grupo@g.us" :author "jogador@lid"
                       :mentionedIds #js [#js {:_serialized "destinatario@lid"}]
                       :hasQuotedMsg true
                       :getContact (fn [] (p/resolved #js {:pushname "Nome Jogador" :name "Outro"}))
                       :getQuotedMessage (fn [] (swap! citacoes inc) (p/resolved #js {:author "citado@c.us"}))}]
      (-> (http/contexto-pedido message "pokemon" "doar 1")
          (p/then (fn [pedido]
                    (is (= "mensagem-estavel" (:requestId pedido)))
                    (is (= "grupo@g.us" (:chatId pedido)))
                    (is (= "jogador@lid" (:playerId pedido)))
                    (is (= "Nome Jogador" (:playerName pedido)))
                    (is (= ["destinatario@lid"] (get-in pedido [:context :mentionedIds])))
                    (is (nil? (get-in pedido [:context :quotedPlayerId])))
                    (is (zero? @citacoes))))
          (p/catch (fn [erro] (is false (str erro))))
          (p/finally done)))))

(deftest doacao-http-usa-autor-citado-sem-mencao-e-chat-de-saida
  (async done
    (let [message #js {:id "req" :fromMe true :to "grupo@g.us" :from "bot@c.us"
                       :hasQuotedMsg true
                       :getQuotedMessage (fn [] (p/resolved #js {:author "citado@lid"}))}]
      (-> (http/contexto-pedido message "pokemon" "doar 1")
          (p/then (fn [pedido]
                    (is (= "grupo@g.us" (:chatId pedido)))
                    (is (= "Alguém" (:playerName pedido)))
                    (is (= "citado@lid" (get-in pedido [:context :quotedPlayerId])))))
          (p/catch (fn [erro] (is false (str erro))))
          (p/finally done)))))

(deftest whatsapp-atual-preserva-id-canonico-dollar-sem-serialized
  (async done
    (let [id "false_grupo@g.us_nonce_jogador@lid"
          message #js {:id #js {:$1 id :fromMe false :remote "grupo@g.us"
                                :id "nonce" :participant #js {:user "jogador" :server "lid"}}
                       :from "grupo@g.us" :author "jogador@lid"
                       :mentionedIds #js []}]
      (-> (p/let [primeiro (http/contexto-pedido message "pokemon" "treinador")
                  replay (http/contexto-pedido message "pokemon" "treinador")]
            (is (= id (:requestId primeiro)))
            (is (= primeiro replay))
            (is (= "pokemon treinador" (:command primeiro)))
            (is (= "jogador@lid" (:playerId primeiro))))
          (p/catch (fn [erro] (is false (str erro))))
          (p/finally done)))))

(deftest serializacao-preserva-legado-e-rejeita-id-sem-string-estavel
  (is (= "legado" (http/serializar-id #js {:_serialized "legado" :$1 "novo"})))
  (is (= "novo" (http/serializar-id #js {:$1 "novo"})))
  (is (= "direto" (http/serializar-id "direto")))
  (doseq [id [nil #js {} #js {:$1 #js {}} #js {:$1 ""} " "]]
    (is (nil? (http/serializar-id id)))))

(deftest comando-whatsapp-atual-chega-ao-http-e-entrega-resposta
  (async done
    (let [original @http/cliente-http
          pedidos (atom []) envios (atom [])
          id "false_grupo@g.us_nonce_jogador@lid"
          message #js {:id #js {:$1 id} :from "grupo@g.us" :author "jogador@lid"
                       :mentionedIds #js []
                       :reply (fn [texto & _] (swap! envios conj texto) (p/resolved nil))}
          cliente #js {:command (fn [pedido]
                                  (swap! pedidos conj (js->clj pedido :keywordize-keys true))
                                  (p/resolved #js {:requestId (.-requestId pedido)
                                                   :messages #js [#js {:type "text" :text "Perfil"}]
                                                   :effects #js [] :timings #js {}}))}]
      (reset! http/cliente-http cliente)
      (-> (isolado!
           (fn []
             (p/let [resultado (http/executar message "pk" "treinador")]
               (is (nil? resultado))
               (is (= 1 (count @pedidos)))
               (is (= id (:requestId (first @pedidos))))
               (is (= "pk treinador" (:command (first @pedidos))))
               (is (= ["Perfil"] @envios)))))
          (p/catch (fn [erro] (is false (str erro))))
          (p/finally (fn [] (reset! http/cliente-http original) (done)))))))

(deftest missoes-e-presentes-jvm-usam-identidade-da-mensagem-e-recibo-estavel
  (async done
    (let [original @http/cliente-jvm
          jvm? http/jvm-configurado?
          chamados (atom []) envios (atom [])
          message #js {:id #js {:_serialized "msg-missao"}
                       :from "grupo@g.us" :author "ash@c.us"
                       :mentionedIds #js ["misty@c.us"]
                       :reply (fn [texto & _] (swap! envios conj texto) (p/resolved nil))}
          message-gift #js {:id #js {:_serialized "msg-presente"}
                            :from "grupo@g.us" :author "ash@c.us"
                            :mentionedIds #js ["misty@c.us"]
                            :getMentions (fn [] (p/resolved #js [#js {:id #js {:_serialized "misty@c.us"}
                                                                       :pushname "Misty"}]))
                            :reply (fn [payload _ opts]
                                     (swap! envios conj (if (string? payload) payload (.-caption opts)))
                                     (p/resolved nil))}
          missions #js {:daily #js {:period "2026-10-21" :level 1
                                    :grace #js {:period "2026-10-20" :ready 1 :deadline "2026-10-22T03:00:00Z"}
                                    :missions #js [#js {:id "capturas" :nome "Colecionador"
                                                        :objetivo "Capturar" :progresso 2 :meta 2
                                                        :xp 3 :pokebolas 4 :estado "completed"}]}
                        :weekly #js {:period "2026-10-19" :missions #js []}
                        :events #js [#js {:nome "Novo Recomeço" :status "ended"}]}
          client (clj->js {:getMissions (fn [_] (p/resolved missions))
                      :getActiveSave (fn [_] (p/resolved #js {:activeSaveId "a" :fenceGeneration 7}))
                      :claimDailyMissions (fn [body]
                                            (swap! chamados conj [:daily (js->clj body :keywordize-keys true)])
                                            (p/resolved #js {:ids #js ["capturas"] :xp 3
                                                             :items #js [#js {:itemId "pokebola" :qty 4}]
                                                             :pending #js []}))
                      :sendGift (fn [body]
                                  (swap! chamados conj [:gift (js->clj body :keywordize-keys true)])
                                  (p/resolved #js {:sent true :targetPlayerId "misty@c.us"
                                                   :items #js [#js {:itemId "pokebola" :qty 3}]
                                                   :pending #js []}))})]
      (set! http/jvm-configurado? (fn [] true))
      (reset! http/cliente-jvm client)
      (-> (isolado!
           (fn []
             (p/let [_ (http/executar message "missoes" "resgatar")
                     _ (http/executar message "missoes" "diarias resgatar anterior")
                     _ (http/executar message-gift "presente" "@ignorado")]
               (is (= [[:daily {:chatId "grupo@g.us" :playerId "ash@c.us" :saveId "a"
                                 :fenceGeneration 7 :operationId "msg-missao:mission-claim:daily:2026-10-21"
                                 :period "2026-10-21"}]
                       [:daily {:chatId "grupo@g.us" :playerId "ash@c.us" :saveId "a"
                                 :fenceGeneration 7 :operationId "msg-missao:mission-claim:daily:2026-10-20"
                                 :period "2026-10-20"}]
                       [:gift {:chatId "grupo@g.us" :playerId "ash@c.us" :saveId "a"
                               :fenceGeneration 7 :operationId "msg-presente:gift-send:misty@c.us"
                               :targetPlayerId "misty@c.us"}]] @chamados))
               (is (some #(re-find #"missão\(ões\) resgatada" %) @envios))
               (is (some #(re-find #"Para: \*Misty\*" %) @envios)))))
          (p/catch (fn [erro] (is false (str erro))))
          (p/finally (fn []
                       (set! http/jvm-configurado? jvm?)
                       (reset! http/cliente-jvm original)
                       (done)))))))

(defn- texto-do-reply
  "reply(conteudo, chatId, opcoes): mídia no primeiro argumento e legenda em opcoes.caption."
  [[conteudo chat-id opcoes]]
  (let [legenda (when opcoes (or (.-caption opcoes) ""))]
    {:chat-id chat-id
     :midia? (not (string? conteudo))
     :texto (cond
              (and (string? legenda) (not= "" legenda)) legenda
              (string? conteudo) conteudo
              :else (str conteudo))}))

(deftest comandos-de-missoes-preservam-o-filtro-de-apresentacao
  (async done
    (let [original @http/cliente-jvm
          jvm? http/jvm-configurado?
          render-orig (.-renderStaticAsset http/jvm-media)
          envios (atom [])
          message (fn [id]
                    #js {:id #js {:_serialized id}
                         :from "grupo@g.us" :author "ash@c.us" :mentionedIds #js []
                         :reply (fn [conteudo chat-id opcoes]
                                  (swap! envios conj [conteudo chat-id opcoes])
                                  (p/resolved nil))})
          missions #js {:daily #js {:period "2026-10-21" :level 1
                                    :missions #js [#js {:id "diaria"
                                                        :nome "Diária exclusiva"
                                                        :objetivo "Diária exclusiva"
                                                        :progresso 1 :meta 2
                                                        :estado "in_progress"}]}
                        :weekly #js {:period "2026-10-19"
                                     :missions #js [#js {:id "semanal"
                                                         :nome "Semanal exclusiva"
                                                         :objetivo "Semanal exclusiva"
                                                         :progresso 1 :meta 3
                                                         :estado "in_progress"}]}
                        :events #js []}
          client (clj->js {:getMissions (fn [_] (p/resolved missions))})]
      (set! http/jvm-configurado? (fn [] true))
      (set! (.-renderStaticAsset http/jvm-media)
            (fn [_ _]
              (p/resolved #js {:base64 "aGk=" :mimeType "image/png" :filename "missao.png"})))
      (reset! http/cliente-jvm client)
      (p/finally
       (p/catch
        (isolado!
         (fn []
           (p/let [_ (http/executar (message "missoes-todas") "pokemon" "missoes")
                   _ (http/executar (message "missoes-diarias") "pokemon" "missoes diarias")
                   _ (http/executar (message "missoes-semanais") "pokemon" "missoes semanais")]
             (let [lidos (mapv texto-do-reply @envios)
                   [todas diarias semanais] (mapv :texto lidos)]
               (is (= 3 (count lidos)))
               (is (every? :midia? lidos))
               (is (every? #(nil? (:chat-id %)) lidos))
               (is (and (re-find #"Diária exclusiva" todas)
                        (re-find #"Semanal exclusiva" todas)))
               (is (and (re-find #"Diária exclusiva" diarias)
                        (nil? (re-find #"Semanal exclusiva" diarias))))
               (is (and (re-find #"Semanal exclusiva" semanais)
                        (nil? (re-find #"Diária exclusiva" semanais))))))))
        (fn [erro] (is false (str erro))))
       (fn []
         (set! http/jvm-configurado? jvm?)
         (set! (.-renderStaticAsset http/jvm-media) render-orig)
         (reset! http/cliente-jvm original)
         (done))))))

(deftest bug-tambem-usa-servico-como-unico-dono-dos-relatorios
  (async done
    (let [chamadas (atom [])
          resultado (with-redefs [http/executar (fn [_ cmd args]
                                                (swap! chamadas conj [cmd args])
                                                (p/resolved "registrado"))]
                      (http/jogar #js {} "bug res 7"))]
      (-> resultado
          (p/then (fn [resposta]
                    (is (= "registrado" resposta))
                    (is (= [["pokemon" "bug res 7"]] @chamadas))))
          (p/catch (fn [erro] (is false (str erro))))
          (p/finally done)))))

(deftest documentos-e-legendas-longas-viram-envios-ordenados
  (let [texto (apply str (repeat 901 "x"))
        acoes (http/acoes-de-envio
               [{:type "image" :text texto :caption "Perfil" :mediaId "foto"}
                {:type "document" :text "Equipe" :mediaId "csv"}])]
    (is (= ["image" "text" "text" "document"] (mapv :type acoes)))
    (is (= ["Perfil" texto "Equipe" ""] (mapv :text acoes)))))

(deftest entrega-repetida-reutiliza-marcadores-e-substitui-penalizacao
  (async done
    (let [envios (atom []) efeitos (atom [])
          resposta {:messages [{:type "text" :text "Resultado: {{rank:e1}}"}]
                    :effects [{:id "e1" :type "rank.decrement" :token "{{rank:e1}}"
                               :whenTrue "perdeu ponto" :whenFalse "nenhum desconto"}]}
          enviar (fn [texto _] (swap! envios conj texto) (p/resolved nil))]
      (-> (isolado!
           (fn []
             (set! rank/aplicar-efeito!
                   (fn [efeito] (swap! efeitos conj (:id efeito)) (p/resolved false)))
             (p/let [_ (http/entregar! #js {} enviar nil "event:test" resposta)
                     _ (http/entregar! #js {} enviar nil "event:test" resposta)]
               (is (= ["Resultado: nenhum desconto"] @envios))
               (is (= ["e1" "e1"] @efeitos))
               (is (= 1 (count @http/entregas))))))
          (p/catch (fn [erro] (is false (str erro))))
          (p/finally done)))))

(deftest evento-so-confirma-depois-da-persistencia-e-ack-repetido-nao-reenvia
  (async done
    (let [envios (atom 0) gravacoes (atom 0) acks (atom 0)
          cliente-original @http/cliente-http
          whatsapp-original @http/cliente-whatsapp
          configurado http/configurado?
          evento #js {:id "event-1" :chatId "grupo@g.us"
                       :messages #js [#js {:type "text" :text "Raide apareceu"}] :effects #js []}
          cliente #js {:pendingEvents (fn [] (p/resolved #js {:events #js [evento]}))
                        :ack (fn [_] (if (= 1 (swap! acks inc))
                                       (p/rejected (js/Error. "ack perdido"))
                                       (p/resolved #js {:acknowledged true})))}]
      (set! http/configurado? (fn [] true))
      (reset! http/cliente-http cliente)
      (reset! http/cliente-whatsapp #js {:sendMessage (fn [& _] (swap! envios inc) (p/resolved nil))})
      (-> (isolado!
           (fn []
             (set! armazenamento/salvar-confirmado!
                   (fn [& _] (if (= 1 (swap! gravacoes inc))
                               (p/rejected (js/Error. "Cassandra indisponível"))
                               (p/resolved nil))))
             (p/let [_ (http/consultar-eventos!)
                     _ (do (is (= 1 @envios)) (is (zero? @acks)))
                     _ (http/consultar-eventos!)
                     _ (do (is (= 1 @envios)) (is (= 1 @acks)))
                     _ (http/consultar-eventos!)]
               (is (= 1 @envios))
               (is (= 2 @acks))
               (is (= 3 @gravacoes)))))
          (p/catch (fn [erro] (is false (str erro))))
          (p/finally (fn []
                       (set! http/configurado? configurado)
                       (reset! http/cliente-http cliente-original)
                       (reset! http/cliente-whatsapp whatsapp-original)
                       (done)))))))

(deftest falha-de-midia-preserva-o-texto-sem-renderizar-no-bot
  (async done
    (let [envios (atom [])
          tentativas (atom 0)
          cliente #js {:media (fn [_] (p/rejected (js/Error. "mídia indisponível")))}]
      (-> (http/enviar-acao! cliente
             (fn [conteudo opcoes]
               (if (= 1 (swap! tentativas inc))
                 (p/rejected (js/Error. "envio de mídia indisponível"))
                 (do (swap! envios conj [conteudo (js->clj (.-mentions opcoes))])
                     (p/resolved nil))))
             nil {:type "image" :mediaId "foto" :mimeType "image/png" :filename "foto.png"
                  :text "Resultado da captura" :mentions ["treinador@lid"]})
          (p/then (fn [_]
                    (is (= [["Resultado da captura" ["treinador@lid"]]] @envios))))
          (p/catch (fn [erro] (is false (str erro))))
          (p/finally done)))))


(deftest catalogo-longo-da-loja-fica-na-legenda-no-whatsapp
  (let [texto (apply str (repeat 1800 "x"))
        mensagem {:type "image" :text texto :filename "loja-pokemon.jpg"
                  :mediaId "loja" :mimeType "image/jpeg"}]
    (is (= [mensagem] (http/acoes-de-envio [mensagem])))
    (let [compra (assoc mensagem :text (str "✅ Comprou Poção!\n\n" texto))]
      (is (= [compra] (http/acoes-de-envio [compra]))))))
(deftest contexto-troca-usa-mencao-real-e-nao-consulta-citacao
  (async done
    (let [citacoes (atom 0)
          message #js {:id #js {:_serialized "neg-msg"}
                       :from "grupo@g.us" :author "ash@lid"
                       :mentionedIds #js [#js {:_serialized "misty@lid"}]
                       :hasQuotedMsg true
                       :getQuotedMessage (fn [] (swap! citacoes inc) (p/resolved #js {:author "forjado@lid"}))}]
      (-> (http/contexto-pedido message "pokemon" "troca 2 3 @texto")
          (p/then (fn [pedido]
                    (is (= "ash@lid" (:playerId pedido)))
                    (is (= ["misty@lid"] (get-in pedido [:context :mentionedIds])))
                    (is (nil? (get-in pedido [:context :quotedPlayerId])))
                    (is (zero? @citacoes))))
          (p/catch (fn [erro] (is false (str erro))))
          (p/finally done)))))
(deftest troca-rejeita-mencoes-ausentes-ou-ambiguas-e-indice-invalido
  (async done
    (let [respostas (atom [])
          original @http/cliente-jvm
          original-config http/jvm-configurado?
          client (clj->js {:getActiveSave (fn [_] (p/resolved #js {:activeSaveId "save"
                                                                    :fenceGeneration 1}))
                           :getCollection (fn [_] (p/resolved #js {:collection #js [#js {:pokemonId "p1"}]}))})
          mensagem (fn [id mentions args]
                    #js {:id #js {:_serialized id}
                         :from (str id "@g.us") :author "ash@lid"
                         :mentionedIds mentions
                         :reply (fn [texto & _] (swap! respostas conj texto) (p/resolved nil))})]
      (set! http/jvm-configurado? (fn [] true))
      (reset! http/cliente-jvm client)
      (-> (isolado!
           (fn []
             (p/let [_ (http/executar (mensagem "troca-sem-mencao" #js [] "troca 2 3 @misty") "pokemon" "troca 2 3 @misty")
                     _ (http/executar (mensagem "troca-duas-mencoes"
                                                #js [#js {:_serialized "misty@lid"}
                                                     #js {:_serialized "brock@lid"}]
                                                "troca 2 3 @misty") "pokemon" "troca 2 3 @misty")
                     _ (http/executar (mensagem "troca-indice-invalido"
                                                #js [#js {:_serialized "misty@lid"}]
                                                "troca 9 3 @misty") "pokemon" "troca 9 3 @misty")]
               (is (= 3 (count @respostas)))
               (is (every? #(re-find #"Mencione exatamente um treinador" %)
                           (take 2 @respostas)))
               (is (re-find #"Índice de Pokémon inválido" (last @respostas))))))
          (p/catch (fn [erro] (is false (str erro))))
          (p/finally (fn []
                       (set! http/jvm-configurado? original-config)
                       (reset! http/cliente-jvm original)
                       (done)))))))

(deftest troca-entrega-uma-resposta-para-listagem-e-transicoes
  (async done
    (let [respostas (atom []) chamadas (atom [])
          original @http/cliente-jvm
          original-config http/jvm-configurado?
          client (clj->js
                  {:getActiveSave (fn [_] (p/resolved #js {:activeSaveId "save"
                                                           :fenceGeneration 1}))
                   :getCollection (fn [_] (p/resolved #js {:collection #js [#js {:pokemonId "p1"}]}))
                   :listTrades (fn [_] (p/resolved #js {:trades #js []}))
                   :createTrade (fn [body] (swap! chamadas conj ["create" body])
                                      (p/resolved #js {:tradeId "t1" :id "t1" :publicId 1
                                                       :publicLabel "#1" :state "invited"
                                                       :playerA "ash@lid" :playerB "misty@lid"
                                                       :pokemonAName "Pikachu" :pokemonBName "Eevee"}))
                   :acceptTrade (fn [body] (swap! chamadas conj ["accept" body])
                                      (p/resolved #js {:tradeId "t1" :publicId 1 :publicLabel "#1"
                                                       :state "accepted" :playerA "ash@lid" :playerB "misty@lid"}))
                   :completeTrade (fn [body] (swap! chamadas conj ["complete" body])
                                        (p/resolved #js {:tradeId "t1" :publicId 1 :publicLabel "#1"
                                                         :state "completed" :evolutions #js []}))
                   :refuseTrade (fn [body] (swap! chamadas conj ["refuse" body])
                                      (p/resolved #js {:tradeId "t1" :publicId 1 :publicLabel "#1"
                                                       :state "refused"}))
                   :cancelTrade (fn [body] (swap! chamadas conj ["cancel" body])
                                      (p/resolved #js {:tradeId "t1" :publicId 1 :publicLabel "#1"
                                                       :state "cancelled"}))})
          mensagem (fn [id player mentions]
                     #js {:id #js {:_serialized id} :from "grupo@g.us" :author player
                          :mentionedIds mentions
                          :reply (fn [texto & _] (swap! respostas conj [id texto]) (p/resolved nil))})]
      (set! http/jvm-configurado? (fn [] true))
      (reset! http/cliente-jvm client)
      (-> (isolado!
           (fn []
             (p/let [_ (http/executar (mensagem "list" "ash@lid" #js []) "pokemon" "troca")
                     _ (http/executar (mensagem "create" "ash@lid" #js [#js {:_serialized "misty@lid"}]) "pokemon" "troca 1 1 @misty")
                     _ (http/executar (mensagem "accept" "misty@lid" #js []) "pokemon" "troca aceitar t1")
                     _ (http/executar (mensagem "complete" "ash@lid" #js []) "pokemon" "troca confirmar t1")
                     _ (http/executar (mensagem "refuse" "misty@lid" #js []) "pokemon" "troca recusar t1")
                     _ (http/executar (mensagem "cancel" "ash@lid" #js []) "pokemon" "troca cancelar t1")]
               (is (= 6 (count @respostas)))
               (is (= ["create" "accept" "complete" "refuse" "cancel"]
                      (mapv first @chamadas)))
               (is (= 6 (count (set (map first @respostas))))))))
          (p/catch (fn [erro] (is false (str erro))))
          (p/finally (fn []
                       (set! http/jvm-configurado? original-config)
                       (reset! http/cliente-jvm original)
                       (done)))))))

(deftest troca-envia-erro-da-jvm-uma-unica-vez
  (async done
    (let [respostas (atom []) original @http/cliente-jvm original-config http/jvm-configurado?
          message #js {:id #js {:_serialized "trade-error"} :from "grupo@g.us" :author "ash@lid"
                       :mentionedIds #js []
                       :reply (fn [texto & _] (swap! respostas conj texto) (p/resolved nil))}]
      (set! http/jvm-configurado? (fn [] true))
      (reset! http/cliente-jvm #js {:listTrades (fn [_] (p/rejected (js/Error. "JVM indisponível")))})
      (-> (isolado! #(http/executar message "pokemon" "troca"))
          (p/then (fn [_]
                    (is (= 1 (count @respostas)))
                    (is (string? (first @respostas)))))
          (p/catch (fn [erro] (is false (str erro))))
          (p/finally (fn []
                       (set! http/jvm-configurado? original-config)
                       (reset! http/cliente-jvm original)
                       (done)))))))

(deftest troca-nao-repete-efeito-quando-envio-whatsapp-falha
  (async done
    (let [envios (atom []) operacoes (atom #{}) chamadas (atom 0)
          original @http/cliente-jvm original-config http/jvm-configurado?
          message #js {:id #js {:_serialized "trade-delivery-failure"} :from "grupo@g.us" :author "ash@lid"
                       :mentionedIds #js [#js {:_serialized "misty@lid"}]
                       :reply (fn [texto & _]
                                (swap! envios conj texto)
                                (p/rejected (js/Error. "WhatsApp indisponível")))}
          client #js {:getActiveSave (fn [_] (p/resolved #js {:activeSaveId "save"
                                                              :fenceGeneration 1}))
                      :getCollection (fn [_] (p/resolved #js {:collection #js [#js {:pokemonId "p1"}]}))
                      :createTrade (fn [body]
                                     (swap! chamadas inc)
                                     (swap! operacoes conj (.-operationId body))
                                     (p/resolved #js {:tradeId "t1" :publicId 7 :publicLabel "#7"
                                                      :playerA "ash@lid" :playerB "misty@lid"
                                                      :pokemonAName "A" :pokemonBName "B"}))}]
      (set! http/jvm-configurado? (fn [] true))
      (reset! http/cliente-jvm client)
      (-> (isolado! #(http/executar message "pokemon" "troca 1 1 @misty"))
          (p/then (fn [_]
                    ;; Uma falha de transporte não reexecuta a criação.
                    (is (= 1 @chamadas))
                    (is (= 1 (count @operacoes)))
                    (is (= 1 (count @envios)))
                    (is (re-find #"#7" (first @envios)))
                    (is (not (re-find #"trade-create" (first @envios))))))
          (p/catch (fn [erro] (is false (str erro))))
          (p/finally (fn []
                       (set! http/jvm-configurado? original-config)
                       (reset! http/cliente-jvm original)
                       (done)))))))

(deftest troca-retry-reutiliza-operation-id-e-entrega-uma-resposta
  (async done
    (let [envios (atom []) operacoes (atom [])
          original @http/cliente-jvm original-config http/jvm-configurado?
          message #js {:id #js {:_serialized "trade-retry"} :from "grupo@g.us" :author "ash@lid"
                       :mentionedIds #js [#js {:_serialized "misty@lid"}]
                       :reply (fn [texto & _] (swap! envios conj texto) (p/resolved nil))}
          client #js {:getActiveSave (fn [_] (p/resolved #js {:activeSaveId "save"
                                                              :fenceGeneration 1}))
                      :getCollection (fn [_] (p/resolved #js {:collection #js [#js {:pokemonId "p1"}]}))
                      :createTrade (fn [body]
                                     (swap! operacoes conj (.-operationId body))
                                     (p/resolved #js {:tradeId "t1" :publicId 3 :publicLabel "#3"
                                                      :playerA "ash@lid" :playerB "misty@lid"
                                                      :pokemonAName "A" :pokemonBName "B"}))}]
      (set! http/jvm-configurado? (fn [] true))
      (reset! http/cliente-jvm client)
      (-> (isolado!
           (fn []
             (p/let [_ (http/executar message "pokemon" "troca 1 1 @misty")
                     _ (http/executar message "pokemon" "troca 1 1 @misty")]
               ;; O recibo global vê a mesma operação; a entrega local também
               ;; não duplica a mensagem já confirmada.
               (is (= 2 (count @operacoes)))
               (is (= 1 (count (set @operacoes))))
               (is (= 1 (count @envios)))
               (is (re-find #"#3" (first @envios))))))
          (p/catch (fn [erro] (is false (str erro))))
          (p/finally (fn []
                       (set! http/jvm-configurado? original-config)
                       (reset! http/cliente-jvm original)
                       (done)))))))

(deftest perfil-professor-titulo-amizade-rota-evento-whatsapp
  (async done
    (let [respostas (atom []) original @http/cliente-jvm original-config http/jvm-configurado?
          imagens (atom [])
          message (fn [id] #js {:id #js {:_serialized id} :from "grupo@g.us" :author "ash@lid"
                                 :mentionedIds #js []
                                 :reply (fn [payload _ opts]
                                          (when-not (string? payload)
                                            (swap! imagens conj (.-mimetype payload)))
                                          (swap! respostas conj (if (string? payload) payload (.-caption opts)))
                                          (p/resolved nil))})
          client #js {:getActiveSave (fn [_] (p/resolved #js {:activeSaveId "a" :fenceGeneration 1}))
                      :getProfessorCards (fn [_] (p/resolved #js {:cards #js {:pidgey 1}}))
                      :getTitles (fn [_] (p/resolved #js {:selected "batalhador"
                                                           :titles #js [#js {:label "Batalhador"}]}))
                      :getFriendship (fn [_] (p/resolved #js {:species "Pidgey" :value 220
                                                               :label "melhor amigo"}))}]
      (set! http/jvm-configurado? (fn [] true))
      (reset! http/cliente-jvm client)
      (-> (isolado!
           (fn []
             (p/let [_ (http/executar (message "perfil-professor") "pokemon" "professor cartoes")
                     _ (http/executar (message "perfil-titulo") "pokemon" "titulo")
                     _ (http/executar (message "perfil-amizade") "pokemon" "amizade 1")]
               (is (= 3 (count @respostas)))
               (is (= ["image/png"] @imagens))
               (is (some #(re-find #"Doces Pokémon|Cartões" %) @respostas))
               (is (some #(re-find #"Batalhador" %) @respostas))
               (is (some #(re-find #"220/255" %) @respostas)))))
          (p/catch (fn [erro] (is false (str erro))))
          (p/finally (fn []
                       (set! http/jvm-configurado? original-config)
                       (reset! http/cliente-jvm original)
                       (done)))))))

(deftest shiny-pc-espaco-rota-jvm-canonica
  (async done
    (let [respostas (atom []) original @http/cliente-jvm original-config http/jvm-configurado?
          message (fn [id] #js {:id #js {:_serialized id} :from "grupo@g.us" :author "ash@lid"
                                 :mentionedIds #js []
                                 :reply (fn [texto & _] (swap! respostas conj texto) (p/resolved nil))})
          collection #js {:saveId "a" :count 2 :collection #js [#js {:collectionIndex 0 :idPokemon "p1" :nome "Pikachu" :shiny true :nivel 5}
                                                                    #js {:collectionIndex 1 :idPokemon "p2" :nome "Rattata" :shiny false :nivel 3}]}
          client #js {:getCollection (fn [_] (p/resolved collection))
                      :getShop (fn [_] (p/resolved #js {:capacidadePokemon 50 :ocupacaoPokemon 2 :expansoesPokemon50 0}))
                      :getActiveSave (fn [_] (p/resolved #js {:activeSaveId "a" :fenceGeneration 1}))
                      :buyItem (fn [_] (p/resolved #js {:expansao true}))}]
      (set! http/jvm-configurado? (fn [] true))
      (reset! http/cliente-jvm client)
      (-> (isolado!
           (fn []
             (p/let [_ (http/executar (message "shiny") "pokemon" "shiny")
                     _ (http/executar (message "pc") "pokemon" "computador")
                     _ (http/executar (message "space") "pokemon" "espaco")
                     _ (http/executar (message "space-buy") "pokemon" "espaco comprar")]
               (is (= 4 (count @respostas)))
               (is (some #(re-find #"Pikachu" %) @respostas))
               (is (some #(re-find #"PC Pokémon" %) @respostas))
               (is (some #(re-find #"2/50" %) @respostas))
               (is (some #(re-find #"50 vagas" %) @respostas)))))
          (p/catch (fn [erro] (is false (str erro))))
          (p/finally (fn []
                       (set! http/jvm-configurado? original-config)
                       (reset! http/cliente-jvm original)
                       (done)))))))

(deftest raid-ataque-ab-usa-o-mesmo-golpe-e-so-renderiza-a-variante-com-imagem
  (async done
    (let [media (js/require "../src/js/presentation/pokemon/pokemon-jvm-media.cjs")
          present (js/require "../src/js/presentation/pokemon/pokemon-jvm-present.cjs")
          orig-render (.-renderRaidBattleCard media)
          orig-egg (.-renderEggGrantCard media)
          orig-egg? (.-shouldRenderEggGrant present)
          original @http/cliente-jvm
          original-config http/jvm-configurado?
          original-grupos config/pokemon-raid-text-experiment-groups
          renderizadas (atom [])
          golpes (atom []) buscas (atom []) envios (atom [])
          raid #js {:raidId "raid-teste" :suaVez true :turnIndex 3
                    :fase "combate" :hpChefe 83 :hpMax 100 :chefe #js {:nome "Chefe"}
                    :vezPokemon #js {:nome "Pokémon" :golpes #js [#js {:nome "Investida" :classe "fisico" :poder 40}]}}
          reply (fn [text & args]
                  (let [opcoes (if (string? text) (first args) (second args))]
                    (swap! envios conj {:tipo (if (string? text) :texto :imagem)
                                        :texto (if (string? text) text (some-> opcoes .-caption))})
                    (p/resolved nil)))
          msg (fn [id grupo]
                #js {:id #js {:_serialized id} :from grupo :author "ash@lid"
                     :mentionedIds #js [] :reply reply})
          executar (fn [id grupo cmd] (http/executar (msg id grupo) "pk" cmd))
          png (fn [nome] #js {:base64 "aW1hZ2Vt" :mimeType "image/png" :filename nome})]
      (set! http/jvm-configurado? (constantly true))
      (set! config/pokemon-raid-text-experiment-groups #{"123@g.us"})
      (set! (.-renderRaidBattleCard media) (fn [_] (swap! renderizadas conj :raid) (p/resolved (png "raid.png"))))
      (set! (.-renderEggGrantCard media) (fn [& _] (swap! renderizadas conj :ovo) (p/resolved nil)))
      (set! (.-shouldRenderEggGrant present) (constantly true))
      (reset! http/cliente-jvm
              #js {:getActiveRaid (fn [_] (p/resolved #js {:raid raid}))
                   :getActiveSave (fn [q] (swap! buscas conj (.-view q))
                                    (p/resolved #js {:activeSaveId "save" :fenceGeneration 1}))
                   :raidAttack (fn [pedido]
                                 (swap! golpes conj (select-keys (js->clj pedido :keywordize-keys true)
                                                                 [:raidId :expectedTurnIndex :moveIndex :saveId :fenceGeneration]))
                                 (p/resolved #js {:raid raid :moveIndex 0 :dano 17
                                                  :golpe #js {:nome "Investida"}}))})
      (-> (isolado!
           (fn []
             (p/let [_ (executar "ab-img" "123@g.us" "raid atacar 1")
                     _ (executar "ab-texto" "123@g.us" "raid atacar 1 --texto")
                     _ (executar "ab-fora" "456@g.us" "raid atacar 1 --texto")
                     _ (executar "ab-invalido" "123@g.us" "raid atacar --texto --texto")]
               (is (= [:raid :ovo] @renderizadas))
               (is (= ["writer" "writer"] @buscas))
               (is (= (repeat 2 {:raidId "raid-teste" :expectedTurnIndex 3 :moveIndex 0
                                  :saveId "save" :fenceGeneration 1}) @golpes))
               (is (= [:imagem :texto :texto :texto] (mapv :tipo @envios)))
               (is (= (:texto (first @envios)) (:texto (second @envios))))
               (is (re-find #"17 de dano" (:texto (second @envios))))
               (is (re-find #"não está habilitado" (:texto (nth @envios 2))))
               (is (re-find #"Nenhum golpe foi executado" (:texto (last @envios)))))))
          (p/catch (fn [erro] (is false (str erro))))
          (p/finally (fn []
                       (set! http/jvm-configurado? original-config)
                       (set! config/pokemon-raid-text-experiment-groups original-grupos)
                       (set! (.-renderRaidBattleCard media) orig-render)
                       (set! (.-renderEggGrantCard media) orig-egg)
                       (set! (.-shouldRenderEggGrant present) orig-egg?)
                       (reset! http/cliente-jvm original)
                       (done)))))))

(deftest ataque-de-caca-usa-writer-leve-sem-consultar-raid
  (async done
    (let [original @http/cliente-jvm
          original-config http/jvm-configurado?
          chamadas (atom [])
          encontro #js {:kind "wild" :active true :battleId "wild-test" :turnIndex 7
                       :pokemonX #js {:nome "Eevee" :golpes #js [#js {:poder 30 :classe "fisico"}]}}
          message #js {:id #js {:_serialized "writer-hunt"} :from "grupo@g.us"
                       :author "ash@lid" :mentionedIds #js []
                       :reply (fn [& _] (p/resolved nil))}]
      (set! http/jvm-configurado? (constantly true))
      (reset! http/cliente-jvm
              #js {:getEncounter (fn [_] (p/resolved #js {:encounter encontro}))
                   :getActiveRaid (fn [_] (swap! chamadas conj :consulta-raid)
                                    (p/resolved #js {}))
                   :getActiveSave (fn [q] (swap! chamadas conj (.-view q))
                                    (p/resolved #js {:activeSaveId "b" :fenceGeneration 0}))
                   :confirmBattleTurn (fn [req]
                                        (swap! chamadas conj (select-keys
                                                             (js->clj req :keywordize-keys true)
                                                             [:saveId :fenceGeneration :battleId
                                                              :action :moveIndex :expectedTurnIndex]))
                                        (p/resolved #js {:battle encontro}))})
      (-> (isolado! #(http/executar message "pk" "cacar atacar 1"))
          (p/then (fn [_]
                    (is (= ["writer" {:saveId "b" :fenceGeneration 0 :battleId "wild-test"
                                      :action "attack" :moveIndex 0 :expectedTurnIndex 7}]
                           @chamadas))))
          (p/catch (fn [erro] (is false (str erro))))
          (p/finally (fn []
                       (set! http/jvm-configurado? original-config)
                       (reset! http/cliente-jvm original)
                       (done)))))))

(deftest sair-do-ginasio-nao-sai-da-raid
  (async done
    (let [original @http/cliente-jvm
          original-config http/jvm-configurado?
          encontro (atom #js {:kind "gym" :modo "insignia" :active true :battleId "npc-teste"})
          calls (atom [])
          respostas (atom [])
          executar (fn [id comando]
                     (http/executar
                      #js {:id #js {:_serialized id} :from "grupo@g.us"
                           :author "ash@lid" :mentionedIds #js []
                           :reply (fn [texto & _] (swap! respostas conj texto) (p/resolved nil))}
                      "pk" comando))]
      (set! http/jvm-configurado? (constantly true))
      (reset! http/cliente-jvm
              #js {:getEncounter (fn [_] (p/resolved #js {:encounter @encontro}))
                   :getActiveSave (fn [_] (p/resolved #js {:activeSaveId "a" :fenceGeneration 1}))
                   :leaveBattle (fn [req]
                                  (swap! calls conj [:gym (.-battleId req)])
                                  (p/resolved #js {:status "left"}))
                   :leaveRaid (fn [_] (swap! calls conj [:raid]) (p/resolved #js {}))})
      (-> (isolado!
           (fn []
             (p/let [_ (executar "gym-sair" "gym sair")
                     _ (executar "gym-desistir" "gym desistir")
                     _ (reset! encontro nil)
                     _ (executar "sem-gym" "gym sair")
                     _ (executar "raid-sair" "raid sair")]
               (is (= [[:gym "npc-teste"] [:gym "npc-teste"] [:raid]] @calls))
               (is (re-find #"Não há batalha de ginásio" (nth @respostas 2))))))
          (p/catch (fn [erro] (is false (str erro))))
          (p/finally (fn []
                       (set! http/jvm-configurado? original-config)
                       (reset! http/cliente-jvm original)
                       (done)))))))

(deftest time-do-ginasio-salva-e-defender-reaproveita-sem-numeros
  (async done
    (let [original @http/cliente-jvm
          original-config http/jvm-configurado?
          calls (atom [])
          fim (.parse js/Date "2026-12-14T03:00:00Z")
          respostas (atom [])
          executar (fn [id comando]
                     (http/executar
                      #js {:id #js {:_serialized id} :from "grupo@g.us"
                           :author "ash@lid" :mentionedIds #js []
                           :reply (fn [payload _ opts]
                                    (swap! respostas conj
                                           {:arquivo (when-not (string? payload) (.-filename payload))
                                            :texto (if (string? payload) payload (.-caption opts))})
                                    (p/resolved nil))}
                      "pk" comando))]
      (set! http/jvm-configurado? (constantly true))
      (reset! http/cliente-jvm
              #js {:getActiveSave (fn [_] (p/resolved #js {:activeSaveId "a" :fenceGeneration 1}))
                   :listGyms (fn [_] (p/resolved #js {:gyms #js [#js {:id "pedra" :nome "Pedra" :desbloqueado true}]
                                                     :temporada #js {:fimMs fim}}))
                   :getLeagueStatus (fn [_] (p/resolved #js {:temporada #js {:fimMs fim :ranking #js []}}))
                   :getGym (fn [_] (p/resolved #js {:gym #js {:id "pedra" :nome "Pedra" :nivel 15 :desbloqueado true}}))
                   :setGymTeam (fn [req]
                                 (swap! calls conj (select-keys (js->clj req :keywordize-keys true)
                                                                [:indices :gymId :saveOnly]))
                                 (p/resolved #js {:indices #js [0 1 2] :defenseUpdated true}))})
      (-> (isolado!
           (fn []
             (p/let [_ (executar "time-manual" "gym time 1 2 3")
                     _ (executar "defesa-existente" "gym defender pedra")
                     _ (executar "defesa-direta" "gym defender pedra 4,5,6")
                     _ (executar "defesa-invalida" "gym defender pedra 1x 2 3")
                     _ (executar "liga" "gym")
                     _ (executar "detalhe" "gym pedra")
                     _ (executar "ajuda-gym" "ajuda gym")
                     ajuda (last @respostas)
                     _ (executar "temporada" "temporada")
                     temporada (last @respostas)
                     _ (executar "temporada-gym" "gym temporada")]
               (is (= [{:indices [0 1 2] :saveOnly true}
                       {:gymId "pedra"}
                       {:gymId "pedra" :indices [3 4 5]}] @calls))
               (is (= "kanto-team.png" (:arquivo (nth @respostas 0))))
               (is (= "kanto-defense-pedra.png" (:arquivo (nth @respostas 1))))
               (is (re-find #"Defesa de \*pedra\* atualizada" (:texto (nth @respostas 1))))
               (is (nil? (:arquivo (nth @respostas 3))))
               (is (re-find #"Use !pk gym defender pedra" (:texto (nth @respostas 3))))
               (is (= "kanto-overview.png" (:arquivo (nth @respostas 4))))
               (is (re-find #"LIGA POKÉMON DE KANTO" (:texto (nth @respostas 4))))
               (is (= "kanto-detail-pedra.png" (:arquivo (nth @respostas 5))))
               (is (= "kanto-help.png" (:arquivo (nth @respostas 6))))
               (is (re-find #"Insígnia e território" (:texto ajuda)))
               (is (re-find #"14/12 às 00h00" (:texto (nth @respostas 4))))
               (is (re-find #"!pk temporada" (:texto (nth @respostas 4))))
               (is (re-find #"14/12 às 00h00" (:texto temporada)))
               (is (= temporada (last @respostas))))))
          (p/catch (fn [erro] (is false (str erro))))
          (p/finally (fn []
                       (set! http/jvm-configurado? original-config)
                       (reset! http/cliente-jvm original)
                       (done)))))))

(deftest vitoria-final-entrega-o-trofeu-no-whatsapp
  (async done
    (let [original @http/cliente-jvm
          original-config http/jvm-configurado?
          respostas (atom [])
          resultado (atom "win")
          batalha #js {:battleId "final-kanto" :kind "gym" :gymId "campeao"
                       :gymNome "Campeão Pokémon" :modo "campeao" :turnIndex 3 :active true
                       :pokemonX #js {:golpes #js [#js {:nome "Investida" :pp 10}]}}
          executar (fn [id]
                     (http/executar
                      #js {:id #js {:_serialized id} :from "grupo@g.us"
                           :author "ash@lid" :mentionedIds #js []
                           :reply (fn [payload _ opts]
                                    (swap! respostas conj
                                           {:arquivo (when-not (string? payload) (.-filename payload))
                                            :texto (if (string? payload) payload (.-caption opts))})
                                    (p/resolved nil))}
                      "pk" "campeao atk 1"))]
      (set! http/jvm-configurado? (constantly true))
      (reset! http/cliente-jvm
              #js {:getEncounter (fn [_] (p/resolved #js {:encounter batalha}))
                   :getActiveSave (fn [_] (p/resolved #js {:activeSaveId "a" :fenceGeneration 1}))
                   :confirmBattleTurn
                   (fn [_]
                     (let [venceu (= "win" @resultado)]
                       (p/resolved #js {:battle (js/Object.assign #js {} batalha #js {:active false :outcome @resultado})
                                        :outcome @resultado
                                        :gymResolve #js {:venceu venceu
                                                         :campeao #js {:nome "Ash" :transferiu venceu}}})))})
      (-> (isolado!
           (fn []
             (p/let [_ (executar "final-win")
                     _ (reset! resultado "lose")
                     _ (executar "final-lose")]
               (is (= "campeao-de-kanto.png" (:arquivo (first @respostas))))
               (is (re-find #"NOVO CAMPEÃO DE KANTO" (:texto (first @respostas))))
               (is (not= "campeao-de-kanto.png" (:arquivo (last @respostas))))
               (is (re-find #"DERROTA NO DESAFIO DO CAMPEÃO" (:texto (last @respostas)))))))
          (p/catch (fn [erro] (is false (str erro))))
          (p/finally (fn []
                       (set! http/jvm-configurado? original-config)
                       (reset! http/cliente-jvm original)
                       (done)))))))

(deftest item-evolutivo-chega-pelo-comando-whatsapp
  (async done
    (let [respostas (atom []) leituras (atom []) renders (atom [])
          media (js/require "../src/js/presentation/pokemon/pokemon-jvm-media.cjs")
          render-original (.-renderTeamGrid media)
          original @http/cliente-jvm
          original-config http/jvm-configurado?
          message (fn [id] #js {:id #js {:_serialized id} :from "grupo@g.us" :author "ash@lid"
                                 :mentionedIds #js []
                                  :reply (fn [corpo & args]
                                          (swap! respostas conj (if (string? corpo)
                                                                 {:texto corpo}
                                                                 {:imagem true :texto (.-caption (second args))}))
                                          (p/resolved nil))})
          col #js {:saveId "a" :count 2
                   :collection #js [#js {:collectionIndex 0 :nome "Pikachu" :species "pikachu" :nivel 12}
                                    #js {:collectionIndex 1 :nome "Clefairy" :species "clefairy" :nivel 14}]}
          client #js {:getCollection (fn [pedido]
                                        (swap! leituras conj [(.-chatId pedido) (.-playerId pedido)])
                                        (p/resolved col))}]
      (set! (.-renderTeamGrid media)
            (fn [grid options]
              (swap! renders conj {:num (.-collectionIndex (aget grid 0))
                                   :evo (.-proximaEvolucao (aget grid 0))
                                   :title (.-title options)})
              (p/resolved (when (= 1 (count @renders))
                            #js {:base64 "aW1hZ2Vt" :mimeType "image/png" :filename "item.png"}))))
      (set! http/jvm-configurado? (constantly true))
      (reset! http/cliente-jvm client)
      (-> (isolado!
           (fn []
             (p/let [_ (http/executar (message "itens-ajuda") "pk" "ajuda item")
                     _ (http/executar (message "itens-basico") "pk" "item")
                     _ (http/executar (message "itens-lua") "pk" "item pedra da lua")
                     _ (http/executar (message "itens-txt") "pk" "item pedra da lua txt")
                     _ (http/executar (message "itens-fallback") "pk" "item pedra da lua")]
               (is (= (repeat 3 ["grupo@g.us" "ash@lid"]) @leituras))
               (is (= 2 (count @renders)))
               (is (= {:num 1 :evo "Clefable" :title "Pedra da Lua"} (first @renders)))
               (is (= 5 (count @respostas)))
               (is (re-find #"!pk item pedra da lua" (:texto (first @respostas))))
               (is (true? (:imagem (nth @respostas 2))))
               (is (re-find #"!pk item pedra-lua txt" (:texto (nth @respostas 2))))
               (doseq [out (drop 3 @respostas)]
                 (is (nil? (:imagem out)))
                 (is (re-find #"Clefairy" (:texto out)))
                 (is (re-find #"Clefable" (:texto out)))
                 (is (not (re-find #"Pikachu" (:texto out))))))))
          (p/catch (fn [erro] (is false (str erro))))
          (p/finally (fn []
                       (set! (.-renderTeamGrid media) render-original)
                       (set! http/jvm-configurado? original-config)
                       (reset! http/cliente-jvm original)
                       (done)))))))

(deftest item-equipado-consulta-colecao-sem-alterar-o-save
  (async done
    (let [respostas (atom []) leituras (atom []) original @http/cliente-jvm
          original-config http/jvm-configurado?
          msg (fn [id] #js {:id #js {:_serialized id} :from "grupo@g.us" :author "ash@lid"
                             :reply (fn [texto & _] (swap! respostas conj texto) (p/resolved nil))})
          client #js {:getCollection
                      (fn [req]
                        (swap! leituras conj [(.-chatId req) (.-playerId req)])
                        (p/resolved #js {:ativoIndex 1
                                         :collection #js [#js {:nome "Pikachu"}
                                                          #js {:nome "Clefairy" :item "faixa-foco"}]}))}]
      (set! http/jvm-configurado? (constantly true))
      (reset! http/cliente-jvm client)
      (-> (isolado!
           (fn []
             (p/let [_ (http/executar (msg "segura-ativo") "pk" "item equipado")
                     _ (http/executar (msg "segura-1") "pk" "item equipado 1")
                     _ (http/executar (msg "segura-invalido") "pk" "item equipado abc")]
               (is (= [["grupo@g.us" "ash@lid"] ["grupo@g.us" "ash@lid"]] @leituras))
               (is (re-find #"Clefairy.*ativo" (nth @respostas 0)))
               (is (re-find #"Faixa de Foco" (nth @respostas 0)))
               (is (re-find #"sem item equipado" (nth @respostas 1)))
               (is (re-find #"item equipado 2" (nth @respostas 2))))))
          (p/catch (fn [erro] (is false (str erro))))
          (p/finally (fn []
                       (set! http/jvm-configurado? original-config)
                       (reset! http/cliente-jvm original)
                       (done)))))))

(deftest poller-auto-hatch-continua-apos-evento-adiado
  (async done
    (let [acks (atom [])
          hatches (atom [])
          sends (atom [])
          cliente-original @http/cliente-jvm
          whatsapp-original @http/cliente-whatsapp
          jvm? http/jvm-configurado?
          chat? config/chat-autorizado?
          usuario? config/usuario-autorizado?
          bloqueado? bloqueio/pokemon-gameplay-bloqueado?
          render-original (.-renderHatchRevealCard http/jvm-media)
          evento (fn [id chat save]
                   #js {:id (str "egg-auto-hatch:" id) :kind "egg-auto-hatch"
                        :chatId chat :playerId "ash@lid" :eggId id
                        :saveId save :hatchId (str "hatch:" id)})
          cliente #js {:pendingEvents (fn [_]
                                         (p/resolved #js {:events #js [(evento "deferred" "a@g.us" "a")
                                                                         (evento "blocked" "b@g.us" "a")
                                                                         (evento "deliver" "c@g.us" "a")]}))
                       :getActiveSave (fn [req]
                                        (p/resolved #js {:activeSaveId (if (= "a@g.us" (.-chatId req)) "b" "a")
                                                         :fenceGeneration 4}))
                       :getAdventure (fn [req]
                                       (p/resolved #js {:eggs #js [#js {:eggId (if (= "a@g.us" (.-chatId req)) "deferred" "deliver")
                                                                       :saveId "a" :state "ready-to-hatch"}]}))
                       :hatchEgg (fn [req]
                                   (swap! hatches conj (js->clj req :keywordize-keys true))
                                   (p/resolved #js {:registro #js {:nome "Bulbasaur" :nivel 1}}))
                       :ackEvent (fn [id _] (swap! acks conj id) (p/resolved #js {:acked true}))}]
      (set! http/jvm-configurado? (fn [] true))
      (set! config/chat-autorizado? (fn ([_] true) ([_ _] true)))
      (set! config/usuario-autorizado? (fn [& _] true))
      (set! bloqueio/pokemon-gameplay-bloqueado? (fn [chat] (p/resolved (= chat "b@g.us"))))
      (set! (.-renderHatchRevealCard http/jvm-media) (fn [& _] (p/resolved nil)))
      (reset! http/cliente-jvm cliente)
      (reset! http/cliente-whatsapp #js {:sendMessage (fn [chat text _]
                                                        (swap! sends conj [chat text])
                                                        (p/resolved nil))})
      (-> (http/consultar-eventos-jvm!)
          (p/then (fn [_]
                    (is (= ["egg-auto-hatch:deliver"] @acks))
                    (is (= ["deliver"] (mapv :eggId @hatches)))
                    (is (= "a" (:saveId (first @hatches))))
                    (is (= 4 (:fenceGeneration (first @hatches))))
                    (is (= "c@g.us" (ffirst @sends)))
                    (is (re-find #"SEU OVO CHOCOU" (second (first @sends))))))
          (p/catch (fn [erro] (is false (str erro))))
          (p/finally (fn []
                       (set! http/jvm-configurado? jvm?)
                       (set! config/chat-autorizado? chat?)
                       (set! config/usuario-autorizado? usuario?)
                       (set! bloqueio/pokemon-gameplay-bloqueado? bloqueado?)
                       (set! (.-renderHatchRevealCard http/jvm-media) render-original)
                       (reset! http/cliente-jvm cliente-original)
                       (reset! http/cliente-whatsapp whatsapp-original)
                        (done)))))))

(deftest ginasio-npc-pocoes-e-cura-na-batalha-nao-na-motivacao
  (async done
    (let [original @http/cliente-jvm
          original-config http/jvm-configurado?
          encontro (atom #js {:kind "gym" :gymId "pedra" :modo "insignia"
                              :active true :battleId "npc-261" :turnIndex 3
                              :status #js {:x "envenenado"}
                              :pokemonX #js {:nome "A" :hp 100 :status nil}
                              :pokemonO #js {:nome "B" :hp 100}
                              :hp #js {:x 20 :o 50}})
          pvp (atom nil)
          raid (atom nil)
          calls (atom [])
          respostas (atom [])
          executar (fn [id comando]
                     (http/executar
                      #js {:id #js {:_serialized id} :from "grupo@g.us"
                           :author "ash@lid" :mentionedIds #js []
                           :reply (fn [payload _ opts]
                                    (swap! respostas conj (if (string? payload) payload (.-caption opts)))
                                    (p/resolved nil))}
                      "pk" comando))
          record-turn (fn [tag req battle]
                        (swap! calls conj [tag (select-keys (js->clj req :keywordize-keys true)
                                                           [:battleId :expectedTurnIndex :action :itemId
                                                            :playerId :saveId :fenceGeneration])])
                        (p/resolved #js {:battle battle}))]
      (set! http/jvm-configurado? (constantly true))
      (reset! http/cliente-jvm
              #js {:getEncounter (fn [_] (p/resolved #js {:encounter @encontro}))
                   :getActivePvp (fn [_] (p/resolved #js {:battle @pvp}))
                   :getActiveRaid (fn [_] (p/resolved #js {:raid @raid}))
                   :getActiveSave (fn [_] (p/resolved #js {:activeSaveId "a" :fenceGeneration 1}))
                   :confirmBattleTurn (fn [req] (record-turn :npc req @encontro))
                   :confirmPvpTurn (fn [req] (record-turn :pvp req @pvp))
                   :healGym (fn [req]
                              (swap! calls conj [:motivacao (select-keys (js->clj req :keywordize-keys true)
                                                                       [:gymId :indice :item])])
                              (p/resolved #js {:gymId "pedra" :antes 20 :depois 60}))
                   :useItem (fn [_] (swap! calls conj [:fora]) (p/resolved #js {}))})
      (-> (isolado!
           (fn []
             (p/let [_ (executar "pocao-sem-contexto" "pocao")
                     _ (is (empty? @calls))
                     _ (is (re-find #"gym pocao" (last @respostas)))
                     _ (executar "pocao-gym" "gym pocao")
                     _ (executar "maxima-gym" "gin poção máxima")
                     _ (executar "maxima-gym-hifen" "ginasio pocao-maxima")
                     _ (executar "cura-gym" "gym cura")
                     _ (executar "cura-top" "cura")
                     _ (executar "cura-outro-alvo" "gym curar 2")
                     _ (executar "cura-alvo-incorreto" "gym pocao 2")
                     _ (executar "cura-contexto-incorreto" "cacar pocao")
                     _ (executar "motivacao" "gym pocao pedra 1")
                     _ (reset! encontro nil)
                     _ (executar "sem-gym" "gym pocao-maxima")
                     _ (reset! pvp #js {:phase "active" :active true :battleId "pvp-261" :turnIndex 2
                                        :vez "o" :jogadores #js {:x "outro@lid" :o "ash@lid"}
                                        :status #js {:o "queimado"}})
                     _ (executar "cura-pvp" "pvp cura")
                     _ (reset! raid #js {:fase "combate" :inscrito true :suaVez true})
                     _ (reset! pvp nil)
                     _ (executar "cura-raid" "cura")]
               (is (= (mapv (fn [i] [:npc {:battleId "npc-261" :expectedTurnIndex 3
                                            :action "item" :itemId i :playerId "ash@lid"
                                            :saveId "a" :fenceGeneration 1}])
                            ["pocao" "pocao-maxima" "pocao-maxima" "antidoto" "antidoto"])
                      (subvec @calls 0 5)))
               (is (= [:motivacao {:gymId "pedra" :indice 0 :item "pocao"}] (nth @calls 5)))
               (is (= [:pvp {:battleId "pvp-261" :expectedTurnIndex 2 :action "item"
                             :itemId "atadura" :playerId "ash@lid" :saveId "a" :fenceGeneration 1}]
                      (nth @calls 6)))
               (is (= 7 (count @calls)))
               (is (re-find #"não permite cura de status" (last @respostas))))))
          (p/catch (fn [erro] (is false (str erro))))
          (p/finally (fn []
                       (set! http/jvm-configurado? original-config)
                       (reset! http/cliente-jvm original)
                       (done)))))))

(deftest frambo-dourada-ginasio-usa-item-e-id-canônico
  (async done
    (let [original @http/cliente-jvm
          original-config http/jvm-configurado?
          calls (atom [])
          respostas (atom [])
          executar (fn [id comando]
                     (http/executar
                      #js {:id #js {:_serialized id} :from "grupo@g.us"
                           :author "ash@lid" :mentionedIds #js []
                           :reply (fn [payload _ opts]
                                    (swap! respostas conj (if (string? payload) payload (.-caption opts)))
                                    (p/resolved nil))}
                      "pk" comando))]
      (set! http/jvm-configurado? (constantly true))
      (reset! http/cliente-jvm
              #js {:getActiveSave (fn [_] (p/resolved #js {:activeSaveId "a" :fenceGeneration 3}))
                   :healGym (fn [req]
                              (swap! calls conj (js->clj req :keywordize-keys true))
                              (p/resolved #js {:gymId (.-gymId req) :indice (.-indice req)
                                               :antes 18 :depois 100 :item (.-item req)
                                               :label "Fruta Dourada"}))})
      (-> (isolado!
           (fn []
             (p/let [_ (executar "dourada-terra" "gym frambo-dourada terra 2")
                     _ (executar "dourada-pedra" "gin frambo dourada brock 1")]
               (is (= ["terrestre" "pedra"] (mapv :gymId @calls)))
               (is (= ["fruta-dourada" "fruta-dourada"] (mapv :item @calls)))
               (is (= [1 0] (mapv :indice @calls)))
               (is (every? #(= 3 (:fenceGeneration %)) @calls))
               (is (= 2 (count (distinct (map :operationId @calls)))))
               (is (every? #(re-find #"18% → 100%" %) @respostas)))))
          (p/catch (fn [erro] (is false (str erro))))
          (p/finally (fn []
                       (set! http/jvm-configurado? original-config)
                       (reset! http/cliente-jvm original)
                       (done)))))))

(deftest frambo-dourada-comandos-caçada-e-raid-usam-tipo-explícito
  (async done
    (let [original @http/cliente-jvm
          original-config http/jvm-configurado?
          calls (atom [])
          respostas (atom [])
          estado (atom #{})
          executar (fn [id comando]
                     (http/executar
                      #js {:id #js {:_serialized id} :from "grupo@g.us"
                           :author "ash@lid" :mentionedIds #js []
                           :reply (fn [payload _ opts]
                                    (swap! respostas conj (if (string? payload) payload (.-caption opts)))
                                    (p/resolved nil))}
                      "pk" comando))]
      (set! http/jvm-configurado? (constantly true))
      (reset! http/cliente-jvm
              #js {:getActiveSave (fn [_] (p/resolved #js {:activeSaveId "a" :fenceGeneration 3}))
                   :getEncounter (fn [_]
                                   (p/resolved #js {:encounter #js {:battleId "e1"
                                                                  :aguardandoCaptura true
                                                                  :framboItem (when (@estado :wild) "fruta-dourada")
                                                                  :framboPreparada (boolean (@estado :wild))
                                                                  :framboDourada 1
                                                                  :pokemonO #js {:nome "Mew" :raridade "mitico"}
                                                                  :chanceBaseCaptura 3}}))
                   :prepareEncounterFrambo (fn [req]
                                             (swap! calls conj (js->clj req :keywordize-keys true))
                                             (swap! estado conj :wild)
                                             (p/resolved #js {:framboItem "fruta-dourada"}))
                   :getActiveRaid (fn [_]
                                    (p/resolved #js {:activeSaveId "a" :fenceGeneration 3
                                                     :raid #js {:raidId "r1" :fase "vitoria" :capturaPendente true
                                                               :chefe #js {:nome "Mew"}}
                                                     :capturaUi #js {:framboItem (when (@estado :raid) "fruta-dourada")
                                                                     :framboPreparada (boolean (@estado :raid))
                                                                     :framboDourada 1 :chanceBase 4}}))
                   :raidFrambo (fn [req]
                                 (swap! calls conj (js->clj req :keywordize-keys true))
                                 (swap! estado conj :raid)
                                 (p/resolved #js {:framboItem "fruta-dourada"}))})
      (-> (isolado!
           (fn []
             (p/let [_ (executar "gold-wild" "frambo-dourada")
                     _ (executar "gold-raid" "raid frambo dourada")]
               (is (= ["fruta-dourada" "fruta-dourada"] (mapv :framboItem @calls)))
               (is (= "e1" (:battleId (first @calls))))
               (is (= "r1" (:raidId (second @calls))))
               (is (every? #(= 3 (:fenceGeneration %)) @calls))
               (is (= 2 (count (distinct (map :operationId @calls)))))
               (is (every? #(re-find #"DOURADA PREPARADA" %) @respostas)))))
          (p/catch (fn [erro] (is false (str erro))))
          (p/finally (fn []
                       (set! http/jvm-configurado? original-config)
                       (reset! http/cliente-jvm original)
                       (done)))))))

(deftest resgate-natal-encerrado-seleciona-ocorrencia-correta
  (async done
    (let [original @http/cliente-jvm
          jvm? http/jvm-configurado?
          chamados (atom [])
          message #js {:id #js {:_serialized "msg-natal"}
                       :from "grupo@g.us" :author "ash@c.us"
                       :reply (fn [& _] (p/resolved nil))}
          missions #js {:daily #js {} :weekly #js {}
                        :events #js [#js {:id "festival-dragoes" :status "active" :occurrenceId "outra" :missions #js [#js {:estado "in_progress"}]}
                                     #js {:id "natal-em-kanto-2026" :status "ended" :claimable true :claimCommand "natal"
                                          :occurrenceId "grupo:g:natal-em-kanto-2026:seasonal" :missions #js [#js {:estado "completed"}]}
                                     #js {:id "festival-da-virada-2026-2027" :status "active" :claimable true :claimCommand "virada"
                                          :occurrenceId "grupo:g:festival-da-virada-2026-2027:seasonal" :missions #js [#js {:estado "completed"}]}]}
          client (clj->js {:getMissions (fn [_] (p/resolved missions))
                          :getActiveSave (fn [_] (p/resolved #js {:activeSaveId "a" :fenceGeneration 7}))
                          :claimEventMissions (fn [body]
                                                (swap! chamados conj (js->clj body :keywordize-keys true))
                                                (p/resolved #js {:ids #js ["natal-ovo"] :items #js [] :pending #js []}))})]
      (set! http/jvm-configurado? (fn [] true))
      (reset! http/cliente-jvm client)
      (-> (isolado! (fn []
                      (p/let [_ (http/executar message "missoes" "evento resgatar natal")
                              _ (http/executar message "missoes" "evento resgatar virada")
                              _ (http/executar message "missoes" "evento resgatar incorreto")]
                        (is (= 2 (count @chamados)))
                        (is (= "grupo:g:natal-em-kanto-2026:seasonal" (:occurrenceId (first @chamados))))
                        (is (= "grupo:g:festival-da-virada-2026-2027:seasonal" (:occurrenceId (second @chamados))))
                        (is (= "a" (:saveId (first @chamados)))))))
          (p/catch (fn [erro] (is false (str erro))))
          (p/finally (fn []
                       (set! http/jvm-configurado? jvm?)
                       (reset! http/cliente-jvm original)
                       (done)))))))

(deftest resgate-evento-nao-chama-core-sem-missao-concluida-e-seleciona-grace
  (async done
    (let [original @http/cliente-jvm
          jvm? http/jvm-configurado?
          chamados (atom []) envios (atom [])
          event (fn [oid cmd status claimable estado]
                  {:occurrenceId oid :claimCommand cmd :status status :claimable claimable
                   :missions [{:id "m" :estado estado}]})
          pendente (event "active" "virada" "active" false "in_progress")
          anterior (event "grace" "natal" "ended" true "completed")
          state (atom [pendente])
          active-save (atom "a")
          message (fn [id] #js {:id #js {:_serialized id} :from "grupo@g.us" :author "ash@c.us"
                                :mentionedIds #js []
                                :reply (fn [text & _] (swap! envios conj text) (p/resolved nil))})
          client #js {:getMissions (fn [_] (p/resolved (clj->js {:saveId "a" :events @state})))
                       :getActiveSave (fn [_] (p/resolved #js {:activeSaveId @active-save :fenceGeneration 7}))
                       :claimEventMissions (fn [body]
                                             (swap! chamados conj (js->clj body :keywordize-keys true))
                                             (p/resolved #js {:ids #js ["m"] :items #js []}))}]
      (set! http/jvm-configurado? (fn [] true))
      (reset! http/cliente-jvm client)
      (-> (isolado!
           (fn []
             (p/let [_ (http/executar (message "pendente") "pokemon" "missoes evento resgatar")
                     _ (is (empty? @chamados))
                     _ (reset! state [pendente anterior])
                     _ (http/executar (message "grace") "pokemon" "missoes evento resgatar")
                     _ (is (= "grace" (:occurrenceId (first @chamados))))
                     _ (http/executar (message "selected") "pokemon" "missoes evento resgatar virada")
                     _ (is (= 1 (count @chamados)))
                     _ (reset! active-save "b")
                     _ (http/executar (message "changed-save") "pokemon" "missoes evento resgatar natal")]
               (is (= 1 (count @chamados)))
               (is (some #(re-find #"Ainda não há missão concluída" (str %)) @envios))
               (is (some #(re-find #"save ativo mudou" (str %)) @envios))
               (is (= "a" (:saveId (first @chamados))))
               (is (= 7 (:fenceGeneration (first @chamados)))))))
          (p/catch (fn [erro] (is false (str erro))))
          (p/finally (fn []
                       (set! http/jvm-configurado? jvm?)
                       (reset! http/cliente-jvm original)
                       (done)))))))
