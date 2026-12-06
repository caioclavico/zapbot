(ns zapbot.retrospectiva
  (:require [clojure.string :as str]
            [promesa.core :as p]
            [zapbot.bloqueio :as bloqueio]
            [zapbot.config :as config]
            ["node:fs/promises" :as fs]
            ["node:path" :as path]))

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
  [{:keys [schema ano grupo pessoas coberturaGrupo coberturaExportacao]} autor]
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
           "\n\n✨ *Sua participação*"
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
             "\nNão tenho um vínculo verificado com mensagens suas na exportação.")
           "\n📅 Registros do grupo no ano: " (data-br (:inicio coberturaGrupo))
           " a " (data-br (:fim coberturaGrupo)) "."))))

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
        ano (selecionar-ano args (ano-atual (js/Date.) config/retrospectiva-timezone))]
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
                        (formatar cartao (.-author message))
                        "Não consegui carregar a retrospectiva agora."))))
          (p/catch (fn [erro]
                     (if (= "ENOENT" (.-code erro))
                       (str "Este grupo ainda não tem uma retrospectiva importada para " ano ".")
                       "Não consegui carregar a retrospectiva agora.")))))))
