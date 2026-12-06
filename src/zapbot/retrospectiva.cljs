(ns zapbot.retrospectiva
  (:require [clojure.string :as str]
            [promesa.core :as p]
            [zapbot.bloqueio :as bloqueio]
            [zapbot.config :as config]
            ["node:fs/promises" :as fs]
            ["node:path" :as path]))

(def ^:private ^js live-lib (js/require "../scripts/lib/odisseu-retrospective-live.cjs"))
(defonce ^:private live (atom nil))

(defn iniciar! []
  (when-not @live
    (let [env (.-env js/process)]
      (try
        (reset! live (.createCollector live-lib
                         #js {:group (aget env "RETROSPECTIVA_LIVE_GROUP")
                              :key (aget env "ODISSEU_TELEMETRY_HMAC_KEY")
                              :directory config/retrospectiva-diretorio
                              :timezone config/retrospectiva-timezone
                              :warn (fn [code] (js/console.warn "[retrospectiva]" code))}))
        (catch :default _
          (js/console.warn "[retrospectiva] configuração automática inválida")))))
  (when-let [^js collector @live] (.-initialized collector)))

(defn observar! [message]
  (when-let [^js collector @live]
    (try
      (.observe collector message config/prefix)
      (catch :default _
        (js/console.warn "[retrospectiva] evento não contabilizado")))))

(defn parar! []
  (when-let [^js collector @live]
    (reset! live nil)
    (.catch (.close collector)
            (fn [_] (js/console.warn "[retrospectiva] não foi possível salvar a última contagem")))))

(defn- automatico [grupo autor ano]
  (when-let [^js collector @live]
    (some-> (.summary collector grupo autor ano) (js->clj :keywordize-keys true))))

(def ^:private meses
  ["janeiro" "fevereiro" "março" "abril" "maio" "junho"
   "julho" "agosto" "setembro" "outubro" "novembro" "dezembro"])

