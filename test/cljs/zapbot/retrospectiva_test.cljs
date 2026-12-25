(ns zapbot.retrospectiva-test
  (:require [cljs.test :refer-macros [async deftest is]]
            [promesa.core :as p]
            [zapbot.bloqueio :as bloqueio]
            [zapbot.config :as config]
            [zapbot.retrospectiva :as retro]
            [zapbot.router :as router]
            ["node:fs" :as fs]
            ["node:os" :as os]
            ["node:path" :as path]))

(defn- cartao [ano mensagens]
  {:schema 2 :ano ano
   :grupo {:mensagens mensagens :diaPico (str ano "-11-14") :mensagensPico 621 :comandos 123}
   :coberturaGrupo {:inicio (str ano "-01-01") :fim (str ano "-11-30")}
   :coberturaExportacao {:inicio "2023-03-12" :fim (str ano "-11-30")}
   :pessoas {"111@c.us" {:entrada "2023-03-12" :primeiroRegistro "2023-03-12"
                         :mensagens 1284 :dias 97 :comandos 146 :mensagensDiaPicoGrupo 38}
             "222@lid" {:primeiroRegistro "2024-01-01" :mensagens 8231 :dias 32
                        :comandos 228 :mensagensDiaPicoGrupo 0}}})

(deftest respeita-o-ano-local-e-valida-o-argumento
  (let [agora (js/Date. "2027-01-01T02:30:00Z")]
    (is (= "2026" (retro/ano-atual agora "America/Campo_Grande")))
    (is (= "2027" (retro/ano-atual agora "UTC")))
    (is (= "2026" (retro/selecionar-ano [] "2026")))
    (is (= "2025" (retro/selecionar-ano ["2025"] "2026")))
    (is (nil? (retro/selecionar-ano ["../2025"] "2026")))
    (is (nil? (retro/selecionar-ano ["2025" "2026"] "2026")))))

