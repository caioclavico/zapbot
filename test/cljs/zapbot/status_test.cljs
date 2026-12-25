(ns zapbot.status-test
  (:require [cljs.test :refer-macros [async deftest is]]
            [clojure.string :as str]
            [zapbot.bloqueio :as bloqueio]
            [zapbot.config :as config]
            [zapbot.router :as router]))

(deftest status-publica-versao-real-e-changelog-instalada-sem-perder-diagnostico
  (async done
    (let [versao (.-version (js/require "../package.json"))
          release-info (js/require "../scripts/lib/odisseu-release-info.cjs")
          novidades (.formatInstalledChangelog release-info (.readInstalledRelease release-info) "!")
          resposta
          (with-redefs [config/prefix "!"
                        bloqueio/chat-id (fn [_] "chat@c.us")
                        bloqueio/bot-bloqueado? (fn [_] false)
                        bloqueio/comando-bloqueado? (fn [_ _] false)]
            (router/processar #js {:body "!status" :from "chat@c.us"}))]
      (-> resposta
          (.then (fn [texto]
                   (is (str/includes? texto (str "Versão do app:* " versao)))
                   (is (str/includes? texto (str "Novidades desta versão:*\n" novidades)))
                   (doseq [campo ["CPU:" "Memória:" "Disco:" "Uptime da VM:" "Uptime do bot:" "load avg"]]
                     (is (str/includes? texto campo)))
                   (is (not (str/includes? texto "Nova funcionalidade de ovos Pokémon e incubadoras")))))
          (.catch (fn [erro] (is false (str "Falha ao despachar !status: " erro))))
          (.finally done)))))