(defn- dia [d]
  (let [[_ mes n] (str/split d #"-")]
    (str (js/parseInt n 10) " de " (nth meses (dec (js/parseInt mes 10))))))

(defn- data-br [d]
  (str/join "/" (reverse (str/split d #"-"))))

(defn- numero [n]
  (.replace (str n) (js/RegExp. "\\B(?=(\\d{3})+(?!\\d))" "g") "."))

(defn formatar
  "Renderiza somente os agregados do grupo e do ID exato de quem pediu."
  [{:keys [schema ano grupo pessoas coberturaGrupo coberturaExportacao]} autor & [tem-automatico?]]
  (if (not= 2 schema)
    "Esta retrospectiva precisa ser reimportada no formato atual."
    (let [{:keys [mensagens diaPico mensagensPico comandos mensagensBot]} grupo
          pessoal (when (and (string? autor) (re-matches #"[0-9]+@(?:c\.us|lid)" autor))
                    (get pessoas autor))]
      (str "🎉 *RETROSPECTIVA " ano "*"
           "\n\n👥 *O ano do grupo*"
           "\n💬 " (numero mensagens) " mensagens enviadas"
           "\n🔥 Dia mais movimentado: " (dia diaPico) ", com " (numero mensagensPico) " mensagens"
           "\n🤖 " (numero comandos) " comandos enviados"
           (when (some? mensagensBot) (str "\n🤖 " (numero mensagensBot) " mensagens do Odisseu"))
           (when (or pessoal (not tem-automatico?)) "\n\n✨ *Sua participação na exportação*")
           (if pessoal
             (let [{:keys [entrada primeiroRegistro mensagens dias comandos mensagensDiaPicoGrupo]} pessoal]
               (str "\n" (if entrada
                           (str "Desde sua entrada em " (data-br entrada) ":")
                           (str "Desde seu primeiro registro em " (data-br primeiroRegistro) ":"))
                    "\n💬 Você mandou " (numero mensagens) " mensagens"
                    "\n📅 Participou em " (numero dias) " dias diferentes"
                    "\n🎮 Enviou " (numero comandos) " comandos"
                    "\n\nNo dia mais movimentado do grupo, "
                    (if (pos? mensagensDiaPicoGrupo)
                      (str "você mandou " (numero mensagensDiaPicoGrupo) " mensagens. 🔥")
                      "não há mensagens suas nos registros.")
                    "\n\n📅 Histórico disponível: " (data-br (:inicio coberturaExportacao))
                    " a " (data-br (:fim coberturaExportacao)) "."))
             (when-not tem-automatico? "\nNão tenho um vínculo verificado com mensagens suas na exportação."))
           "\n📅 Registros do grupo no ano: " (data-br (:inicio coberturaGrupo))
           " a " (data-br (:fim coberturaGrupo)) "."))))

(defn formatar-automatico [ano {:keys [inicio grupo pessoa incompleto]}]
  (let [quantidade (fn [{:keys [mensagens comandos]}]
                     (str (numero mensagens) " mensagens · "
                          (numero comandos) " comandos enviados"))]
    (str "📊 *Contagem automática de " ano "*"
         "\nRegistros desde " (data-br inicio) ". Não somados à exportação."
         "\n👥 Grupo: " (quantidade grupo)
         "\n✨ Você: "
         (if pessoa
           (str (quantidade pessoa) " · " (numero (:dias pessoa)) " dias ativos")
           "ainda sem participação registrada nessa contagem.")
         (when incompleto "\nA contagem automática é parcial."))))

(defn consolidar
  "Não soma fontes antigas ou sobrepostas sem um corte verificável."
  [{:keys [grupo pessoas coberturaGrupo]} autor
   {:keys [inicioEventoEpochMs timezone incompleto] live-grupo :grupo live-pessoa :pessoa}]
  (let [corte (:fimEventoEpochMs coberturaGrupo)
        historico (:mensagensPorDia grupo)
        automatico (:mensagensPorDia live-grupo)]
    (when (and (number? corte) (number? inicioEventoEpochMs)
               (< corte inicioEventoEpochMs)
               (= timezone (:timezone coberturaGrupo))
               (map? historico) (map? automatico)
               (= (:mensagens grupo) (reduce + 0 (vals historico)))
               (= (:mensagens live-grupo) (reduce + 0 (vals automatico))))
      (let [dias (merge-with + historico automatico)
            pico (first (sort-by (fn [[d n]] [(- n) (name d)]) dias))
            anterior (get pessoas autor)
            pessoa (when (and anterior (sequential? (:diasRegistrados anterior)))
                     {:mensagens (+ (:mensagens anterior) (or (:mensagens live-pessoa) 0))
                      :comandos (+ (:comandos anterior) (or (:comandos live-pessoa) 0))
                      :dias (count (set (concat (:diasRegistrados anterior)
                                                (:diasRegistrados live-pessoa))))})]
        {:mensagens (+ (:mensagens grupo) (:mensagens live-grupo))
         :comandos (+ (:comandos grupo) (:comandos live-grupo))
         :diaPico (some-> pico first name) :mensagensPico (second pico)
         :pessoa pessoa :incompleto incompleto}))))

(defn- formatar-consolidado [{:keys [mensagens comandos diaPico mensagensPico pessoa incompleto]}]
  (str "🧮 *Total dos registros: exportação + contagem automática*"
       "\n👥 " (numero mensagens) " mensagens · " (numero comandos) " comandos enviados."
       (when diaPico
         (str "\n🔥 Pico combinado: " (dia diaPico) ", com " (numero mensagensPico) " mensagens."))
       (when pessoa
         (str "\n✨ Seu total confirmado: " (numero (:mensagens pessoa)) " mensagens · "
              (numero (:comandos pessoa)) " comandos · " (numero (:dias pessoa)) " dias ativos."))
       "\nPeríodos sem registro não entram na soma."
       (when incompleto "\nA contagem automática é parcial.")))

(defn ano-atual [agora timezone]
  (try
    (.format (js/Intl.DateTimeFormat. "en-US" #js {:year "numeric" :timeZone timezone}) agora)
    (catch :default _ (str (.getUTCFullYear agora)))))

(defn selecionar-ano [args ano-padrao]
  (case (count args)
    0 ano-padrao
    1 (when (re-matches #"[2-9][0-9]{3}" (or (first args) "")) (first args))
    nil))

(defn executar [^js message args]
  (let [grupo (bloqueio/chat-id message)
        ano (selecionar-ano args (ano-atual (js/Date.) config/retrospectiva-timezone))
        autor (.-author message)
        live-data (when ano (automatico grupo autor ano))
        novo (when live-data (formatar-automatico ano live-data))]
    (cond
      (nil? ano) (p/resolved (str "Use " config/prefix "retrospectiva ou " config/prefix "retrospectiva 2025."))
      (not (and (string? grupo) (re-matches #"[0-9]+(?:-[0-9]+)?@g\.us" grupo)))
      (p/resolved "A retrospectiva está disponível dentro do grupo.")
      :else
      (-> (fs/readFile (path/join config/retrospectiva-diretorio (str grupo "-" ano ".json")) "utf8")
          (p/then (fn [texto]
                    (let [r (js->clj (js/JSON.parse texto) :keywordize-keys true)
                          ;; JSON keys may contain @; never derive identity from the display name.
                          cartao (update r :pessoas (fn [xs] (into {} (map (fn [[id v]] [(name id) v])) xs)))]
                      (if (= ano (str (:ano cartao)))
                        (let [total (when live-data (consolidar cartao autor live-data))]
                          (str (formatar cartao autor (some? novo))
                               (when novo (str "\n\n" novo))
                               (when total (str "\n\n" (formatar-consolidado total)))))
                        "Não consegui carregar a retrospectiva agora."))))
          (p/catch (fn [erro]
                     (if (= "ENOENT" (.-code erro))
                       (or novo (str "Este grupo ainda não tem uma retrospectiva importada para " ano "."))
                       "Não consegui carregar a retrospectiva agora.")))))))
