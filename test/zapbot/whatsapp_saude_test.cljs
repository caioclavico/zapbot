(ns zapbot.whatsapp-saude-test
  (:require [cljs.test :refer-macros [deftest is async]]
            ["node:events" :refer [EventEmitter]]
            [zapbot.desempenho :as desempenho]
            [zapbot.recursos :as recursos]
            [zapbot.whatsapp-saude :as saude]))

(defn cliente []
  (doto (EventEmitter.)
    (aset "pupBrowser" #js {:isConnected (fn [] true)})
    (aset "pupPage" #js {:isClosed (fn [] false)})))

(deftest ready-antigo-nao-oculta-recuperacao-falha-ou-logout
  (let [s (saude/criar) c (cliente)]
    (reset! (:estado s) "READY")
    (doseq [estado ["starting" "recovering" "error" "stopped"]]
      (aset c "zapbotStartupState" estado)
      (is (= "degraded" (:status (saude/resposta s c)))))
    (aset c "zapbotStartupState" "ready")
    (is (= "ok" (:status (saude/resposta s c))))
    (aset c "lastLoggedOut" true)
    (is (= "degraded" (:status (saude/resposta s c))))
    (aset c "pupBrowser" #js {:isConnected (fn [] (throw (js/Error. "context gone")))})
    (is (= "degraded" (:status (saude/resposta s c))))))

(deftest eventos-controlam-saude-sem-inicializar-navegador
  (let [s (saude/criar) c (cliente)]
    (saude/acompanhar! s c)
    (is (= "degraded" (:status (saude/resposta s c))))
    (doseq [[evento esperado] [["qr" "QR"] ["authenticated" "AUTHENTICATED"]
                              ["ready" "READY"] ["disconnected" "DISCONNECTED"]
                              ["auth_failure" "AUTH_FAILURE"]]]
      (.emit c evento "teste")
      (is (= esperado (:whatsapp (saude/resposta s c))))
      (is (= (if (= esperado "READY") "ok" "degraded")
             (:status (saude/resposta s c)))))
    (.emit c "ready")
    (aset c "pupBrowser" #js {:isConnected (fn [] false)})
    (is (= "degraded" (:status (saude/resposta s c))))
    (aset c "pupBrowser" #js {:isConnected (fn [] true)})
    (aset c "pupPage" #js {:isClosed (fn [] true)})
    (is (= "degraded" (:status (saude/resposta s c))))))

(deftest watchdog-nao-muda-estado-nem-reinicia-cliente
  (let [s (saude/criar) logs (atom [])]
    (with-redefs [saude/log! #(swap! logs conj %)]
      (doseq [segundos [60 120 180]] (saude/avisar! s segundos))
      (is (= 3 (count @logs)))
      (is (= "STARTING" @(:estado s)))
      (reset! (:estado s) "QR")
      (saude/avisar! s 180)
      (is (re-find #"Aguardando leitura" (last @logs)))
      (reset! (:estado s) "READY")
      (saude/avisar! s 180)
      (is (= 4 (count @logs))))
    (saude/iniciar-avisos! s)
    (is (= 3 (count @(:timers s))))
    (saude/atualizar! s "READY" "READY.")
    (is (empty? @(:timers s)))))

(deftest health-http-diferencia-pronto-de-processo-vivo
  (let [s (saude/criar) c (cliente) codigo (atom nil) corpo (atom nil)
        req (fn [path] #js {:method "GET" :url path :on (fn [& _] nil)})
        res #js {:writeHead (fn [n & _] (reset! codigo n))
                 :on (fn [& _] nil)
                 :end (fn [& [texto]] (reset! corpo texto))}]
    (saude/atender! s c (req "/health") res)
    (is (= 503 @codigo))
    (is (= "STARTING" (.-whatsapp (js/JSON.parse @corpo))))
    (reset! (:estado s) "READY")
    (saude/atender! s c (req "/health") res)
    (is (= 200 @codigo))
    (saude/atender! s c (req "/") res)
    (is (= 404 @codigo))))

(deftest diagnostico-passivo-nao-consulta-chromium
  (let [codigo (atom nil) corpo (atom nil)
        req #js {:method "GET" :url "/diagnostics" :on (fn [& _] nil)}
        res #js {:writeHead (fn [n & _] (reset! codigo n))
                 :on (fn [& _] nil)
                 :end #(reset! corpo %)}]
    (with-redefs [desempenho/pendentes (fn [] [{:id 7 :pendentes ["fila_pokemon"]}])]
      (saude/atender! (saude/criar) nil req res)
      (is (= 200 @codigo))
      (is (= {:operacoes [{:id 7 :pendentes ["fila_pokemon"]}]}
             (js->clj (js/JSON.parse @corpo) :keywordize-keys true))))))

(deftest diagnostico-retorna-amostra-em-cache-sem-consultar-browser
  (let [corpo (atom nil)
        req #js {:method "GET" :url "/diagnostics" :on (fn [& _] nil)}
        amostra #js {:node #js {:rss_bytes 12345}}
        res #js {:writeHead (fn [& _]) :on (fn [& _] nil) :end #(reset! corpo %)}]
    (with-redefs [recursos/amostra (fn [] amostra)
                  desempenho/pendentes (fn [] [])]
      (saude/atender! (saude/criar) nil req res)
      (is (= {:operacoes [] :recursos {:node {:rss_bytes 12345}}}
             (js->clj (js/JSON.parse @corpo) :keywordize-keys true))))))

(deftest consulta-de-grupos-e-local-autenticada-e-so-retorna-totais
  (async done
    (let [s (saude/criar)
          path "/ops/maintenance/announcement-scope"
          calls (atom 0)
          maintenance #js {:authorized (fn [token] (= "local-fixture" token))}
          callback (fn []
                     (swap! calls inc)
                     (js/Promise.resolve #js {:status "preview-only" :version "0.23.0"
                                               :active 9 :eligible 7 :groupIds #js ["fixture-private"]}))
          opts {:maintenance maintenance :on-announcement-scope callback}
          request! (fn [method remote token]
                     (js/Promise.
                       (fn [resolve _reject]
                         (let [code (atom nil)
                               req #js {:method method :url path :on (fn [& _] nil)
                                        :headers #js {"x-a6-node-maintenance-token" token}
                                        :socket #js {:remoteAddress remote}}
                               res #js {:writeHead (fn [n & _] (reset! code n))
                                        :on (fn [& _] nil)
                                        :end (fn [body] (resolve [@code (js->clj (js/JSON.parse body)
                                                                                :keywordize-keys true)]))}]
                           (saude/atender! s nil req res opts)))))]
      (-> (js/Promise.all
            #js [(request! "GET" "127.0.0.1" "bad")
                 (request! "GET" "192.0.2.1" "local-fixture")
                 (request! "POST" "127.0.0.1" "local-fixture")
                 (request! "GET" "127.0.0.1" "local-fixture")])
          (.then (fn [results]
                   (let [[bad remote post ok] (array-seq results)]
                     (is (= [401 403 405] (mapv first [bad remote post])))
                     (is (= [200 {:status "preview-only" :version "0.23.0" :active 9 :eligible 7}] ok))
                     (is (= 1 @calls))
                     (done))))
          (.catch (fn [_] (is false "a consulta de teste falhou") (done)))))))
