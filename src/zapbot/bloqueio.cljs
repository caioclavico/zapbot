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
            [zapbot.admins :as admins]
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

(defn- autorizado-por-config? [serialized-id]
  (contains? config/admin-numbers serialized-id))

(defn- esperar [ms]
  (p/create (fn [resolve _] (js/setTimeout resolve ms))))

;; message.getChat() (e chat.participants) usa um serializador interno do
;; WhatsApp Web conhecido por falhar esporadicamente com um erro genérico
;; "r: r" (já documentado em zapbot.historico) - confirmado em produção
;; (docker logs) que é exatamente isso que está impedindo admins reais de
;; serem reconhecidos. Tenta de novo algumas vezes antes de desistir.
(defn- pegar-chat
  ([message] (pegar-chat message 3))
  ([message tentativas-restantes]
   (-> (.getChat message)
       (p/catch (fn [err]
                  (if (pos? tentativas-restantes)
                    (-> (esperar 400)
                        (p/then #(pegar-chat message (dec tentativas-restantes))))
                    (p/rejected err)))))))

(defn- so-usuario [serialized-id]
  (first (str/split (or serialized-id "") #"@")))

(defn- participante [chat serialized-id]
  (or (first (filter #(= (.. % -id -_serialized) serialized-id) (.-participants chat)))
      ;; fallback: às vezes só um dos dois lados normaliza pro formato
      ;; "user@lid" vs "user@c.us" (rollout do LID) - compara só a parte
      ;; antes do "@" (o número/id em si) como último recurso
      (first (filter #(= (.-user (.-id %)) (so-usuario serialized-id)) (.-participants chat)))))

;; WhatsApp às vezes reporta IDs diferentes pra mesma pessoa dependendo do
;; caminho de resolução (rollout do formato @lid vs @c.us - já vimos isso
;; quebrar a comparação com ADMIN_NUMBERS, ver nota de 2026-08-12); aqui o
;; mesmo pode acontecer entre o id da mensagem e o id salvo na lista de
;; participantes do grupo, então tenta todos os ids conhecidos da pessoa
;; antes de desistir.
(defn- admin-do-grupo? [chat ids]
  (if-let [p (some #(participante chat %) ids)]
    (boolean (or (.-isAdmin p) (.-isSuperAdmin p)))
    (do (js/console.warn "bloqueio: nenhum participante do grupo bateu com os ids" (pr-str ids)
                          "- participantes no chat:" (count (.-participants chat))
                          "- chat.isGroup:" (.-isGroup chat))
        false)))

(defn- ids-da-pessoa [message]
  (let [autor-id (or (.-author message) (.-from message))]
    (-> (p/let [contato (.getContact message)]
          (let [contato-id (.. contato -id -_serialized)]
            (distinct [autor-id contato-id])))
        (p/catch (fn [_] [autor-id])))))

(defn autorizado?
  "Confirma se o autor está autorizado como administrador do bot ou do grupo."
  [message]
  (let [autor-id (or (.-author message) (.-from message))
        cid      (chat-id message)]
    (cond
      (autorizado-por-config? autor-id)
      (p/resolved true)

      ;; sem .-author = mensagem direta (fora de grupo) - não tem "admin do
      ;; grupo" aqui; não depende de chat.isGroup, que já vimos vir
      ;; incorreto quando o modelo interno do WhatsApp Web não tem os
      ;; metadados do grupo carregados ainda
      (nil? (.-author message))
      (p/resolved false)

      :else
      (-> (p/let [chat (pegar-chat message)
                  ids  (ids-da-pessoa message)
                  ok?  (admin-do-grupo? chat ids)]
            (when ok? (run! #(admins/lembrar-admin! cid %) ids))
            ok?)
          (p/catch (fn [err]
                     (js/console.error "bloqueio: erro ao verificar admin do grupo (usando cadastro conhecido como último recurso):" err)
                     (p/let [ids (ids-da-pessoa message)
                             conhecido? (admins/admin-conhecido? cid ids)]
                       conhecido?)))))))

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
    (str "📋 *Status nesse chat:*\n"
         "Bot: " (if bot? "🔇 bloqueado" "🔊 ativo") "\n"
         "Comandos bloqueados: " (if (seq comandos)
                                    (str/join ", " (map #(str config/prefix %) comandos))
                                    "nenhum"))))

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
    (do (swap! estado update-in [cid :comandos] (fnil disj #{}) alvo)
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
                   (platform/unblock-commands! cid [alvo] op))]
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
  (p/let [ok? (autorizado? message)
          cid (chat-id message)
          arg (let [a (-> args str/trim str/lower-case)] (if (str/blank? a) "tudo" a))
          texto (cond
                  (not ok?)
                  "🚫 Você precisa ser administrador do grupo para usar esse comando."

                  (= arg "listar")
                  (formatar-lista cid)

                  (contains? protegidos arg)
                  (str "🚫 " config/prefix arg " não pode ser bloqueado.")

                  (= cmd "bloquear")
                  (bloquear! cid arg)

                  :else
                  (desbloquear! cid arg))]
    texto))
