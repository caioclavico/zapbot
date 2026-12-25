(ns zapbot.bloqueio
  "Comandos !bloquear/!desbloquear - admins do grupo (ou números em
  ADMIN_NUMBERS) podem desligar o bot inteiro num chat, bloquear
  comandos específicos (ex.: !naval), ou todos os jogos de uma vez
  (!bloquear jogos), sem precisar mexer no .env.
  Estado persistido via zapbot.armazenamento (sobrevive a reinicios/deploys)."
  (:require [promesa.core :as p]
            [clojure.string :as str]
            [clojure.set :as set]
            [zapbot.config :as config]
            [zapbot.armazenamento :as armazenamento]
            [zapbot.platform-jvm :as platform]))

;; nunca podem ser bloqueados, pra nunca travar o chat sem saída
(def ^:private protegidos #{"bloquear" "desbloquear"})

;; !bloquear jogos / !desbloquear jogos afeta todos de uma vez (inclui apelidos, ex.: stop)
(def ^:private jogos-comandos #{"bola8" "sorteio" "velha" "naval" "adedonha" "stop" "quiz" "pokemon"})

(defn- transformar-estado [dados]
  (into {}
        (map (fn [[cid info]]
               [cid {:bot? (boolean (get info "bot?"))
                     :comandos (set (get info "comandos"))}]))
        dados))

(defn- estado->persistivel [estado]
  (into {}
        (map (fn [[cid info]]
               [cid {"bot?" (boolean (:bot? info))
                     "comandos" (vec (:comandos info))}]))
        estado))

(defonce ^:private estado
  (atom (transformar-estado
         (when-not (platform/enabled?)
           (armazenamento/obter "bloqueio")))))

(when-not (platform/enabled?)
  (armazenamento/registrar! "bloqueio" estado transformar-estado))

(defn- apply-blocks-wire!
  "Atualiza atom a partir do mapa wire {chat {bot? comandos}} retornado pela bridge."
  [blocks]
  (when blocks
    (reset! estado (transformar-estado (js->clj blocks :keywordize-keys false)))))

(defn- persistir! []
  (when-not (platform/enabled?)
    (armazenamento/salvar! "bloqueio" (estado->persistivel @estado))))

(defn hidratar-datomic!
  "Staging: carrega bloqueios da bridge. Fail-closed se a bridge estiver fora."
  []
  (when (platform/enabled?)
    (platform/hydrate-blocks! estado transformar-estado)))

(defn chat-id [message]
  (if (.-fromMe message) (.-to message) (.-from message)))

(def ^:private grupo-admin (js/require "../src/js/adapters/whatsapp/odisseu-group-admin.cjs"))

(defn- status-autorizacao [message]
  (p/let [verificacao (.inspectGroupAdmin grupo-admin message
                         #js {:configured (into-array config/admin-numbers)})]
    (.-actor verificacao)))

(defn autorizado?
  "Confirma administrador do bot ou do grupo; falha de verificação não autoriza."
  [message]
  (p/let [status (status-autorizacao message)]
    (= "admin" status)))

(defn bot-bloqueado? [cid]
  (boolean (get-in @estado [cid :bot?])))

(defn comando-bloqueado? [cid comando]
  (contains? (get-in @estado [cid :comandos] #{}) comando))

(defn anuncios-bloqueados?
  "Preferência de avisos institucionais, independente do bloqueio de jogos."
  [cid]
  (or (bot-bloqueado? cid)
      (comando-bloqueado? cid "anuncio")
      (comando-bloqueado? cid "anúncio")))

(defn- normalizar-alvo [args]
  (let [alvo (-> args str/trim str/lower-case)]
    (cond
      (str/blank? alvo) "tudo"
      (contains? #{"anuncio" "anuncios" "anúncio" "anúncios"} alvo) "anuncio"
      :else alvo)))

(defn pokemon-gameplay-bloqueado?
  "Bot inteiro ou comando pokemon/jogos bloqueados nesse chat."
  [cid]
  (or (bot-bloqueado? cid)
      (comando-bloqueado? cid "pokemon")))

(defn chats-com-pokemon-bloqueado
  "Lista canônica de chat-ids com Pokémon/jogos/bot bloqueados (scheduler/outbox)."
  []
  (->> @estado
       (filter (fn [[cid _]] (pokemon-gameplay-bloqueado? cid)))
       (map (fn [[cid _]] (str cid)))
       vec))

(defonce ^:private gameplay-block-hooks (atom {:suspend nil :resume nil}))

(defn registrar-gameplay-hooks!
  "Evita require circular com pokemon-http."
  [{:keys [suspend resume]}]
  (reset! gameplay-block-hooks {:suspend suspend :resume resume}))

(defn- maybe-suspend-gameplay! [cid alvo]
  (when (or (= alvo "tudo") (= alvo "jogos") (= alvo "pokemon"))
    (when-let [f (:suspend @gameplay-block-hooks)]
      (try (f (str cid))
           (catch :default e
             (js/console.warn "bloqueio: suspend hook" e))))))

(defn- maybe-resume-gameplay! [cid alvo]
  (when (or (= alvo "tudo") (= alvo "jogos") (= alvo "pokemon"))
    (when-let [f (:resume @gameplay-block-hooks)]
      (try (f (str cid))
           (catch :default e
             (js/console.warn "bloqueio: resume hook" e))))))

(defn- formatar-lista [cid]
  (let [{:keys [bot? comandos]} (get @estado cid)]
    (let [comandos (disj (or comandos #{}) "anuncio" "anúncio")]
      (str "📋 *Status nesse chat:*\n"
         "Bot: " (if bot? "🔇 bloqueado" "🔊 ativo") "\n"
         "Anúncios do Odisseu: " (if (anuncios-bloqueados? cid) "🔇 bloqueados" "🔊 ativos") "\n"
         "Comandos bloqueados: " (if (seq comandos)
                                    (str/join ", " (map #(str config/prefix %) comandos))
                                    "nenhum")))))

(defn- bloquear-cassandra! [cid alvo]
  (cond
    (= alvo "tudo")
    (do (swap! estado assoc-in [cid :bot?] true)
        (persistir!)
        (str "🔇 Bot bloqueado nesse chat. Use " config/prefix "desbloquear para reativar."))

    (= alvo "jogos")
    (do (swap! estado update-in [cid :comandos] (fnil into #{}) jogos-comandos)
        (persistir!)
        "🔇 Todos os jogos foram bloqueados nesse chat.")

    :else
    (do (swap! estado update-in [cid :comandos] (fnil conj #{}) alvo)
        (persistir!)
        (str "🔇 " config/prefix alvo " bloqueado nesse chat."))))

(defn- desbloquear-cassandra! [cid alvo]
  (cond
    (= alvo "tudo")
    (do (swap! estado assoc-in [cid :bot?] false)
        (persistir!)
        "🔊 Bot reativado nesse chat.")

    (= alvo "jogos")
    (do (swap! estado update-in [cid :comandos] (fnil set/difference #{}) jogos-comandos)
        (persistir!)
        "🔊 Todos os jogos foram liberados nesse chat.")

    :else
    (do (swap! estado update-in [cid :comandos] (fnil disj #{}) alvo (if (= alvo "anuncio") "anúncio" alvo))
        (persistir!)
        (str "🔊 " config/prefix alvo " liberado nesse chat."))))

(defn- bloquear-datomic! [cid alvo]
  (let [op (platform/op-id (str "block:" cid ":" alvo))]
    (p/let [data (cond
                   (= alvo "tudo")
                   (platform/set-bot! cid true op)

                   (= alvo "jogos")
                   (platform/block-commands! cid (vec jogos-comandos) op)

                   :else
                   (platform/block-commands! cid [alvo] op))]
      (apply-blocks-wire! (.-blocks data))
      (cond
        (= alvo "tudo")
        (str "🔇 Bot bloqueado nesse chat. Use " config/prefix "desbloquear para reativar.")
        (= alvo "jogos")
        "🔇 Todos os jogos foram bloqueados nesse chat."
        :else
        (str "🔇 " config/prefix alvo " bloqueado nesse chat.")))))

(defn- desbloquear-datomic! [cid alvo]
  (let [op (platform/op-id (str "unblock:" cid ":" alvo))]
    (p/let [data (cond
                   (= alvo "tudo")
                   (platform/set-bot! cid false op)

                   (= alvo "jogos")
                   (platform/unblock-commands! cid (vec jogos-comandos) op)

                   :else
                   (platform/unblock-commands! cid (if (= alvo "anuncio") ["anuncio" "anúncio"] [alvo]) op))]
      (apply-blocks-wire! (.-blocks data))
      (cond
        (= alvo "tudo") "🔊 Bot reativado nesse chat."
        (= alvo "jogos") "🔊 Todos os jogos foram liberados nesse chat."
        :else (str "🔊 " config/prefix alvo " liberado nesse chat.")))))

(defn- bloquear! [cid alvo]
  (-> (if (platform/enabled?)
        (bloquear-datomic! cid alvo)
        (p/resolved (bloquear-cassandra! cid alvo)))
      (p/then (fn [msg]
                (maybe-suspend-gameplay! cid alvo)
                msg))))

(defn- desbloquear! [cid alvo]
  (-> (if (platform/enabled?)
        (desbloquear-datomic! cid alvo)
        (p/resolved (desbloquear-cassandra! cid alvo)))
      (p/then (fn [msg]
                (maybe-resume-gameplay! cid alvo)
                msg))))

(defn processar-comando
  "cmd é \"bloquear\" ou \"desbloquear\"; args é o resto do texto (vazio ou
  \"tudo\" = bot inteiro, \"jogos\" = todos os jogos de uma vez, \"listar\" =
  mostra o status, ou o nome de um comando)."
  [message cmd args]
  (p/let [status (status-autorizacao message)
          cid (chat-id message)
          arg (normalizar-alvo args)
          texto (cond
                  (= "unavailable" status)
                  "⚠️ Não consegui confirmar se você é admin neste grupo. Nenhum bloqueio foi alterado. Tente de novo em instantes."

                  (not= "admin" status)
                  "🚫 Você precisa ser administrador do grupo para usar esse comando."

                  (and (= arg "anuncio") (not (.groupId grupo-admin cid)))
                  "⚠️ A preferência de anúncios só pode ser alterada no próprio grupo."

                  (= arg "anuncio")
                  (p/let [_ (if (= cmd "bloquear") (bloquear! cid arg) (desbloquear! cid arg))]
                    (cond
                      (= cmd "bloquear")
                      "🔇 Anúncios do Odisseu bloqueados neste grupo. Os comandos, lembretes solicitados e avisos do jogo continuam funcionando."
                      (bot-bloqueado? cid)
                      "🔊 Preferência de anúncios reativada. O grupo voltará a receber avisos quando o bot for reativado."
                      :else
                      "🔊 Este grupo voltou a receber anúncios do Odisseu."))

                  (= arg "listar")
                  (formatar-lista cid)

                  (contains? protegidos arg)
                  (str "🚫 " config/prefix arg " não pode ser bloqueado.")

                  (= cmd "bloquear")
                  (bloquear! cid arg)

                  :else
                  (desbloquear! cid arg))]
    texto))
