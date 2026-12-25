(ns zapbot.staging-fair-ingress-test
  (:require [cljs.test :refer-macros [async deftest is]]
            [promesa.core :as p]
            [clojure.string :as str]
            [zapbot.core :as core]
            [zapbot.config :as config]
            [zapbot.pokemon.whatsapp.adapter :as adapter]
            [zapbot.bloqueio :as bloqueio]
            [zapbot.historico :as historico]
            [zapbot.retrospectiva :as retrospectiva]
            [zapbot.adedonha :as adedonha]
            [zapbot.armazenamento :as armazenamento]))

(deftest rota-real-ajuda-preserva-fila-e-drena-no-gate-original
  (async done
    (let [gate (.create (js/require "../scripts/lib/a6-maintenance.cjs") #js {})
          saved [config/app-env config/pokemon-fair-ingress-staging?
                 config/staging-strict-user-allowlist? config/chat-autorizado?
                 config/usuario-autorizado? adapter/jvm-configurado? core/node-maintenance
                 bloqueio/bot-bloqueado? bloqueio/comando-bloqueado?
                 historico/registrar! retrospectiva/observar! adedonha/capturar-resposta!
                 armazenamento/salvar-confirmado!]
          old-client @adapter/cliente-jvm old-receipts @adapter/entregas
          events (atom []) history (atom []) release (atom nil) started (atom nil) hist-release (atom nil) evt-release (atom nil) evt-started (atom nil)
          hold (js/Promise. #(reset! release %1))
          start (js/Promise. #(reset! started %1))
          hist-hold (js/Promise. #(reset! hist-release %1))
          evt-hold (js/Promise. #(reset! evt-release %1))
          evt-start (js/Promise. #(reset! evt-started %1))
          mk (fn [id chat author]
               #js {:id id :body "!pk ajuda" :from chat :author author :mentionedIds #js []
                    :reply (fn [texto & _]
                             (swap! events conj [id texto])
                             (if (= id "first")
                               (do (@started nil) hold)
                               (p/resolved nil)))})]
      (set! config/app-env "staging")
      (set! config/pokemon-fair-ingress-staging? true)
      (set! config/staging-strict-user-allowlist? true)
      (set! config/chat-autorizado? (fn ([cid] (contains? #{"101@g.us" "202@g.us"} cid)) ([cid _] (contains? #{"101@g.us" "202@g.us"} cid))))
      (set! config/usuario-autorizado? (fn [id] (contains? #{"111@c.us" "222@c.us"} id)))
      (set! adapter/jvm-configurado? (constantly true))
      (set! core/node-maintenance gate)
      (set! bloqueio/bot-bloqueado? (constantly false))
      (set! bloqueio/comando-bloqueado? (constantly false))
      (set! historico/registrar! (fn [m] (swap! history conj (.-_serialized (.-id m)))
                                  (if (= "101@g.us" (.-from m)) hist-hold (p/resolved nil))))
      (set! retrospectiva/observar! (fn [_] nil))
      (set! adedonha/capturar-resposta! (fn [_] nil))
      (set! armazenamento/salvar-confirmado! (fn [& _] (p/resolved true)))
      (reset! adapter/cliente-jvm #js {})
      (reset! adapter/entregas {})
      (let [restore (fn []
                      (let [[env flag strict chat user jvm old-gate bot blocked record observe capture save] saved]
                        (set! config/app-env env)
                        (set! config/pokemon-fair-ingress-staging? flag)
                        (set! config/staging-strict-user-allowlist? strict)
                        (set! config/chat-autorizado? chat)
                        (set! config/usuario-autorizado? user)
                        (set! adapter/jvm-configurado? jvm)
                        (set! core/node-maintenance old-gate)
                        (set! bloqueio/bot-bloqueado? bot)
                        (set! bloqueio/comando-bloqueado? blocked)
                        (set! historico/registrar! record)
                        (set! retrospectiva/observar! observe)
                        (set! adedonha/capturar-resposta! capture)
                        (set! armazenamento/salvar-confirmado! save))
                      (reset! adapter/cliente-jvm old-client)
                      (reset! adapter/entregas old-receipts))
            ;; The same FIFO is used by pending outbox events. Simulate its
            ;; existing outer lease and actual text/receipt delivery, not a second pool.
            _ (.begin gate)
            event (p/finally (adapter/enfileirar! "101@g.us"
                              #(adapter/entregar! nil
                                  (fn [texto _] (swap! events conj ["event" texto]) (@evt-started nil) evt-hold)
                                  nil "event:synthetic" {:messages [{:type "text" :text "notificação anterior"}] :effects []})
                              nil)
                            #(.end gate))
            p-first (core/on-message (mk "first" "101@g.us" "111@c.us"))
            p-second (core/on-message (mk "second" "101@g.us" "111@c.us"))
            p-third (core/on-message (mk "third" "101@g.us" "111@c.us"))
            other (core/on-message (mk "other" "202@g.us" "222@c.us"))
            denied (core/on-message (mk "denied" "202@g.us" "333@c.us"))]
        (-> (p/let [_ evt-start
                    _ other
                    _ denied
                    _ (is (= ["event" "other"] (mapv first @events)))
                    _ (is (nil? (get @adapter/entregas "event:synthetic:0")))
                    _ (@hist-release nil)
                    _ (is (= ["event" "other"] (mapv first @events)))
                    _ (@evt-release nil)
                    _ event
                    _ start
                    _ (is (= ["event" "other" "first"] (mapv first @events)))
                    _ (is (= ["first" "second" "third" "other"] @history))
                    _ (is (= 3 (.-activeOperations (.snapshot gate))))
                    _ (is (nil? (get @adapter/entregas "jvm:first:0")))
                    _ (is (= 3 (.-accepted (.snapshot @adapter/staging-ingress))))
                    result (.enter gate 2)
                    _ (is (false? (.-quiescent result)))
                    _ (core/on-message (mk "maintenance" "101@g.us" "111@c.us"))
                    _ (is (str/includes? (second (last @events)) "manutenção"))
                    _ (@release nil)
                    _ (js/Promise.all #js [p-first p-second p-third])
                    after (.enter gate 100)]
              (is (true? (.-quiescent after)))
              (is (= 0 (.-activeOperations (.snapshot gate))))
              (is (= ["event" "other" "first" "maintenance" "second" "third"] (mapv first @events)))
              (is (str/includes? (second (last @events)) "Fila de consultas Pokémon cheia"))
              (is (empty? @adapter/filas))
              (is (contains? @adapter/entregas "jvm:first:0"))
              (is (not (contains? @adapter/entregas "jvm:third:0"))))
            (p/catch (fn [err] (is false (str err))))
            (p/finally (fn [] (@evt-release nil) (@hist-release nil) (@release nil) (restore) (done))))))))
