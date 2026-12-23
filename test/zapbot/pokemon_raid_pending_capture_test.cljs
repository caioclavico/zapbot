(ns zapbot.pokemon-raid-pending-capture-test
  (:require [cljs.test :refer-macros [async deftest is]]
            [promesa.core :as p]
            [zapbot.pokemon.whatsapp.adapter :as http]
            [zapbot.armazenamento :as armazenamento]
            [zapbot.rank :as rank]))

(def pending (js/require "../scripts/lib/pokemon-raid-pending-capture.cjs"))

(deftest comando-de-captura-antiga-nao-redireciona-para-raid-nova
  (async done
    (let [orig @http/cliente-jvm
          config-orig http/jvm-configurado?
          deliver-orig @http/entregas
          save-orig armazenamento/salvar-confirmado!
          rank-orig rank/aplicar-efeito!
          render-orig (.-renderCaptureBall http/jvm-media)
          calls (atom [])
          replies (atom [])
          old #js {:raid #js {:raidId "id-antiga" :fase "vitoria"
                              :capturaPendente true :capturaExpira 60000
                              :chefe #js {:nome "Onix"}}
                   :capturaUi #js {:bolas #js {"ultra-bola" 2} :tentativas 0}}
          old2 #js {:raid #js {:raidId "id-segunda" :fase "vitoria"
                               :capturaPendente true :capturaExpira 80000
                               :chefe #js {:nome "Lapras"}}
                    :capturaUi #js {:bolas #js {"ultra-bola" 2} :tentativas 1}}
          active #js {:raidId "id-nova" :fase "combate" :vez "other"
                      :chefe #js {:nome "Pikachu"}}
          list* (atom [old old2])
          rev (atom 4)
          data (fn [] #js {:raid active :capturasPendentes (clj->js @list*)
                            :activeSaveId "a" :fenceGeneration 4 :agora 1000})
          entry (aget (.entries pending (data)) 0)
          code (.-code entry)
          do-cmd (fn [id args]
                   (http/executar
                    #js {:id #js {:_serialized id} :from "g@g.us" :author "ash@lid"
                         :mentionedIds #js []
                         :reply (fn [payload _ opts]
                                  (swap! replies conj
                                         (if (string? payload) payload (.-caption opts)))
                                  (p/resolved nil))}
                    "pk" args))]
      (reset! http/entregas {})
      (set! http/jvm-configurado? (constantly true))
      (set! armazenamento/salvar-confirmado! (fn [& _] (p/resolved nil)))
      (set! rank/aplicar-efeito! (fn [& _] (p/resolved nil)))
      (set! (.-renderCaptureBall http/jvm-media) (fn [_] (p/resolved nil)))
      (reset! http/cliente-jvm
              #js {:getActiveRaid (fn [_] (p/resolved (data)))
                   :getActiveSave (fn [_] (p/resolved #js {:activeSaveId "a" :fenceGeneration @rev}))
                   :raidCapture (fn [req]
                                  (swap! calls conj [:cap (.-raidId req) (.-bola req) (.-operationId req)])
                                  (p/resolved #js {:capturou false :tentativas 1 :bola "ultra-bola"
                                                   :chefe #js {:nome "Onix"}}))
                   :raidFrambo (fn [req] (swap! calls conj [:frambo (.-raidId req) (.-framboItem req)]) (p/resolved #js {}))
                   :raidRelease (fn [req] (swap! calls conj [:release (.-raidId req)])
                                  (p/resolved #js {:chefe #js {:nome "Onix"}}))})
      (-> (p/let [_ (do-cmd "status" "raid")
                  _ (is (re-find #"Pikachu" (last @replies)))
                  _ (is (re-find #"Capturas de raids pendentes" (last @replies)))
                  _ (do-cmd "ambiguous" "raid capturar 3")
                  _ (is (empty? @calls))
                  _ (is (re-find #"Lapras" (last @replies)))
                  _ (do-cmd "select" (str "raid capturar " code))
                  _ (is (.includes (last @replies) (str "raid capturar 3 " code)))
                  _ (do-cmd "cap" (str "raid capturar 3 " code))
                  _ (is (= [:cap "id-antiga" "3" "cap:raid-cap:selected:3"] (last @calls)))
                  _ (is (.includes (last @replies) (str "raid capturar 1|2|3 " code)))
                  _ (do-cmd "prepare" (str "raid fruta " code))
                  _ (is (= [:frambo "id-antiga" "fruta"] (last @calls)))
                  _ (is (.includes (last @replies) (str "raid capturar 3 " code)))
                  _ (do-cmd "prepare-gold" (str "raid fruta-dourada " code))
                  _ (is (= [:frambo "id-antiga" "fruta-dourada"] (last @calls)))
                  _ (do-cmd "release" (str "raid liberar " code))
                  _ (is (= [:release "id-antiga"] (last @calls)))
                  _ (reset! list* [old2])
                  _ (do-cmd "default" "raid capturar 1")
                  _ (is (= [:cap "id-segunda" "1" "default:raid-cap:selected:1"] (last @calls)))
                  _ (reset! rev 5)
                  _ (do-cmd "stale" "raid capturar 1")]
            (is (= 5 (count @calls)))
            (is (re-find #"save ativo mudou" (last @replies))))
          (p/catch (fn [e] (is false (str e))))
          (p/finally (fn []
                       (set! http/jvm-configurado? config-orig)
                       (reset! http/cliente-jvm orig)
                       (reset! http/entregas deliver-orig)
                       (set! armazenamento/salvar-confirmado! save-orig)
                       (set! rank/aplicar-efeito! rank-orig)
                       (set! (.-renderCaptureBall http/jvm-media) render-orig)
                       (done)))))))
