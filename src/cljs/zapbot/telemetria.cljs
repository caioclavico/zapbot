(ns zapbot.telemetria
  "Captura agregada opcional. O dashboard lê somente o snapshot pré-calculado."
  (:require [clojure.string :as str]
            [zapbot.config :as config]))

(def ^:private ^js collector (js/require "../src/js/observability/odisseu-telemetry.cjs"))
(def ^:private ^js groups (js/require "../src/js/observability/odisseu-telemetry-groups.cjs"))
(def ^:private ^js identities (js/require "../src/js/observability/odisseu-telemetry-identities.cjs"))
(defonce ^:private group-sampling (atom nil))
(def ^:private enabled?
  (contains? #{"1" "true" "yes"}
             (str/lower-case (str/trim (or (aget (.-env js/process) "ODISSEU_TELEMETRY_ENABLED") "")))))
(defn- ativo ^js [] (when enabled? (.getTelemetry collector)))

(defn iniciar! [^js client]
  (when enabled?
    (try
      (let [resolver (when client (.createIdentityResolver identities client))]
       (when-let [^js telemetry
                 (.startTelemetry collector (.-env js/process)
                   #js {:whatsappRunning false :detailed config/performance-metrics-enabled :identityResolver resolver})]
        (when (and client (nil? @group-sampling))
          (.setIdentityResolver telemetry resolver)
          (reset! group-sampling
            (.startGroupSampling groups client telemetry
              #js {:intervalMs (aget (.-env js/process) "ODISSEU_TELEMETRY_GROUP_INTERVAL_MS") :identityResolver resolver})))))
      (catch :default _
        (js/console.warn "[Telemetria] Coletor indisponível; execução do bot preservada.")))))

(defn whatsapp-pronto! []
  (when-let [^js sampling @group-sampling] (.ready sampling)))

(defn parar! []
  (when enabled?
    (try
      (when-let [^js sampling @group-sampling]
        (reset! group-sampling nil)
        (.stop sampling))
      (-> (.stopTelemetry collector) (.catch (fn [_] nil)))
      (catch :default _ nil))))

(defn snapshot []
  (when-let [^js telemetry (ativo)] (.snapshot telemetry)))

(defn record-http! []
  (when-let [^js telemetry (ativo)] (.observeHttp telemetry)))

(defn recebido! [message]
  (when-let [^js telemetry (when-not (.-fromMe message) (ativo))]
    (.observeIncoming telemetry)))

(defn acompanhar! [message comando? trabalho]
  (if-let [^js telemetry (when (and comando? (not (.-fromMe message))) (ativo))]
    (.trackCommand telemetry trabalho)
    (trabalho)))

(defn aceitar-comando! [message]
  (when-let [^js telemetry (when-not (.-fromMe message) (ativo))]
    (.acceptCommand telemetry)))

(defn registrar-erro! []
  (when-let [^js telemetry (ativo)] (.recordCommandError telemetry)))

(defn medir! [etapa executar]
  (if-let [^js telemetry (ativo)]
    (.measureStage telemetry etapa executar)
    (executar)))

(defn observar-duracao [etapa]
  (when-let [^js telemetry (ativo)]
    (fn [ms] (.latencyStage telemetry etapa ms))))

(defn medir-resposta! [executar]
  (if-let [^js telemetry (ativo)]
    (.trackReply telemetry executar)
    (executar)))

(defn aproveitar-etapa! [etapa ms]
  ;; Os tempos HTTP e de envio já têm observador próprio. Só aproveite fases
  ;; exclusivas da instrumentação antiga, nunca agrupe nomes livres.
  (when-let [^js telemetry (ativo)]
    (cond
      (= "pokemon_fila_http" etapa) (.latencyStage telemetry "queue" ms)
      (or (str/includes? etapa "pokeapi") (str/includes? etapa "api_externa"))
      (.latencyStage telemetry "external" ms)
      (= "imagem_base64" etapa) (.latencyStage telemetry "render" ms)
      :else nil)))

(defn- tipo-de-comando [cmd]
  (cond
    (#{"pk" "pokemon" "pokedex" "dex" "pdx" "presente" "presentes" "missoes" "mochila" "loja"} cmd) "pokemon"
    (#{"pergunta" "resuma" "resumo" "resumir" "resume" "piada" "curiosidade"} cmd) "ai"
    (#{"musica" "filme" "filmes" "oscar" "genero"} cmd) "media"
    (#{"bloquear" "desbloquear" "ban"} cmd) "moderation"
    (#{"adedonha" "stop" "velha" "naval" "quiz" "bola8"} cmd) "games"
    :else "utility"))

(defn comando-valido! [message cmd]
  (when-let [^js telemetry (when-not (.-fromMe message) (ativo))]
    (let [chat (.-from message)
          user (or (.-author message)
                   (when (and (string? chat) (not (str/ends-with? chat "@g.us"))) chat))]
      (.recordValid telemetry user chat (tipo-de-comando cmd)))))