(deftest formata-apenas-o-participante-que-pediu
  (let [ana (retro/formatar (cartao 2026 18432) "111@c.us")
        bruno (retro/formatar (cartao 2026 18432) "222@lid")
        desconhecido (retro/formatar (cartao 2026 18432) "333@c.us")]
    (is (re-find #"18\.432 mensagens" ana))
    (is (re-find #"14 de novembro, com 621 mensagens" ana))
    (is (re-find #"entrada em 12/03/2023" ana))
    (is (re-find #"1\.284 mensagens" ana))
    (is (re-find #"38 mensagens suas" ana))
    (is (not (re-find #"8\.231|111@c\.us|222@lid" ana)))
    (is (re-find #"primeiro registro em 01/01/2024" bruno))
    (is (re-find #"0 mensagens suas" bruno))
    (is (re-find #"registros vinculados" desconhecido))
    (is (not (re-find #"8\.231|1\.284" desconhecido)))))

(deftest comando-real-escolhe-o-cartao-exato-e-isola-grupos
  (async done
    (let [dir (fs/mkdtempSync (path/join (os/tmpdir) "odisseu-retro-test-"))
          ano (js/parseInt (retro/ano-atual (js/Date.) config/retrospectiva-timezone) 10)
          grupo "123@g.us"
          valores [[ano 18432] [(dec ano) 4711]]
          msg (fn [body chat] #js {:body body :from chat :author "111@c.us"})]
      (doseq [[y n] valores]
        (fs/writeFileSync (path/join dir (str grupo "-" y ".json"))
                          (js/JSON.stringify (clj->js (cartao y n)))))
      (-> (with-redefs [config/prefix "!"
                        config/retrospectiva-diretorio dir
                        bloqueio/bot-bloqueado? (constantly false)
                        bloqueio/comando-bloqueado? (constantly false)]
            (p/all (mapv #(router/processar (apply msg %))
                         [["!retrospectiva" grupo]
                          [(str "!retrospectiva " (dec ano)) grupo]
                          [(str "!retrospectiva " (- ano 2)) grupo]
                          ["!retrospectiva" "456@g.us"]
                          ["!retrospectiva" "111@c.us"]
                          ["!retrospectiva ../../dados" grupo]])))
          (p/then (fn [[atual anterior ausente vizinho dm invalido]]
                    (is (re-find #"18\.432 mensagens" atual))
                    (is (re-find #"4\.711 mensagens" anterior))
                    (is (re-find (re-pattern (str "para " (- ano 2))) ausente))
                    (is (re-find #"não tem uma retrospectiva" vizinho))
                    (is (re-find #"dentro do grupo" dm))
                    (is (re-find #"retrospectiva 2025" invalido))))
          (p/catch (fn [erro] (is false (str erro))))
          (p/finally (fn [] (fs/rmSync dir #js {:recursive true :force true}) (done)))))))

(deftest mostra-um-total-do-grupo-e-um-resumo-do-autor
  (let [r (-> (cartao 2026 18432)
              (assoc-in [:grupo :mensagensPorDia] {"2026-11-14" 18432})
              (update :coberturaGrupo merge {:fimEventoEpochMs 1000 :timezone "America/Campo_Grande"}))
        live {:inicioEventoEpochMs 2000 :timezone "America/Campo_Grande"
              :grupo {:mensagens 11 :comandos 2 :dias 1 :mensagensPorDia {"2026-12-06" 11}}
              :pessoa {:mensagens 3 :comandos 1 :dias 1}}
        texto (retro/formatar r "333@lid" live)
        sobreposto (retro/formatar r "333@lid" (assoc live :inicioEventoEpochMs 1000))]
    (is (re-find #"18\.443 mensagens" texto))
    (is (re-find #"125 comandos" texto))
    (is (re-find #"3 mensagens vinculadas a você" texto))
    (is (not (re-find #"💬 18\.432|Contagem automática|exportação|💬 11 mensagens|1\.284" texto)))
    (is (re-find #"18\.432 mensagens" sobreposto))
    (is (not (re-find #"18\.443|Contagem automática|exportação" sobreposto)))))

(deftest comando-real-le-contagem-automatica-sem-exportacao
  (async done
    (let [dir (fs/mkdtempSync (path/join (os/tmpdir) "odisseu-retro-live-router-"))
          grupo "123-456@g.us"
          membro "111@lid"
          env (.-env js/process)
          chave "ODISSEU_TELEMETRY_HMAC_KEY"
          flag "RETROSPECTIVA_LIVE_GROUP"
          saved (mapv #(aget env %) [chave flag])
          lib (js/require "../src/js/presentation/odisseu/odisseu-retrospective-live.cjs")
          event #js {:from grupo :author membro :fromMe false :type "chat" :body "mensagem privada"
                     :timestamp (js/Math.floor (/ (.now js/Date) 1000))
                     :id #js {:_serialized "evento-teste"}}]
      (aset env chave (apply str (repeat 64 "a")))
      (aset env flag grupo)
      (let [started (.createCollector lib #js {:group grupo :key (aget env chave) :directory dir
                                                :timezone config/retrospectiva-timezone})]
        ;; Crie o arquivo pela interface que o processo usa, sem exportação.
        (-> (.-initialized started)
            (p/then (fn [ok]
                      (is ok)
                      (is (.observe started event))
                      (.close started)))
            (p/then (fn []
                      ;; O roteador lê a sessão real, inicializada com o volume de teste.
                      (with-redefs [config/retrospectiva-diretorio dir]
                        (retro/iniciar!))))
            (p/then (fn [_]
                      (with-redefs [config/prefix "!" config/retrospectiva-diretorio dir
                                    bloqueio/bot-bloqueado? (constantly false)
                                    bloqueio/comando-bloqueado? (constantly false)]
                        (p/all [(router/processar #js {:body "!retrospectiva" :from grupo :author membro})
                                (router/processar #js {:body "!retrospectiva" :from grupo :author "222@lid"})
                                (router/processar #js {:body "!retrospectiva" :from "456@g.us" :author membro})]))))
            (p/then (fn [[dono outro vizinho]]
                      (is (re-find #"1 mensagem vinculada a você" dono))
                      (is (re-find #"!retrospectiva outro-eu participar" dono))
                      (is (re-find #"!retrospectiva outro-eu agora-nao" dono))
                      (is (not (re-find #"Pares registrados|em todo o Odisseu" dono)))
                      (is (re-find #"desde o início da contagem automática\.$" dono))
                      (is (not (re-find #"Só entram mensagens" dono)))
                      (is (re-find #"Ainda não há registros vinculados" outro))
                      (is (re-find #"não tem uma retrospectiva" vizinho))
                      (with-redefs [config/prefix "!" config/retrospectiva-diretorio dir
                                    bloqueio/bot-bloqueado? (constantly false)
                                    bloqueio/comando-bloqueado? (constantly false)]
                        (p/let [recusou (router/processar #js {:body "!retrospectiva outro-eu agora-nao" :from grupo :author membro})
                                sem-convite (router/processar #js {:body "!retrospectiva" :from grupo :author membro})
                                entrou (router/processar #js {:body "```!retrospectiva outro-eu participar```" :from grupo :author membro})
                                resumo (router/processar #js {:body "!retrospectiva" :from grupo :author membro})
                                saiu (router/processar #js {:body "*!retrospectiva outro-eu sair*" :from grupo :author membro})
                                ajuda (router/processar #js {:body "!retrospectiva outro-eu" :from grupo :author membro})
                                dm (router/processar #js {:body "!retrospectiva outro-eu participar" :from membro :author membro})]
                          (is (re-find #"Tudo bem" recusou))
                          (is (re-find #"O ano do grupo" sem-convite))
                          (is (not (re-find #"Quer participar do Outro Eu" sem-convite)))
                          (is (re-find #"Você entrou no Outro Eu" entrou))
                          (is (re-find #"Ainda não encontramos" resumo))
                          (is (re-find #"Você saiu do Outro Eu" saiu))
                          (is (re-find #"\*!retrospectiva outro-eu participar\*" ajuda))
                          (is (not (re-find #"Você entrou" ajuda)))
                          (is (re-find #"dentro do grupo" dm))))))
            (p/then (fn [_]
                      (with-redefs [config/prefix "!" config/retrospectiva-diretorio dir
                                    config/retrospectiva-historico-obrigatorio #{grupo}
                                    bloqueio/bot-bloqueado? (constantly false)
                                    bloqueio/comando-bloqueado? (constantly false)]
                        (router/processar #js {:body "!retrospectiva 2026" :from grupo :author membro}))))
            (p/then (fn [bloqueado]
                      (is (re-find #"Falta validar o histórico próprio" bloqueado))
                      (is (not (re-find #"vinculada a você" bloqueado)))))
            (p/catch (fn [erro] (is false (str erro))))
            (p/finally (fn []
                         (-> (p/resolved (retro/parar!))
                             (p/finally (fn []
                                          (doseq [[k v] (map vector [chave flag] saved)]
                                            (if (some? v) (aset env k v) (js-delete env k)))
                                          (fs/rmSync dir #js {:recursive true :force true})
                                          (done)))))))))))

(deftest comando-confirma-historico-sem-revelar-dados-antes
  (async done
    (let [dir (fs/mkdtempSync (path/join (os/tmpdir) "odisseu-retro-vinculo-"))
          grupo "789@g.us"
          membro "222@lid"
          env (.-env js/process)
          chave "ODISSEU_TELEMETRY_HMAC_KEY"
          flag "RETROSPECTIVA_LIVE_GROUP"
          saved (mapv #(aget env %) [chave flag])
          lib (js/require "../src/js/presentation/odisseu/odisseu-retrospective-live.cjs")
          claims (js/require "../src/js/presentation/odisseu/odisseu-retrospective-claims.cjs")
          crypto (js/require "node:crypto")
          tz config/retrospectiva-timezone
          start (.parse js/Date "2026-12-06T16:00:00Z")
          aggregate {:entrada nil :primeiroRegistro "2026-12-05" :mensagens 9 :comandos 3
                     :dias 1 :diasRegistrados ["2026-12-05"]}
          msg (fn [body id chat] #js {:body body :from chat :author id
                                      :getContact #(p/resolved #js {:pushname "Ana"})})]
      (aset env chave (apply str (repeat 64 "f")))
      (aset env flag grupo)
      (let [collector (.createCollector lib #js {:group grupo :key (aget env chave) :directory dir
                                                   :timezone tz :now (constantly start)})
            raw (js/JSON.stringify (clj->js {:schema 2 :ano 2026 :pessoas {}
                                               :coberturaGrupo {:timezone tz :fimEventoEpochMs (- start 1000)}
                                               :grupo {:mensagens 9 :comandos 3 :mensagensPorDia {"2026-12-05" 9}}}))
            k (.aliasKey claims grupo "Ana")
            index {:schema 1 :group grupo :year 2026 :timezone tz :cut start
                   :cardSha (.digest (.update (.createHash crypto "sha256") raw) "hex")
                   :reserved {} :entries {k aggregate}}
            call (fn [body id chat]
                   (with-redefs [config/prefix "!" config/retrospectiva-diretorio dir
                                 bloqueio/bot-bloqueado? (constantly false)
                                 bloqueio/comando-bloqueado? (constantly false)]
                     (router/processar (msg body id chat))))]
        (fs/writeFileSync (path/join dir (str grupo "-2026.json")) raw #js {:mode 384})
        (fs/writeFileSync (path/join dir (str grupo "-2026-candidatos.json"))
                          (js/JSON.stringify (clj->js index)) #js {:mode 384})
        (-> (.-initialized collector)
            (p/then (fn [_]
                      (is (.observe collector #js {:from grupo :author membro :type "chat" :body "oi"
                                                    :id "evento-vinculo" :timestamp (/ start 1000)}))
                      (.close collector)))
            (p/then (fn [_] (with-redefs [config/retrospectiva-diretorio dir] (retro/iniciar!))))
            (p/then (fn [_] (call "!retrospectiva 2026" membro grupo)))
            (p/then (fn [offer]
                      (is (string? offer))
                      (when (string? offer)
                        (is (re-find #"Você confirma que o nome apresentado" offer))
                        (is (re-find #"Só vincular" offer))
                        (is (re-find #"!retrospectiva confirmar participar" offer))
                        (is (< (.indexOf offer "Nome identificado")
                               (.indexOf offer "Só vincular meu histórico")
                               (.indexOf offer "Vincular e participar do Outro Eu")
                               (.indexOf offer "Usamos o histórico")))
                        (is (re-find #"Se não tiver certeza" offer))
                        (is (re-find #"seu nome pode aparecer como par" offer))
                        (is (not (re-find #"O ano do grupo|Sua participação|mensagens? vinculadas? a você|Pares registrados" offer))))
                      (call "!retrospectiva confirmar participar" "333@lid" grupo)))
            (p/then (fn [outro]
                      (is (re-find #"Nenhuma confirmação válida" outro))
                      (is (re-find #"Envie \*!retrospectiva\*" outro))
                      (call "*!retrospectiva confirmar participar*" membro grupo)))
            (p/then (fn [ok]
                      (is (re-find #"Histórico vinculado" ok))
                      (is (re-find #"Você entrou no Outro Eu" ok))
                      (is (re-find #"10 mensagens vinculadas" ok))
                      (is (re-find #"O ano do grupo" ok))
                      (call "!retrospectiva 2026" membro grupo)))
            (p/then (fn [vinculado]
                      (is (re-find #"10 mensagens vinculadas" vinculado))
                      (is (not (re-find #"Você confirma" vinculado)))))
            (p/catch (fn [erro] (is false (str erro))))
            (p/finally (fn []
                         (-> (p/resolved (retro/parar!))
                             (p/finally (fn []
                                          (doseq [[k v] (map vector [chave flag] saved)]
                                            (if (some? v) (aset env k v) (js-delete env k)))
                                          (fs/rmSync dir #js {:recursive true :force true})
                                          (done)))))))))))

(deftest soma-so-fontes-com-corte-exato-sem-duplicar-dias
  (let [r {:grupo {:mensagens 4 :comandos 2 :mensagensPorDia {"2026-12-06" 4}}
           :pessoas {"1@lid" {:mensagens 4 :comandos 2 :diasRegistrados ["2026-12-06"]}}
           :coberturaGrupo {:fimEventoEpochMs 1000 :timezone "America/Campo_Grande"}}
        a {:inicioEventoEpochMs 2000 :timezone "America/Campo_Grande"
           :grupo {:mensagens 3 :comandos 1 :mensagensPorDia {"2026-12-06" 3}}
           :pessoa {:mensagens 2 :comandos 1 :diasRegistrados ["2026-12-06"]}}
        total (retro/consolidar r "1@lid" a)]
    (is (= 7 (:mensagens total) (:mensagensPico total)))
    (is (= 3 (:comandos total)))
    (is (= {:mensagens 6 :comandos 3 :dias 1} (dissoc (:pessoa total) :midias)))
    (is (nil? (:pessoa (retro/consolidar r "2@lid" a))))
    (is (nil? (retro/consolidar r "1@lid" (assoc a :inicioEventoEpochMs 1000))))
    (is (nil? (retro/consolidar r "1@lid" (assoc a :timezone "UTC"))))
    (is (nil? (retro/consolidar (dissoc r :coberturaGrupo) "1@lid" a)))))

(deftest midias-tipadas-e-destaque-sem-expor-terceiros
  (let [live {:grupo {:mensagens 12 :comandos 2 :midias {:figurinhas 5 :fotos 3 :videos 2 :audios 1}}
              :pessoa {:mensagens 7 :comandos 1 :dias 2 :midias {:figurinhas 4 :fotos 1}}}
        msg (retro/formatar-automatico 2026 live)]
    (is (re-find #"5 figurinhas" msg))
    (is (re-find #"3 fotos" msg))
    (is (re-find #"2 vídeos" msg))
    (is (re-find #"1 áudio" msg))
    (is (re-find #"4 figurinhas" msg))
    (is (re-find #"Álbum de figurinhas" msg))
    (is (not (re-find #"0 fotos|0 vídeos|0 áudios" msg)))))

(deftest enquetes-entram-no-resumo-do-grupo-sem-comando-novo
  (let [s (retro/formatar-automatico 2026 {:grupo {:mensagens 40 :comandos 3
                                                  :enquetes {:total 4 :top {:question "Dia do torneio?"
                                                                            :voters 12 :winners ["Sábado"]
                                                                            :winningVotes 8}}}})]
    (is (re-find #"4 enquetes registradas" s))
    (is (re-find #"Dia do torneio.*12 votantes" s))
    (is (re-find #"Sábado · 8 votos" s))
    (is (re-find #"Os números podem estar incompletos" s))
    (is (not (re-find #"quem votou|!enquete" s)))))

(deftest midia-historica-soma-so-com-corte-confirmado
  (let [r (-> (cartao 2026 4)
              (assoc-in [:grupo :mensagensPorDia] {"2026-11-14" 4})
              (assoc-in [:grupo :midias] {:fotos 4 :figurinhas 2})
              (assoc :coberturaGrupo {:fimEventoEpochMs 1000 :timezone "America/Campo_Grande"}
                     :coberturaMidias {:antesEventoEpochMs 2000 :timezone "America/Campo_Grande"}))
        a {:inicioEventoEpochMs 2000 :timezone "America/Campo_Grande"
           :grupo {:mensagens 3 :comandos 1 :mensagensPorDia {"2026-12-06" 3}
                   :midias {:fotos 1 :videos 2}}}]
    (is (= {:fotos 5 :figurinhas 2 :videos 2} (:midias (retro/consolidar r "1@lid" a))))
    (is (= {:fotos 4 :figurinhas 2}
           (:midias (retro/consolidar r "1@lid" (assoc a :inicioEventoEpochMs 1999)))))
    (is (re-find #"5 fotos" (retro/formatar r nil a)))
    (is (re-find #"4 fotos" (retro/formatar r nil)))))


(deftest media-diaria-usa-dias-ativos-dos-totais-exibidos
  (let [r (-> (cartao 2026 4)
              (assoc-in [:grupo :mensagensPorDia] {"2026-12-06" 4})
              (assoc :coberturaGrupo {:fimEventoEpochMs 1000 :timezone "UTC"}))
        live {:inicioEventoEpochMs 2000 :timezone "UTC"
              :grupo {:mensagens 3 :comandos 1 :mensagensPorDia {"2026-12-06" 1 "2026-12-07" 2}}
              :pessoa {:mensagens 5 :comandos 1 :dias 2}}
        combinado (retro/formatar r "333@lid" live)
        sobreposto (retro/formatar r "333@lid" (assoc live :inicioEventoEpochMs 1000))
        sem-registros (retro/formatar-automatico 2026 {:grupo {:mensagens 0 :comandos 0 :mensagensPorDia {}}})]
    (is (re-find #"Média: 3,5 mensagens por dia ativo" combinado))
    (is (re-find #"Média: 2,5 mensagens por dia ativo" combinado))
    (is (re-find #"5 mensagens vinculadas a você" combinado))
    (is (re-find #"Média: 4 mensagens por dia ativo" sobreposto))
    (is (not (re-find #"Média: 3,5|NaN|Infinity" sobreposto)))
    (is (not (re-find #"Média:|NaN|Infinity" sem-registros)))))

(deftest outro-eu-aparece-no-resumo-se-houver-par
  (let [dados {:grupo {:mensagens 10 :comandos 2}
               :pessoa {:mensagens 5 :dias 2 :comandos 1}
               :participaOutroEu true}
        resumo (retro/formatar-automatico "2026" (assoc dados :outroEu {:nome "Bia" :motivo "ritmo de mensagens"}))]
    (is (re-find #"Seu outro eu no grupo: Bia" resumo))
    (is (re-find #"escrevem em um ritmo parecido" resumo))
    (doseq [[periodo esperado] [["madrugada" "de madrugada"] ["noite" "à noite"]]]
      (is (re-find (re-pattern esperado)
                   (retro/formatar-automatico "2026"
                     (assoc dados :outroEu {:nome "Bia" :periodo periodo})))))
    (is (re-find #"Ainda não encontramos" (retro/formatar-automatico "2026" dados)))
    (is (re-find #"outro-eu participar"
                 (retro/formatar-automatico "2026" (dissoc dados :participaOutroEu))))))


(deftest mencao-do-outro-eu-so-em-resumo-com-par
  (let [par {:nome "Bia" :mentionId "222@lid"}
        texto "🎉 *RETROSPECTIVA 2026*\n\n🪞 *Seu outro eu no grupo: Bia*\nTexto seguinte."
        convite "📊 Confirme seu nome na Retrospectiva 2026"]
    (is (= {:texto "🎉 *RETROSPECTIVA 2026*\n\n🪞 *Seu outro eu no grupo:* @222\nTexto seguinte."
            :mentions ["222@lid"]}
           (retro/com-mencao-do-outro-eu texto par "111@lid")))
    (is (= convite (retro/com-mencao-do-outro-eu convite par "111@lid")))
    (is (= texto (retro/com-mencao-do-outro-eu texto (assoc par :mentionId "456@g.us") "111@lid")))
    (is (= texto (retro/com-mencao-do-outro-eu texto par "222@lid")))
    (is (= texto (retro/com-mencao-do-outro-eu texto nil "111@lid")))))

(deftest adesao-combinada-exige-vinculo-novo-e-consentimento
  (async done
    (let [count (atom 0)
          salvar (fn [] (swap! count inc) (p/resolved true))]
      (-> (p/let [expirado (retro/confirmar-com-outro-eu "expired" true salvar)
                  vinculado (retro/confirmar-com-outro-eu "linked" true salvar)
                  so-historico (retro/confirmar-com-outro-eu "confirmed" false salvar)
                  ambos (retro/confirmar-com-outro-eu "confirmed" true salvar)]
            (is (nil? expirado))
            (is (nil? vinculado))
            (is (nil? so-historico))
            (is (= true ambos))
            (is (= 1 @count)))
          (p/catch (fn [erro] (is false (str erro))))
          (p/finally done)))))

(deftest roteador-aceita-o-padrao-de-comando-em-outros-modulos
  (async done
    (let [mensagem (fn [texto] #js {:body texto :from "789@g.us" :author "222@lid"})]
      (with-redefs [config/prefix "!"
                    bloqueio/bot-bloqueado? (constantly false)
                    bloqueio/comando-bloqueado? (constantly false)]
        (let [ajuda-antiga (router/processar (mensagem "```!ajuda```"))
              ajuda-nova (router/processar (mensagem "*!ajuda*"))]
          (is (nil? (router/processar (mensagem "> *!ajuda*"))))
          (-> (p/let [antiga ajuda-antiga
                      nova ajuda-nova]
                (is (string? antiga))
                (is (= antiga nova)))
              (p/catch (fn [erro] (is false (str erro))))
              (p/finally done)))))))
