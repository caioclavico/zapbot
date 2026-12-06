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
    (is (re-find #"você mandou 38 mensagens" ana))
    (is (not (re-find #"8\.231|111@c\.us|222@lid" ana)))
    (is (re-find #"primeiro registro em 01/01/2024" bruno))
    (is (re-find #"não há mensagens suas" bruno))
    (is (re-find #"vínculo verificado" desconhecido))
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
