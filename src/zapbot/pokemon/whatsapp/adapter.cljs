(ns zapbot.pokemon.whatsapp.adapter
  "Adaptador HTTP do Pokémon: contexto WhatsApp, entrega e efeitos genéricos.
  A JVM decide e persiste o jogo; o Node adapta o transporte, a apresentação e a mídia."
  (:require [promesa.core :as p]
            [clojure.string :as str]
            ["whatsapp-web.js" :as wwjs]
            [zapbot.config :as config]
            [zapbot.armazenamento :as armazenamento]
            [zapbot.desempenho :as desempenho]
            [zapbot.rank :as rank]
            [zapbot.historico :as historico]
            [zapbot.bloqueio :as bloqueio]))

(def ^:private transport (js/require "../scripts/lib/pokemon-http-client.cjs"))
(def ^:private jvm-transport (js/require "../scripts/lib/pokemon-jvm-client.cjs"))
(def ^:private jvm-present (js/require "../scripts/lib/pokemon-jvm-present.cjs"))
(def ^:private raid-pending (js/require "../scripts/lib/pokemon-raid-pending-capture.cjs"))
(def ^:private jvm-event-card (js/require "../scripts/lib/pokemon-event-command.cjs"))
(def ^:private jvm-media (js/require "../scripts/lib/pokemon-jvm-media.cjs"))
(def ^:private gym-cards (js/require "../scripts/lib/pokemon-kanto-gym-cards.cjs"))
(def ^:private profile-cards (js/require "../scripts/lib/pokemon-profile-cards.cjs"))
(def ^:private ^js node-maintenance (js/require "../scripts/lib/a6-maintenance.cjs"))
(def ^:private item-eligibility (js/require "../scripts/lib/pokemon-item-eligibility.cjs"))
(def ^:private trainer-characters (js/require "../scripts/lib/pokemon-trainer-characters.cjs"))
(def ^:private trainer-character-card (js/require "../scripts/lib/pokemon-trainer-character-card.cjs"))
(def ^:private pokeapi (js/require "../scripts/lib/pokemon-pokeapi.cjs"))
(def ^:private pokedex-species (js/require "../scripts/lib/pokemon-pokedex-species.cjs"))
(def ^:private pokedex-pilot (js/require "../scripts/lib/pokedex-species-pilot.cjs"))
(def ^:private MessageMedia (.-MessageMedia wwjs))
(def ^:private versao-bot (.-version (js/require "../package.json")))
(def ^:private chave-entregas "pokemon-http-deliveries")
(defonce ^:private entregas (atom (or (armazenamento/obter chave-entregas) {})))
(armazenamento/registrar! chave-entregas entregas)
(defonce ^:private cliente-http (atom nil))
(defonce ^:private cliente-jvm (atom nil))
(defonce ^:private cliente-whatsapp (atom nil))
(defonce ^:private relogio-eventos (atom nil))
(defonce ^:private consultando-eventos? (atom false))
(defonce ^:private filas (atom {}))
(def ^:private staging-ingress-lib (js/require "../scripts/lib/events/dispatch/staging-ingress.cjs"))
(defonce ^:private staging-ingress (delay (.createStagingIngress staging-ingress-lib)))
;; Remoção de golpe com janela de cancelamento (espelha master; estado só no Node).
(defonce ^:private remocoes-pendentes (atom {}))
(def ^:private segundos-remover-golpe 30)
;; MT: confirmação explícita — estado durável (sobrevive a restart do Node).
(def ^:private chave-mts-pendentes "pokemon-mt-pendentes")
(defonce ^:private mts-pendentes (atom (or (armazenamento/obter chave-mts-pendentes) {})))
(armazenamento/registrar! chave-mts-pendentes mts-pendentes)
(def ^:private segundos-mt-pendente 600)
(declare erro-contrato)

(defn- qty-item-inventario
  "Quantidade de um item no DTO de inventário JVM (camelCase)."
  [inv item-id]
  (let [itens (vec (or (some-> inv .-itens) (some-> inv .-items) #js []))
        id (str item-id)]
    (long (or (some (fn [it]
                      (when (= id (str (or (.-itemId it) (aget it "item-id") "")))
                        (or (.-qty it) (aget it "qty") 0)))
                    itens)
              0))))

(defn- mt-chave [chat-id player-id]
  (str chat-id "|" player-id))

(defn- limpar-mt-pendente!
  [chave]
  (let [k (if (vector? chave) (apply mt-chave chave) (str chave))]
    (swap! mts-pendentes dissoc k)
    (armazenamento/salvar! chave-mts-pendentes @mts-pendentes)))

(defn- gravar-mt-pendente!
  [chave pend]
  (let [k (if (vector? chave) (apply mt-chave chave) (str chave))
        limpo (dissoc pend :timer)]
    (swap! mts-pendentes assoc k limpo)
    (armazenamento/salvar! chave-mts-pendentes @mts-pendentes)
    limpo))

(defn- ler-mt-pendente
  [chave]
  (let [k (if (vector? chave) (apply mt-chave chave) (str chave))
        pend (get @mts-pendentes k)]
    (when pend
      (let [exp (long (or (:expires-at pend) 0))
            agora (.now js/Date)]
        (if (and (pos? exp) (> agora exp))
          (do (limpar-mt-pendente! k) nil)
          pend)))))

(defn- golpe-para-jvm
  "Normaliza golpe do catálogo/JS para o payload learn-move (kebab-case)."
  [g]
  (let [m (cond
            (nil? g) {}
            (map? g) g
            :else (js->clj g :keywordize-keys true))]
    (cond-> {:slug (str (or (:slug m) ""))
             :nome-exibicao (str (or (:nome-exibicao m) (:nomeExibicao m)
                                     (:nome m) (:slug m) ""))
             :tipo (str (or (:tipo m) "normal"))
             :poder (long (or (:poder m) 0))
             :classe (str (or (:classe m) "fisico"))}
      (true? (or (:autodesmaio m) (:autodesmaio? m))) (assoc :autodesmaio true)
      (some? (:recuo m)) (assoc :recuo (:recuo m))
      (some? (:dreno m)) (assoc :dreno (:dreno m)))))

(defn- mt-data-do-recibo
  "Monta DTO de presenter a partir do summary do recibo (recuperação)."
  [receipt]
  (let [s (or (.-summary receipt) (aget receipt "summary") #js {})
        s (cond
            (string? s) (try (js/JSON.parse s) (catch :default _ #js {}))
            (map? s) (clj->js s)
            :else (or s #js {}))
        registro (or (.-registro s) (aget s "registro") (.-pokemon s)
                     (.-pokemon receipt))
        ant (or (.-golpeAnterior s) (aget s "golpe-anterior")
                (aget s "golpeAnterior") (.-golpeAnterior receipt))
        novo (or (.-golpeNovo s) (aget s "golpe-novo")
                 (aget s "golpeNovo") (.-golpeNovo receipt))]
    #js {:operationId (or (.-operationId receipt) (.-operation-id receipt))
         :duplicate true
         :reconciled true
         :pokemon registro
         :golpeAnterior ant
         :golpeNovo novo
         :itemQtyAfter (or (.-itemQtyAfter s) (aget s "item-qty-after")
                           (aget s "itemQtyAfter") 0)
         :consumeItemId (or (.-consumeItemId s) (aget s "consume-item-id")
                            (aget s "consumeItemId") "mt")
         :idPokemon (or (.-idPokemon s) (aget s "id-pokemon")
                        (aget s "idPokemon"))}))

(defn- normalizar-resultado-mt
  "Se mutateOnce reconciliou só o recibo, promove summary → DTO do presenter."
  [data]
  (if (and data
           (or (true? (.-reconciled data)) (true? (.-duplicate data)))
           (nil? (.-golpeAnterior data))
           (nil? (.-golpeNovo data))
           (some? (or (.-summary data) (aget data "summary"))))
    (mt-data-do-recibo data)
    data))

(defn- parse-indice-1based
  "Converte texto 1-based em índice 0-based, ou nil se inválido."
  [texto total]
  (when (and (pos? (long total)) (re-matches #"[1-9][0-9]*" (str texto)))
    (let [n (js/parseInt (str texto) 10)]
      (when (and (<= 1 n) (<= n total)) (dec n)))))

(defn- mensagem-pedras
  [prefix slug]
  (str "❓ Use " prefix " evoluir <número> <pedra>."
       "\nPedras compatíveis: "
       (or (not-empty
            (str/join ", "
                      (js->clj (.pedrasCompativeis pokeapi (or slug "")))))
           "nenhuma nesta versão")
       "\nGanhe pedras nos ginásios."
       (when (= slug "sinistea")
         (str "\nSinistea: " prefix " evoluir <número> especial."))))

(defn- concluir-evolucao!
  "POST /v1/pokemon/evolve. O item só entra no corpo depois da validação do chamador."
  [jvm ctx pedido chat-id player-id prefix idx item-id destino poke]
  (p/let [evoluido (.fetchPokemonByName pokeapi destino)
          nivel (or (.-nivel poke) 1)
          escalado (.escalarNivel pokeapi evoluido nivel)
          dados (.dadosEvolucao pokeapi escalado)
          ativo (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
          op-id (.stableOperationId jvm-transport
                                    (:requestId pedido)
                                    (str "evolve:" idx ":" item-id))
          data (desempenho/medir! ctx "pokemon_jvm_evolve"
                 #(.evolvePokemon jvm
                    (clj->js {:chatId chat-id
                              :playerId player-id
                              :saveId (.-activeSaveId ativo)
                              :fenceGeneration (.-fenceGeneration ativo)
                              :operationId op-id
                              :collectionIndex idx
                              :itemId item-id
                              :dados dados})))]
    (envelope-jvm pedido (.formatEvolve jvm-present data prefix))))

(defn- evoluir-sinistea!
  "Catalisador só para Sinistea → Polteageist. Falha não chama a JVM."
  [jvm ctx pedido chat-id player-id prefix idx poke slug destino-txt]
  (p/let [cadeia (when (= slug "sinistea")
                   (.cadeiaEvolucaoSinistea pokeapi slug))
          inv (when (= slug "sinistea")
                (desempenho/medir! ctx "pokemon_jvm_inventory"
                  #(.getInventory jvm #js {:chatId chat-id :playerId player-id})))
          plano (.planejarEvolucaoSinistea pokeapi
                  #js {:species slug
                       :chain cadeia
                       :destino destino-txt
                       :inventario inv})]
    (cond
      (and (.-ok plano) (.-consumir plano) (= (.-itemId plano) "catalisador-evolutivo"))
      (concluir-evolucao! jvm ctx pedido chat-id player-id prefix
                          idx (.-itemId plano) (.-destino plano) poke)

      (= (.-motivo plano) "sem-item")
      (envelope-jvm pedido
                    (str "🧬 Você precisa de um Catalisador Evolutivo para evoluir Sinistea."
                         "\nO item não foi consumido."))

      (= (.-motivo plano) "destino")
      (envelope-jvm pedido
                    (str "❓ Sinistea evolui para Polteageist com "
                         prefix " evoluir <número> especial."
                         "\nO item não foi consumido."))

      (= slug "sinistea")
      (envelope-jvm pedido
                    (str "❓ Não confirmei a evolução especial do Sinistea."
                         "\nO item não foi consumido."))

      :else
      (envelope-jvm pedido
                    (str "❓ Esse Pokémon não evolui com Catalisador Evolutivo."
                         "\n" (mensagem-pedras prefix slug))))))

(defn- configurado? []
  (and (not (str/blank? config/pokemon-service-url))
       (not (str/blank? config/pokemon-service-token))))

(defn- jvm-configurado? []
  (and config/pokemon-jvm-enabled?
       (not (str/blank? config/pokemon-jvm-url))
       (not (str/blank? config/pokemon-jvm-token))))

(defn- cliente! []
  (or @cliente-http
      (let [cliente (.createClient transport
                       #js {:baseUrl config/pokemon-service-url
                            :token config/pokemon-service-token
                            :connectTimeoutMs config/pokemon-connect-timeout-ms
                            :timeoutMs config/pokemon-timeout-ms
                            :maxMediaBytes config/pokemon-max-media-bytes})]
        (reset! cliente-http cliente)
        cliente)))

(defn- cliente-jvm! []
  (or @cliente-jvm
      (let [cliente (.createClient jvm-transport
                       #js {:baseUrl config/pokemon-jvm-url
                            :token config/pokemon-jvm-token
                            :connectTimeoutMs config/pokemon-jvm-connect-timeout-ms
                            :timeoutMs config/pokemon-jvm-timeout-ms
                            :allowDockerJvmHost config/pokemon-jvm-allow-docker-host?})]
        (reset! cliente-jvm cliente)
        cliente)))

(defn- tokens-args [argumentos]
  (vec (remove str/blank? (str/split (str/trim (str/lower-case (or argumentos ""))) #"\s+"))))

(defn- tokens-para-jvm
  "Top-level !loja/!mochila entram como comando; !pk * já traz o subcomando nos args."
  [comando argumentos]
  (let [args (tokens-args argumentos)
        cmd (str/lower-case (str comando))]
    (if (contains? #{"loja" "mochila" "presente" "presentes" "missoes" "missões"} cmd)
      (into [cmd] args)
      args)))

(defn- envelope-texto [texto]
  (js->clj (.envelope jvm-present nil texto) :keywordize-keys true))

(defn- chat-id [message]
  (if (.-fromMe message) (.-to message) (.-from message)))

(defn- serializar-id [id]
  ;; WhatsApp atual serializa MsgKey em $1; builds anteriores usam _serialized.
  ;; Preservar o ID canônico recebido mantém dedupe e identidade entre versões.
  (let [valor (if (string? id) id
                (when id (or (.-_serialized id) (aget id "$1"))))]
    (when (and (string? valor) (not (str/blank? valor))) valor)))

(defn- com-limite [executar ms fallback]
  (p/create
   (fn [resolve _]
     (let [timer (js/setTimeout #(resolve fallback) ms)]
       (try
         (.then (js/Promise.resolve (executar))
                (fn [valor] (js/clearTimeout timer) (resolve valor))
                (fn [_] (js/clearTimeout timer) (resolve fallback)))
         (catch :default _ (js/clearTimeout timer) (resolve fallback)))))))

(defn- contexto-pedido [message comando argumentos]
  (let [ctx (desempenho/contexto-de message)
        request-id (serializar-id (.-id message))
        _ (when (str/blank? request-id)
            (throw (erro-contrato "Mensagem sem identificador estável; comando não encaminhado.")))
        [subcomando acao] (str/split (str/trim (str/lower-case argumentos)) #"\s+")
        pokemon? (contains? #{"pk" "pokemon"} comando)
        raid-capture? (and pokemon? (contains? #{"raid" "raide" "raids"} subcomando)
                           (contains? #{"capturar" "fruta" "frambo" "fruta-dourada" "liberar" "soltar"}
                                      (.resolveRaidSubcommand jvm-present (or acao ""))))
        raid-quote? (and raid-capture? (true? (.-hasQuotedMsg message)))
        bug? (and pokemon? (= "bug" subcomando) (nil? acao))
        consulta-bug? (and pokemon? (or (= "bugs" subcomando)
                                        (and (= "bug" subcomando) (contains? #{"ver" "resolver" "res"} acao))))
        anterior (when bug? (some-> (historico/mensagem-anterior message) (assoc :origem "anterior")))
        ;; Doações continuam aceitando o autor citado; negociação usa somente
        ;; menções reais, para que uma resposta citada nunca autorize uma troca.
        cita? (and pokemon? (or bug? (contains? #{"doar" "doa"} subcomando))
                   (.-hasQuotedMsg message) (fn? (.-getQuotedMessage message)))
        mencionados (vec (keep serializar-id (array-seq (or (.-mentionedIds message) #js []))))]
    (p/let [contato (desempenho/medir! ctx "pokemon_contexto_whatsapp"
                     #(com-limite (fn [] (if (fn? (.-getContact message)) (.getContact message) nil))
                                  2000 nil))
            citada (when (and cita? (or bug? (empty? mencionados)))
                     (desempenho/medir! ctx "pokemon_citacao_whatsapp"
                       #(com-limite (fn [] (.getQuotedMessage message)) 2000 nil)))
            raid-citada (when (and raid-quote? (fn? (.-getQuotedMessage message)))
                          (desempenho/medir! ctx "pokemon_raid_citacao_whatsapp"
                            #(com-limite (fn [] (.getQuotedMessage message)) 2000 nil)))
            raid-refs (when (and raid-citada (true? (.-fromMe raid-citada))
                                 (serializar-id (.-id raid-citada))
                                 (= (chat-id message) (chat-id raid-citada)))
                        (some-> (.resolvePanel raid-pending (chat-id message)
                                              (or (.-author message) (.-from message))
                                              (serializar-id (.-id raid-citada)))
                                (js->clj :keywordize-keys true)))
            admin? (when consulta-bug?
                     (desempenho/medir! ctx "pokemon_admin_whatsapp"
                       #(bloqueio/autorizado? message)))]
      {:requestId request-id
       :chatId (chat-id message)
       :playerId (or (.-author message) (.-from message))
       :playerName (or (some-> contato .-pushname) (some-> contato .-name)
                       (some-> contato .-number) "Alguém")
       :command (str comando (when-not (str/blank? argumentos) (str " " argumentos)))
       :context {:mentionedIds mencionados
                 :raidCaptureQuote (when raid-quote? (assoc raid-refs :present true))
                 :quotedPlayerId (when citada (or (.-author citada) (.-from citada)))
                 :isAdmin (true? admin?)
                 :botVersion versao-bot
                 :bugTarget (when bug?
                              (if citada
                                {:author (or (.-author citada) (.-from citada) "desconhecido")
                                 :text (or (.-body citada) (.-caption citada) "")
                                 :timestamp (when (number? (.-timestamp citada)) (* 1000 (.-timestamp citada)))
                                 :source "citada"}
                                anterior))}})))

(defn- enfileirar! [cid acao ctx]
  ;; A fila conserva a ordem de entrega do chat, inclusive notificações.
  (let [anterior (get @filas cid (p/resolved nil))
        atual (-> (desempenho/medir! ctx "pokemon_fila_http" #(identity anterior))
                  (p/catch (fn [_] nil))
                  (p/then (fn [_] (acao))))]
    (swap! filas assoc cid atual)
    (p/finally atual #(when (identical? atual (get @filas cid)) (swap! filas dissoc cid)))))

(defn- enfileirar-comando! [message comando argumentos acao ctx]
  (let [cid (chat-id message)]
    (if (and config/pokemon-fair-ingress-staging?
             (.eligible staging-ingress-lib
                        #js {:enabled true
                             :staging (= "staging" config/app-env)
                             :strictUsers config/staging-strict-user-allowlist?
                             :jvm (jvm-configurado?)
                             :command comando :args argumentos
                             :chatId cid :playerId (.-author message)
                             :fromMe (.-fromMe message) :requestId (serializar-id (.-id message))}))
      (let [ingress @staging-ingress
            anterior (get @filas cid (p/resolved nil))
            resultado (.submit ingress
                               #js {:chatId cid :playerId (.-author message)
                                    :submittedAt (.arrivalAt staging-ingress-lib message)
                                    :previous #(desempenho/medir! ctx "pokemon_fila_http" (fn [] anterior))
                                    :run acao})]
        (if (.-accepted resultado)
          (let [atual (.-completion resultado)]
            ;; The same FIFO tail is used by every legacy command and outbox
            ;; event. No second queue owns ordering; reserve synchronously.
            (swap! filas assoc cid atual)
            (p/finally atual #(when (identical? atual (get @filas cid)) (swap! filas dissoc cid))))
          (.notifyBusy ingress cid
                       #(enfileirar! cid
                                      (fn [] (.reply message "⏳ Fila de consultas Pokémon cheia ou tempo de admissão excedido. Comandos de consulta recusados não foram executados; tente novamente mais tarde."))
                                      ctx))))
      (enfileirar! cid acao ctx))))

(defn- erro-contrato [texto]
  (doto (js/Error. texto) (aset "code" "INVALID_RESPONSE")))

(defn- validar-resposta! [resposta]
  (when-not (and (map? resposta) (vector? (:messages resposta))
                 (vector? (:effects resposta)))
    (throw (erro-contrato "Envelope Pokémon inválido.")))
  (doseq [mensagem (:messages resposta)]
    (when-not (and (contains? #{"text" "image" "document"} (:type mensagem))
                   (or (nil? (:text mensagem)) (string? (:text mensagem)))
                   (or (nil? (:mentions mensagem))
                       (and (vector? (:mentions mensagem)) (every? string? (:mentions mensagem))))
                   (or (= "text" (:type mensagem))
                       (and (string? (:mimeType mensagem))
                            (string? (:filename mensagem))
                            (or (string? (:mediaId mensagem))
                                (string? (:base64 mensagem))))))
      (throw (erro-contrato "Mensagem Pokémon inválida."))))
  resposta)

(defn- aplicar-efeitos! [resposta]
  (-> (reduce
       (fn [anterior efeito]
         (p/let [substituicoes anterior
                 resultado (rank/aplicar-efeito! efeito)]
           (if-let [token (:token efeito)]
             (assoc substituicoes token (or (if resultado (:whenTrue efeito) (:whenFalse efeito)) ""))
             substituicoes)))
       (p/resolved {}) (:effects resposta))
      (p/then
       (fn [substituicoes]
         (update resposta :messages
                 (fn [mensagens]
                   (mapv #(update % :text
                                  (fn [texto]
                                    (reduce-kv (fn [s token valor] (str/replace s token valor))
                                               (or texto "") substituicoes))) mensagens)))))))

(defn- acoes-de-envio [mensagens]
  ;; Preserva o catálogo da loja na legenda; separa documentos e demais
  ;; legendas longas antes de marcar entregas. Uma falha
  ;; posterior não repete o texto ou a imagem já confirmados no Cassandra.
  (vec
   (mapcat
    (fn [mensagem]
      (let [texto (or (:text mensagem) "")
            texto-acao {:type "text" :text texto :mentions (:mentions mensagem)}]
        (cond
          (= "document" (:type mensagem))
          (cond-> [] (not (str/blank? texto)) (conj texto-acao)
            true (conj (assoc mensagem :text "")))

          (and (= "image" (:type mensagem))
               (not= "loja-pokemon.jpg" (:filename mensagem))
               (> (count texto) 900))
          [(assoc mensagem :text (or (:caption mensagem) "🖼️ *Imagem Pokémon*")) texto-acao]

          :else [mensagem]))) mensagens)))

(defn- enviar-acao! [http enviar ctx {:keys [type text mentions mediaId base64 mimeType filename] :as acao}]
  (let [opcoes #js {:mentions (clj->js (or mentions []))}
        enviar-texto #(when-not (str/blank? text)
                        (desempenho/medir! ctx "pokemon_envio_whatsapp" (fn [] (enviar text opcoes))))]
    (if (= "text" type)
      ;; `resolved` wraps a Promise as a value in Promesa 12; it does
      ;; not wait for Message.reply. Opt-in staging must await real delivery
      ;; for ALL shared FIFO paths, including outbox and legacy commands.
      (if config/pokemon-fair-ingress-staging?
        (p/promise (enviar-texto))
        (p/resolved (enviar-texto)))
      (-> (p/let [b64 (if (and (string? base64) (not (str/blank? base64)))
                       base64
                       (desempenho/codificar-base64!
                        ctx
                        (desempenho/medir! ctx "pokemon_transferencia_midia" #(.media http mediaId))))
                  media (MessageMedia. mimeType b64 filename)
                  _ (desempenho/medir! ctx "pokemon_envio_whatsapp"
                      #(enviar media
                               (js/Object.assign #js {} opcoes
                                 (if (= "document" type)
                                   #js {:sendMediaAsDocument true}
                                   #js {:caption text}))))]
            nil)
          (p/catch (fn [erro]
                     (if (and (= "image" type) (not (str/blank? text)))
                       (enviar-texto)
                       (p/rejected erro))))))))

(defn- entregar! [http enviar ctx identificador resposta]
  (validar-resposta! resposta)
  (p/let [resposta (desempenho/medir! ctx "pokemon_efeitos_rank" #(aplicar-efeitos! resposta))]
    (reduce
     (fn [anterior [indice acao]]
       (p/then
        anterior
        (fn [_]
          (let [chave (str identificador ":" indice)]
            (p/let [_ (when-not (contains? @entregas chave)
                        (p/then (enviar-acao! http enviar ctx acao)
                                (fn [_] (swap! entregas assoc chave {"at" (.now js/Date)}))))
                    ;; Repetir a gravação também resolve falha anterior depois
                    ;; do envio. Nunca confirmar evento apenas em memória.
                    _ (armazenamento/salvar-confirmado! chave-entregas @entregas)]
              nil)))))
     (p/resolved nil) (map-indexed vector (acoes-de-envio (:messages resposta))))))

(defn- mensagem-falha [erro]
  ;; Legado HTTP e JVM compartilham códigos; JVM usa present.formatError.
  (let [codigo (str/upper-case (str (or (some-> erro .-code) "")))]
    (cond
      (= codigo "INVALID_RESPONSE")
      (or (not-empty (str (.-message erro))) "⚠️ Resposta inválida.")

      (= codigo "BATTLE_PENDING")
      "⚠️ Há batalha/encontro em andamento neste save — não dá para iniciar outra caçada agora."

      (jvm-configurado?)
      (.formatError jvm-present erro)

      :else
      (case (.-code erro)
          ("TIMEOUT" "CONNECT_TIMEOUT")
          "⏳ O serviço Pokémon demorou para responder. O comando pode ter sido processado; confira o estado antes de repetir uma compra, troca ou captura."
          "CONFIG" "⚠️ O serviço Pokémon ainda não está configurado. Os outros comandos continuam disponíveis."
          "LIMIT" "⚠️ A resposta Pokémon excedeu o limite de tamanho. Tente consultar a coleção em texto: !pk time txt."
          "⚠️ Não consegui concluir a resposta do Pokémon. O comando pode ter sido processado; confira o estado antes de repetir uma ação. Os outros comandos continuam disponíveis."))))

(defn- entregar-envelope-jvm! [message ctx pedido envelope]
  (let [resposta (assoc (js->clj envelope :keywordize-keys true)
                        :requestId (:requestId pedido))
        panel (.panelForEnvelope raid-pending envelope)
        enviar (fn [conteudo opcoes]
                 (p/then (.reply message conteudo nil opcoes)
                   (fn [sent]
                     ;; Register only the actual successful outgoing message of
                     ;; a typed capture envelope, never quoted/echoed text.
                     (when (and panel sent (true? (.-fromMe sent))
                                (= (:chatId pedido) (chat-id sent))
                                (serializar-id (.-id sent))
                                (= (.-text panel)
                                   (if (string? conteudo) conteudo (.-caption opcoes))))
                       (.rememberPanel raid-pending (serializar-id (.-id sent)) panel))
                     sent)))]
    (entregar! nil enviar ctx (str "jvm:" (:requestId pedido)) resposta)))

(defn- envelope-jvm
  "Texto obrigatório; imagem e mentions opcionais. Efeitos vazios (não são TX Datomic)."
  ([pedido texto] (envelope-jvm pedido texto nil nil))
  ([pedido texto imagem] (envelope-jvm pedido texto imagem nil))
  ([pedido texto imagem mentions]
   (let [extras #js {:effects #js []}]
     (when imagem
       (aset extras "image" imagem)
       (aset extras "caption" texto))
     (when (seq mentions)
       (aset extras "mentions" (clj->js (vec mentions))))
     (.envelope jvm-present (:requestId pedido) texto extras))))

(defn- append-trainer-level-ups [texto data]
  (.appendTrainerLevelUps jvm-present (str texto) data))

(defn- especie-pokedex-top-level?
  "Top-level !pokedex/!dex/!pdx = ficha de espécie (master). !pk pokedex = coleção."
  [comando]
  (contains? #{"pokedex" "dex" "pdx"} (str/lower-case (str comando))))

(defn- especie-pokedex-autorizada?
  [message]
  (.pilotAuthorized pokedex-pilot (chat-id message)
                    #js {:pilotOnly config/pokedex-species-pilot-only?
                         :pilotChatId config/pokedex-species-pilot-chat-id}))

(defn- executar-especie-pokedex!
  "Pokédex de espécie via PokeAPI no Node (paridade master) + moldura vermelha.
   Respeita POKEDEX_SPECIES_PILOT_ONLY (default true) — demais chats recebem aviso."
  [message ctx pedido entrada]
  (if-not (especie-pokedex-autorizada? message)
    (entregar-envelope-jvm! message ctx pedido
                            (envelope-jvm pedido
                                          (.foraDoPilotoMessage pokedex-pilot config/prefix)))
    (p/let [resultado (desempenho/medir! ctx "pokemon_jvm_species_pokedex"
                         #(.lookup pokedex-species (str (or entrada "")) config/bot-name))
            texto (or (.-text resultado) "")
            poke (.-pokemon resultado)
            img (when poke
                  (render-seguro! ctx "pokemon_jvm_media_pokedex"
                    #(.renderPokedexCard jvm-media poke
                                         #js {:filename "pokedex.png"})))
            envelope (envelope-jvm pedido texto img)]
      (entregar-envelope-jvm! message ctx pedido envelope))))


(defn- nome-pokemon-colecao [p]
  (or (some-> p .-nome str not-empty)
      (some-> p .-nickname str not-empty)
      (when-let [sp (some-> p .-species str not-empty)]
        (str (str/upper-case (subs sp 0 1)) (subs sp 1)))
      nil))

(defn- trade-token-publico [data]
  (let [label (or (some-> data .-publicLabel str not-empty)
                  (when-let [n (some-> data .-publicId)]
                    (str "#" n)))]
    (when label (str/replace label #"^#" ""))))

(defn- trade-ref-arg [raw]
  (let [tok (-> (str (or raw "")) str/trim (str/replace #"^#" ""))]
    (when-not (str/blank? tok) tok)))

(defn- trades-abertas [trades]
  (->> (array-seq (or trades #js []))
       (filter (fn [tr]
                 (contains? #{"invited" "accepted" "selecting"
                              "awaiting-confirmations" "awaiting_confirmations"}
                            (str/lower-case (str (or (.-state tr) ""))))))))

(defn- escolher-trade-unica [trades player-id acao]
  (let [abertas (trades-abertas trades)
        elegiveis
        (filter
         (fn [tr]
           (let [st (str/lower-case (str (or (.-state tr) "")))
                 a (str (or (.-playerA tr) (.-player-a tr) ""))
                 b (str (or (.-playerB tr) (.-player-b tr) ""))]
             (case acao
               "aceitar" (and (= st "invited") (= player-id b))
               "recusar" (and (= st "invited") (= player-id b))
               "confirmar" (and (= st "accepted") (= player-id a))
               "cancelar" (and (contains? #{"invited" "accepted" "selecting"
                                            "awaiting-confirmations" "awaiting_confirmations"} st)
                               (or (= player-id a) (= player-id b)))
               false)))
         abertas)]
    (when (= 1 (count elegiveis)) (first elegiveis))))

(defn- render-seguro!
  "Render de mídia pós-TX. Qualquer falha → nil (nunca reexecuta gameplay)."
  [ctx metrica f]
  (-> (desempenho/medir! ctx metrica f)
      (p/catch (fn [err]
                 (js/console.error (str "mídia JVM (" metrica "):") err)
                 nil))))

(defn- envelope-ginasio!
  ([ctx pedido texto tela] (envelope-ginasio! ctx pedido texto tela nil))
  ([ctx pedido texto tela gym-id]
   (p/let [img (render-seguro! ctx "pokemon_jvm_media_kanto"
                               #(.renderGymCard gym-cards tela gym-id))]
     (.gymCardEnvelope gym-cards (:requestId pedido) texto tela gym-id img))))

(defn- envelope-cards-perfil!
  [ctx pedido tela data texto]
  (p/let [img (render-seguro! ctx "pokemon_jvm_media_profile"
                              #(.renderProfileCard profile-cards tela data))]
    (.profileCardEnvelope profile-cards (:requestId pedido) tela texto img)))

(defn- codigo-jvm [erro]
  (str/upper-case (str (or (some-> erro .-code) ""))))

(defn- stale-writer-fence? [erro]
  (= "STALE_WRITER_FENCE" (codigo-jvm erro)))

(defn- hunt-start-body [chat-id player-id ativo op-id plano cands]
  #js {:chatId chat-id
       :playerId player-id
       :saveId (.-activeSaveId ativo)
       :fenceGeneration (.-fenceGeneration ativo)
       :operationId op-id
       :areaId (.-id (.-area plano))
       :climaId (.-id (.-clima plano))
       :tiposEncontro (.-tiposEncontro plano)
       :surto (.-surto plano)
       :poderAlvo (.-poderAlvo plano)
       :candidates cands})

(defn- preparar-caca-apos-pokeapi!
  "Fence/save frescos após consultar o catálogo local. Se o slot ativo mudou desde o plano, replaneja
  e revalida elegibilidade — não inicia caça planejada para outro save."
  [jvm pokeapi ctx chat-id player-id area-pedida plano cands]
  (p/let [ativo (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})]
    (if (= (str (.-activeSaveId ativo)) (str (.-activeSaveId plano)))
      {:plano plano :cands cands :ativo ativo :bloqueio nil}
      (p/let [plano2 (desempenho/medir! ctx "pokemon_jvm_hunt_replan"
                         #(.getHuntPlan jvm
                            #js {:chatId chat-id
                                 :playerId player-id
                                 :areaId area-pedida}))
              bloqueio (.formatHuntEligibility jvm-present plano2)]
        (if bloqueio
          {:plano plano2 :cands nil :ativo ativo :bloqueio bloqueio}
          (p/let [cands2 (desempenho/medir! ctx "pokemon_jvm_catalog_hunt_replan"
                             #(.buildHuntCandidates pokeapi plano2))
                  ;; Fence de novo após o segundo acesso ao catálogo (mesmo TOCTOU).
                  ativo2 (.getActiveSave jvm #js {:chatId chat-id
                                                  :playerId player-id})]
            (if (not= (str (.-activeSaveId ativo2)) (str (.-activeSaveId plano2)))
              ;; Slot ainda oscilando — não inicia com contexto cruzado.
              {:plano plano2 :cands nil :ativo ativo2
               :bloqueio (str "⚠️ O save ativo mudou durante a caça. "
                              "Confira !pk saves e tente de novo.")}
              {:plano plano2 :cands cands2 :ativo ativo2 :bloqueio nil})))))))

(defn- start-hunt-jvm!
  "POST /v1/hunt/start com fence fresco. No máx. 1 retry em STALE_WRITER_FENCE
  (reload + revalidação). Não retenta WRITER_FENCE_CONFLICT nem erros desconhecidos.
  Mesmo operationId em todas as tentativas (idempotência).
  Retorno: {:bloqueio s} | {:plano p :data d}."
  [jvm pokeapi ctx chat-id player-id area-pedida plano cands op-id]
  (p/let [prep (preparar-caca-apos-pokeapi!
                jvm pokeapi ctx chat-id player-id area-pedida plano cands)]
    (if-let [bloqueio (:bloqueio prep)]
      {:bloqueio bloqueio}
      (-> (desempenho/medir! ctx "pokemon_jvm_hunt_start"
            #(.startHunt jvm (hunt-start-body chat-id player-id
                                              (:ativo prep) op-id
                                              (:plano prep) (:cands prep))))
          (p/then (fn [data]
                    {:plano (:plano prep) :data data}))
          (p/catch
           (fn [erro]
             (if-not (stale-writer-fence? erro)
               (p/rejected erro)
               ;; Uma única retomada controlada: estado fresco + pré-condições.
               (p/let [prep2 (preparar-caca-apos-pokeapi!
                              jvm pokeapi ctx chat-id player-id
                              area-pedida (:plano prep) (:cands prep))]
                 (if-let [bloqueio2 (:bloqueio prep2)]
                   {:bloqueio bloqueio2}
                   (p/let [data2 (desempenho/medir! ctx "pokemon_jvm_hunt_start_retry"
                                    #(.startHunt jvm
                                       (hunt-start-body chat-id player-id
                                                        (:ativo prep2) op-id
                                                        (:plano prep2)
                                                        (:cands prep2))))]
                     {:plano (:plano prep2) :data data2}))))))))))

(defn- try-joy-collect!
  "Lazy collect como o legado: ignora joy_nothing_ready."
  [jvm ctx pedido chat-id player-id]
  (p/let [ativo (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
          op-id (.stableOperationId jvm-transport
                                    (:requestId pedido) "joy-collect")
          data (-> (desempenho/medir! ctx "pokemon_jvm_joy_collect"
                     #(.joyCollect jvm
                        #js {:chatId chat-id
                             :playerId player-id
                             :saveId (.-activeSaveId ativo)
                             :fenceGeneration (.-fenceGeneration ativo)
                             :operationId op-id}))
                   (p/catch (fn [err]
                              (when-not (= "JOY_NOTHING_READY"
                                           (str/upper-case (str (or (.-code err) ""))))
                                (throw err))
                              nil)))]
    data))

(defn- executar-joy-jvm!
  "Fluxo !pk joy / enfermeira / hospital."
  [jvm ctx pedido chat-id player-id args-joy]
  (let [prefix (str config/prefix "pk")
        raw (str/trim (str/join " " args-joy))]
    (if (str/blank? raw)
      (p/let [coletados (try-joy-collect! jvm ctx pedido chat-id player-id)
              data (desempenho/medir! ctx "pokemon_jvm_joy"
                     #(.getJoyStatus jvm #js {:chatId chat-id :playerId player-id}))
              texto (if (and coletados (pos? (or (.-n coletados) 0)))
                      (str (.formatJoyCollect jvm-present coletados prefix)
                           "\n\n"
                           (.formatJoyStatus jvm-present data prefix))
                      (.formatJoyStatus jvm-present data prefix))
              tema (.resolveJoyTheme jvm-media texto)
              img (when tema
                    (render-seguro! ctx "pokemon_jvm_media_joy"
                      #(.renderStaticAsset jvm-media tema
                                           #js {:filename (str tema ".png")})))]
        (envelope-jvm pedido texto img))
      (let [nums (->> (str/split raw #"[,\s]+")
                      (map #(js/parseInt % 10))
                      (filter #(and (not (js/isNaN %)) (pos? %)))
                      (map dec)
                      (sort >)
                      vec)]
        (when (empty? nums)
          (throw (erro-contrato (str "❓ Use " prefix " joy 1,2 (índices da coleção)"))))
        (p/let [ativo (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
                enviados
                (reduce
                 (fn [chain idx]
                   (p/then chain
                           (fn [acc]
                             (let [op-id (.stableOperationId jvm-transport
                                                             (:requestId pedido)
                                                             (str "joy-send:" idx))]
                               (p/then (desempenho/medir! ctx "pokemon_jvm_joy_send"
                                          #(.joySend jvm
                                             #js {:chatId chat-id
                                                  :playerId player-id
                                                  :saveId (.-activeSaveId ativo)
                                                  :fenceGeneration (.-fenceGeneration ativo)
                                                  :operationId op-id
                                                  :collectionIndex idx}))
                                       (fn [data] (conj acc data)))))))
                 (js/Promise.resolve [])
                 nums)
                ;; Duração efetiva vem do JVM (pronto-em / config); não hardcodar 30 min.
                primeiro (first enviados)
                texto (if (= 1 (count enviados))
                        (.formatJoySend jvm-present primeiro prefix)
                        (let [nomes (->> enviados
                                         (map #(some-> % .-pokemon .-nome))
                                         (filter some?)
                                         (str/join ", "))
                              rest-ms (or (some-> primeiro .-restanteMs)
                                          (some-> primeiro .-restante-ms))
                              secs-cfg (or (some-> primeiro .-tempoTratamentoSegundos)
                                           (some-> primeiro .-tempo-tratamento-segundos))
                              payload #js {:pokemon #js {:nome (if (str/blank? nomes) "Pokémon" nomes)}
                                           :restanteMs rest-ms
                                           :tempoTratamentoSegundos secs-cfg}]
                          (.formatJoySend jvm-present payload prefix)))
                tema (.resolveJoyTheme jvm-media texto)
                img (when tema
                      (render-seguro! ctx "pokemon_jvm_media_joy"
                        #(.renderStaticAsset jvm-media tema
                                             #js {:filename (str tema ".png")})))]
          (envelope-jvm pedido texto img))))))

(defn- hatch-egg-jvm!
  "Choca um ovo; retorna {:texto :img} com PNG de revelação quando aplicável."
  [jvm ctx pedido chat-id player-id egg]
  (let [prefix (str config/prefix "pk")]
    (p/let [ativo (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
            op-id (.stableOperationId jvm-transport
                                      (:requestId pedido)
                                      (str "egg-hatch:" (.-eggId egg)))
            data (desempenho/medir! ctx "pokemon_jvm_egg_hatch"
                   #(.hatchEgg jvm
                      #js {:chatId chat-id
                           :playerId player-id
                           :saveId (.-activeSaveId ativo)
                           :fenceGeneration (.-fenceGeneration ativo)
                           :operationId op-id
                           :eggId (.-eggId egg)
                           :hatchId (str "hatch:" (.-eggId egg))}))
            texto (.formatEggHatch jvm-present data prefix)
            pending? (.isEggHatchPending jvm-present data)
            img (when (and (not pending?)
                           (.shouldRenderHatchReveal jvm-present data))
                  (render-seguro! ctx "pokemon_jvm_media_hatch"
                    #(.renderHatchRevealCard jvm-media data
                                             #js {:filename "ovo-chocou.png"})))]
      {:texto texto :img img})))

(defn- executar-ovos-jvm!
  "Fluxo !pk ovos / incubar / incubadoras / incubacao / chocar — sob demanda.
   ovos/incubadoras anexam PNG Sharp (egg-cards); falha de mídia → só texto."
  [jvm ctx pedido chat-id player-id sub args]
  (let [prefix (str config/prefix "pk")
        sub (str/lower-case (str (or sub "")))]
    (cond
      (or (= "incubadoras" sub) (= "incubadora" sub))
      (p/let [data (desempenho/medir! ctx "pokemon_jvm_adventure"
                       #(.getAdventure jvm #js {:chatId chat-id :playerId player-id}))
              texto (.formatIncubators jvm-present data prefix)
              img (render-seguro! ctx "pokemon_jvm_media_incubators"
                    #(.renderIncubatorCard jvm-media data
                                           #js {:filename "incubadoras.png"}))]
        (envelope-jvm pedido texto img))

      (or (= "incubacao" sub) (= "incubação" sub) (= "pi" sub))
      (p/let [data (desempenho/medir! ctx "pokemon_jvm_adventure"
                       #(.getAdventure jvm #js {:chatId chat-id :playerId player-id}))]
        (envelope-jvm pedido (.formatIncubationHelp jvm-present data prefix)))

      (= "incubar" sub)
      (let [n-str (first args)
            incubator-arg (second args)]
        (when (str/blank? (str n-str))
          (throw (erro-contrato (str "❓ Use " prefix " incubar <n> [incubadora]"))))
        (p/let [adv (.getAdventure jvm #js {:chatId chat-id :playerId player-id})
                egg (.resolveEggIndex jvm-present adv n-str)
                _ (when-not egg
                    (throw (erro-contrato "❓ Índice de ovo inválido. Use !pk ovos.")))
                _ (when-not (= "inventory" (str (.-state egg)))
                    (throw (erro-contrato "❓ Esse ovo não está disponível para incubar.")))
                selection (.resolveIncubatorSelection jvm-present adv (or incubator-arg ""))
                options (.incubatorOptionsText jvm-present adv prefix)
                usable (when selection (.assertIncubatorUsable jvm-present selection prefix))
                _ (when-not selection
                    (throw (erro-contrato
                            (str "❓ Incubadora inválida. Opções:\n" options))))
                _ (when-not (.-ok usable)
                    (throw (erro-contrato
                            (case (str (.-reason usable))
                              "busy" (str "❓ Incubadora " (.-index selection) " ocupada.\n" options)
                              "no_uses" (str "❓ Incubadora " (.-index selection) " sem usos.\n" options)
                              (str "❓ Incubadora indisponível.\n" options)))))
                ativo (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
                op-id (.stableOperationId jvm-transport
                                          (:requestId pedido)
                                          (str "egg-inc:" (.-eggId egg)))
                data (desempenho/medir! ctx "pokemon_jvm_egg_incubate"
                       #(.incubateEgg jvm
                          #js {:chatId chat-id
                               :playerId player-id
                               :saveId (.-activeSaveId ativo)
                               :fenceGeneration (.-fenceGeneration ativo)
                               :operationId op-id
                               :eggId (.-eggId egg)
                               :incubatorId (.-incubatorId selection)}))]
          (envelope-jvm pedido (.formatEggIncubate jvm-present data prefix))))

      (or (= "nascer" sub) (= "hatch" sub) (= "chocar" sub))
      (p/let [adv (.getAdventure jvm #js {:chatId chat-id :playerId player-id})
              n-str (first args)
              eggs (or (.-eggs adv) #js [])
              prontos (.filter eggs
                               (fn [e]
                                 (let [st (str (.-state e))]
                                   (or (= st "ready-to-hatch")
                                       (= st "delivery-pending")))))
              sem-prontos (let [incubando (.filter eggs #(= "incubating" (.-state %)))
                                faltam (map #(str (.-category %) ": " (.-pointsRestante %) " PI")
                                            (array-seq incubando))]
                            (str "❓ Nenhum ovo pronto. "
                                 (when (seq faltam) (str "Faltam " (str/join " · " faltam) ". "))
                                 "Use " prefix " incubadoras."))
              alvos (if (str/blank? (str n-str))
                      (vec (array-seq prontos))
                      (let [egg (.resolveHatchEggIndex jvm-present adv n-str)]
                        (when-not egg
                          (throw (erro-contrato
                                  (if (zero? (.-length prontos))
                                    sem-prontos
                                    (str "❓ Índice inválido entre ovos prontos. Use "
                                         prefix " incubadoras.")))))
                        [egg]))
              _ (when (empty? alvos)
                  (throw (erro-contrato sem-prontos)))
              resultados (atom [])]
        (-> (reduce (fn [p egg]
                      (p/then p (fn [_]
                                  (p/then (hatch-egg-jvm! jvm ctx pedido chat-id player-id egg)
                                          (fn [r] (swap! resultados conj r))))))
                    (p/resolved nil)
                    alvos)
            (p/then (fn [_]
                      (let [parts @resultados
                            texto (str/join "\n\n" (map :texto parts))
                            img (some :img parts)]
                        (envelope-jvm pedido texto img))))))

      :else
      ;; ovos / ovo / ajuda → status + card PNG
      (p/let [data (desempenho/medir! ctx "pokemon_jvm_adventure"
                       #(.getAdventure jvm #js {:chatId chat-id :playerId player-id}))
              texto (.formatAdventureStatus jvm-present data prefix)
              img (render-seguro! ctx "pokemon_jvm_media_eggs"
                    #(.renderEggInventoryCard jvm-media data
                                              #js {:filename "ovos.png"}))]
        (envelope-jvm pedido texto img)))))

(defn- consultar-writer-turno! [jvm ctx chat-id player-id]
  (desempenho/medir! ctx "pokemon_jvm_active_writer"
    #(.getActiveSave jvm #js {:chatId chat-id :playerId player-id :view "writer"})))

(defn- escolher-captura-raid!
  [data tokens prefix pedido]
  (let [choice (.select raid-pending data (clj->js (vec tokens)) prefix
                        (clj->js (get-in pedido [:context :raidCaptureQuote])))]
    (when-let [erro (.-error choice)]
      (throw (erro-contrato erro)))
    choice))

(defn- envelope-captura-raid
  "Metadata privada para registrar a mensagem de captura após envio real."
  ([pedido texto data refs] (envelope-captura-raid pedido texto data refs nil nil))
  ([pedido texto data refs imagem] (envelope-captura-raid pedido texto data refs imagem nil))
  ([pedido texto data refs imagem mentions]
   (let [envelope (envelope-jvm pedido texto imagem mentions)
         panel (.panelMetadata raid-pending (:chatId pedido) (:playerId pedido)
                               (some-> data .-activeSaveId) (some-> data .-fenceGeneration) refs texto)]
     (.attachPanel raid-pending envelope panel))))

(defn- validar-captura-writer!
  "Se o save ativo mudou entre a leitura e o writer, nunca redirecionar."
  [raid-data ativo]
  (when (and (some? (.-activeSaveId raid-data))
             (or (not= (.-activeSaveId raid-data) (.-activeSaveId ativo))
                 (not= (.-fenceGeneration raid-data) (.-fenceGeneration ativo))))
    (throw (erro-contrato "❓ O save ativo mudou. Consulte as capturas novamente."))))

(defn- executar-raid-jvm!
  "Fluxo !pk raide / gin entrar|iniciar|atacar|… — gameplay JVM antes de mídia."
  [jvm ctx pedido chat-id player-id player-name args-raid]
  (let [;; Poção máxima multi-token (`pocao maxima`, `pmax`, …) antes do 1º token só.
        potion (.resolveRaidPotionTokens jvm-present (clj->js (or args-raid [])))
        dourada-dupla? (and (#{"fruta" "frambo"} (str/lower-case (str (first args-raid))))
                            (= "dourada" (str/lower-case (str (second args-raid)))))
        sub (cond potion (.-sub potion)
                  dourada-dupla? "fruta-dourada"
                  :else (.resolveRaidSubcommand jvm-present (or (first args-raid) "")))
        ;; Preferir resto do scoped (pokemon_http) quando args-raid já veio sem o token de contexto.
        resto (if potion
                (vec (drop (max 1 (int (or (.-consumed potion) 1))) args-raid))
                (if (seq args-raid)
                  (vec (drop (if dourada-dupla? 2 1) args-raid))
                  []))
        prefix (str config/prefix "pk")]
    (cond
      (or (nil? sub) (str/blank? (str sub)) (= "status" sub))
      (p/let [data (desempenho/medir! ctx "pokemon_jvm_raid_active"
                       #(.getActiveRaid jvm #js {:chatId chat-id :playerId player-id}))
              pendings (array-seq (.entries raid-pending data))
              matching (some #(when (= (some-> data .-raid .-raidId)
                                         (some-> % .-raid .-raidId)) %) pendings)
              raw (.formatRaidStatus jvm-present data prefix)
              texto (cond
                      (and matching (> (count pendings) 1)) (.formatList raid-pending data prefix)
                      matching (.scopeCommands raid-pending raw prefix matching)
                      :else (str raw (when (seq pendings)
                                      (str "\n\n" (.formatList raid-pending data prefix)))))
              present (.withRaidTurnMention jvm-present texto (.-raid data))]
        (envelope-captura-raid pedido (.-text present) data (.refsForList raid-pending data) nil (js->clj (.-mentions present))))

      (contains? #{"capturas" "pendentes"} sub)
      (p/let [data (.getActiveRaid jvm #js {:chatId chat-id :playerId player-id})]
        (envelope-captura-raid pedido (.formatList raid-pending data prefix) data (.refsForList raid-pending data)))

      (= "abrir" sub)
      (let [token (str/trim (str/join " " resto))]
        (if (str/blank? token)
          (envelope-jvm pedido (.formatRaidOpenHelp jvm-present prefix))
          (let [ginasio (.resolveRaidGym jvm-present token)]
            (when-not ginasio
              (throw (erro-contrato
                      (str "❓ Treinador inválido. Use " prefix " raid abrir para ver a lista."))))
            (p/let [ativo (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
                    op-id (.stableOperationId jvm-transport
                                              (:requestId pedido)
                                              (str "raid-open:" ginasio))
                    data (desempenho/medir! ctx "pokemon_jvm_raid_open"
                           #(.openRaid jvm
                              #js {:chatId chat-id
                                   :playerId player-id
                                   :saveId (.-activeSaveId ativo)
                                   :fenceGeneration (.-fenceGeneration ativo)
                                   :operationId op-id
                                   :ginasio ginasio}))]
              (envelope-jvm pedido (.formatRaidOpened jvm-present data prefix))))))

      (contains? #{"cura" "curar" "cur"} sub)
      (envelope-jvm pedido
        (str "❓ A raid permite poções de HP durante o combate; não permite cura de status. Use "
             prefix " raid pocao ou " prefix " raid pocao-maxima."))

      (= "cancelar" sub)
      (p/let [ativo (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
              op-id (.stableOperationId jvm-transport
                                        (:requestId pedido) "raid-cancel")
              data (desempenho/medir! ctx "pokemon_jvm_raid_cancel"
                     #(.cancelRaid jvm
                        #js {:chatId chat-id
                             :playerId player-id
                             :saveId (.-activeSaveId ativo)
                             :fenceGeneration (.-fenceGeneration ativo)
                             :operationId op-id}))]
        (envelope-jvm pedido (.formatRaidCancelled jvm-present data prefix)))

      (= "time" sub)
      (p/let [data (desempenho/medir! ctx "pokemon_jvm_raid_eligible"
                       #(.getRaidEligible jvm #js {:chatId chat-id :playerId player-id}))]
        (envelope-jvm pedido (.formatRaidEligible jvm-present data prefix)))

      (= "entrar" sub)
      ;; Default: Pokémon *ativo* (escolher). `auto` = melhor apto. `<n>` = índice.
      (let [raw (str/lower-case (str/trim (str (or (first resto) "ativo"))))
            auto? (= "auto" raw)
            use-active? (or (str/blank? raw) (= "ativo" raw) (= "active" raw)
                            (= "escolhido" raw))
            idx (when-not (or auto? use-active?)
                  (let [n (js/parseInt raw 10)]
                    (when-not (js/isNaN n) (dec n))))]
        (when (and (not auto?) (not use-active?) (or (nil? idx) (neg? idx)))
          (throw (erro-contrato
                  (str "❓ Use " prefix " raid entrar  ·  "
                       prefix " raid entrar auto  ·  "
                       prefix " raid entrar <n>"))))
        (p/let [ativo (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
                mode (cond auto? "auto" use-active? "ativo" :else (str idx))
                op-id (.stableOperationId jvm-transport
                                          (:requestId pedido)
                                          (str "raid-join:" mode))
                data (desempenho/medir! ctx "pokemon_jvm_raid_join"
                       #(.joinRaid jvm
                          (clj->js (cond-> {:chatId chat-id
                                            :playerId player-id
                                            :saveId (.-activeSaveId ativo)
                                            :fenceGeneration (.-fenceGeneration ativo)
                                            :operationId op-id
                                            :nome player-name}
                                     auto? (assoc :auto true)
                                     use-active? (assoc :useActive true)
                                     (and (not auto?) (not use-active?))
                                     (assoc :collectionIndex idx)))))]
          (envelope-jvm pedido (.formatRaidJoin jvm-present data prefix))))

      (= "sair" sub)
      (p/let [ativo (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
              op-id (.stableOperationId jvm-transport
                                        (:requestId pedido) "raid-leave")
              data (desempenho/medir! ctx "pokemon_jvm_raid_leave"
                     #(.leaveRaid jvm
                        #js {:chatId chat-id
                             :playerId player-id
                             :saveId (.-activeSaveId ativo)
                             :fenceGeneration (.-fenceGeneration ativo)
                             :operationId op-id}))]
        (envelope-jvm pedido (.formatRaidLeave jvm-present data prefix)))

      (= "iniciar" sub)
      (p/let [ativo (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
              op-id (.stableOperationId jvm-transport
                                        (:requestId pedido) "raid-start")
              data (desempenho/medir! ctx "pokemon_jvm_raid_start"
                     #(.startRaid jvm
                        #js {:chatId chat-id
                             :playerId player-id
                             :saveId (.-activeSaveId ativo)
                             :fenceGeneration (.-fenceGeneration ativo)
                             :operationId op-id}))
              img (render-seguro! ctx "pokemon_jvm_media_raid_start"
                    #(.renderRaidBattleCard jvm-media
                       #js {:ginasio (or (.-nomeGinasio (.-raid data))
                                         (.-ginasio (.-raid data)))
                            :chefe (some-> (.-raid data) .-chefe)
                            :atacante (some-> (.-raid data) .-vezPokemon)
                            :treinador (or (.-vezNome (.-raid data)) player-name)
                            :hpChefe (.-hpChefe (.-raid data))
                            :hpMax (.-hpMax (.-raid data))
                            :hpAtacante (.-vezHp (.-raid data))
                            :fase (.-fase (.-raid data))
                            :turnIndex (.-turnIndex (.-raid data))
                            :renderPhase "raid-start-manual"}))
              present (.withRaidTurnMention jvm-present
                        (.formatRaidStart jvm-present data prefix) (.-raid data))]
        (envelope-jvm pedido (.-text present) img (js->clj (.-mentions present))))

      (or (= "pocao" sub) (= "pocao-maxima" sub))
      (let [item-id (if potion
                      (str (.-itemId potion))
                      (if (= sub "pocao-maxima") "pocao-maxima" "pocao"))]
        (p/let [raid-data (desempenho/medir! ctx "pokemon_jvm_raid_active"
                             #(.getActiveRaid jvm #js {:chatId chat-id :playerId player-id}))
                raid (.-raid raid-data)
                _ (when-not raid
                    (throw (erro-contrato "❓ Nenhuma raid ativa neste chat.")))
                _ (when-not (= "combate" (.-fase raid))
                    (throw (erro-contrato "❓ Use poção apenas durante o combate da raid.")))
                sua-vez? (or (true? (.-suaVez raid))
                             (true? (aget raid "suaVez?"))
                             (and player-id (.-vez raid) (= player-id (.-vez raid))))
                _ (when-not sua-vez?
                    (throw (erro-contrato "⏳ Não é a sua vez de usar item.")))
                ativo (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
                op-id (.stableOperationId jvm-transport
                                          (:requestId pedido)
                                          (str "raid-item:" (.-raidId raid) ":"
                                               (.-turnIndex raid) ":" item-id))
                data (desempenho/medir! ctx "pokemon_jvm_raid_item"
                       #(.raidUseItem jvm
                          #js {:chatId chat-id
                               :playerId player-id
                               :saveId (.-activeSaveId ativo)
                               :fenceGeneration (.-fenceGeneration ativo)
                               :operationId op-id
                               :raidId (.-raidId raid)
                               :expectedTurnIndex (.-turnIndex raid)
                               :itemId item-id}))
                raid-pos (.-raid data)
                img (render-seguro! ctx "pokemon_jvm_media_raid_item"
                      #(.renderRaidBattleCard jvm-media
                         #js {:ginasio (or (.-nomeGinasio raid-pos)
                                           (.-ginasio raid-pos)
                                           (.-nomeGinasio raid)
                                           (.-ginasio raid))
                              :chefe (or (some-> raid-pos .-chefe)
                                         (some-> raid .-chefe))
                              :atacante (or (.-vezPokemon raid-pos)
                                            (some-> raid .-vezPokemon))
                              :treinador (or (.-vezNome raid-pos)
                                             (.-vezNome raid)
                                             player-name)
                              :hpChefe (.-hpChefe raid-pos)
                              :hpMax (.-hpMax raid-pos)
                              :hpAtacante (or (.-vezHp raid-pos)
                                              (.-vezHp raid))
                              :fase (.-fase raid-pos)
                              :turnIndex (.-turnIndex raid-pos)
                              :renderPhase "raid-item"}))
                present (.withRaidTurnMention jvm-present
                          (.formatRaidItemUse jvm-present data prefix) raid-pos)]
          (envelope-jvm pedido (.-text present) img (js->clj (.-mentions present)))))

      (= "atacar" sub)
      (let [texto? (= "--texto" (peek resto))
            autorizado? (contains? config/pokemon-raid-text-experiment-groups chat-id)
            tokens (if texto? (pop resto) resto)]
        (if (and texto? (not autorizado?))
          (p/resolved (envelope-jvm pedido "O teste de ataque só em texto não está habilitado neste grupo. Nenhum golpe foi executado."))
          (p/let [raid-data (desempenho/medir! ctx "pokemon_jvm_raid_active"
                               #(.getActiveRaid jvm #js {:chatId chat-id :playerId player-id}))
                  raid (.-raid raid-data)
                  _ (when-not raid
                      (throw (erro-contrato "❓ Nenhuma raid ativa neste chat.")))
                  ;; Aceita `suaVez` (contrato) e `suaVez?` (legado camelCase com ?).
                  ;; Também confere igualdade literal player-id === vez (identidade canônica).
                  sua-vez? (or (true? (.-suaVez raid))
                               (true? (aget raid "suaVez?"))
                               (and player-id (.-vez raid) (= player-id (.-vez raid))))
                  _ (when-not sua-vez?
                      (throw (erro-contrato "⏳ Não é a sua vez de atacar.")))
                  escolha (escolha-ataque (into ["raid" "atacar"] tokens)
                                         {:prefix prefix
                                          :scope "raid"
                                          :moves (some-> raid .-vezPokemon .-golpes)})
                  _ (when-not (:ok escolha)
                      (throw (erro-contrato (:message escolha))))
                  move-idx (:moveIndex escolha)
                  ativo (consultar-writer-turno! jvm ctx chat-id player-id)
                  op-id (.stableOperationId jvm-transport
                                            (:requestId pedido)
                                            (str "raid-atk:" (.-raidId raid) ":"
                                                 (.-turnIndex raid) ":" move-idx))
                  data (desempenho/medir! ctx "pokemon_jvm_raid_attack"
                         #(.raidAttack jvm
                            #js {:chatId chat-id
                                 :playerId player-id
                                 :saveId (.-activeSaveId ativo)
                                 :fenceGeneration (.-fenceGeneration ativo)
                                 :operationId op-id
                                 :raidId (.-raidId raid)
                                 :expectedTurnIndex (.-turnIndex raid)
                                 :moveIndex move-idx}))
                  img (when-not texto?
                        (render-seguro! ctx "pokemon_jvm_media_raid_atk"
                        #(if (true? (.-venceu data))
                           (.renderBattleConquista jvm-media "raid" (some-> data .-raid .-chefe))
                           (.renderRaidBattleCard jvm-media
                           #js {:ginasio (or (.-nomeGinasio (.-raid data))
                                             (.-ginasio (.-raid data)))
                                :chefe (some-> (.-raid data) .-chefe)
                                :atacante (or (.-vezPokemon (.-raid data))
                                              (some-> raid .-vezPokemon))
                                :treinador (or (.-vezNome (.-raid data))
                                               (.-vezNome raid)
                                               player-name)
                                :hpChefe (.-hpChefe (.-raid data))
                                :hpMax (.-hpMax (.-raid data))
                                :hpAtacante (or (.-vezHp (.-raid data))
                                                (.-vezHp raid))
                                :fase (.-fase (.-raid data))
                                :turnIndex (.-turnIndex (.-raid data))
                                :renderPhase "raid-attack"}))))
                  egg-img (when (and (not texto?) (.shouldRenderEggGrant jvm-present data))
                            (render-seguro! ctx "pokemon_jvm_media_egg_grant"
                              #(.renderEggGrantCard jvm-media data
                                 #js {:filename "ovo.png"
                                      :category (.eggGrantCategory jvm-present data)})))
                  present (.withRaidTurnMention jvm-present
                            (let [formatted (.formatRaidAttack jvm-present data prefix)]
                              (if (string? formatted)
                                (.scopeVictory raid-pending formatted prefix (.-raid data))
                                (js/Object.assign #js {} formatted
                                  #js {:text (.scopeVictory raid-pending (.-text formatted)
                                                           prefix (.-raid data))})))
                            (.-raid data))]
            (let [midia (or egg-img img)
                  resposta #(envelope-captura-raid pedido (append-trainer-level-ups (.-text present) data)
                                          ativo (.refsForRaid raid-pending (.-raid data)) midia (js->clj (or (.-mentions present) #js [])))]
              (if autorizado?
                (desempenho/medir! ctx
                  (cond texto? "pokemon_jvm_raid_ab_texto"
                        midia "pokemon_jvm_raid_ab_imagem"
                        :else "pokemon_jvm_raid_ab_fallback")
                  resposta)
                (resposta))))))

      ;; fruta / frambo / fruta frambo — espelha caça selvagem: prepare + UI completa
      (contains? #{"frambo" "fruta" "fruta-dourada"} sub)
      (p/let [raid-data (desempenho/medir! ctx "pokemon_jvm_raid_active"
                           #(.getActiveRaid jvm #js {:chatId chat-id :playerId player-id}))
              choice (escolher-captura-raid! raid-data resto prefix pedido)
              entry (.-entry choice)
              raid (.-raid entry)
              _ (when-not (every? #{"frambo" "framb" "razz"} (array-seq (.-tokens choice)))
                  (throw (erro-contrato "❓ Use raid fruta (Frambo) ou raid fruta-dourada seguido do código da captura.")))
              ativo (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
              _ (validar-captura-writer! raid-data ativo)
              op-id (.stableOperationId jvm-transport
                                        (:requestId pedido)
                                        "raid-frambo:selected")
              _prep (desempenho/medir! ctx "pokemon_jvm_raid_frambo"
                      #(.raidFrambo jvm
                         #js {:chatId chat-id
                              :playerId player-id
                              :saveId (.-activeSaveId ativo)
                              :fenceGeneration (.-fenceGeneration ativo)
                              :operationId op-id
                              :raidId (.-raidId raid)
                              :framboItem (if (= sub "fruta-dourada") "fruta-dourada" "fruta")}))
              ;; Re-fetch e selecionar a mesma captura, nunca o ponteiro novo.
              raid-ui (desempenho/medir! ctx "pokemon_jvm_raid_active"
                         #(.getActiveRaid jvm #js {:chatId chat-id :playerId player-id}))
              selected (.select raid-pending raid-ui #js [(.-code entry)] prefix)]
        (let [next-entry (.-entry selected)]
          (envelope-captura-raid pedido
                        (if next-entry
                          (.scopeCommands raid-pending
                            (.formatRaidCaptureUi jvm-present
                              (.scoped raid-pending raid-ui next-entry) prefix
                              #js {:afterFrambo true}) prefix next-entry)
                          (str "🍓 Frambo preparada. Consulte novamente as capturas."
                               "\n" (.formatList raid-pending raid-ui prefix)))
                        raid-ui (if next-entry (.refsForEntry raid-pending next-entry)
                                    (.refsForList raid-pending raid-ui)))))

      (= "capturar" sub)
      (p/let [raid-data (desempenho/medir! ctx "pokemon_jvm_raid_active"
                           #(.getActiveRaid jvm #js {:chatId chat-id :playerId player-id}))
              choice (escolher-captura-raid! raid-data resto prefix pedido)
              entry (.-entry choice)
              raid (.-raid entry)
              tokens (vec (array-seq (.-tokens choice)))]
        (if (empty? tokens)
          (envelope-captura-raid pedido
                        (.scopeCommands raid-pending
                          (.formatRaidCaptureUi jvm-present
                            (.scoped raid-pending raid-data entry) prefix)
                          prefix entry) raid-data (.refsForEntry raid-pending entry))
          (let [tokens (->> tokens (map str) (remove str/blank?) vec)
                frambo? (boolean (some #(contains? #{"frambo" "framb" "razz"}
                                                   (str/lower-case %))
                                       tokens))
                bola (->> tokens
                          (remove #(contains? #{"frambo" "framb" "razz"}
                                              (str/lower-case %)))
                          (str/join " "))
                _ (when (str/blank? bola)
                    (throw (erro-contrato
                            (str "❓ Use " prefix
                                 " raid capturar 1|2|3"
                                 " (ou pokebola|grande-bola|ultra-bola)"))))]
            (p/let [ativo (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
                    _ (validar-captura-writer! raid-data ativo)
                    ;; Recibo independente da seleção implícita: replay não pode
                    ;; gastar outra bola se outra captura tornou-se a única.
                    op-id (.stableOperationId jvm-transport
                                              (:requestId pedido)
                                              (str "raid-cap:selected:"
                                                   bola (when frambo? ":frambo")))
                    data (desempenho/medir! ctx "pokemon_jvm_raid_capture"
                           #(.raidCapture jvm
                              (clj->js (cond-> {:chatId chat-id
                                                :playerId player-id
                                                :saveId (.-activeSaveId ativo)
                                                :fenceGeneration (.-fenceGeneration ativo)
                                                :operationId op-id
                                                :raidId (.-raidId raid)
                                                :bola bola}
                                         frambo? (assoc :frambo true)))))
                    img (render-seguro! ctx "pokemon_jvm_media_raid_cap"
                          #(.renderCaptureBall jvm-media
                              #js {:bola (or (.-bola data) "pokebola")
                                   :capturou (boolean (.-capturou data))
                                   :fugiu false
                                   :pokemon (.-chefe data)}))]
              (envelope-captura-raid pedido
                            (.scopeCommands raid-pending
                              (append-trainer-level-ups
                               (.formatRaidCapture jvm-present data prefix) data)
                              prefix entry) raid-data (.refsForEntry raid-pending entry) img)))))

      
      (or (= "liberar" sub) (= "libera" sub) (= "soltar" sub))
      (p/let [raid-data (desempenho/medir! ctx "pokemon_jvm_raid_active"
                           #(.getActiveRaid jvm #js {:chatId chat-id :playerId player-id}))
              choice (escolher-captura-raid! raid-data resto prefix pedido)
              entry (.-entry choice)
              raid (.-raid entry)
              _ (when (seq (array-seq (.-tokens choice)))
                  (throw (erro-contrato "❓ Use raid liberar seguido somente do código.")))
              ativo (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
              _ (validar-captura-writer! raid-data ativo)
              op-id (.stableOperationId jvm-transport
                                        (:requestId pedido)
                                        "raid-release:selected")
              data (desempenho/medir! ctx "pokemon_jvm_raid_release"
                     #(.raidRelease jvm
                        #js {:chatId chat-id
                             :playerId player-id
                             :saveId (.-activeSaveId ativo)
                             :fenceGeneration (.-fenceGeneration ativo)
                             :operationId op-id
                             :raidId (.-raidId raid)}))]
        (envelope-jvm pedido (.formatRaidRelease jvm-present data prefix)))

(or (= "ajuda" sub) (= "help" sub) (= "?" sub))
      (envelope-jvm pedido (.formatHelp jvm-present "raid" prefix))

      :else
      (envelope-jvm pedido
                    (str "❓ Comando de raid não reconhecido.\n"
                         "Use " prefix " ajuda raid para consultar os comandos disponíveis.")))))

(defn- lado-pvp
  "Retorna \"x\"|\"o\"|nil a partir de jogadores no DTO da batalha."
  [battle player-id]
  (let [jog (some-> battle .-jogadores)
        ;; DTO pode expor suaVez; prioriza jogadores canônicos.
        x-id (when jog (or (.-x jog) (aget jog "x")))
        o-id (when jog (or (.-o jog) (aget jog "o")))]
    (cond
      (and player-id (= player-id x-id)) "x"
      (and player-id (= player-id o-id)) "o"
      :else nil)))

(defn- sua-vez-pvp?
  [battle player-id]
  (let [side (lado-pvp battle player-id)
        vez (some-> battle .-vez)]
    (boolean (or (true? (some-> battle .-suaVez))
                 (and side vez (= side vez))))))

(defn- turno-apresentado [texto battle player-id]
  (.withBattleTurnMention jvm-present texto battle player-id))

(defn- envelope-turno [pedido present imagem]
  (envelope-jvm pedido (.-text present) imagem (js->clj (.-mentions present))))

(defn- envelope-jvm-pvp [pedido texto imagem battle]
  (envelope-turno pedido (turno-apresentado texto battle nil) imagem))

(defn- lado-vez-pvp
  "Lado canônico de quem deve jogar agora (\"x\"|\"o\"|nil)."
  [battle]
  (let [vez (some-> battle .-vez)]
    (when (or (= vez "x") (= vez "o")) vez)))

(defn- hp-js
  "Par {atual,max} a partir do DTO de batalha (mapa :hp ou hpAtual no Pokémon)."
  [pokemon side-hp]
  (let [max-hp (some-> pokemon .-hp)
        atual (or (some-> pokemon .-hpAtual)
                  (when (number? side-hp) side-hp)
                  (when (and side-hp (.-atual side-hp)) (.-atual side-hp))
                  max-hp)]
    (when (and (number? max-hp) (pos? max-hp) (number? atual))
      #js {:atual atual :max max-hp})))

(defn- render-arena-pvp!
  "Arena estilo caça com assentos fixos: X à esquerda, O à direita.
   Nunca espelha por turno — evita barras/sprites trocando de lugar."
  [ctx battle _side {:keys [texto efeito mostrar-entrada?]}]
  (let [hp (some-> battle .-hp)
        px (.-pokemonX battle)
        po (.-pokemonO battle)
        hp-x (hp-js px (when hp (or (.-x hp) (aget hp "x"))))
        hp-o (hp-js po (when hp (or (.-o hp) (aget hp "o"))))
        nomes (some-> battle .-nomes)
        rotulo-x (or (when nomes (or (.-x nomes) (aget nomes "x")))
                     (some-> px .-nome))
        rotulo-o (or (when nomes (or (.-o nomes) (aget nomes "o")))
                     (some-> po .-nome))]
    (render-seguro! ctx "pokemon_jvm_media_pvp"
      #(.renderHuntArena jvm-media
          #js {:area (or (some-> battle .-area)
                         #js {:id "pvp" :nome "PvP" :emoji "⚔️"})
               :pokemonX px
               :pokemonO po
               :fugiu false
               :aguardandoCaptura false
               :caption texto
               :efeito efeito
               :mostrarEntrada (boolean mostrar-entrada?)
               :hpX hp-x
               :hpO hp-o
               :rotuloX rotulo-x
               :rotuloO rotulo-o}))))

(defn- responder-pvp!
  "Texto + arena + @vez. `entrada?` true quando o 2º aceita / luta começa."
  [ctx pedido battle player-id {:keys [entrada? efeito]}]
  (let [prefix (str config/prefix "pk")
        side (lado-pvp battle player-id)
        texto (.formatPvpBattle jvm-present battle prefix
                                #js {:mySide side
                                     :suaVez (sua-vez-pvp? battle player-id)
                                     :playerName nil})]
    (p/let [img (render-arena-pvp! ctx battle (lado-vez-pvp battle)
                                   {:texto texto
                                    :efeito efeito
                                    :mostrar-entrada? (boolean entrada?)})]
      (envelope-jvm-pvp pedido texto img battle))))

(defn- confirmar-turno-pvp!
  [jvm ctx pedido chat-id player-id battle
   {:keys [action move-index item-id collection-index]}]
  (let [prefix (str config/prefix "pk")
        side0 (lado-pvp battle player-id)]
    (cond
      (nil? side0)
      (p/resolved (envelope-jvm pedido "❓ Você não está nesta batalha PvP."))

      (not (sua-vez-pvp? battle player-id))
      (responder-pvp! ctx pedido battle player-id {:entrada? false})

      :else
      (p/let [ativo (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
              op-suffix (cond
                          (= action "attack") (str "atk:" (or move-index 0))
                          (= action "defend") "def"
                          (= action "item") (str "item:" (or item-id "?"))
                          (= action "switch") (str "switch:" collection-index)
                          :else (str action))
              op-id (.stableOperationId jvm-transport
                                        (:requestId pedido)
                                        (str "pvp-turn:"
                                             (.-battleId battle) ":"
                                             (or (.-turnIndex battle) 0) ":"
                                             op-suffix))
              body (clj->js (cond-> {:chatId chat-id
                                     :playerId player-id
                                     :saveId (.-activeSaveId ativo)
                                     :fenceGeneration (.-fenceGeneration ativo)
                                     :operationId op-id
                                     :battleId (.-battleId battle)
                                     :expectedTurnIndex (or (.-turnIndex battle) 0)
                                     :action action}
                              (some? move-index) (assoc :moveIndex move-index)
                              (some? item-id) (assoc :itemId item-id)
                              (some? collection-index) (assoc :collectionIndex collection-index)))
              data (desempenho/medir! ctx "pokemon_jvm_pvp_turn"
                     #(.confirmPvpTurn jvm body))
              b (.-battle data)
              side (or (lado-pvp b player-id) side0)
              sua-vez? (sua-vez-pvp? b player-id)
              texto (append-trainer-level-ups
                     (.formatPvpTurn jvm-present data prefix
                                    #js {:mySide side
                                         :suaVez sua-vez?
                                         :rewards (.-rewards data)}) data)
              efeito (.efeitoDeTurno jvm-media data)
              img (render-arena-pvp! ctx b side
                                     {:texto texto
                                      :efeito efeito
                                      :mostrar-entrada? (= action "switch")})]
        (envelope-jvm-pvp pedido texto img b)))))

(defn- confirmar-turno-encontro!
  "Turno de caça/ginásio: attack | defend | item. TX JVM antes da mídia."
  [jvm ctx pedido chat-id player-id encontro
   {:keys [action move-index item-id]}]
  (p/let [ativo (consultar-writer-turno! jvm ctx chat-id player-id)
          op-suffix (cond
                      (= action "attack") (str "atk:" (or move-index 0))
                      (= action "switch") (str "sw:" (or move-index 0))
                      (= action "defend") "def"
                      (= action "item") (str "item:" (or item-id "?"))
                      :else (str action))
          op-id (.stableOperationId jvm-transport
                                    (:requestId pedido)
                                    (str "battle-turn:"
                                         (.-battleId encontro) ":"
                                         (.-turnIndex encontro) ":"
                                         op-suffix))
          body (clj->js (cond-> {:chatId chat-id
                                 :playerId player-id
                                 :saveId (.-activeSaveId ativo)
                                 :fenceGeneration (.-fenceGeneration ativo)
                                 :operationId op-id
                                 :battleId (.-battleId encontro)
                                 :expectedTurnIndex (.-turnIndex encontro)
                                 :action action}
                          (some? move-index) (assoc :moveIndex move-index)
                          (some? item-id) (assoc :itemId item-id)))
          data (desempenho/medir! ctx "pokemon_jvm_battle_turn"
                 #(.confirmBattleTurn jvm body))
          texto (append-trainer-level-ups
                 (.formatBattleTurn jvm-present data (str config/prefix "pk")) data)
          b (.-battle data)
          present (turno-apresentado texto b player-id)
          fugiu? (= "flee" (or (.-outcome data) (some-> b .-outcome)))
          egg-img (when (.shouldRenderEggGrant jvm-present data)
                    (render-seguro! ctx "pokemon_jvm_media_egg_grant"
                      #(.renderEggGrantCard jvm-media data
                         #js {:filename "ovo.png"
                              :category (.eggGrantCategory jvm-present data)})))
          venceu? (or (= "win" (or (.-outcome data) (some-> b .-outcome)))
                      (true? (some-> data .-gymResolve .-venceu)))
          gym? (or (= "gym" (some-> b .-kind))
                   (some-> b .-gymId) (.-gymId encontro))
          champion-img (when (.isKantoChampionVictory jvm-present data encontro)
                         (render-seguro! ctx "pokemon_jvm_media_kanto_champion"
                           #(.renderKantoChampionCard jvm-media
                              (or (some-> data .-gymResolve .-campeao .-nome)
                                  (:playerName pedido)))))
          elite-stage (.eliteVictoryStage jvm-present data encontro)
          elite-img (when elite-stage
                      (render-seguro! ctx "pokemon_jvm_media_elite_victory"
                        #(.renderEliteVictoryCard gym-cards (.-count elite-stage))))
          milestone-img (or champion-img elite-img)
          img (or milestone-img egg-img
                  (when venceu?
                    (render-seguro! ctx "pokemon_jvm_media_conquista"
                      #(.renderBattleConquista jvm-media (if gym? "gym" "wild")
                         (or (some-> b .-pokemonO) (.-pokemonO encontro)))))
                  (render-seguro! ctx "pokemon_jvm_media_turn"
                    #(.renderHuntArena jvm-media
                    #js {:area (or (some-> b .-area) (.-area encontro))
                         :gymId (or (some-> b .-gymId) (.-gymId encontro))
                         :pokemonX (or (some-> b .-pokemonX) (.-pokemonX encontro))
                         :pokemonO (or (some-> b .-pokemonO) (.-pokemonO encontro))
                         :fugiu fugiu?
                         :aguardandoCaptura
                         (boolean (or (.-aguardandoCaptura data)
                                      (some-> b .-aguardandoCaptura)))
                         :caption texto
                         :efeito (.efeitoDeTurno jvm-media data)
                         :mostrarEntrada false})))]
    (let [envelope (envelope-turno pedido present img)]
      (when (and milestone-img egg-img)
        (.push (.-messages envelope)
               (aget (.-messages (envelope-jvm pedido "🥚 Ovo recebido!" egg-img)) 0)))
      envelope)))

(defn- escolha-ataque
  "Número digitado → índice do mesmo slot. Nunca devolve o golpe 1 por omissão."
  [tokens {:keys [prefix scope moves]}]
  (let [opts #js {}]
    (when prefix (aset opts "prefix" prefix))
    (when scope (aset opts "scope" scope))
    (when moves (aset opts "moves" moves))
    (js->clj (.resolveAttackChoice jvm-present (clj->js (vec tokens)) opts)
             :keywordize-keys true)))

(defn- indices-time-ginasio [raw usage]
  (let [tokens (vec (remove str/blank? (str/split raw #"[,\s]+")))
        nums (mapv #(js/Number %) tokens)]
    (when-not (and (= 3 (count nums)) (= 3 (count (set nums)))
                   (every? #(re-matches #"[1-9][0-9]*" %) tokens)
                   (every? js/Number.isSafeInteger nums))
      (throw (erro-contrato usage)))
    (mapv dec nums)))

(defn- atacar-ginasio!
  "Comando do menu (`!pk gym atk N`) no encontro de ginásio já aberto."
  [jvm ctx pedido chat-id player-id resto prefix]
  (let [sintaxe (escolha-ataque (into ["gym" "atk"] resto)
                                {:prefix prefix :scope "gym"})]
    (if-not (:ok sintaxe)
      (p/resolved (envelope-jvm pedido (:message sintaxe)))
      (p/let [enc (desempenho/medir! ctx "pokemon_jvm_encounter"
                     #(.getEncounter jvm #js {:chatId chat-id :playerId player-id}))
              encontro (some-> enc .-encounter)]
        (if (and encontro (#{"elite" "campeao"} (str (.-modo encontro))))
          (envelope-jvm pedido
                        (str "❓ Esta batalha não é de ginásio.\n`"
                             prefix " " (.-modo encontro) " atk 1`"))
          (if-not (and encontro
                     (.-active encontro)
                     (or (= "gym" (str (.-kind encontro))) (.-gymId encontro))
                     (not (.-aguardandoCaptura encontro)))
          (envelope-jvm pedido
                        (str "❓ Não há ginásio em andamento.\n"
                             "Nenhum golpe foi executado.\n"
                             "Comece com `" prefix " gym desafiar <pedra|agua|eletrico|planta|fogo>`."))
          (let [escolha (escolha-ataque
                         (into ["gym" "atk"] resto)
                         {:prefix prefix
                          :scope "gym"
                          :moves (some-> encontro .-pokemonX .-golpes)})]
            (if-not (:ok escolha)
              (envelope-jvm pedido (:message escolha))
              (confirmar-turno-encontro!
               jvm ctx pedido chat-id player-id encontro
               {:action "attack" :move-index (:moveIndex escolha)})))))))))

(defn- normalizar-missao-token
  "Remove acentos/caixa — aceita diaria(s), semanal(is), evento(s)."
  [s]
  (-> (str (or s ""))
      str/lower-case
      (.normalize "NFD")
      (str/replace #"[\u0300-\u036f]" "")
      str/trim))

(defn- executar-missoes-jvm!
  "Consulta e resgate de missões; período, prêmio e estado pertencem ao Core."
  [jvm ctx pedido chat-id player-id resto]
  (let [prefix (str config/prefix "pk")
        primeiro (normalizar-missao-token (first resto))
        diarias? (contains? #{"diaria" "diarias" "dia" "daily"} primeiro)
        semanais? (contains? #{"semanal" "semanais" "semana" "weekly"} primeiro)
        eventos? (contains? #{"evento" "eventos" "event"} primeiro)
        acao (if (or diarias? semanais? eventos?) (second resto) (first resto))
        scope (cond semanais? "weekly" diarias? "daily" eventos? "event" :else "all")]
    (p/let [missoes (desempenho/medir! ctx "pokemon_jvm_missions"
                         #(.getMissions jvm #js {:chatId chat-id :playerId player-id}))]
      (if-not (= "resgatar" (normalizar-missao-token acao))
        (p/let [texto (.formatMissions jvm-present missoes scope prefix)
                img (render-seguro! ctx "pokemon_jvm_media_missao"
                      #(.renderStaticAsset jvm-media "missao"
                                           #js {:filename "missao.png"}))]
          (envelope-jvm pedido texto img))
        (if eventos?
          (let [selector (not-empty (normalizar-missao-token (nth resto 2 nil)))
                ativos (filter #(if selector
                                  (and (= selector (or (:claim-command %) (:claimCommand %))) (true? (:claimable %)))
                                  (or (= "active" (:status %)) (true? (:available %))))
                               (js->clj (or (.-events missoes) #js []) :keywordize-keys true))
                ;; Preferir ocorrência temática (tem occurrence-id); legado Novo Recomeço não.
                occ-id (some (fn [ev]
                               (or (:occurrence-id ev) (:occurrenceId ev)))
                             ativos)]
            (if-not occ-id
              (envelope-jvm pedido
                            (str (if selector "🎁 Não há missão do evento selecionado disponível para resgatar. "
                                           "🎉 Nenhum evento temático ativo para resgatar. ")
                                 "Consulte `" prefix " missoes evento`."))
              (p/let [ativo (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
                      op-id (.stableOperationId jvm-transport (:requestId pedido)
                                                 (str "mission-claim:event:" occ-id))
                      data (desempenho/medir! ctx "pokemon_jvm_mission_claim_event"
                             #(.claimEventMissions jvm #js {:chatId chat-id :playerId player-id
                                                            :saveId (.-activeSaveId ativo)
                                                            :fenceGeneration (.-fenceGeneration ativo)
                                                            :operationId op-id
                                                            :occurrenceId occ-id}))
                      texto (append-trainer-level-ups
                             (.formatMissionClaim jvm-present data "event" prefix) data)
                      img (when (.shouldRenderEggGrant jvm-present data)
                            (render-seguro! ctx "pokemon_jvm_media_egg_grant"
                              #(.renderEggGrantCard jvm-media data
                                 #js {:filename "ovo.png"
                                      :category (.eggGrantCategory jvm-present data)})))]
                (envelope-jvm pedido texto img))))
          (p/let [ativo (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
                  weekly? semanais?
                  group (if weekly? (.-weekly missoes) (.-daily missoes))
                  previous? (= "anterior" (normalizar-missao-token (if (or diarias? semanais?) (nth resto 2 nil) (second resto))))
                  period (if previous? (some-> group .-grace .-period) (.-period group))
                  op-id (.stableOperationId jvm-transport (:requestId pedido)
                                              (str "mission-claim:" (if weekly? "weekly:" "daily:") period))
                  data (if-not period #js {:empty true}
                         (desempenho/medir! ctx "pokemon_jvm_mission_claim"
                         #(if weekly?
                            (.claimWeeklyMissions jvm #js {:chatId chat-id :playerId player-id
                                                           :saveId (.-activeSaveId ativo)
                                                           :fenceGeneration (.-fenceGeneration ativo)
                                                           :operationId op-id :period period})
                            (.claimDailyMissions jvm #js {:chatId chat-id :playerId player-id
                                                          :saveId (.-activeSaveId ativo)
                                                          :fenceGeneration (.-fenceGeneration ativo)
                                                          :operationId op-id :period period}))))
                  texto (append-trainer-level-ups
                         (.formatMissionClaim jvm-present data
                                             (if weekly? "weekly" "daily") prefix) data)
                  img (when (.shouldRenderEggGrant jvm-present data)
                        (render-seguro! ctx "pokemon_jvm_media_egg_grant"
                          #(.renderEggGrantCard jvm-media data
                             #js {:filename "ovo.png"
                                  :category (.eggGrantCategory jvm-present data)})))]
            (envelope-jvm pedido texto img)))))))

(defn- nome-presente!
  [message target]
  (com-limite
   (fn []
     (let [client @cliente-whatsapp
           lookup (cond
                    (and client (fn? (.-getContactById client)))
                    (.getContactById client target)

                    (fn? (.-getMentions message))
                    (.getMentions message)

                    :else nil)]
       (p/let [contacts lookup]
         (.giftRecipientName jvm-present target contacts))))
   650 ""))

(defn- executar-presente-jvm!
  [jvm message ctx pedido chat-id player-id]
  (let [target (first (get-in pedido [:context :mentionedIds]))]
    (when (str/blank? (str target))
      (throw (erro-contrato (str "🎁 Use " config/prefix "presente @amigo."))))
    (p/let [ativo (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
            op-id (.stableOperationId jvm-transport (:requestId pedido) (str "gift-send:" target))
            data (desempenho/medir! ctx "pokemon_jvm_gift_send"
                   #(.sendGift jvm #js {:chatId chat-id :playerId player-id
                                         :saveId (.-activeSaveId ativo)
                                         :fenceGeneration (.-fenceGeneration ativo)
                                         :operationId op-id :targetPlayerId target}))
            ;; Só depois de confirmar o envio. Nome e mídia não alteram a transação.
            [nome img] (p/all [(nome-presente! message target)
                                (render-seguro! ctx "pokemon_jvm_media_gift"
                                  #(.renderGiftCard jvm-media))])]
      (envelope-jvm pedido (.formatGift jvm-present data (str config/prefix "presente") nome) img))))

(defn- executar-jvm! [message ctx pedido args]
  ;; Identidade só do contexto WhatsApp; formatação/mídia só no Node.
  ;; Gameplay (JVM) completa antes de qualquer composição de imagem.
  (let [jvm (cliente-jvm!)
        chat-id (:chatId pedido)
        player-id (:playerId pedido)
        player-name (:playerName pedido)
        primeiro (str (or (first args) ""))
        ;; !pk 1‥4 → atacar com o índice preservado em resto.
        primeiro-arg (str/lower-case (str (or (first args) "")))
        trade? (contains? #{"troca" "trocas"} primeiro-arg)
        recovery? (= "recuperar" primeiro-arg)
        save-management? (contains? #{"novo" "renomear"} primeiro-arg)
        ;; A negociação só é exposta por !pk troca(s). O token já vem nos args
        ;; recebidos de pokemon/jogar e não integra o contrato HTTP.
        trade-args (cond
                     (= "trocas" primeiro-arg) []
                     trade? (vec (rest args))
                     :else args)
        help-req (.resolveHelpRequest jvm-present (clj->js args))
        scoped (when (and (not trade?) (not recovery?) (not help-req) (not save-management?))
                 (.resolveScopedCommand jvm-present (clj->js args)))
        resolved-cmd (cond
                       trade? nil
                       recovery? nil
                       help-req "ajuda"
                       save-management? "save-management"
                       scoped (.-cmd scoped)
                       :else (.resolveCommand jvm-present (clj->js args)))
        battle-scope (when scoped (some-> (.-scope scoped) str))
        cmd (if (and (= "time" resolved-cmd)
                     (contains? #{"salvar" "usar" "ver" "excluir" "apagar" "remover"}
                                (str/lower-case (str (or (first (rest args)) "")))))
              "times"
              resolved-cmd)
        ;; resto: para escopo raid, TODOS os tokens após raid/raide (entrar/abrir/…).
        ;; para cacar/pvp com ação, tokens após a ação (ex.: cacar atacar 1 → [1]).
        resto (cond
                (re-matches #"[1-4]" primeiro)
                [primeiro]

                (and scoped (.-resto scoped))
                (mapv str (js->clj (.-resto scoped)))

                :else
                (let [consumed (if (= "pocao-maxima" cmd)
                                 (max 1 (.maxPotionTokenCount jvm-present (clj->js args)))
                                 1)]
                  (vec (drop consumed args))))]
    (if (and help-req (not recovery?))
      (let [tema (or (.-topic help-req) "")
            texto (.formatHelp jvm-present tema (str config/prefix "pk"))]
        (p/let [envelope (case (.resolveHelpTopic jvm-present tema)
                           "ginasio" (envelope-ginasio! ctx pedido texto "help")
                           "liga" (envelope-ginasio! ctx pedido texto "league")
                           "elite" (envelope-ginasio! ctx pedido texto "elite")
                           "campeao" (envelope-ginasio! ctx pedido texto "campeao")
                           (envelope-jvm pedido texto))]
          (entregar-envelope-jvm! message ctx pedido envelope)))
    (if recovery?
      (p/let [sub (str/lower-case (str (or (second args) "")))
              texto
              (cond
                (contains? #{"confirmar" "confirm"} sub)
                (p/let [data (.confirmRecovery jvm #js {:chatId chat-id :playerId player-id})]
                  (str "✅ Solicitação confirmada (" (or (.-choice data) "?") ").\n"
                       "Status: aguardando importação administrativa.\n"
                       "Nenhum save foi importado ou ativado ainda.\n"
                       "Depois da importação use !pk saves / !pk save."))

                (str/blank? sub)
                (p/let [data (.getRecoveryAvailable jvm #js {:chatId chat-id :playerId player-id})
                        ready? (boolean (.-catalogReady data))
                        versoes (array-seq (or (.-versions data) #js []))
                        disponiveis (array-seq (or (.-available data) #js []))]
                  (if-not ready?
                    (str "🗂️ Recuperação histórica indisponível no momento.\n"
                         "O catálogo offline autorizado ainda não foi carregado.\n"
                         "Nenhum progresso foi alterado.")
                    (if (empty? versoes)
                      (str "🗂️ Nenhum save histórico V1/V2 vinculado com segurança à sua conta.\n"
                           "A identidade vem só do WhatsApp (chat + jogador); "
                           "não use IDs digitados.\n"
                           "Nenhum progresso foi alterado.")
                      (str "🗂️ SAVES HISTÓRICOS DISPONÍVEIS\n"
                           (str/join "\n"
                                     (map (fn [p]
                                            (str "• " (str/upper-case (str (or (.-version p) "?")))
                                                 " → slot " (or (.-slotId p) "?")
                                                 " | Pokémon: " (or (.-pokemonCount p) 0)
                                                 (when (some? (.-coins p))
                                                   (str " | moedas: " (.-coins p)))))
                                          disponiveis))
                           (when (.-aliasApplied data)
                             "\n(identidade histórica resolvida via alias autorizado)")
                           "\n\nUse !pk recuperar v1, !pk recuperar v2 ou !pk recuperar ambos.\n"
                           "Depois: !pk recuperar confirmar\n"
                           "A importação final é administrativa; o save ativo não muda."))))

                (contains? #{"v1" "v2" "ambos" "both"} sub)
                (let [choice (if (= sub "ambos") "both" (if (= sub "both") "both" sub))]
                  (p/let [data (.requestRecovery jvm #js {:chatId chat-id
                                                          :playerId player-id
                                                          :choice choice})
                          selected (array-seq (or (.-selected data) #js []))]
                    (str "🗂️ Prévia " (str/upper-case (str (or (.-choice data) choice)))
                         " registrada.\n"
                         (str/join "\n"
                                   (map (fn [p]
                                          (str "• " (str/upper-case (str (or (.-version p) "?")))
                                               " | Pokémon: " (or (.-pokemonCount p) 0)))
                                        selected))
                         "\n\nConfirme com !pk recuperar confirmar (válido por ~10 min).\n"
                         "Nenhum save foi importado ou ativado.")))

                :else
                (p/resolved "❓ Use !pk recuperar, !pk recuperar v1|v2|ambos ou !pk recuperar confirmar."))]
        (entregar-envelope-jvm! message ctx pedido (envelope-jvm pedido texto)))
      (if trade?
      (p/let [envelope
              (let [prefix (str config/prefix "pk")
                    sub (str/lower-case (str (or (first trade-args) "")))
                    rest-args (vec (rest trade-args))
                    op-id (fn [suffix] (.stableOperationId jvm-transport (:requestId pedido) suffix))
                    ativo! #(.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
                    col! #(.getCollection jvm #js {:chatId chat-id :playerId player-id})
                    indice-poke! (fn [texto col]
                                   (let [arr (or (.-collection col) #js [])
                                         idx (parse-indice-1based texto (alength arr))]
                                     (when (nil? idx)
                                       (throw (erro-contrato "❓ Índice de Pokémon inválido.")))
                                     (aget arr idx)))
                    resolver-ref! (fn [acao raw]
                                    (p/let [listed (.listTrades jvm #js {:chatId chat-id :playerId player-id})
                                            trades (or (.-trades listed) #js [])
                                            token (trade-ref-arg raw)]
                                      (if token
                                        token
                                        (if-let [unica (escolher-trade-unica trades player-id acao)]
                                          (or (trade-token-publico unica)
                                              (str (or (.-id unica) (.-tradeId unica))))
                                          (throw (erro-contrato
                                                  (str "❓ Informe o número da proposta: `"
                                                       prefix " troca " acao " <n>`.\n"
                                                       "Veja as pendentes com `" prefix " trocas`.")))))))
                    body-op (fn [action trade-id]
                              (p/let [a (ativo!)]
                                #js {:chatId chat-id :playerId player-id :tradeId trade-id
                                     :saveId (.-activeSaveId a) :fenceGeneration (.-fenceGeneration a)
                                     :operationId (op-id action)}))]
                (cond
                  (or (str/blank? sub) (= sub "lista") (= sub "listar"))
                  (p/let [data (.listTrades jvm #js {:chatId chat-id :playerId player-id})]
                    (envelope-jvm pedido (.formatTradeList jvm-present (.-trades data) #js {:prefix prefix})))

                  (= sub "aceitar")
                  (p/let [ref (resolver-ref! "aceitar" (first rest-args))
                          b (body-op "trade-accept" ref)
                          data (.acceptTrade jvm b)
                          texto (.formatTradeAccepted jvm-present data #js {:prefix prefix})]
                    (envelope-jvm pedido texto nil
                                  (array-seq (.tradeMentions jvm-present
                                                             (or (.-playerA data) (.-player-a data))
                                                             (or (.-playerB data) (.-player-b data))
                                                             player-id))))

                  (= sub "confirmar")
                  (p/let [ref (resolver-ref! "confirmar" (first rest-args))
                          b (body-op "trade-complete" ref)
                          data (.completeTrade jvm b)
                          texto (.formatTradeCompleted jvm-present data #js {:prefix prefix})]
                    (envelope-jvm pedido texto nil
                                  (array-seq (.tradeMentions jvm-present
                                                             (or (.-playerA data) (.-player-a data))
                                                             (or (.-playerB data) (.-player-b data))
                                                             player-id))))

                  (= sub "recusar")
                  (p/let [ref (resolver-ref! "recusar" (first rest-args))
                          b (body-op "trade-refuse" ref)
                          data (.refuseTrade jvm b)]
                    (envelope-jvm pedido (.formatTradeRefused jvm-present data)))

                  (= sub "cancelar")
                  (p/let [ref (resolver-ref! "cancelar" (first rest-args))
                          b (body-op "trade-cancel" ref)
                          data (.cancelTrade jvm b)]
                    (envelope-jvm pedido (.formatTradeCancelled jvm-present data)))

                  (and (= 3 (count trade-args)) (re-matches #"[1-9][0-9]*" (first trade-args)))
                  (let [[meu outro] trade-args
                        mentions (vec (get-in pedido [:context :mentionedIds]))
                        target (first mentions)]
                    (when-not (= 1 (count mentions))
                      (throw (erro-contrato "❓ Mencione exatamente um treinador.")))
                    (p/let [a (ativo!) ca (col!)
                            at (.getActiveSave jvm #js {:chatId chat-id :playerId target})
                            ct (.getCollection jvm #js {:chatId chat-id :playerId target})
                            poke-a (indice-poke! meu ca)
                            poke-b (indice-poke! outro ct)
                            ;; Bridge JVM serializa `:id-pokemon` → `idPokemon`.
                            ;; Sem esse campo a proposta nasce só com nomes e
                            ;; `troca confirmar` estoura internal_error na bridge.
                            pokemon-a (or (.-idPokemon poke-a) (.-pokemonId poke-a)
                                          (aget poke-a "id-pokemon")
                                          (.-id poke-a) (.-uuid poke-a))
                            pokemon-b (or (.-idPokemon poke-b) (.-pokemonId poke-b)
                                          (aget poke-b "id-pokemon")
                                          (.-id poke-b) (.-uuid poke-b))
                            _ (when (or (str/blank? (str pokemon-a))
                                        (str/blank? (str pokemon-b)))
                                (throw (erro-contrato
                                        "❓ Não consegui identificar os Pokémon da troca. Atualize a coleção com !pk e tente de novo.")))
                            nome-a (nome-pokemon-colecao poke-a)
                            nome-b (nome-pokemon-colecao poke-b)
                            body (clj->js {:chatId chat-id :playerId player-id
                                           :playerA player-id :playerB target
                                           :saveA (.-activeSaveId a) :saveB (.-activeSaveId at)
                                           :fenceGeneration (.-fenceGeneration a)
                                           :fenceA (.-fenceGeneration a) :fenceB (.-fenceGeneration at)
                                           :pokemonA pokemon-a :pokemonB pokemon-b
                                           :operationId (op-id (str "trade-create:" target ":" meu ":" outro))})
                            _ (when nome-a (aset body "pokemonAName" nome-a))
                            _ (when nome-b (aset body "pokemonBName" nome-b))
                            data (.createTrade jvm body)
                            texto (.formatTradeCreated jvm-present data
                                                       #js {:prefix prefix
                                                            :fromPlayerId player-id
                                                            :toPlayerId target})]
                      (envelope-jvm pedido texto nil [player-id target])))

                  :else
                  (throw (erro-contrato
                          (str "❓ Use `" prefix " troca <seu nº> <nº do outro> @treinador`\n"
                               "ou `" prefix " troca aceitar|confirmar|recusar|cancelar <n>`\n"
                               "ou `" prefix " trocas`.")))))]
        (entregar-envelope-jvm! message ctx pedido envelope))
      (if-not cmd
      (entregar-envelope-jvm!
       message ctx pedido
       (envelope-jvm pedido (.formatUnavailable jvm-present (str/join " " args))))
      (p/let [envelope
              (case cmd
                "ajuda"
                (envelope-jvm pedido
                              (.formatHelp jvm-present
                                           (str (or (some-> help-req .-topic) ""))
                                           (str config/prefix "pk")))

                "amizade"
                (p/let [ativo (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
                        texto (first resto)
                        idx (parse-indice-1based (or texto "1") 999999)
                        data (.getFriendship jvm #js {:chatId chat-id :playerId player-id
                                                      :saveId (.-activeSaveId ativo) :collectionIndex idx})]
                  (envelope-jvm pedido (.formatFriendship jvm-present data)))

                "conquistas"
                (p/let [ativo (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
                        data (desempenho/medir! ctx "pokemon_jvm_conquistas"
                               #(.getTitles jvm #js {:chatId chat-id :playerId player-id :saveId (.-activeSaveId ativo)}))]
                  (envelope-cards-perfil! ctx pedido "conquistas" data
                                         (.formatAchievements jvm-present data (str config/prefix "pk"))))

                "titulo"
                (let [prefix (str config/prefix "pk")
                      tokens (vec resto)
                      equipar? (= "equipar" (str/lower-case (str (first tokens))))
                      numero (when (= (count tokens) (if equipar? 2 1))
                               (str (last tokens)))]
                  (cond
                    (empty? tokens)
                    (p/let [ativo (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
                            data (.getTitles jvm #js {:chatId chat-id :playerId player-id :saveId (.-activeSaveId ativo)})]
                      (envelope-cards-perfil! ctx pedido "titulos" data
                                             (.formatTitles jvm-present data prefix)))

                    (and numero (re-matches #"[1-9][0-9]?" numero))
                    (let [idx (dec (js/parseInt numero 10))]
                      (p/let [ativo (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
                              data (.selectTitle jvm #js {:chatId chat-id :playerId player-id :saveId (.-activeSaveId ativo)
                                                          :fenceGeneration (.-fenceGeneration ativo)
                                                          :titleIndex idx
                                                          :operationId (.stableOperationId jvm-transport (:requestId pedido) (str "title:" numero))})]
                        (envelope-jvm pedido (str "🏷️ Título equipado: *" (or (.-label data) (.-title data)) "*."
                                                  "\n\n📌 `" prefix " treinador` — veja no seu perfil."))))

                    :else
                    (envelope-jvm pedido (str "❓ Use `" prefix " títulos` para ver a lista ou `"
                                              prefix " título equipar <número>` para trocar."))))

                "professor"
                (let [prefix (str config/prefix "pk")
                      sub (str/lower-case (str (or (first resto) "")))
                      restp (vec (rest resto))
                      ;; !pk professor enviar 1 | 1,2,3 → índices 0-based da coleção.
                      idxs-enviar
                      (when (= sub "enviar")
                        (->> (str/split (str/join " " restp) #"[,\s]+")
                             (map #(js/parseInt % 10))
                             (filter #(and (not (js/isNaN %)) (pos? %)))
                             (map dec)
                             distinct
                             sort
                             vec))
                      numero (cond
                               (= sub "usar") (first restp)
                               (= sub "confirmar") (first restp)
                               :else nil)
                      idx-usar (let [n (js/parseInt (str numero) 10)]
                                 (when (and (not (js/isNaN n)) (pos? n)) (dec n)))]
                  (cond
                    (or (str/blank? sub)
                        (contains? #{"ajuda" "help" "?"} sub)
                        (not (contains? #{"enviar" "confirmar" "usar" "cancelar"
                                          "cartoes" "cartões" "saldo" "doces" "doce"} sub)))
                    (envelope-jvm pedido (.formatProfessorHelp jvm-present prefix))

                    (contains? #{"cartoes" "cartões" "saldo" "doces" "doce"} sub)
                    (p/let [a (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
                            d (.getProfessorCards jvm #js {:chatId chat-id :playerId player-id
                                                           :saveId (.-activeSaveId a)})]
                      (envelope-jvm pedido (.formatProfessorCards jvm-present d prefix)))

                    (= sub "cancelar")
                    (p/let [a (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
                            d (.professorCancel jvm #js {:chatId chat-id :playerId player-id
                                                         :saveId (.-activeSaveId a)
                                                         :fenceGeneration (.-fenceGeneration a)
                                                         :operationId (.stableOperationId jvm-transport
                                                                         (:requestId pedido) "prof-cancel")})]
                      (envelope-jvm pedido (.formatProfessor jvm-present d prefix)))

                    (= sub "confirmar")
                    (if (str/blank? (str numero))
                      (envelope-jvm pedido (.formatProfessorHelp jvm-present prefix))
                      (p/let [a (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
                              d (.professorConfirm jvm #js {:chatId chat-id :playerId player-id
                                                            :saveId (.-activeSaveId a)
                                                            :fenceGeneration (.-fenceGeneration a)
                                                            :token (str numero)
                                                            :now (js/Date.now)
                                                            :operationId (.stableOperationId jvm-transport
                                                                            (:requestId pedido) "prof-confirm")})]
                        (envelope-jvm pedido
                                      (append-trainer-level-ups
                                       (.formatProfessor jvm-present d prefix) d))))

                    (= sub "usar")
                    (if (nil? idx-usar)
                      (envelope-jvm pedido (str "❓ Número inválido. Consulte " prefix " tm."))
                      (p/let [a (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
                              d (.professorUse jvm #js {:chatId chat-id :playerId player-id
                                                        :saveId (.-activeSaveId a)
                                                        :fenceGeneration (.-fenceGeneration a)
                                                        :collectionIndex idx-usar
                                                        :operationId (.stableOperationId jvm-transport
                                                                        (:requestId pedido)
                                                                        (str "prof-use:" (inc idx-usar)))})]
                        (envelope-jvm pedido
                                      (append-trainer-level-ups
                                       (.formatProfessor jvm-present d prefix) d))))

                    ;; enviar (um ou vários)
                    (empty? idxs-enviar)
                    (envelope-jvm pedido (str "❓ Número inválido. Use " prefix " professor enviar 1 ou "
                                               prefix " professor enviar 1,2,3."))

                    :else
                    (p/let [a (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
                            op-key (str "prof-send:" (str/join "," (map inc idxs-enviar)))
                            d (.professorSend jvm #js {:chatId chat-id :playerId player-id
                                                       :saveId (.-activeSaveId a)
                                                       :fenceGeneration (.-fenceGeneration a)
                                                       :collectionIndexes (clj->js idxs-enviar)
                                                       :collectionIndex (first idxs-enviar)
                                                       :now (js/Date.now)
                                                       :operationId (.stableOperationId jvm-transport
                                                                       (:requestId pedido)
                                                                       op-key)})]
                      (envelope-jvm pedido
                                    (append-trainer-level-ups
                                     (.formatProfessor jvm-present d prefix) d)))))

                "retrospectiva"
                (let [year (first resto)
                      prefix (str config/prefix "pk")]
                  (if (and (<= (count resto) 1)
                           (or (nil? year) (re-matches #"20[0-9]{2}" (str year))))
                    (p/let [data (.getPokemonRetrospective jvm #js {:chatId chat-id :playerId player-id
                                                                  :year year})]
                      (envelope-jvm pedido (.formatPokemonRetrospective jvm-present data)))
                    (envelope-jvm pedido (str "Use " prefix " retrospectiva ou " prefix " retrospectiva 2025."))))

                "treinador"
                (let [prefix (str config/prefix "pk")
                      chooser? (= "personagem" (str/lower-case (str (first resto))))
                      selected (when (and chooser? (= 2 (count resto)))
                                 (.resolveTrainerCharacter trainer-characters (second resto)))]
                  (if (and (seq resto) (not selected))
                    (p/let [data (.getTrainer jvm #js {:chatId chat-id :playerId player-id})
                            character (.-trainerCharacter data)
                            text (.formatTrainerCharacters trainer-characters character prefix
                                   (boolean (or (not chooser?) (> (count resto) 1))))
                            img (render-seguro! ctx "pokemon_jvm_media_trainer_characters"
                                  #(.renderTrainerCharacterCard trainer-character-card character))]
                      (envelope-jvm pedido text img))
                    (p/let [updated (when selected
                                      (p/let [save (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})]
                                        (.selectTrainerCharacter jvm
                                          #js {:chatId chat-id :playerId player-id :saveId (.-activeSaveId save)
                                               :fenceGeneration (.-fenceGeneration save)
                                               :trainerCharacter selected
                                               :operationId (.stableOperationId jvm-transport (:requestId pedido)
                                                                (str "trainer-character:" selected))})))
                            data (desempenho/medir! ctx "pokemon_jvm_trainer"
                                     #(.getTrainer jvm #js {:chatId chat-id :playerId player-id}))
                            formato (.formatTrainer jvm-present data player-name prefix)
                            texto (if updated
                                    (str "✅ Personagem escolhido: *"
                                         (.trainerCharacterName trainer-characters (.-trainerCharacter data))
                                         "*\n\n" formato)
                                    formato)
                            img (render-seguro! ctx "pokemon_jvm_media_trainer"
                                  #(.renderTrainerCard jvm-media (.-ativo data)
                                       #js {:filename "treinador-pokemon.png" :playerName player-name
                                            :character (.-trainerCharacter data)
                                            :profile (.-profile data)
                                            :title (or (.-titulo data) (.-titleLabel data))}))]
                      (envelope-jvm pedido texto img))))

                "time"
                (let [prefix (str config/prefix "pk")
                      marcadores-txt #{"txt" "texto"}
                      modo-texto? (boolean (some marcadores-txt resto))
                      resto* (vec (remove marcadores-txt resto))]
                  (cond
                    (contains? #{"csv" "planilha"} (str/lower-case (str (or (first resto*) ""))))
                    (p/let [d (.getTeamCsv jvm #js {:chatId chat-id :playerId player-id})
                            doc #js {:base64 (.-base64 d)
                                     :mimeType (or (.-mimeType d) "text/csv")
                                     :filename (or (.-filename d) "odisseu-time-pokemon.csv")}
                            texto (or (.-text d) "🎒 Seu time em CSV (odisseu-time-pokemon.csv).")]
                      (.envelope jvm-present (:requestId pedido) texto
                                  #js {:document doc :effects #js []}))

                    (= "ativo" (first resto*))
                    (p/let [col (desempenho/medir! ctx "pokemon_jvm_collection"
                                   #(.getCollection jvm #js {:chatId chat-id :playerId player-id}))
                            idx (long (or (.-ativoIndex col) 0))
                            total (alength (or (.-collection col) #js []))
                            ficha (when (pos? total)
                                    (desempenho/medir! ctx "pokemon_jvm_ficha"
                                      #(.getPokemonFicha jvm
                                         #js {:chatId chat-id
                                              :playerId player-id
                                              :collectionIndex idx})))
                            texto (if ficha
                                    (.formatFicha jvm-present ficha prefix)
                                    (str "❓ Sem Pokémon ativo. " prefix " time"))
                            poke (when ficha (.-pokemon ficha))
                            img (when poke
                                  (render-seguro! ctx "pokemon_jvm_media_ficha"
                                    #(.renderPokemonPortraitCard jvm-media poke
                                                        #js {:filename "ficha-ativo.png"
                                                             :title (str "Nv. " (or (.-nivel poke) (.-level poke) "?"))
                                                             :subtitle "Pokémon ativo"})))]
                      (envelope-jvm pedido texto img))

                    :else
                    (p/let [data (desempenho/medir! ctx "pokemon_jvm_collection"
                                    #(.getCollection jvm #js {:chatId chat-id :playerId player-id}))
                            tokens (clj->js resto*)
                            texto-completo (.formatCollection jvm-present data tokens prefix)
                            caption-curta (.formatCollectionCardCaption jvm-present data tokens prefix)
                            page (.collectionPageSlice jvm-present data tokens)
                            slice (.-slice page)
                            img (when (and (not modo-texto?)
                                           slice
                                           (pos? (alength slice)))
                                  (render-seguro! ctx "pokemon_jvm_media_time"
                                    #(.renderTeamGrid jvm-media slice
                                                      #js {:filename "meu-time-pokemon.png"
                                                           :title "Meu Time Pokémon"
                                                           :trainerLevel (or (.-trainerLevel data) 1)
                                                           :ativoIndex (or (.-ativoIndex data) 0)})))
                            ;; Card-only: legenda curta (sem listagem). Texto completo só em `txt`
                            ;; ou quando o PNG falhar (fallback).
                            texto (cond
                                    modo-texto? texto-completo
                                    img caption-curta
                                    :else texto-completo)]
                      (envelope-jvm pedido texto img))))

                "shiny"
                (p/let [data (desempenho/medir! ctx "pokemon_jvm_shiny"
                                #(.getCollection jvm #js {:chatId chat-id :playerId player-id}))]
                  (envelope-jvm pedido (.formatCollection jvm-present data #js ["shiny"] (str config/prefix "pk"))))

                "pc"
                (p/let [data (desempenho/medir! ctx "pokemon_jvm_storage"
                                #(.getCollection jvm #js {:chatId chat-id :playerId player-id}))]
                  (envelope-jvm pedido (.formatStorage jvm-present data (clj->js resto) (str config/prefix "pk"))))

                "espaco"
                (if (= "comprar" (str/lower-case (str (or (first resto) ""))))
                  (p/let [a (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
                          data (.buyItem jvm #js {:chatId chat-id :playerId player-id
                                                  :saveId (.-activeSaveId a)
                                                  :fenceGeneration (.-fenceGeneration a)
                                                  :operationId (.stableOperationId jvm-transport (:requestId pedido) "space-buy")
                                                  :itemId "espaco-pokemon" :qty 1})]
                    (envelope-jvm pedido (str "✅ +50 vagas Pokémon compradas. "
                                               "Consulte " config/prefix "pk espaco.")))
                  (p/let [data (desempenho/medir! ctx "pokemon_jvm_space"
                                  #(.getShop jvm #js {:chatId chat-id :playerId player-id}))]
                    (envelope-jvm pedido (.formatSpace jvm-present data (str config/prefix "pk")))))

                "times"
                (let [sub (str/lower-case (str (or (first resto) "")))
                      restp (vec (rest resto))
                      op-id (fn [suffix] (.stableOperationId jvm-transport (:requestId pedido) suffix))
                      team-name (fn [xs] (str/trim (str/join " " xs)))]
                  (cond
                    (str/blank? sub)
                    (p/let [a (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
                            d (.listTeams jvm #js {:chatId chat-id :playerId player-id :saveId (.-activeSaveId a)})]
                      (envelope-jvm pedido (.formatTeams jvm-present d (str config/prefix "pk"))))
                    (= sub "salvar")
                    (let [raw (last restp) nome (team-name (butlast restp))
                          nums (str/split (str raw) #",")]
                      (p/let [a (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
                              c (.getCollection jvm #js {:chatId chat-id :playerId player-id})
                              total (alength (or (.-collection c) #js []))
                              idxs (mapv #(parse-indice-1based (str/trim %) total) nums)]
                        (when (or (str/blank? nome) (not= 3 (count idxs)) (some nil? idxs))
                          (throw (erro-contrato (str "❓ Use " config/prefix "pk times salvar <nome> <1,2,3>."))))
                        (p/let [d (.saveTeam jvm #js {:chatId chat-id :playerId player-id
                                                       :saveId (.-activeSaveId a) :fenceGeneration (.-fenceGeneration a)
                                                       :operationId (op-id (str "team-save:" nome))
                                                       :name nome :indices (clj->js idxs)})]
                          (envelope-jvm pedido (str "✅ Escalação *" nome "* salva.")))))
                    (= sub "usar")
                    (let [gym-suffix? (#{"ginasio" "ginásio"} (str/lower-case (str (last restp))))
                          nome (team-name (if gym-suffix? (butlast restp) restp))]
                      (when (str/blank? nome)
                        (throw (erro-contrato (str "❓ Use " config/prefix "pk times usar <nome> ginasio."))))
                      (p/let [a (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
                              _ (.useTeam jvm #js {:chatId chat-id :playerId player-id
                                                   :saveId (.-activeSaveId a)
                                                   :fenceGeneration (.-fenceGeneration a)
                                                   :operationId (op-id (str "team-use:" nome ":ginasio"))
                                                   :name nome :destination "ginasio"})]
                        (envelope-jvm pedido (str "✅ Escalação *" nome "* preparada para Kanto."))))
                    (contains? #{"excluir" "apagar" "remover"} sub)
                    (let [nome (team-name restp)]
                      (p/let [a (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
                              d (.deleteTeam jvm #js {:chatId chat-id :playerId player-id :saveId (.-activeSaveId a)
                                                      :fenceGeneration (.-fenceGeneration a) :operationId (op-id (str "team-delete:" nome))
                                                      :name nome})]
                        (envelope-jvm pedido (str "🗑️ Escalação *" nome "* excluída."))))
                    (= sub "ver")
                    (p/let [a (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
                            d (.listTeams jvm #js {:chatId chat-id :playerId player-id :saveId (.-activeSaveId a)})]
                      (envelope-jvm pedido (.formatTeams jvm-present d (str config/prefix "pk"))))
                    :else (throw (erro-contrato (str "❓ Use " config/prefix "pk times salvar|usar|excluir.")))))

                "liga"
                (p/let [data (-> (desempenho/medir! ctx "pokemon_jvm_league_invite"
                                   #(.listGyms jvm #js {:chatId chat-id :playerId player-id}))
                                 (p/catch (fn [err]
                                            (if (= "PLAYER_NOT_FOUND" (codigo-jvm err))
                                              #js {:semTreinador true}
                                              (throw err)))))]
                  (envelope-ginasio! ctx pedido
                                     (.formatLeagueInvite jvm-present data (str config/prefix "pk"))
                                     "league"))

                "pokedex"
                (let [prefix (str config/prefix "pk")
                      sub (str/lower-case (str (or (first resto) "")))]
                  (cond
                    (= "descobertas" sub)
                    (p/let [data (desempenho/medir! ctx "pokemon_jvm_pokedex"
                                    #(.getPokedex jvm #js {:chatId chat-id :playerId player-id}))]
                      (envelope-jvm pedido (.formatDiscoveries jvm-present data prefix)))

                    (re-matches #"[0-9]+" sub)
                    (p/let [col (desempenho/medir! ctx "pokemon_jvm_collection"
                                   #(.getCollection jvm #js {:chatId chat-id :playerId player-id}))
                            total (alength (or (.-collection col) #js []))
                            idx (parse-indice-1based sub total)]
                      (if (nil? idx)
                        (envelope-jvm pedido
                                      (str "❓ Escolha um número válido: " prefix " pokedex <1-"
                                           (max 1 total) "> (veja com " prefix " time)."))
                        (p/let [ficha (desempenho/medir! ctx "pokemon_jvm_ficha"
                                         #(.getPokemonFicha jvm
                                            #js {:chatId chat-id
                                                 :playerId player-id
                                                 :collectionIndex idx}))
                                texto (.formatFicha jvm-present ficha prefix)
                                poke (.-pokemon ficha)
                                img (when poke
                                      (render-seguro! ctx "pokemon_jvm_media_pokedex"
                                        #(.renderPokedexCard jvm-media poke
                                                             #js {:filename "pokedex.png"})))]
                          (envelope-jvm pedido texto img))))

                    :else
                    (p/let [data (desempenho/medir! ctx "pokemon_jvm_pokedex"
                                    #(.getPokedex jvm #js {:chatId chat-id :playerId player-id}))]
                      (envelope-jvm pedido
                                    (.formatPokedex jvm-present data (clj->js resto) prefix)))))

                "favorito"
                (let [prefix (str config/prefix "pk")
                      raw (str/lower-case (str (or (first resto) "")))]
                  (cond
                    (contains? #{"remover" "rm" "tirar" "clear"} raw)
                    (p/let [ativo (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
                            op-id (.stableOperationId jvm-transport
                                                      (:requestId pedido)
                                                      "favorite-clear")
                            data (desempenho/medir! ctx "pokemon_jvm_favorite"
                                   #(.setFavoritePokemon jvm
                                      #js {:chatId chat-id
                                           :playerId player-id
                                           :saveId (.-activeSaveId ativo)
                                           :fenceGeneration (.-fenceGeneration ativo)
                                           :operationId op-id
                                           :clear true}))]
                      (envelope-jvm pedido (.formatFavorite jvm-present
                                                            #js {:clear true} prefix)))

                    (re-matches #"[0-9]+" raw)
                    (p/let [col (desempenho/medir! ctx "pokemon_jvm_collection"
                                   #(.getCollection jvm #js {:chatId chat-id :playerId player-id}))
                            total (alength (or (.-collection col) #js []))
                            idx (parse-indice-1based raw total)]
                      (if (nil? idx)
                        (envelope-jvm pedido
                                      (str "❓ Escolha um número válido: " prefix " favorito <1-"
                                           (max 1 total) ">."))
                        (p/let [ativo (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
                                op-id (.stableOperationId jvm-transport
                                                          (:requestId pedido)
                                                          (str "favorite:" idx))
                                data (desempenho/medir! ctx "pokemon_jvm_favorite"
                                       #(.setFavoritePokemon jvm
                                          #js {:chatId chat-id
                                               :playerId player-id
                                               :saveId (.-activeSaveId ativo)
                                               :fenceGeneration (.-fenceGeneration ativo)
                                               :operationId op-id
                                               :collectionIndex idx}))]
                          (envelope-jvm pedido (.formatFavorite jvm-present data prefix)))))

                    :else
                    (p/let [col (desempenho/medir! ctx "pokemon_jvm_collection"
                                   #(.getCollection jvm #js {:chatId chat-id :playerId player-id}))
                            fav (.-favorito col)]
                      (envelope-jvm pedido
                                    (.formatFavorite jvm-present
                                                     (if fav #js {:atual fav} #js {})
                                                     prefix)))))

                "save"
                (if (empty? resto)
                  (p/let [data (desempenho/medir! ctx "pokemon_jvm_active"
                                  #(.getActiveSave jvm #js {:chatId chat-id :playerId player-id}))]
                    (envelope-jvm pedido (.formatActiveSave jvm-present data)))
                  (p/let [listed (.listSaves jvm #js {:chatId chat-id :playerId player-id})
                          selected (.resolveSaveSelection jvm-present
                                                          (or (.-saves listed) #js [])
                                                          (first resto))]
                    (when-not selected
                      (throw (erro-contrato "❓ Save inválido. Use !pk saves para consultar.")))
                    (let [data (desempenho/medir! ctx "pokemon_jvm_activate"
                               #(.activateSave jvm #js {:chatId chat-id
                                                         :playerId player-id
                                                         :saveId (or (.-saveId selected) (.-slotId selected))
                                                         :expectedFenceGeneration (.-fenceGeneration listed)}))]
                      (envelope-jvm pedido (.formatActivate jvm-present data)))))

                "saves"
                (p/let [data (desempenho/medir! ctx "pokemon_jvm_saves"
                                #(.listSaves jvm #js {:chatId chat-id :playerId player-id}))]
                  (envelope-jvm pedido (.formatSavesList jvm-present data
                                                         (str config/prefix "pk"))))

                "save-management"
                (let [sub primeiro-arg]
                  (cond
                    (= sub "novo")
                    (do
                      (when-not (= "save" (str/lower-case (str (first resto))))
                        (throw (erro-contrato "❓ Use: !pk novo save [nome]")))
                      (let [desired-name (->> (rest resto)
                                              (remove str/blank?)
                                              (str/join " ")
                                              str/trim)
                            op-id (.stableOperationId jvm-transport (:requestId pedido) "save-create")]
                        (p/let [listed (.listSaves jvm #js {:chatId chat-id :playerId player-id})
                                slot-id (or (.nextSaveSlotId jvm-present
                                                              (or (.-saves listed) #js []))
                                            (throw (erro-contrato
                                                    "❓ Limite de saves atingido.")))
                                payload (clj->js
                                         (cond-> {:chatId chat-id
                                                  :playerId player-id
                                                  :saveId slot-id
                                                  :operationId op-id}
                                           (not (str/blank? desired-name))
                                           (assoc :displayName desired-name)))
                                data (.createSave jvm payload)
                                label (or (.-displayName data)
                                          (when-not (str/blank? desired-name) desired-name)
                                          (.-saveId data)
                                          (.-slotId data)
                                          slot-id)]
                          (envelope-jvm pedido
                                        (str "✅ Save criado: *" label "*.\n"
                                             "Use `!pk save " label "` para selecionar.\n"
                                             "(O save ativo não foi alterado.)")))))

                    (= sub "renomear")
                    (let [tokens (vec resto)]
                      (when-not (and (= "save" (str/lower-case (str (first tokens))))
                                     (>= (count tokens) 3))
                        (throw (erro-contrato
                                "❓ Use: !pk renomear save <nome|número|id> <novo-nome>")))
                      (let [target (second tokens)
                            name (str/join " " (drop 2 tokens))]
                        (p/let [listed (.listSaves jvm #js {:chatId chat-id :playerId player-id})
                                selected (.resolveSaveSelection jvm-present
                                                                (or (.-saves listed) #js [])
                                                                target)]
                          (when-not selected
                            (throw (erro-contrato "❓ Save inválido. Use !pk saves para consultar.")))
                          (let [data (.renameSave jvm #js {:chatId chat-id :playerId player-id
                                                           :saveId (or (.-saveId selected) (.-slotId selected))
                                                           :displayName name
                                                           :expectedFenceGeneration (.-fenceGeneration listed)
                                                           :operationId (.stableOperationId jvm-transport
                                                                                             (:requestId pedido)
                                                                                             (str "save-rename:"
                                                                                                  (or (.-saveId selected)
                                                                                                      (.-slotId selected))))})
                                shown (or (.-displayName data) name)]
                            (envelope-jvm pedido
                                          (str "✅ Save renomeado para *" shown "*.\n"
                                               "Use `!pk save " shown "` / `!pk saves`."))))))

                    :else
                    (throw (erro-contrato
                            "❓ Use: !pk novo save [nome] ou !pk renomear save <nome> <novo-nome>"))))

                "menu"
                (p/let [data (desempenho/medir! ctx "pokemon_jvm_onboarding"
                                #(.getOnboarding jvm #js {:chatId chat-id :playerId player-id}))
                        img (render-seguro! ctx "pokemon_jvm_media_menu"
                              #(.renderPokemonMenuBanner jvm-media))]
                  (envelope-jvm pedido
                                (.formatMainMenu jvm-present data (str config/prefix "pk"))
                                img))

                "iniciar"
                (p/let [op-id (.stableOperationId jvm-transport
                                                  (:requestId pedido)
                                                  "onboard-start")
                        data (desempenho/medir! ctx "pokemon_jvm_onboard_start"
                               #(.startJourney jvm
                                  #js {:chatId chat-id
                                       :playerId player-id
                                       :operationId op-id}))
                        onboard (.-onboarding data)
                        starters (when onboard (.-starters onboard))
                        img (when (and starters
                                       (pos? (alength starters))
                                       (= "awaiting_starter" (some-> onboard .-status)))
                              (render-seguro! ctx "pokemon_jvm_media_starters"
                                #(.renderStartersCard jvm-media starters
                                                      #js {:filename "iniciais.png"})))]
                  (envelope-jvm pedido
                                (.formatStartJourney jvm-present data (str config/prefix "pk"))
                                img))

                "inicial"
                (let [choice (str/join " " resto)]
                  (if (str/blank? choice)
                    (p/let [data (desempenho/medir! ctx "pokemon_jvm_onboarding"
                                    #(.getOnboarding jvm #js {:chatId chat-id :playerId player-id}))
                            starters (.-starters data)
                            img (when (and starters
                                           (pos? (alength starters))
                                           (not= "completed" (.-status data)))
                                  (render-seguro! ctx "pokemon_jvm_media_starters"
                                    #(.renderStartersCard jvm-media starters
                                                          #js {:filename "iniciais.png"})))]
                      (if (= "completed" (.-status data))
                        (envelope-jvm pedido
                                      (.formatStarterChosen jvm-present
                                                            #js {:starterAlreadyChosen true}
                                                            (str config/prefix "pk")))
                        (envelope-jvm pedido
                                      (.formatStartersMenu jvm-present data
                                                           (str config/prefix "pk"))
                                      img)))
                    (p/let [op-id (.stableOperationId jvm-transport
                                                      (:requestId pedido)
                                                      (str "onboard-starter:" choice))
                            data (desempenho/medir! ctx "pokemon_jvm_onboard_starter"
                                   #(.chooseStarter jvm
                                      #js {:chatId chat-id
                                           :playerId player-id
                                           :operationId op-id
                                           :choice choice}))
                            img (when (.-imagem data)
                                  (render-seguro! ctx "pokemon_jvm_media_starter_ok"
                                    #(.renderPokemonPortraitCard jvm-media
                                                        #js {:nome (or (.-nome data) (.-species data))
                                                             :imagem (.-imagem data)
                                                             :nivel 1
                                                             :tipos (.-tipos data)}
                                                        #js {:filename "inicial-escolhido.png"
                                                             :title "Pokémon inicial"
                                                             :subtitle "Bem-vindo à jornada!"})))]
                      (envelope-jvm pedido
                                    (.formatStarterChosen jvm-present data
                                                          (str config/prefix "pk"))
                                    img))))

                "ativar"
                (let [slot (first resto)]
                  (when (str/blank? (str slot))
                    (throw (erro-contrato "Use: !pk ativar <nome|número|id>")))
                  (p/let [antes (.listSaves jvm #js {:chatId chat-id :playerId player-id})
                          selected (.resolveSaveSelection jvm-present
                                                          (or (.-saves antes) #js [])
                                                          slot)]
                    (when-not selected
                      (throw (erro-contrato "❓ Save inválido. Use !pk saves para consultar.")))
                    (p/let [data (desempenho/medir! ctx "pokemon_jvm_activate"
                                   #(.activateSave jvm
                                      #js {:chatId chat-id
                                           :playerId player-id
                                           :saveId (or (.-saveId selected) (.-slotId selected))
                                           :expectedFenceGeneration (.-fenceGeneration antes)}))]
                      (envelope-jvm pedido (.formatActivate jvm-present data)))))

                "recibo"
                (let [op-id (first resto)]
                  (when (str/blank? op-id)
                    (throw (erro-contrato "Use: !pk recibo <operationId>")))
                  (p/let [data (desempenho/medir! ctx "pokemon_jvm_receipt"
                                  #(.getOperation jvm
                                     #js {:operationId op-id
                                          :chatId chat-id
                                          :playerId player-id}))]
                    (envelope-jvm pedido (.formatReceipt jvm-present data))))

                "missoes"
                (executar-missoes-jvm! jvm ctx pedido chat-id player-id resto)

                "presente"
                (executar-presente-jvm! jvm message ctx pedido chat-id player-id)

                "insignias"
                (executar-liga! jvm ctx pedido chat-id player-id player-name "insignias" resto)

                "elite"
                (executar-liga! jvm ctx pedido chat-id player-id player-name "elite" resto)

                "campeao"
                (executar-liga! jvm ctx pedido chat-id player-id player-name "campeao" resto)

                "temporada"
                (executar-liga! jvm ctx pedido chat-id player-id player-name "temporada" resto)

                "ginasio"
                (let [dourada-dupla? (and (#{"fruta" "frambo"} (str/lower-case (str (first resto))))
                                          (= "dourada" (str/lower-case (str (second resto)))))
                      sub (if dourada-dupla? "fruta-dourada"
                              (.resolveGymSubcommand jvm-present (or (first resto) "")))
                      args-gin (vec (drop (if dourada-dupla? 2 1) resto))
                      prefix-pk (str config/prefix "pk")
                      gym-id-de (fn [token]
                                  (let [id (.resolveGymId jvm-present (str (or token "")))]
                                    (when id (str id))))]
                  (cond
                    (contains? #{"ajuda" "help" "?"} (str/lower-case (str (or (first resto) ""))))
                    (envelope-ginasio! ctx pedido (.formatHelp jvm-present "ginasio" prefix-pk) "help")

                    (or (nil? sub) (str/blank? (str sub))
                        (some? (gym-id-de (first resto))))
                    (let [gym-id (when (seq resto) (gym-id-de (str/join " " resto)))]
                      (if gym-id
                        (p/let [data (desempenho/medir! ctx "pokemon_jvm_gym_detail"
                                       #(.getGym jvm #js {:chatId chat-id
                                                          :playerId player-id
                                                          :gymId gym-id}))]
                          (envelope-ginasio! ctx pedido
                                             (.formatGymDetail jvm-present data prefix-pk)
                                             "detail" (some-> data .-gym .-id)))
                        (p/let [data (desempenho/medir! ctx "pokemon_jvm_gyms"
                                       #(.listGyms jvm #js {:chatId chat-id
                                                            :playerId player-id}))]
                          (envelope-ginasio! ctx pedido
                                             (.formatGymsOverview jvm-present data prefix-pk)
                                             "overview"))))

                    (= "npc" sub)
                    (let [gym-id (gym-id-de (first args-gin))]
                      (when-not gym-id
                        (throw (erro-contrato
                                (str "❓ Use " prefix-pk " gym npc <pedra|agua|eletrico|planta|venenoso|psiquico|fogo|terrestre>"))))
                      (iniciar-desafio-ginasio! jvm ctx pedido chat-id player-id player-name
                                                gym-id "insignia"))

                    (= "desafiar" sub)
                    (let [gym-id (gym-id-de (first args-gin))]
                      (when-not gym-id
                        (throw (erro-contrato
                                (str "❓ Use " prefix-pk " gym desafiar <tipo>. A insígnia é " prefix-pk " gym npc <tipo>."))))
                      (p/let [raid-data (desempenho/medir! ctx "pokemon_jvm_raid_active"
                                          #(.getActiveRaid jvm #js {:chatId chat-id
                                                                    :playerId player-id}))
                              raid (.-raid raid-data)]
                        (if (and raid (= gym-id (str (.-ginasio raid)))
                                 (= "inscricoes" (str (.-fase raid))))
                          ;; Legado: desafiar com raide no ginásio → entrar auto.
                          (p/let [ativo (.getActiveSave jvm #js {:chatId chat-id
                                                                 :playerId player-id})
                                  op-id (.stableOperationId jvm-transport
                                                            (:requestId pedido)
                                                            (str "raid-join:" (.-raidId raid) ":auto"))
                                  data (desempenho/medir! ctx "pokemon_jvm_raid_join"
                                         #(.joinRaid jvm
                                            #js {:chatId chat-id
                                                 :playerId player-id
                                                 :saveId (.-activeSaveId ativo)
                                                 :fenceGeneration (.-fenceGeneration ativo)
                                                 :operationId op-id
                                                 :raidId (.-raidId raid)
                                                 :auto true
                                                 :nome player-name}))]
                            (envelope-jvm pedido
                                          (.formatRaidJoin jvm-present data
                                                           (str config/prefix "pk"))))
                          (iniciar-desafio-ginasio! jvm ctx pedido chat-id player-id
                                                         player-name gym-id "territorio"))))

                    (= "temporadas" sub)
                    (executar-liga! jvm ctx pedido chat-id player-id player-name "temporada" args-gin)

                    (contains? #{"ranking" "historico"} sub)
                    (let [gym-id (when (seq args-gin)
                                   (or (gym-id-de (first args-gin))
                                       (str/lower-case (str (first args-gin)))))
                          tela (if (= "ranking" sub) "ranking" "history")
                          fetch (fn [gid]
                                  (if (= "ranking" sub)
                                    (.getGymRanking jvm #js {:chatId chat-id :playerId player-id
                                                             :gymId gid})
                                    (.getGymHistory jvm #js {:chatId chat-id :playerId player-id
                                                             :gymId gid})))]
                      (if gym-id
                        (p/let [data (desempenho/medir! ctx "pokemon_jvm_gym_stats"
                                                        #(fetch gym-id))]
                          (envelope-ginasio! ctx pedido
                                             (if (= "ranking" sub)
                                               (.formatGymRanking jvm-present data (str config/prefix "pk") gym-id)
                                               (.formatGymHistory jvm-present data))
                                             tela gym-id))
                        (p/let [overview (desempenho/medir! ctx "pokemon_jvm_gyms"
                                                            #(.listGyms jvm #js {:chatId chat-id
                                                                                  :playerId player-id}))
                                rows (js->clj (.-gyms overview) :keywordize-keys true)
                                results (p/all (map (fn [row]
                                                      (desempenho/medir! ctx "pokemon_jvm_gym_stats"
                                                                          (fn [] (fetch (:id row)))))
                                                    rows))]
                          (envelope-ginasio! ctx pedido
                                             (if (= "ranking" sub)
                                               (.formatGymRankings jvm-present (into-array results) (str config/prefix "pk"))
                                               (str/join "\n\n" (map #(.formatGymHistory jvm-present %) results)))
                                             tela))))

                    (contains? #{"abrir" "entrar" "iniciar" "cancelar" "atacar" "capturar"} sub)
                    ;; Mesmos fluxos que !pk raide <sub> … (abrir N sem menu prévio).
                    (p/let [args-raid (into [sub] args-gin)
                            env (executar-raid-jvm! jvm ctx pedido chat-id player-id
                                                    player-name args-raid)]
                      env)

                    (= "time" sub)
                    (let [raw (str/trim (str/join " " args-gin))]
                      (cond
                        (str/blank? raw)
                        (p/let [data (desempenho/medir! ctx "pokemon_jvm_gym_team"
                                       #(.getGymTeam jvm #js {:chatId chat-id
                                                              :playerId player-id}))]
                          (envelope-ginasio! ctx pedido (.formatGymTeam jvm-present data prefix-pk) "team"))

                        (= "auto" (str/lower-case raw))
                        (p/let [col (.getCollection jvm #js {:chatId chat-id :playerId player-id})
                                items (vec (js->clj (.-collection col) :keywordize-keys true))
                                saudaveis (->> items
                                               (filter #(pos? (long (or (:hp-atual %)
                                                                        (:hpAtual %) 0))))
                                               (take 3)
                                               (mapv #(long (or (:collection-index %)
                                                                (:collectionIndex %) 0))))
                                ativo (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
                                _ (when-not (= 3 (count saudaveis))
                                    (throw (erro-contrato
                                            "❓ Precisa de 3 Pokémon saudáveis: !pk gin time 1,2,3")))
                                data (desempenho/medir! ctx "pokemon_jvm_gym_team_set"
                                       #(.setGymTeam jvm
                                          #js {:chatId chat-id
                                               :playerId player-id
                                               :saveId (.-activeSaveId ativo)
                                               :fenceGeneration (.-fenceGeneration ativo)
                                               :saveOnly true
                                               :indices (clj->js saudaveis)}))]
                          (envelope-ginasio! ctx pedido (.formatGymTeamSaved jvm-present data prefix-pk) "team"))

                        :else
                        (let [nums (indices-time-ginasio
                                    raw (str "❓ Use " prefix-pk " gym time 1 2 3 ou "
                                             prefix-pk " gym time auto."))]
                          (p/let [ativo (.getActiveSave jvm #js {:chatId chat-id
                                                                :playerId player-id})
                                  data (desempenho/medir! ctx "pokemon_jvm_gym_team_set"
                                         #(.setGymTeam jvm
                                            #js {:chatId chat-id
                                                 :playerId player-id
                                                 :saveId (.-activeSaveId ativo)
                                                 :fenceGeneration (.-fenceGeneration ativo)
                                                 :saveOnly true
                                                 :indices (clj->js nums)}))]
                            (envelope-ginasio! ctx pedido (.formatGymTeamSaved jvm-present data prefix-pk) "team")))))

                    (contains? #{"pocao" "fruta" "fruta-dourada"} sub)
                    (let [gym-id (gym-id-de (first args-gin))
                          n-str (second args-gin)
                          indice (when (and n-str (re-matches #"[1-3]" n-str))
                                   (dec (js/parseInt n-str 10)))]
                      (when-not gym-id
                        (throw (erro-contrato "❓ Ginásio: pedra, agua, eletrico, planta, venenoso, psiquico, fogo ou terrestre.")))
                      (when (nil? indice)
                        (throw (erro-contrato
                                (str "❓ Use !pk gin " sub " " gym-id " <1-3>"))))
                      (p/let [ativo (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
                              op-id (.stableOperationId jvm-transport
                                                        (:requestId pedido)
                                                        (str "gym-heal:" gym-id ":" indice ":" sub))
                              data (desempenho/medir! ctx "pokemon_jvm_gym_heal"
                                     #(.healGym jvm
                                        #js {:chatId chat-id
                                             :playerId player-id
                                             :saveId (.-activeSaveId ativo)
                                             :fenceGeneration (.-fenceGeneration ativo)
                                             :operationId op-id
                                             :gymId gym-id
                                             :indice indice
                                             :item sub}))]
                        (envelope-ginasio! ctx pedido (.formatGymHeal jvm-present data prefix-pk) "recovery" (gym-id-de gym-id))))

                    (= "atk" sub)
                    (atacar-ginasio! jvm ctx pedido chat-id player-id args-gin prefix-pk)

                    (= "trocar" sub)
                    (p/let [enc (desempenho/medir! ctx "pokemon_jvm_encounter"
                                  #(.getEncounter jvm #js {:chatId chat-id :playerId player-id}))
                            encontro (some-> enc .-encounter)
                            n (js/parseInt (or (first args-gin) "1") 10)
                            reserva (if (js/isNaN n) 0 (max 0 (dec n)))]
                      (cond
                        (or (nil? encontro) (not= "gym" (str (.-kind encontro))))
                        (envelope-jvm pedido
                                      (str "❓ Troca só durante uma batalha de ginásio.\n`"
                                           prefix-pk " gym batalha`"))
                        (str/blank? (str (first args-gin)))
                        (envelope-jvm pedido
                                      (str "🔄 Escolha a reserva.\n\n`"
                                           prefix-pk " gym trocar 1` ou `"
                                           prefix-pk " gym trocar 2`\n"
                                           "Desmaio obrigatório não gasta as três trocas voluntárias."))
                        :else
                        (confirmar-turno-encontro!
                         jvm ctx pedido chat-id player-id encontro
                         {:action "switch" :move-index reserva})))

                    (= "desistir" sub)
                    (p/let [enc (desempenho/medir! ctx "pokemon_jvm_encounter"
                                  #(.getEncounter jvm #js {:chatId chat-id :playerId player-id}))
                            encontro (some-> enc .-encounter)]
                      (if (and encontro (.-active encontro)
                               (= "gym" (str (.-kind encontro)))
                               (not (#{"elite" "campeao"} (str (.-modo encontro)))))
                        (p/let [ativo (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
                                op-id (.stableOperationId jvm-transport
                                                          (:requestId pedido) "gym-leave")
                                data (desempenho/medir! ctx "pokemon_jvm_battle_leave"
                                       #(.leaveBattle jvm
                                          (clj->js {:chatId chat-id
                                                    :playerId player-id
                                                    :saveId (.-activeSaveId ativo)
                                                    :fenceGeneration (.-fenceGeneration ativo)
                                                    :operationId op-id
                                                    :battleId (.-battleId encontro)})))]
                          (envelope-ginasio! ctx pedido
                                           (str "🏳️ Você desistiu da batalha de ginásio. Sem moedas e sem pontos.\n\n"
                                             (.formatLeaveResult jvm-present data prefix-pk)
                                             "\n\n📌 `" prefix-pk " gym`")
                                           "battle" (.-gymId encontro)))
                        (envelope-jvm pedido
                                      (str "❓ Não há batalha de ginásio para sair.\n"
                                           "Para sair de uma raid, use `" prefix-pk " raid sair`."))))

                    (= "batalha" sub)
                    (p/let [enc (desempenho/medir! ctx "pokemon_jvm_encounter"
                                  #(.getEncounter jvm #js {:chatId chat-id :playerId player-id}))
                            encontro (some-> enc .-encounter)]
                      (if (and encontro (= "gym" (str (.-kind encontro))) (.-active encontro))
                        (envelope-ginasio! ctx pedido
                                           (.formatBattleState jvm-present encontro prefix-pk)
                                           "battle" (.-gymId encontro))
                        (envelope-jvm pedido
                                      (str "❓ Não há batalha de ginásio aberta.\n`"
                                           prefix-pk " gym`"))))

                    (= "defender" sub)
                    (let [gym-id (gym-id-de (first args-gin))
                          nums (vec (rest args-gin))]
                      (when-not gym-id
                        (throw (erro-contrato
                                (str "❓ Use " prefix-pk " gym defender <tipo> [1 2 3]\n"
                                     "Sem números, usa a equipe de `" prefix-pk " gym time`."))))
                      (let [base (str prefix-pk " gym defender " gym-id)
                            idxs (when (seq nums)
                                   (indices-time-ginasio (str/join " " nums)
                                                        (str "❓ Use " base " 1 2 3.")))]
                        (p/let [ativo (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
                                data (desempenho/medir! ctx "pokemon_jvm_gym_team_set"
                                       #(.setGymTeam jvm
                                          (clj->js (cond-> {:chatId chat-id
                                                           :playerId player-id
                                                           :saveId (.-activeSaveId ativo)
                                                           :fenceGeneration (.-fenceGeneration ativo)
                                                           :gymId gym-id}
                                                     idxs (assoc :indices idxs)))))]
                          (envelope-ginasio! ctx pedido
                                             (.formatGymDefenderTeam jvm-present data gym-id prefix-pk (boolean idxs))
                                             "defense" gym-id))))

                    (= "abandonar" sub)
                    (let [gym-id (gym-id-de (first args-gin))
                          confirma? (= "sim" (str/lower-case (str (second args-gin))))]
                      (when-not gym-id
                        (throw (erro-contrato
                                (str "❓ Use " prefix-pk " gym abandonar <tipo> sim\n"
                                     "Ex.: `" prefix-pk " gym abandonar fogo sim`"))))
                      (if-not confirma?
                        (envelope-ginasio! ctx pedido
                                         (str "🏰 *Abandonar " gym-id "*\n\n"
                                           "O território volta para o líder NPC. A insígnia permanece.\n"
                                           "A permanência elegível entra no teto diário de moedas.\n"
                                           "Se houver uma batalha aberta, termine ou desista antes.\n\n"
                                           "📌 *Próximos comandos*\n"
                                           "`" prefix-pk " gym abandonar " gym-id " sim`\n"
                                           "`" prefix-pk " gym " gym-id "`")
                                         "territory" gym-id)
                        (p/let [ativo (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
                                op-id (.stableOperationId jvm-transport
                                                          (:requestId pedido)
                                                          (str "gym-abandon:" gym-id))
                                data (desempenho/medir! ctx "pokemon_jvm_gym_abandon"
                                       #(.abandonGym jvm
                                          #js {:chatId chat-id
                                               :playerId player-id
                                               :saveId (.-activeSaveId ativo)
                                               :fenceGeneration (.-fenceGeneration ativo)
                                               :operationId op-id
                                               :gymId gym-id
                                               :nome player-name}))]
                          (envelope-ginasio! ctx pedido
                                           (str "🏳️ Território devolvido ao NPC. Sua insígnia continua sua.\n"
                                             "Moedas creditadas: " (or (.-moedas data) 0) "\n"
                                             "Pontos de permanência: " (or (.-pontosPermanencia data) 0) "\n\n"
                                             "📌 *Próximos comandos*\n"
                                             "`" prefix-pk " gym`\n"
                                             "`" prefix-pk " gym desafiar " gym-id "`")
                                           "territory" gym-id))))

                    :else
                    (envelope-jvm pedido
                                  (.formatUnavailable jvm-present
                                                      (str "ginasio " (str/join " " resto))))))

                "cacar"
                (let [area-pedida (not-empty (str/join " " resto))]
                  (if (contains? #{"ajuda" "help" "?"} (str/lower-case (str (or area-pedida ""))))
                    (envelope-jvm pedido
                                  (.formatHelp jvm-present "cacar" (str config/prefix "pk")))
                  (p/let [plano (desempenho/medir! ctx "pokemon_jvm_hunt_plan"
                                   #(.getHuntPlan jvm
                                      #js {:chatId chat-id
                                           :playerId player-id
                                           :areaId area-pedida}))
                          bloqueio (.formatHuntEligibility jvm-present plano)]
                    (if bloqueio
                      (envelope-jvm pedido bloqueio)
                      (p/let [cands (desempenho/medir! ctx "pokemon_jvm_catalog_hunt"
                                       #(.buildHuntCandidates pokeapi plano))
                              op-id (.stableOperationId jvm-transport
                                                        (:requestId pedido) "hunt-start")
                              ;; Fence fresco pós-catálogo; 1 retry só em stale.
                              started (start-hunt-jvm!
                                       jvm pokeapi ctx chat-id player-id
                                       area-pedida
                                       plano cands op-id)]
                        (if-let [bloqueio2 (:bloqueio started)]
                          (envelope-jvm pedido bloqueio2)
                          (p/let [plano-final (:plano started)
                                  data (:data started)
                                  texto (.formatHuntStart jvm-present plano-final data
                                                          (str config/prefix "pk"))
                                  battle (.-battle data)
                                  present (turno-apresentado texto battle player-id)
                                  img (render-seguro! ctx "pokemon_jvm_media_hunt"
                                        #(.renderHuntArena jvm-media
                                            #js {:area (or (.-area data)
                                                           (.-area plano-final))
                                                 :pokemonX (some-> battle .-pokemonX)
                                                 :pokemonO (or (.-selvagem data)
                                                               (some-> battle .-pokemonO))
                                                 :fugiu false
                                                 :aguardandoCaptura false
                                                 :caption texto
                                                 :mostrarEntrada true}))]
                            (envelope-turno pedido present img))))))))

                ("fruta" "fruta-dourada")
                (p/let [enc (desempenho/medir! ctx "pokemon_jvm_encounter"
                               #(.getEncounter jvm #js {:chatId chat-id :playerId player-id}))
                        encontro (.-encounter enc)]
                  (cond
                    (nil? encontro)
                    (envelope-jvm pedido
                                  (str "❓ Não há encontro de caça para usar Frambo. "
                                       "Em raids: " config/prefix "pk raide frambo"))

                    (not (.-aguardandoCaptura encontro))
                    (envelope-jvm pedido
                                  "⚔️ Derrote o Pokémon selvagem antes de usar a Fruta Frambo.")

                    :else
                    (p/let [ativo (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
                            op-id (.stableOperationId jvm-transport (:requestId pedido)
                                                      (str "encounter-frambo:"
                                                           (.-battleId encontro)))
                            _ (desempenho/medir! ctx "pokemon_jvm_encounter_frambo"
                                #(.prepareEncounterFrambo jvm
                                   #js {:chatId chat-id
                                        :playerId player-id
                                        :saveId (.-activeSaveId ativo)
                                        :fenceGeneration (.-fenceGeneration ativo)
                                        :operationId op-id
                                        :battleId (.-battleId encontro)
                                        :framboItem (if (= cmd "fruta-dourada") "fruta-dourada" "fruta")}))
                            enc2 (desempenho/medir! ctx "pokemon_jvm_encounter"
                                   #(.getEncounter jvm #js {:chatId chat-id :playerId player-id}))
                            texto (.formatCaptureMenu jvm-present enc2
                                                      (str config/prefix "pk"))]
                      (envelope-jvm pedido texto))))

                "liberar"
                (p/let [enc (desempenho/medir! ctx "pokemon_jvm_encounter"
                               #(.getEncounter jvm #js {:chatId chat-id :playerId player-id}))
                        encontro (.-encounter enc)]
                  (cond
                    (nil? encontro)
                    (envelope-jvm pedido "❓ Não há encontro para liberar.")

                    (not (.-aguardandoCaptura encontro))
                    (envelope-jvm pedido
                                  (str "⚔️ Só é possível liberar após vencer. "
                                       "Durante o combate use " config/prefix "pk sair."))

                    :else
                    (p/let [ativo (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
                            op-id (.stableOperationId jvm-transport (:requestId pedido)
                                                      (str "encounter-release:"
                                                           (.-battleId encontro)))
                            data (desempenho/medir! ctx "pokemon_jvm_release"
                                   #(.releaseEncounter jvm
                                      #js {:chatId chat-id
                                           :playerId player-id
                                           :saveId (.-activeSaveId ativo)
                                           :fenceGeneration (.-fenceGeneration ativo)
                                           :operationId op-id
                                           :battleId (.-battleId encontro)}))
                            texto (.formatReleaseResult jvm-present data
                                                        (str config/prefix "pk"))]
                      (envelope-jvm pedido texto))))

                "capturar"
                (p/let [enc (desempenho/medir! ctx "pokemon_jvm_encounter"
                               #(.getEncounter jvm #js {:chatId chat-id :playerId player-id}))]
                  (if (empty? resto)
                    (envelope-jvm pedido
                                  (.formatCaptureMenu jvm-present enc
                                                      (str config/prefix "pk")))
                    (p/let [ativo (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
                            tokens (mapv str/lower-case resto)
                            frambo? (boolean (some #(contains? #{"frambo" "framb" "razz" "fruta"} %)
                                                   tokens))
                            bola-tokens (remove #(contains? #{"frambo" "framb" "razz" "fruta"} %)
                                                tokens)
                            op-id (.stableOperationId jvm-transport
                                                      (:requestId pedido)
                                                      (str "encounter-capture:"
                                                           (str/join "-" resto)))
                            body (clj->js {:chatId chat-id
                                           :playerId player-id
                                           :saveId (.-activeSaveId ativo)
                                           :fenceGeneration (.-fenceGeneration ativo)
                                           :operationId op-id
                                           :bola (str/join " " bola-tokens)
                                           :battleId (some-> (.-encounter enc) .-battleId)
                                           :frambo frambo?})
                            data (desempenho/medir! ctx "pokemon_jvm_capture"
                                   #(.attemptEncounterCapture jvm body))
                            texto (.formatCaptureResult jvm-present data
                                                        (str config/prefix "pk"))
                            egg-grant? (.shouldRenderEggGrant jvm-present data)
                            egg-cat (when egg-grant? (.eggGrantCategory jvm-present data))
                            img (if egg-grant?
                                  (render-seguro! ctx "pokemon_jvm_media_egg_grant"
                                    #(.renderEggGrantCard jvm-media data
                                                          #js {:filename "ovo-ganho.png"
                                                               :category egg-cat}))
                                  (render-seguro! ctx "pokemon_jvm_media_capture"
                                    #(.renderCaptureBall jvm-media
                                        #js {:bola (or (.-bola data) "pokebola")
                                             :capturou (boolean (.-capturou data))
                                             :fugiu (boolean (.-fugiu data))
                                             :pokemon (or (.-registro data)
                                                          (some-> data .-encounter .-pokemonO))})))]
                      (envelope-jvm pedido
                                    (append-trainer-level-ups texto data) img))))

                "atacar"
                (p/let [prefix (str config/prefix "pk")
                        raid-data (when-not (#{"cacar" "pvp"} battle-scope)
                                    (desempenho/medir! ctx "pokemon_jvm_raid_active"
                                      #(.getActiveRaid jvm #js {:chatId chat-id :playerId player-id})))
                        raid (some-> raid-data .-raid)
                        raid-ok? (boolean (and raid (.raidCombatEligibleForPlayer jvm-present raid player-id)))
                        pvp (when-not (= battle-scope "cacar")
                              (.getActivePvp jvm #js {:chatId chat-id}))
                        battle (some-> pvp .-battle)
                        pvp-on? (and battle (.-active battle) (= "active" (.-phase battle))
                                     (lado-pvp battle player-id))
                        enc (when-not (or (= battle-scope "raid") (= battle-scope "pvp"))
                              (desempenho/medir! ctx "pokemon_jvm_encounter"
                                #(.getEncounter jvm #js {:chatId chat-id :playerId player-id})))
                        encontro (some-> enc .-encounter)
                        gym-on? (and encontro (= "gym" (str (.-kind encontro))) (.-active encontro))
                        hunt-on? (and encontro (.-active encontro)
                                  (not gym-on?)
                                  (not (.-aguardandoCaptura encontro)))
                        contexts (cond-> []
                                   (and (or (nil? battle-scope) (= battle-scope "raid")) raid-ok?)
                                   (conj "raid")
                                   (and (or (nil? battle-scope) (= battle-scope "pvp")) pvp-on?)
                                   (conj "pvp")
                                   (and (or (nil? battle-scope) (= battle-scope "cacar")) hunt-on?)
                                   (conj "cacar"))]
                  (cond
                    (and (nil? battle-scope) (> (count contexts) 1))
                    (envelope-jvm pedido (.ambiguousBattlePrompt jvm-present prefix
                                                                 (clj->js contexts)))

                    ;; Raid: SOMENTE comando explícito (!pk raid atk N).
                    ;; !pk 1 / !pk atk 1 sem scope NÃO avançam a raid.
                    (= battle-scope "raid")
                    (executar-raid-jvm! jvm ctx pedido chat-id player-id player-name
                                        (into ["atacar"] resto))

                    (and (nil? battle-scope) (some #{"raid"} contexts))
                    (envelope-jvm pedido
                                  (str "⚠️ Você está participando de uma raid!\n\n"
                                       "Para atacar, use:\n"
                                       "`" prefix " raid atacar <número do golpe>`\n\n"
                                       "Comandos sem `raid` não executam ações nessa batalha."))

                    (or (= battle-scope "pvp") (= contexts ["pvp"]))
                    (let [lado (lado-pvp battle player-id)
                          moves (if (= "o" lado)
                                  (some-> battle .-pokemonO .-golpes)
                                  (some-> battle .-pokemonX .-golpes))
                          escolha (escolha-ataque (into ["atacar"] resto)
                                                  {:prefix prefix
                                                   :scope "pvp"
                                                   :moves moves})]
                      (if-not (:ok escolha)
                        (envelope-jvm pedido (:message escolha))
                        (confirmar-turno-pvp!
                         jvm ctx pedido chat-id player-id battle
                         {:action "attack" :move-index (:moveIndex escolha)})))

                    gym-on?
                    (envelope-jvm pedido
                                  (str "⚔️ Há uma batalha de ginásio em andamento.\n\n"
                                       "Caça, raid e PvP não andam esse turno.\n"
                                       "Use o número do menu, por exemplo `" prefix " gym atk 3`.\n"
                                       "`" prefix " gym batalha`"))

                    (or (= battle-scope "cacar") (= contexts ["cacar"]) hunt-on?)
                    (cond
                      (nil? encontro)
                      (envelope-jvm pedido "❓ Não há caçada em andamento.")
                      (.-aguardandoCaptura encontro)
                      (envelope-jvm pedido
                                    (str "🎯 O selvagem já está pronto para captura. Use "
                                         prefix " capturar · " prefix " cacar capturar."))
                      (not (.-active encontro))
                      (envelope-jvm pedido "❓ Esta batalha não está ativa.")
                      :else
                      (let [gym? (or (= "gym" (str (.-kind encontro)))
                                     (some? (.-gymId encontro)))
                            escolha (escolha-ataque
                                     (into [(if gym? "gym" "atacar")] resto)
                                     {:prefix prefix
                                      :scope (when gym? "gym")
                                      :moves (some-> encontro .-pokemonX .-golpes)})]
                        (if-not (:ok escolha)
                          (envelope-jvm pedido (:message escolha))
                          (confirmar-turno-encontro!
                           jvm ctx pedido chat-id player-id encontro
                           {:action "attack" :move-index (:moveIndex escolha)}))))

                    :else
                    (envelope-jvm pedido "❓ Não há caçada, ginásio, raid ou PvP em andamento.")))

                "defender"
                (p/let [prefix (str config/prefix "pk")
                        ;; Escopo cacar NUNCA depende da ausência de PvP — consulta o encontro.
                        pvp (when-not (= battle-scope "cacar")
                              (.getActivePvp jvm #js {:chatId chat-id}))
                        battle (some-> pvp .-battle)
                        pvp-on? (and battle (.-active battle) (= "active" (.-phase battle))
                                     (lado-pvp battle player-id))
                        enc (when-not (= battle-scope "pvp")
                              (desempenho/medir! ctx "pokemon_jvm_encounter"
                                #(.getEncounter jvm #js {:chatId chat-id :playerId player-id})))
                        encontro (some-> enc .-encounter)
                        gym-on? (and encontro (= "gym" (str (.-kind encontro))) (.-active encontro))
                        hunt-on? (and encontro (.-active encontro)
                                  (not gym-on?)
                                  (not (.-aguardandoCaptura encontro)))
                        contexts (cond-> []
                                   (and (or (nil? battle-scope) (= battle-scope "pvp")) pvp-on?)
                                   (conj "pvp")
                                   (and (or (nil? battle-scope) (= battle-scope "cacar")) hunt-on?)
                                   (conj "cacar"))]
                  (cond
                    (and (nil? battle-scope) (> (count contexts) 1))
                    (envelope-jvm pedido (.ambiguousBattlePrompt jvm-present prefix
                                                                 (clj->js contexts)))

                    (or (= battle-scope "pvp") (= contexts ["pvp"]))
                    (confirmar-turno-pvp!
                     jvm ctx pedido chat-id player-id battle
                     {:action "defend"})

                    gym-on?
                    (envelope-jvm pedido
                                  (str "⚔️ A batalha de ginásio não usa `" prefix " defender`.\n"
                                       "Golpes: `" prefix " gym atk 1` · painel: `" prefix " gym batalha`"))

                    (or (= battle-scope "cacar") (= contexts ["cacar"]) hunt-on?)
                    (cond
                      (nil? encontro)
                      (envelope-jvm pedido "❓ Não há caçada em andamento.")
                      (.-aguardandoCaptura encontro)
                      (envelope-jvm pedido
                                    (str "🎯 O selvagem já está pronto para captura. Use "
                                         prefix " capturar."))
                      (not (.-active encontro))
                      (envelope-jvm pedido "❓ Esta batalha não está ativa.")
                      :else
                      (confirmar-turno-encontro!
                       jvm ctx pedido chat-id player-id encontro
                       {:action "defend"}))

                    :else
                    (envelope-jvm pedido "❓ Não há caçada ou PvP em andamento.")))

                "batalhar"
                (p/let [pvp (.getActivePvp jvm #js {:chatId chat-id})
                        battle (.-battle pvp)
                        prefix (str config/prefix "pk")
                        ativo (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})]
                  (cond
                    (and battle (.-active battle) (= "active" (.-phase battle)))
                    ;; turnIndex 0 = luta acabou de começar → entrada com os dois.
                    (responder-pvp! ctx pedido battle player-id
                                    {:entrada? (or (nil? (.-turnIndex battle))
                                                   (zero? (js/Number (.-turnIndex battle))))})

                    (and battle (.-aguardando battle))
                    (if (= player-id (some-> battle .-jogadores .-x))
                      (envelope-jvm pedido
                                    (str "⏳ Seu desafio ainda aguarda adversário.\n"
                                         (.formatPvpChallenge jvm-present battle player-name prefix)))
                      (p/let [op-id (.stableOperationId jvm-transport
                                                        (:requestId pedido) "pvp-accept")
                              data (desempenho/medir! ctx "pokemon_jvm_pvp_accept"
                                     #(.acceptPvp jvm
                                        #js {:chatId chat-id
                                             :playerId player-id
                                             :saveId (.-activeSaveId ativo)
                                             :fenceGeneration (.-fenceGeneration ativo)
                                             :operationId op-id
                                             :playerName player-name
                                             :battleId (.-battleId battle)}))
                              b (.-battle data)]
                        ;; Aceite: imagem vs com os dois Pokémon + menu da vez.
                        (responder-pvp! ctx pedido b player-id {:entrada? true})))

                    :else
                    (p/let [op-id (.stableOperationId jvm-transport
                                                      (:requestId pedido) "pvp-open")
                            data (desempenho/medir! ctx "pokemon_jvm_pvp_open"
                                   #(.openPvp jvm
                                      #js {:chatId chat-id
                                           :playerId player-id
                                           :saveId (.-activeSaveId ativo)
                                           :fenceGeneration (.-fenceGeneration ativo)
                                           :operationId op-id
                                           :playerName player-name}))]
                      (envelope-jvm pedido
                                    (.formatPvpChallenge jvm-present (.-battle data)
                                                         player-name prefix)))))

                "sair"
                (p/let [ativo (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
                        enc (desempenho/medir! ctx "pokemon_jvm_encounter"
                              #(.getEncounter jvm #js {:chatId chat-id :playerId player-id}))
                        encontro (some-> enc .-encounter)
                        bid (some-> encontro .-battleId)
                        op-id (.stableOperationId jvm-transport
                                                  (:requestId pedido) "battle-leave")
                        data (desempenho/medir! ctx "pokemon_jvm_battle_leave"
                               #(.leaveBattle jvm
                                  (clj->js (cond-> {:chatId chat-id
                                                    :playerId player-id
                                                    :saveId (.-activeSaveId ativo)
                                                    :fenceGeneration (.-fenceGeneration ativo)
                                                    :operationId op-id}
                                             bid (assoc :battleId bid)))))]
                  (envelope-jvm pedido
                                (.formatLeaveResult jvm-present data
                                                    (str config/prefix "pk"))))

                "clima"
                (p/let [plano (desempenho/medir! ctx "pokemon_jvm_hunt_plan"
                                 #(.getHuntPlan jvm
                                    #js {:chatId chat-id :playerId player-id}))]
                  (envelope-jvm pedido
                                (.formatWorldInfo jvm-present plano
                                                  (str config/prefix "pk"))))

                "biomas"
                (p/let [plano (desempenho/medir! ctx "pokemon_jvm_hunt_plan"
                                 #(.getHuntPlan jvm
                                    #js {:chatId chat-id :playerId player-id}))]
                  (envelope-jvm pedido
                                (.formatBiomesCatalog jvm-present plano
                                                      (str config/prefix "pk"))))

                "eventos"
                (p/let [plano (desempenho/medir! ctx "pokemon_jvm_hunt_plan"
                                 #(.getHuntPlan jvm
                                    #js {:chatId chat-id :playerId player-id}))
                        missoes (if (fn? (.-getMissions jvm))
                                  (-> (.getMissions jvm #js {:chatId chat-id :playerId player-id})
                                      (p/catch (fn [_] nil)))
                                  (p/resolved nil))
                        resposta (.buildEventCommand jvm-event-card plano (str config/prefix "pk")
                                                      #js {:missions missoes})]
                  (envelope-jvm pedido (.-text resposta) (.-image resposta)))

                "raid"
                (executar-raid-jvm! jvm ctx pedido chat-id player-id player-name resto)

                "joy"
                (executar-joy-jvm! jvm ctx pedido chat-id player-id resto)

                "ovos"
                (executar-ovos-jvm! jvm ctx pedido chat-id player-id
                                    (or (first resto) "ovos") (vec (rest resto)))

                "incubar"
                (executar-ovos-jvm! jvm ctx pedido chat-id player-id
                                    "incubar" resto)

                "incubadoras"
                (executar-ovos-jvm! jvm ctx pedido chat-id player-id
                                    "incubadoras" resto)

                "incubacao"
                (executar-ovos-jvm! jvm ctx pedido chat-id player-id
                                    "incubacao" resto)

                "chocar"
                (executar-ovos-jvm! jvm ctx pedido chat-id player-id
                                    "chocar" resto)

                "loja"
                (let [sub (str/lower-case (str (or (first resto) "")))
                      item-raw (str/join " " (rest resto))]
                  (cond
                    (or (str/blank? sub) (= "ver" sub) (= "catalogo" sub) (= "catálogo" sub))
                    (p/let [data (desempenho/medir! ctx "pokemon_jvm_shop"
                                     #(.getShop jvm #js {:chatId chat-id :playerId player-id}))
                            img (render-seguro! ctx "pokemon_jvm_media_loja"
                                  #(.renderStaticAsset jvm-media "loja"
                                                       #js {:filename "loja-pokemon.png"}))]
                      (.formatShopEnvelope jvm-present (:requestId pedido) data img "!loja"))

                    (contains? #{"detalhes" "detalhe" "info"} sub)
                    (p/let [d (when (seq item-raw) (.getShopItem jvm item-raw))]
                      (envelope-jvm pedido (.formatShopDetails jvm-present (some-> d .-item) "!loja"
                                                                       (str config/prefix "pk"))))

                    (= "comprar" sub)
                    (do
                      (when (str/blank? item-raw)
                        (throw (erro-contrato "❓ Use !loja comprar <item>")))
                      (p/let [ativo (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
                              op-id (.stableOperationId jvm-transport
                                                        (:requestId pedido)
                                                        (str "shop-buy:" item-raw))
                              data (desempenho/medir! ctx "pokemon_jvm_shop_buy"
                                     #(.buyItem jvm
                                        #js {:chatId chat-id
                                             :playerId player-id
                                             :saveId (.-activeSaveId ativo)
                                             :fenceGeneration (.-fenceGeneration ativo)
                                             :operationId op-id
                                             :itemId item-raw}))]
                        (envelope-jvm pedido (.formatShopBuy jvm-present data))))

                    :else
                    (envelope-jvm pedido
                                  (.formatUnavailable jvm-present
                                                      (str "loja " (str/join " " resto))))))

                "mochila"
                (let [sub (str/lower-case (str (or (first resto) "")))]
                  (cond
                    (contains? #{"ajuda" "help" "?"} sub)
                    (envelope-jvm pedido
                                  (.formatHelp jvm-present "mochila" (str config/prefix "pk")))

                    (= "resgatar" sub)
                    (p/let [ativo (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
                            op-id (.stableOperationId jvm-transport (:requestId pedido)
                                                              "mission-pending-collect")
                            data (desempenho/medir! ctx "pokemon_jvm_mission_pending"
                                   #(.collectMissionPending jvm
                                      #js {:chatId chat-id :playerId player-id
                                           :saveId (.-activeSaveId ativo)
                                           :fenceGeneration (.-fenceGeneration ativo)
                                           :operationId op-id}))]
                      (envelope-jvm pedido (.formatMissionPending jvm-present data "!mochila")))

                    (contains? #{"kit" "diario" "diário"} sub)
                    (if-not config/pokemon-bag-kit-daily-enabled?
                      (envelope-jvm pedido
                                    (str "🚧 `" sub "` aguarda backfill das flags recovery "
                                         "(POKEMON_BAG_KIT_DAILY_ENABLED). Use !mochila para ver o inventário."))
                      (p/let [ativo (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
                              kit? (= "kit" sub)
                              op-id (.stableOperationId jvm-transport (:requestId pedido)
                                                                (if kit?
                                                                  "bag-kit"
                                                                  (str "bag-daily:"
                                                                       ;; dia resolvido na JVM; op estável por request
                                                                       (or (:requestId pedido) "x"))))
                              data (desempenho/medir! ctx
                                     (if kit? "pokemon_jvm_bag_kit" "pokemon_jvm_bag_daily")
                                     #(if kit?
                                        (.claimBagKit jvm
                                          #js {:chatId chat-id :playerId player-id
                                               :operationId op-id})
                                        (.claimBagDaily jvm
                                          #js {:chatId chat-id :playerId player-id
                                               :operationId op-id})))]
                        (envelope-jvm pedido
                                      (if kit?
                                        (.formatBagKit jvm-present data "!mochila")
                                        (.formatBagDaily jvm-present data "!mochila")))))

                    :else
                    (p/let [data (desempenho/medir! ctx "pokemon_jvm_inventory"
                                     #(.getInventory jvm #js {:chatId chat-id :playerId player-id}))
                            missoes (desempenho/medir! ctx "pokemon_jvm_missions"
                                      #(.getMissions jvm #js {:chatId chat-id :playerId player-id}))]
                      (aset data "pendingRewards" (.-pendingRewards missoes))
                      (envelope-jvm pedido (.formatInventory jvm-present data "!mochila")))))

                "reviver"
                (p/let [ativo (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
                        n-str (first resto)
                        idx (when-not (str/blank? (str n-str))
                              (let [n (js/parseInt n-str 10)]
                                (when-not (js/isNaN n) (dec n))))
                        op-id (.stableOperationId jvm-transport
                                                  (:requestId pedido)
                                                  (str "item-reviver:" (or idx "ativo")))
                        data (desempenho/medir! ctx "pokemon_jvm_item_use"
                               #(.useItem jvm
                                  (clj->js (cond-> {:chatId chat-id
                                                    :playerId player-id
                                                    :saveId (.-activeSaveId ativo)
                                                    :fenceGeneration (.-fenceGeneration ativo)
                                                    :operationId op-id
                                                    :itemId "reviver"}
                                             (some? idx) (assoc :collectionIndex idx)))))]
                  (envelope-jvm pedido (.formatItemUse jvm-present data
                                                       (str config/prefix "pk"))))

                "equipar"
                (let [n-str (first resto)
                      item-id (second resto)]
                  (p/let [ativo (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
                          n (js/parseInt n-str 10)
                          idx (when-not (js/isNaN n) (dec n))
                          op-id (.stableOperationId jvm-transport (:requestId pedido)
                                                    (str "item-equipar:" idx ":" item-id))
                          data (.useItem jvm
                                        (clj->js {:chatId chat-id :playerId player-id
                                                  :saveId (.-activeSaveId ativo)
                                                  :fenceGeneration (.-fenceGeneration ativo)
                                                  :operationId op-id :itemId item-id
                                                  :collectionIndex idx}))]
                    (envelope-jvm pedido (.formatItemUse jvm-present data
                                                         (str config/prefix "pk")))))

                "curar"
                (let [prefix (str config/prefix "pk")
                      scope (or (.-scope scoped) "auto")]
                  (p/let [enc (desempenho/medir! ctx "pokemon_jvm_encounter"
                                 #(.getEncounter jvm #js {:chatId chat-id :playerId player-id}))
                          pvp (.getActivePvp jvm #js {:chatId chat-id})
                          raid-data (.getActiveRaid jvm #js {:chatId chat-id :playerId player-id})
                          encontro (.-encounter enc)
                          enc-scope (.encounterPotionScope jvm-present encontro)
                          pvp-b (.-battle pvp)
                          side (lado-pvp pvp-b player-id)
                          pvp-ok? (and side (= "active" (some-> pvp-b .-phase)))
                          raid-ok? (.raidCombatEligibleForPlayer jvm-present (.-raid raid-data) player-id)
                          candidatos (cond-> []
                                       enc-scope (conj enc-scope)
                                       pvp-ok? (conj "pvp")
                                       raid-ok? (conj "raid"))
                          escolhido (if (= scope "auto")
                                      (when (= 1 (count candidatos)) (first candidatos))
                                      scope)
                          st (cond
                               (= escolhido enc-scope) (some-> encontro .-status .-x)
                               (= escolhido "pvp") (some-> pvp-b .-status (aget side))
                               :else nil)
                          item-cura (case (str st)
                                      "queimado" "atadura"
                                      "envenenado" "antidoto"
                                      "paralisado" "paralisia"
                                      "adormecido" "despertar"
                                      "congelado" "degelo"
                                      "confuso" "persim"
                                      nil)]
                    (cond
                      (and (= scope "auto") (> (count candidatos) 1))
                      (envelope-jvm pedido
                        (str "❓ Escolha a batalha para curar status:\n"
                             (str/join "\n" (map #(str prefix " " % " curar") candidatos))
                             "\nNenhum item foi utilizado."))

                      (and escolhido (not (some #{escolhido} candidatos)))
                      (envelope-jvm pedido "❓ Não há batalha ativa nesse contexto.")

                      (= escolhido "raid")
                      (envelope-jvm pedido
                        (str "❓ A raid permite poções de HP durante o combate; não permite cura de status. Use "
                             prefix " raid pocao ou " prefix " raid pocao-maxima."))

                      (and escolhido (seq resto))
                      (envelope-jvm pedido
                        (str "❓ Em batalha, cure somente o Pokémon ativo com " prefix " " escolhido " curar."))

                      (and escolhido (nil? st))
                      (envelope-jvm pedido "❓ Seu Pokémon ativo não tem status para curar.")

                      (and escolhido (nil? item-cura))
                      (envelope-jvm pedido (str "❓ Status `" st "` sem item de cura mapeado."))

                      (= escolhido "pvp")
                      (confirmar-turno-pvp! jvm ctx pedido chat-id player-id pvp-b
                                            {:action "item" :item-id item-cura})

                      escolhido
                      (confirmar-turno-encontro! jvm ctx pedido chat-id player-id encontro
                                                 {:action "item" :item-id item-cura})

                      :else
                      (p/let [ativo (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
                              n-str (first resto)
                              idx (when-not (str/blank? (str n-str))
                                    (let [n (js/parseInt n-str 10)]
                                      (when-not (js/isNaN n) (dec n))))
                              op-id (.stableOperationId jvm-transport
                                                        (:requestId pedido)
                                                        (str "item-curar:" (or idx "ativo")))
                              data (desempenho/medir! ctx "pokemon_jvm_item_use"
                                     #(.useItem jvm
                                        (clj->js (cond-> {:chatId chat-id
                                                          :playerId player-id
                                                          :saveId (.-activeSaveId ativo)
                                                          :fenceGeneration (.-fenceGeneration ativo)
                                                          :operationId op-id
                                                          :kind "curar"}
                                                   (some? idx) (assoc :collectionIndex idx)))))]
                        (envelope-jvm pedido (.formatItemUse jvm-present data prefix))))))

                ("pocao" "pocao-maxima")
                (let [item-id (if (= cmd "pocao-maxima") "pocao-maxima" "pocao")
                      prefix (str config/prefix "pk")
                      escopo-cmd (keyword (or (.-scope scoped) "auto"))]
                  ;; Contrato HTTP: getEncounter (não getActiveEncounter) → .-encounter.
                  (p/let [raid-data (desempenho/medir! ctx "pokemon_jvm_raid_active"
                                       #(.getActiveRaid jvm #js {:chatId chat-id :playerId player-id}))
                          enc-data (desempenho/medir! ctx "pokemon_jvm_encounter"
                                     #(.getEncounter jvm #js {:chatId chat-id :playerId player-id}))
                          pvp (.getActivePvp jvm #js {:chatId chat-id})
                          raid (.-raid raid-data)
                          encontro (some-> enc-data .-encounter)
                          pvp-b (.-battle pvp)
                          raid-ok? (.raidCombatEligibleForPlayer jvm-present raid player-id)
                          enc-scope (some-> (.encounterPotionScope jvm-present encontro) keyword)
                          pvp-ok? (and (= "active" (some-> pvp-b .-phase))
                                       (lado-pvp pvp-b player-id))
                          candidatos (cond-> []
                                       raid-ok? (conj :raid)
                                       enc-scope (conj enc-scope)
                                       pvp-ok? (conj :pvp))
                          ;; Sem escopo explícito em combate: orientar (sem mutação).
                          escolhido (when-not (= :auto escopo-cmd) escopo-cmd)]
                    (cond
                      (and (nil? escolhido) (seq candidatos))
                      (envelope-jvm pedido (.potionContextGuide jvm-present prefix
                                                                (clj->js (mapv name candidatos))
                                                                item-id))

                      (= :raid escolhido)
                      (if-not raid-ok?
                        (envelope-jvm pedido
                                      (str "❓ Sem raid em combate para você. Use "
                                           prefix " raid pocao."))
                        (let [ativo (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
                              op-id (.stableOperationId jvm-transport
                                                        (:requestId pedido)
                                                        (str "raid-item:" (.-raidId raid) ":"
                                                             (.-turnIndex raid) ":" item-id))]
                          (p/let [data (desempenho/medir! ctx "pokemon_jvm_raid_item"
                                         #(.raidUseItem jvm
                                            #js {:chatId chat-id
                                                 :playerId player-id
                                                 :saveId (.-activeSaveId ativo)
                                                 :fenceGeneration (.-fenceGeneration ativo)
                                                 :operationId op-id
                                                 :raidId (.-raidId raid)
                                                 :expectedTurnIndex (.-turnIndex raid)
                                                 :itemId item-id}))
                                  img (render-seguro! ctx "pokemon_jvm_media_raid_item"
                                        #(.renderRaidBattleCard jvm-media
                                           #js {:ginasio (or (.-nomeGinasio (.-raid data))
                                                             (.-ginasio (.-raid data)))
                                                :chefe (some-> (.-raid data) .-chefe)
                                                :atacante (or (.-vezPokemon (.-raid data))
                                                              (some-> raid .-vezPokemon))
                                                :treinador (or (.-vezNome (.-raid data))
                                                               (.-vezNome raid)
                                                               player-name)
                                                :hpChefe (.-hpChefe (.-raid data))
                                                :hpMax (.-hpMax (.-raid data))
                                                :hpAtacante (or (.-vezHp (.-raid data))
                                                                (.-vezHp raid))
                                                :fase (.-fase (.-raid data))
                                                :turnIndex (.-turnIndex (.-raid data))
                                                :renderPhase "raid-item"}))
                                  present (.withRaidTurnMention jvm-present
                                            (.formatRaidItemUse jvm-present data prefix) (.-raid data))]
                            (envelope-jvm pedido (.-text present) img (js->clj (.-mentions present))))))

                      (= :pvp escolhido)
                      (if-not pvp-ok?
                        (envelope-jvm pedido
                                      (str "❓ Sem PvP ativo para você. Use " prefix " pvp pocao."))
                        (confirmar-turno-pvp!
                         jvm ctx pedido chat-id player-id pvp-b
                         {:action "item" :item-id item-id}))

                      (#{:cacar :gym :elite :campeao} escolhido)
                      (cond
                        (not= escolhido enc-scope)
                        (envelope-jvm pedido
                          (if enc-scope
                            (str "❓ O combate ativo é outro. Use "
                                 prefix " " (name enc-scope) " " cmd ".")
                            "❓ Não há batalha ativa nesse contexto."))

                        (seq resto)
                        (envelope-jvm pedido
                          (str "❓ Durante a batalha, use " prefix " " (name escolhido) " " cmd
                               " para curar apenas o Pokémon ativo."))

                        :else
                        (confirmar-turno-encontro!
                         jvm ctx pedido chat-id player-id encontro
                         {:action "item" :item-id item-id}))

                      :else
                      ;; Fora de combate: useItem legado (sem ambiguidade de batalha).
                      (let [n-str (first resto)
                            idx (when-not (str/blank? (str n-str))
                                  (let [n (js/parseInt n-str 10)]
                                    (when-not (js/isNaN n) (dec n))))]
                        (p/let [ativo (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
                                op-id (.stableOperationId jvm-transport
                                                          (:requestId pedido)
                                                          (str "item-use:" item-id ":"
                                                               (or idx "ativo")))
                                data (desempenho/medir! ctx "pokemon_jvm_item_use"
                                       #(.useItem jvm
                                          (clj->js (cond-> {:chatId chat-id
                                                            :playerId player-id
                                                            :saveId (.-activeSaveId ativo)
                                                            :fenceGeneration (.-fenceGeneration ativo)
                                                            :operationId op-id
                                                            :itemId item-id}
                                                     (some? idx)
                                                     (assoc :collectionIndex idx)))))]
                          (envelope-jvm pedido
                                        (.formatItemUse jvm-present data
                                                        (str config/prefix "pk"))))))))

                "escolher"
                (p/let [col (desempenho/medir! ctx "pokemon_jvm_collection"
                               #(.getCollection jvm #js {:chatId chat-id :playerId player-id}))
                        total (or (.-count col) 0)
                        idx (parse-indice-1based (first resto) total)
                        prefix (str config/prefix "pk")
                        pvp (.getActivePvp jvm #js {:chatId chat-id})
                        battle (.-battle pvp)
                        em-pvp? (and (= "active" (some-> battle .-phase))
                                     (lado-pvp battle player-id))]
                  (cond
                    (zero? total)
                    (envelope-jvm pedido (str "❓ Coleção vazia. Use " prefix " iniciar."))
                    (nil? idx)
                    (envelope-jvm pedido
                                  (str "❓ Escolha um número válido: " prefix " escolher <1-"
                                       total "> (veja com " prefix " time)."))
                    em-pvp?
                    (confirmar-turno-pvp! jvm ctx pedido chat-id player-id battle
                                          {:action "switch" :collection-index idx})

                    :else
                    (p/let [ativo (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
                            op-id (.stableOperationId jvm-transport
                                                      (:requestId pedido)
                                                      (str "set-active:" idx))
                            data (desempenho/medir! ctx "pokemon_jvm_set_active"
                                   #(.setActivePokemon jvm
                                      #js {:chatId chat-id
                                           :playerId player-id
                                           :saveId (.-activeSaveId ativo)
                                           :fenceGeneration (.-fenceGeneration ativo)
                                           :operationId op-id
                                           :collectionIndex idx}))]
                      (envelope-jvm pedido (.formatSetActive jvm-present data prefix)))))

                "item"
                (let [prefix (str config/prefix "pk")
                      sub (str/lower-case (str (first resto)))
                      txt? (contains? #{"txt" "texto"} (last resto))
                      args-item (if txt? (butlast resto) resto)
                      pagina? (and (> (count args-item) 1)
                                   (re-matches #"[1-9][0-9]*" (str (last args-item))))
                      item (str/join " " (if pagina? (butlast args-item) args-item))
                      pagina (if pagina? (last args-item) 1)]
                  (cond
                    (contains? #{"ajuda" "help" "?"} sub)
                    (envelope-jvm pedido (.formatHelp jvm-present "item" prefix))

                    (contains? #{"detalhes" "detalhe" "info"} sub)
                    (let [nome (str/join " " (rest resto))]
                      (p/let [d (when (seq nome) (.getShopItem jvm nome))]
                        (envelope-jvm pedido (.formatShopDetails jvm-present (some-> d .-item)
                                                                              (str prefix " item") prefix))))

                    (= "equipado" sub)
                    (let [idx (second resto)]
                      (if (and (<= (count resto) 2)
                               (or (nil? idx) (re-matches #"[1-9][0-9]*" idx)))
                        (p/let [col (desempenho/medir! ctx "pokemon_jvm_collection"
                                       #(.getCollection jvm #js {:chatId chat-id :playerId player-id}))]
                          (envelope-jvm pedido (.formatHeldItem item-eligibility col idx prefix)))
                        (envelope-jvm pedido (.formatHeldItem item-eligibility nil "invalid" prefix))))
                    :else
                    (if (.resolveEvolutionItem item-eligibility item)
                      (p/let [col (desempenho/medir! ctx "pokemon_jvm_collection"
                                     #(.getCollection jvm #js {:chatId chat-id :playerId player-id}))
                              resultado (.buildItemEligibility item-eligibility col item prefix pagina txt?)
                              grid (.-grid resultado)
                              img (when (and (not txt?) grid (pos? (alength grid)))
                                    (render-seguro! ctx "pokemon_jvm_media_item"
                                      #(.renderTeamGrid jvm-media grid
                                                        #js {:filename "pokemon-por-item.png"
                                                             :title (.-title resultado)
                                                             :subtitle (.-subtitle resultado)
                                                             :ativoIndex -1})))]
                        (envelope-jvm pedido (if img (.-caption resultado) (.-text resultado)) img))
                      (envelope-jvm pedido (.formatItemEligibility item-eligibility nil item prefix pagina)))))

                "evoluir"
                (let [prefix (str config/prefix "pk")
                      idx-txt (first resto)
                      item-raw (second resto)
                      destino-especial (str/join " " (drop 2 resto))]
                  (p/let [col (desempenho/medir! ctx "pokemon_jvm_collection"
                                 #(.getCollection jvm #js {:chatId chat-id :playerId player-id}))
                          items (vec (or (.-collection col) #js []))
                          idx (parse-indice-1based idx-txt (count items))
                          poke (when (some? idx) (nth items idx nil))
                          slug (some-> poke .-species str/lower-case)
                          item-id (when item-raw (.normalizarItem pokeapi item-raw))
                          destino (when (and slug item-id (not= item-id "especial"))
                                    (.destinoPedra pokeapi item-id slug))]
                    (cond
                      (nil? poke)
                      (envelope-jvm pedido
                                    (str "❓ Use " prefix " evoluir <número> <pedra>."
                                         "\nO número é o de " prefix " time."))

                      (= item-id "especial")
                      (evoluir-sinistea! jvm ctx pedido chat-id player-id prefix
                                         idx poke slug destino-especial)

                      (nil? destino)
                      (envelope-jvm pedido (mensagem-pedras prefix slug))

                      :else
                      (concluir-evolucao! jvm ctx pedido chat-id player-id prefix
                                          idx item-id destino poke))))

                "mt"
                (let [prefix (str config/prefix "pk")
                      chave (mt-chave chat-id player-id)
                      sub (str/lower-case (str (or (first resto) "")))
                      args-mt (vec (rest resto))]
                  (cond
                    (or (str/blank? sub) (= "ajuda" sub) (= "help" sub) (= "?" sub))
                    (p/let [inv (.getInventory jvm #js {:chatId chat-id :playerId player-id})]
                      (envelope-jvm pedido
                                    (.formatMtHelp jvm-present prefix
                                                   (qty-item-inventario inv "mt"))))

                    (= "cancelar" sub)
                    (if-let [pend (ler-mt-pendente chave)]
                      (do (limpar-mt-pendente! chave)
                          (envelope-jvm pedido
                                        (str "✅ MT cancelada. *"
                                             (or (:nome-pokemon pend) "Pokémon")
                                             "* mantém os golpes. Nenhuma MT consumida.")))
                      (envelope-jvm pedido
                                    (str "❓ Nenhuma MT pendente. Use " prefix " mt usar <n> <slot>.")))

                    (= "confirmar" sub)
                    (let [pend (ler-mt-pendente chave)]
                      (cond
                        (nil? pend)
                        (envelope-jvm pedido
                                      (str "❓ Nenhuma MT pendente. Use " prefix
                                           " mt usar <n> <slot>."))
                        (or (nil? (:golpe pend)) (str/blank? (str (:id-pokemon pend)))
                            (str/blank? (str (:operation-id pend))))
                        (do (limpar-mt-pendente! chave)
                            (envelope-jvm pedido
                                          "❓ Pendência de MT inválida. Monte de novo com mt usar."))
                        :else
                        (p/let [ativo (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
                                save-ok? (and (= (str (.-activeSaveId ativo))
                                                 (str (:save-id pend)))
                                              (= (long (.-fenceGeneration ativo))
                                                 (long (:fence-generation pend))))]
                          (if-not save-ok?
                            (do (limpar-mt-pendente! chave)
                                (envelope-jvm pedido
                                              (str "⚠️ Save ativo mudou desde a pendência. "
                                                   "Use " prefix " mt usar de novo.")))
                            (-> (p/let [body (clj->js
                                              {:chatId chat-id
                                               :playerId player-id
                                               :saveId (.-activeSaveId ativo)
                                               :fenceGeneration (.-fenceGeneration ativo)
                                               :operationId (:operation-id pend)
                                               :collectionIndex (:idx pend)
                                               :idPokemon (:id-pokemon pend)
                                               :slot (:slot pend)
                                               :expectedSlotSlug (:expected-slot-slug pend)
                                               :catalogVersion (:catalog-version pend)
                                               :golpe (:golpe pend)
                                               :consumeItemId "mt"})
                                        raw (.learnMove jvm body)
                                        data (normalizar-resultado-mt raw)]
                                  (limpar-mt-pendente! chave)
                                  (envelope-jvm pedido
                                                (.formatMtUsed jvm-present data prefix)))
                                (p/catch
                                 (fn [err]
                                   (let [code (str (or (.-code err) ""))]
                                     (cond
                                       ;; Recibo já commitado — recupera sem novo sorteio/consumo.
                                       (or (= "TIMEOUT" code) (= "CONNECT_TIMEOUT" code)
                                           (= "OPERATION_PENDING" code))
                                       (-> (p/let [rec (.getOperation jvm
                                                            #js {:operationId (:operation-id pend)
                                                                 :chatId chat-id
                                                                 :playerId player-id})
                                                   data (mt-data-do-recibo rec)]
                                             (limpar-mt-pendente! chave)
                                             (envelope-jvm pedido
                                                           (.formatMtUsed jvm-present data prefix)))
                                           (p/catch
                                            (fn [_]
                                              (envelope-jvm pedido
                                                            (str "⏳ Confirmação de MT *incerta*. "
                                                                 "Não tente outra MT ainda.\n"
                                                                 "Recupere com `" prefix " recibo "
                                                                 (:operation-id pend) "` "
                                                                 "ou repita `" prefix " mt confirmar`.")))))

                                       (contains? #{"POKEMON_IDENTITY_MISMATCH" "MT_SLOT_CHANGED"
                                                    "MT_MOVE_NOT_ELIGIBLE" "MT_MOVE_NOT_IN_CATALOG"
                                                    "MT_LEARNSET_UNAVAILABLE"
                                                    "MT_CATALOG_VERSION_MISMATCH"}
                                                  code)
                                       (do (limpar-mt-pendente! chave)
                                           (throw err))

                                       :else (throw err))))))))))

                    (= "usar" sub)
                    (p/let [inv (.getInventory jvm #js {:chatId chat-id :playerId player-id})
                            mt-qty (qty-item-inventario inv "mt")
                            col (.getCollection jvm #js {:chatId chat-id :playerId player-id})
                            items (vec (or (.-collection col) #js []))
                            idx (parse-indice-1based (first args-mt) (count items))
                            poke (when (some? idx) (nth items idx nil))
                            slot (parse-indice-1based (second args-mt)
                                                      (count (vec (or (some-> poke .-golpes)
                                                                      #js []))))]
                      (cond
                        (zero? mt-qty)
                        (envelope-jvm pedido
                                      (str "💿 Você não tem MT. Compre com `!loja comprar mt` "
                                           "ou veja " prefix " mt."))

                        (nil? poke)
                        (envelope-jvm pedido
                                      (str "❓ Use " prefix " mt usar <número da coleção> [slot].\n"
                                           "Consulte " prefix " time."))

                        (str/blank? (str (or (.-idPokemon poke) (.-id poke)
                                             (aget poke "id-pokemon"))))
                        (envelope-jvm pedido
                                      "🚫 Este Pokémon não tem ID canônico. Contate um admin.")

                        (ler-mt-pendente chave)
                        (envelope-jvm pedido
                                      (str "⏳ Já há MT pendente. "
                                           prefix " mt confirmar ou " prefix " mt cancelar."))

                        (nil? (second args-mt))
                        (try
                          (let [tipos (vec (or (.-tipos poke) #js []))
                                golpes (vec (or (.-golpes poke) #js []))
                                cands (.listarCandidatosMt pokeapi
                                         (or (.-species poke) (.-nome poke))
                                         #js {:nivel (or (.-nivel poke) 1)
                                              :tipos (clj->js tipos)
                                              :golpesAtuais (clj->js golpes)})]
                            (envelope-jvm pedido
                                          (.formatMtPreview jvm-present poke
                                                            #js {:mtQty mt-qty
                                                                 :candidatos (alength cands)
                                                                 :prefix prefix
                                                                 :idx idx})))
                          (catch :default e
                            (if (= "MT_LEARNSET_UNAVAILABLE" (.-code e))
                              (envelope-jvm pedido
                                            (str "🚫 Learnset de MT ainda não disponível para *"
                                                 (.-nome poke) "*. Espécie fora do catálogo "
                                                 (.mtCatalogVersion pokeapi) "."))
                              (throw e))))

                        (nil? slot)
                        (envelope-jvm pedido
                                      (str "❓ Slot inválido. Use " prefix " mt usar "
                                           (inc idx) " <1-"
                                           (count (vec (or (.-golpes poke) #js []))) ">."))

                        :else
                        (p/let [ativo (.getActiveSave jvm
                                            #js {:chatId chat-id :playerId player-id})]
                          (try
                            (let [tipos (vec (or (.-tipos poke) #js []))
                                  golpes (vec (or (.-golpes poke) #js []))
                                  cands (.listarCandidatosMt pokeapi
                                           (or (.-species poke) (.-nome poke))
                                           #js {:nivel (or (.-nivel poke) 1)
                                                :tipos (clj->js tipos)
                                                :golpesAtuais (clj->js golpes)
                                                :slot slot})
                                  id-poke (str (or (.-idPokemon poke) (.-id poke)
                                                   (aget poke "id-pokemon")))
                                  token (str (js/Date.now) "-" (rand-int 1e9))
                                  op-id (str "mt-confirm:" chat-id ":" player-id ":" token)
                                  golpe-raw (.escolherGolpeMtAleatorio pokeapi cands
                                              (str chat-id "|" player-id "|" id-poke
                                                   "|slot:" slot "|" token))
                                  golpe (when golpe-raw (golpe-para-jvm golpe-raw))
                                  slot-golpe (nth golpes slot nil)
                                  expected-slug (str (or (some-> slot-golpe .-slug)
                                                         (some-> slot-golpe (aget "slug"))
                                                         ""))]
                              (cond
                                (zero? (alength cands))
                                (envelope-jvm pedido
                                              (str "🚫 Nenhum golpe compatível novo para *"
                                                   (.-nome poke) "* com a MT genérica."))

                                (nil? golpe)
                                (envelope-jvm pedido
                                              "🚫 Falha ao sortear golpe compatível. Tente de novo.")

                                :else
                                (do (gravar-mt-pendente!
                                     chave
                                     {:token token
                                      :operation-id op-id
                                      :idx idx
                                      :slot slot
                                      :id-pokemon id-poke
                                      :expected-slot-slug expected-slug
                                      :catalog-version (.mtCatalogVersion pokeapi)
                                      :nome-pokemon (.-nome poke)
                                      :save-id (.-activeSaveId ativo)
                                      :fence-generation (.-fenceGeneration ativo)
                                      :golpe golpe
                                      :candidatos (alength cands)
                                      :expires-at (+ (.now js/Date)
                                                     (* 1000 segundos-mt-pendente))})
                                    (envelope-jvm pedido
                                                  (.formatMtPending jvm-present poke slot
                                                                    #js {:mtQty mt-qty
                                                                         :prefix prefix
                                                                         :candidatos
                                                                         (alength cands)})))))
                            (catch :default e
                              (if (= "MT_LEARNSET_UNAVAILABLE" (.-code e))
                                (envelope-jvm pedido
                                              (str "🚫 Learnset de MT ainda não disponível para *"
                                                   (.-nome poke) "*."))
                                (throw e)))))))

                    :else
                    (envelope-jvm pedido
                                  (str "❓ Use " prefix " mt, " prefix " mt usar <n> [slot], "
                                       prefix " mt confirmar ou " prefix " mt cancelar."))))

                "aprender"
                (let [prefix (str config/prefix "pk")
                      acao (str/lower-case (str (or (first resto) "")))]
                  (p/let [treinador (.getTrainer jvm #js {:chatId chat-id :playerId player-id})
                          idx (or (.-ativoIndex treinador) 0)
                          col (.getCollection jvm #js {:chatId chat-id :playerId player-id})
                          items (vec (or (.-collection col) #js []))
                          poke (when (seq items) (nth items idx nil))
                          ofertas (when poke
                                    (or (.-ofertasGolpes poke) (.-golpesOferecidos poke) #js []))
                          oferta (when (and ofertas (pos? (alength ofertas))) (aget ofertas 0))]
                    (cond
                      (nil? poke)
                      (envelope-jvm pedido (str "❓ Sem Pokémon ativo. " prefix " time"))

                      (and (str/blank? acao) (nil? oferta))
                      (envelope-jvm pedido (.formatMoveOfferMenu jvm-present poke prefix))

                      (and (str/blank? acao) oferta)
                      (envelope-jvm pedido (.formatMoveOfferMenu jvm-present poke prefix))

                      (= acao "recusar")
                      (p/let [ativo (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
                              op-id (.stableOperationId jvm-transport
                                                        (:requestId pedido)
                                                        (str "refuse-offer:" idx))
                              data (.refuseOffer jvm
                                     #js {:chatId chat-id
                                          :playerId player-id
                                          :saveId (.-activeSaveId ativo)
                                          :fenceGeneration (.-fenceGeneration ativo)
                                          :operationId op-id
                                          :collectionIndex idx})]
                        (envelope-jvm pedido (.formatRefuseOffer jvm-present data prefix)))

                      (or (= acao "aceitar") (re-matches #"[1-4]" acao))
                      (if-not oferta
                        (envelope-jvm pedido (.formatMoveOfferMenu jvm-present poke prefix))
                        (let [slot (when (re-matches #"[1-4]" acao)
                                     (dec (js/parseInt acao 10)))
                              golpe (js->clj oferta :keywordize-keys true)]
                          (p/let [ativo (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
                                  op-id (.stableOperationId jvm-transport
                                                            (:requestId pedido)
                                                            (str "learn-offer:" idx ":"
                                                                 (or slot "open")))
                                  data (.learnMove jvm
                                         (clj->js (cond-> {:chatId chat-id
                                                           :playerId player-id
                                                           :saveId (.-activeSaveId ativo)
                                                           :fenceGeneration (.-fenceGeneration ativo)
                                                           :operationId op-id
                                                           :collectionIndex idx
                                                           :golpe golpe
                                                           :oferta true}
                                                    (some? slot) (assoc :slot slot))))]
                            (envelope-jvm pedido (.formatLearnMove jvm-present data prefix)))))

                      :else
                      (envelope-jvm pedido
                                    (str "❓ Use " prefix " aprender, "
                                         prefix " aprender <1-4>, aceitar ou recusar.")))))

                "reaprender"
                (let [prefix (str config/prefix "pk")]
                  (p/let [treinador (.getTrainer jvm #js {:chatId chat-id :playerId player-id})
                          idx (or (.-ativoIndex treinador) 0)
                          col (.getCollection jvm #js {:chatId chat-id :playerId player-id})
                          items (vec (or (.-collection col) #js []))
                          poke (when (seq items) (nth items idx nil))
                          hist (when poke (or (.-historicoGolpes poke) #js {}))
                          removidos (when poke (vec (or (.-golpesRemovidos poke) #js [])))
                          conhecidos (set (map #(or (.-slug %) (get % "slug"))
                                               (vec (or (some-> poke .-golpes) #js []))))
                          opcoes (->> (concat (js->clj (js/Object.keys (or hist #js {})))
                                             removidos)
                                      distinct
                                      (remove #(contains? conhecidos %))
                                      sort
                                      vec)
                          escolha (when (re-matches #"[1-9][0-9]*" (str (or (first resto) "")))
                                    (dec (js/parseInt (first resto) 10)))
                          slug (when (and escolha (<= 0 escolha) (< escolha (count opcoes)))
                                 (nth opcoes escolha))
                          slot-txt (second resto)
                          slot (when (re-matches #"[1-4]" (str slot-txt))
                                 (dec (js/parseInt slot-txt 10)))]
                    (cond
                      (nil? poke)
                      (envelope-jvm pedido (str "❓ Sem Pokémon ativo. " prefix " time"))
                      (empty? resto)
                      (envelope-jvm pedido
                                    (.formatRelearnMenu jvm-present poke (clj->js opcoes) prefix))
                      (nil? slug)
                      (envelope-jvm pedido
                                    (str "❓ Consulte " prefix " reaprender e use números válidos."))
                      :else
                      (p/let [ativo (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
                              op-id (.stableOperationId jvm-transport
                                                        (:requestId pedido)
                                                        (str "relearn:" idx ":" slug))
                              data (.relearnMove jvm
                                     (clj->js (cond-> {:chatId chat-id
                                                       :playerId player-id
                                                       :saveId (.-activeSaveId ativo)
                                                       :fenceGeneration (.-fenceGeneration ativo)
                                                       :operationId op-id
                                                       :collectionIndex idx
                                                       :slug slug}
                                                (some? slot) (assoc :slot slot))))]
                        (envelope-jvm pedido (.formatRelearnMove jvm-present data prefix))))))

                "removergolpe"
                (let [prefix (str config/prefix "pk")
                      chave [chat-id player-id]]
                  (p/let [treinador (.getTrainer jvm #js {:chatId chat-id :playerId player-id})
                          idx (or (.-ativoIndex treinador) 0)
                          col (.getCollection jvm #js {:chatId chat-id :playerId player-id})
                          items (vec (or (.-collection col) #js []))
                          poke (when (seq items) (nth items idx nil))
                          golpes (vec (or (some-> poke .-golpes) #js []))
                          slot (parse-indice-1based (first resto) (count golpes))]
                    (cond
                      (nil? poke)
                      (envelope-jvm pedido (str "❓ Sem Pokémon ativo. " prefix " time"))
                      (get @remocoes-pendentes chave)
                      (envelope-jvm pedido
                                    (str "⏳ Já há remoção marcada. Aguarde ou "
                                         prefix " cancelar."))
                      (< (count golpes) 2)
                      (envelope-jvm pedido
                                    (str "🚫 *" (.-nome poke) "* precisa manter ao menos um golpe."))
                      (nil? slot)
                      (envelope-jvm pedido
                                    (str "❓ Use " prefix " removergolpe <1-" (count golpes) ">."))
                      :else
                      (let [golpe (nth golpes slot)
                            nome-g (or (.-nomeExibicao golpe) (.-slug golpe) "golpe")
                            token (str (js/Date.now) "-" (rand-int 100000))
                            timer (js/setTimeout
                                   (fn []
                                     (when (= token (:token (get @remocoes-pendentes chave)))
                                       (swap! remocoes-pendentes dissoc chave)
                                       (-> (p/let [ativo (.getActiveSave jvm
                                                             #js {:chatId chat-id
                                                                  :playerId player-id})
                                                   op-id (.stableOperationId
                                                          jvm-transport
                                                          (str "rmg-" token)
                                                          (str "forget:" idx ":" slot))
                                                   _ (.forgetMove jvm
                                                        #js {:chatId chat-id
                                                             :playerId player-id
                                                             :saveId (.-activeSaveId ativo)
                                                             :fenceGeneration (.-fenceGeneration ativo)
                                                             :operationId op-id
                                                             :collectionIndex idx
                                                             :slot slot})]
                                             nil)
                                           (p/catch (fn [err]
                                                      (js/console.warn "[PokemonJVM] forget:"
                                                                       (.-message err)))))))
                                   (* 1000 segundos-remover-golpe))]
                        (swap! remocoes-pendentes assoc chave
                               {:token token :timer timer :slot slot
                                :nome-golpe nome-g :nome-pokemon (.-nome poke)})
                        (envelope-jvm pedido
                                      (str "⚠️ Removendo *" nome-g "* de *" (.-nome poke)
                                           "* em " segundos-remover-golpe "s.\n"
                                           "Mudou de ideia? " prefix " cancelar"))))))

                "cancelar"
                (let [chave [chat-id player-id]
                      pendente (get @remocoes-pendentes chave)
                      prefix (str config/prefix "pk")]
                  (if pendente
                    (do (js/clearTimeout (:timer pendente))
                        (swap! remocoes-pendentes dissoc chave)
                        (envelope-jvm pedido
                                      (str "✅ Beleza, *" (:nome-golpe pendente)
                                           "* continua com *" (:nome-pokemon pendente) "*.")))
                    (envelope-jvm pedido
                                  (str "❓ Nenhuma remoção marcada. Use " prefix
                                       " removergolpe <número>."))))

                (envelope-jvm pedido
                              (.formatUnavailable jvm-present (str/join " " args))))]
        (entregar-envelope-jvm! message ctx pedido envelope))))))))

(defn executar [message comando argumentos]
  (let [ctx (desempenho/contexto-de message)
        argumentos (or argumentos "")]
    (enfileirar-comando!
     message comando argumentos
     (fn []
       (if (jvm-configurado?)
         ;; Adaptador JVM: fail-closed; sem fallback Cassandra/legado em falha.
         ;; Top-level !pokedex é espécie (PokeAPI no Node), não a coleção pessoal.
         (-> (p/let [pedido (contexto-pedido message comando argumentos)
                     _ (if (especie-pokedex-top-level? comando)
                         (executar-especie-pokedex! message ctx pedido argumentos)
                         (executar-jvm! message ctx pedido
                                        (tokens-para-jvm comando argumentos)))]
               nil)
             (p/catch (fn [erro]
                        (let [code (str/upper-case (str (or (.-code erro) "DELIVERY")))
                              det (or (.-details erro) #js {})
                              tokens-jvm (when (jvm-configurado?)
                                           (try
                                             (tokens-para-jvm comando argumentos)
                                             (catch :default _ nil)))
                              scoped (when (seq tokens-jvm)
                                       (try
                                         (.resolveScopedCommand jvm-present (clj->js tokens-jvm))
                                         (catch :default _ nil)))
                              plan (when (seq tokens-jvm)
                                     (try
                                       (.planPotionRoute jvm-present (clj->js tokens-jvm))
                                       (catch :default _ nil)))]
                          (when (= code "INVALID_QUERY")
                            (js/console.warn
                             (js/JSON.stringify
                              (clj->js {:event "pokemon_invalid_query"
                                        :ts (.now js/Date)
                                        :cmd (when scoped (.-cmd scoped))
                                        :scope (when scoped (.-scope scoped))
                                        :handler (when plan (.-handler plan))
                                        :jvmMethod (when plan (.-write plan))
                                        :itemId (when plan (.-itemId plan))
                                        :required (aget det "required")
                                        :invalidField (or (aget det "field")
                                                          (aget det "invalidField"))
                                        :errorCode code}))))
                          (js/console.warn "[PokemonJVM] Falha:" code
                                           (or (.-status erro) "") (.-message erro)
                                           (when (.-details erro)
                                             (js/JSON.stringify (.-details erro))))
                          (let [texto (mensagem-falha erro)]
                            (.reply message texto))))))
         ;; Adaptador legado: pokemon-service trata !pokedex como espécie.
         (-> (p/let [pedido (contexto-pedido message comando argumentos)
                     http (cliente!)
                     resposta (desempenho/medir! ctx "pokemon_http"
                                #(.command http (clj->js (update pedido :context dissoc :raidCaptureQuote))))
                     resposta (js->clj resposta :keywordize-keys true)
                     _ (when-not (= (:requestId pedido) (:requestId resposta))
                         (throw (erro-contrato "requestId Pokémon divergente.")))
                     _ (when-let [tempos (:timings resposta)]
                         (js/console.log "[PokemonHTTP]" (js/JSON.stringify
                            (clj->js {:requestId (:requestId pedido) :timings tempos}))))
                     _ (entregar! http (fn [conteudo opcoes] (.reply message conteudo nil opcoes))
                                  ctx (str "command:" (:requestId pedido)) resposta)]
               nil)
             (p/catch (fn [erro]
                        (js/console.warn "[PokemonHTTP] Falha:" (or (.-code erro) "DELIVERY") (or (.-status erro) "")
                                         (when (= "INVALID_RESPONSE" (.-code erro)) (.-message erro)))
                        (.reply message (mensagem-falha erro)))))))
     ctx)))

(defn- iniciar-desafio-ginasio!
  "Inicia insígnia (`insignia`, sempre NPC) ou território (`territorio`)."
  [jvm ctx pedido chat-id player-id player-name gym-id modo]
  (p/let [detail (desempenho/medir! ctx "pokemon_jvm_gym_detail"
                   #(.getGym jvm #js {:chatId chat-id :playerId player-id :gymId gym-id}))
          gym (.-gym detail)
          _ (when-not (.-desbloqueado gym)
              (throw (erro-contrato
                      (str "🔒 Você ainda não pode desafiar este ginásio.\n"
                           "Veja o requisito em `" config/prefix "pk gym`."))))
          ocup (.-ocupacao gym)
          ativo (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
          op-id (.stableOperationId jvm-transport
                                    (:requestId pedido)
                                    (str "gym-" modo ":" gym-id))
          cands (if (and ocup (not= modo "insignia"))
                  #js []
                  (p/let [rolled (desempenho/medir! ctx "pokemon_jvm_gym_npc_roll"
                                   #(.rollGymNpcSpecies jvm
                                      #js {:gymId gym-id :seed op-id}))
                          spp (.-species rolled)]
                    (desempenho/medir! ctx "pokemon_jvm_gym_npc"
                      #(.buildGymNpcTeam pokeapi spp))))
          data (desempenho/medir! ctx "pokemon_jvm_gym_challenge"
                 #(.startGymChallenge jvm
                    #js {:chatId chat-id
                         :playerId player-id
                         :saveId (.-activeSaveId ativo)
                         :fenceGeneration (.-fenceGeneration ativo)
                         :operationId op-id
                         :gymId gym-id
                         :candidates cands
                         :modo modo
                         :nome player-name}))
          texto (.formatGymChallengeStart jvm-present data (str config/prefix "pk"))
          battle (.-battle data)
          present (turno-apresentado texto battle player-id)
          hp-map (some-> battle .-hp)
          px (some-> battle .-pokemonX)
          po (some-> battle .-pokemonO)
          img (render-seguro! ctx "pokemon_jvm_media_gym"
                #(.renderHuntArena jvm-media
                    #js {:area nil
                         :gymId gym-id
                         :pokemonX px
                         :pokemonO po
                         :fugiu false
                         :aguardandoCaptura false
                         :caption texto
                         :mostrarEntrada true
                         :hpX (when hp-map
                                #js {:atual (.-x hp-map)
                                     :max (or (some-> px .-hp) (.-x hp-map))})
                         :hpO (when hp-map
                                #js {:atual (.-o hp-map)
                                     :max (or (some-> po .-hp) (.-o hp-map))})}))]
    (envelope-turno pedido present img)))

(defn- texto-liga
  [status prefix modo]
  (let [badges (or (.-badges status) 0)
        prox (some-> status .-proximoElite)
        camp (.-campeao status)]
    (case modo
      "insignias"
      (.formatBadgeAlbum jvm-present status prefix)
      "elite"
      (str "❄️ *Elite dos Quatro*\n"
           "Lorelei → Bruno → Agatha → Lance\n"
           "Insígnias: " badges "/8 · Vitórias na Elite: "
           (count (or (some-> status .-eliteProgresso array-seq) [])) "/4\n\n"
           "Para entrar, tenha 8 insígnias e 3 Pokémon saudáveis. As lutas são 3×3, sem cura automática. Perdeu ou desistiu? Volta pra Lorelei.\n\n"
           (cond
             (< badges 8)
             (str "🔒 Faltam " (- 8 badges) " insígnias pra liberar a Elite.\n\n📌 *Próximo passo*\n"
                  (str "`" prefix " gym`"))
             (.-eliteCompleta status)
             (str "👑 Você venceu os quatro! Agora pode disputar o título do grupo.\n\n📌 *Próximo passo*\n"
                  (str "`" prefix " campeao desafiar`"))
             :else
             (str "⚔️ Próxima batalha: *" (or (some-> prox .-nome) "Lorelei") "*\n\n📌 *Próximo passo*\n"
                  (str "`" prefix " elite desafiar`"))))
      "campeao"
      (str "👑 *Campeão de Kanto*\n"
           (if camp
             (str "Atual: *" (.-nome camp) "*\nDefesas: " (or (.-defesas camp) 0) "\n")
             "O título está com o campeão NPC.\n")
           "O título é do grupo e não expira com a temporada de territórios.\n\n"
           (if (and (>= badges 8) (.-eliteCompleta status))
             (str "Vença o campeão atual para assumir o título.\n\n📌 *Próximo passo*\n"
                  (str "`" prefix " campeao desafiar`"))
             (str "🔒 Junte as 8 insígnias e supere a Elite pra poder disputar a coroa.\n\n📌 *Próximo passo*\n"
                  (str "`" prefix (if (< badges 8) " gym" " elite") "`"))))
      "temporada"
      (.formatGymSeason jvm-present (.-temporada status) prefix))))

(defn- executar-liga!
  [jvm ctx pedido chat-id player-id player-name modo resto]
  (let [prefix (str config/prefix "pk")
        sub (str/lower-case (str (or (first resto) "")))]
    (cond
      (contains? #{"ajuda" "help"} sub)
      (let [texto (.formatHelp jvm-present modo prefix)]
        (if (#{"elite" "campeao"} modo)
          (envelope-ginasio! ctx pedido texto modo)
          (envelope-jvm pedido texto)))

      (#{"atk" "trocar" "desistir" "batalha"} sub)
      (p/let [enc (.getEncounter jvm #js {:chatId chat-id :playerId player-id})
              encontro (some-> enc .-encounter)
              certo? (and encontro (= modo (str (.-modo encontro))) (.-active encontro))]
        (cond
          (not certo?)
          (envelope-jvm pedido
                        (str "❓ Não há batalha de " modo " aberta.\n`"
                             prefix " " modo "`"))
          (= sub "batalha")
          (envelope-jvm pedido (.formatBattleState jvm-present encontro prefix))
          (= sub "desistir")
          (p/let [ativo (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
                  op-id (.stableOperationId jvm-transport (:requestId pedido) (str modo "-leave"))
                  data (.leaveBattle jvm
                         (clj->js {:chatId chat-id :playerId player-id
                                   :saveId (.-activeSaveId ativo)
                                   :fenceGeneration (.-fenceGeneration ativo)
                                   :operationId op-id
                                   :battleId (.-battleId encontro)}))]
            (envelope-jvm pedido
                          (str "🏳️ Desistência registrada. Sem moedas.\n"
                               (if (= modo "elite")
                                 "O progresso da Elite volta para Lorelei.\n"
                                 "O campeão manteve o título.\n")
                               "\n📌 `" prefix " " modo "`")))
          (= sub "trocar")
          (let [n (js/parseInt (or (second resto) "1") 10)]
            (confirmar-turno-encontro!
             jvm ctx pedido chat-id player-id encontro
             {:action "switch" :move-index (if (js/isNaN n) 0 (max 0 (dec n)))}))
          :else
          (let [escolha (escolha-ataque
                         (into [modo "atk"] (rest resto))
                         {:prefix prefix :scope modo
                          :moves (some-> encontro .-pokemonX .-golpes)})]
            (if-not (:ok escolha)
              (envelope-jvm pedido (:message escolha))
              (confirmar-turno-encontro!
               jvm ctx pedido chat-id player-id encontro
               {:action "attack" :move-index (:moveIndex escolha)})))))

      (and (= modo "campeao") (= sub "renunciar"))
      (p/let [ativo (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
              op-id (.stableOperationId jvm-transport (:requestId pedido) "champion-resign")
              _ (.resignChampionship jvm
                  #js {:chatId chat-id :playerId player-id
                       :saveId (.-activeSaveId ativo)
                       :fenceGeneration (.-fenceGeneration ativo)
                       :operationId op-id})]
        (envelope-jvm pedido
                      (str "👑 Você renunciou. O título voltou ao NPC.\n\n📌 `"
                           prefix " campeao`")))

      (or (= modo "insignias")
          (contains? #{"" "progresso" "historico" "ranking"} sub))
      (p/let [status (.getLeagueStatus jvm #js {:chatId chat-id :playerId player-id})
              texto (texto-liga status prefix (if (= modo "insignias") "insignias" modo))
              img (when (= modo "insignias")
                    (render-seguro! ctx "pokemon_jvm_media_badges"
                      #(let [ids (or (js/Object.keys (or (.-insignias status) #js {})) #js [])]
                         (.renderBadgeAlbum jvm-media
                           #js {:nome (or player-name player-id)
                                :conquistadas ids
                                :total (.-badges status)
                                :proximo (some-> status .-proximoElite .-nome)}))))]
        (if (#{"elite" "campeao"} modo)
          (envelope-ginasio! ctx pedido texto modo)
          (envelope-turno pedido (turno-apresentado texto nil player-id) img)))

      (= sub "desafiar")
      (p/let [status (.getLeagueStatus jvm #js {:chatId chat-id :playerId player-id})
              alvo (if (= modo "elite")
                     (some-> status .-proximoElite .-id)
                     "campeao")
              especies (js->clj (if (= modo "elite")
                                  (or (.-eliteSpecies status) #js [])
                                  (or (.-championSpecies status) #js [])))
              ativo (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
              op-id (.stableOperationId jvm-transport (:requestId pedido)
                                         (str modo "-start:" (or alvo "npc")))
              cands (if (seq especies)
                      (.buildGymNpcTeam pokeapi (clj->js especies))
                      #js [])
              data (.startGymChallenge jvm
                     #js {:chatId chat-id :playerId player-id
                          :saveId (.-activeSaveId ativo)
                          :fenceGeneration (.-fenceGeneration ativo)
                          :operationId op-id
                          :gymId (or alvo "campeao")
                          :candidates cands
                          :modo modo
                          :nome player-name})
              texto (.formatGymChallengeStart jvm-present data prefix)
              battle (.-battle data)
              ;; Render pós-TX: aguardar a imagem (ou nil no fallback) antes
              ;; de montar o envelope; uma Promise não contém base64.
              img (render-seguro! ctx "pokemon_jvm_media_liga"
                    #(.renderHuntArena jvm-media
                        #js {:gymId (or alvo "campeao")
                             :pokemonX (some-> battle .-pokemonX)
                             :pokemonO (some-> battle .-pokemonO)
                             :caption texto}))]
        (envelope-turno pedido
                       (turno-apresentado
                        (str texto "\n\n📌 `" prefix " " modo " atk 1`")
                        battle player-id)
                       img))

      :else
      (envelope-jvm pedido
                    (str "❓ Comando não reconhecido.\n📌 `" prefix " " modo "`")))))

(defn jogar [message argumentos]
  (executar message "pokemon" argumentos))

(defn- log-raid-auto-delivery! [event fields]
  (js/console.warn
   (js/JSON.stringify
    (clj->js (merge {:event event :ts (.now js/Date)} fields)))))

(defn- evento-sistema-outbox?
  "Anúncios/lembretes de raide automática / eventos temáticos / idle de raid no chat."
  [evento]
  (let [kind (str (or (:kind evento) ""))]
    (or (str/starts-with? kind "raid-reminder")
        (#{"raid-opened" "raid-started" "raid-cancelled"
           "thematic-event-started" "thematic-event-ended"
           "raid-turn-skip" "season-close"} kind)
        ;; Idle de raid: uma msg por chat (playerId pode ser culpado ou "chat").
        (and (= "battle-idle-timeout" kind)
             (let [bk (str (or (get-in evento [:payload :battle-kind])
                               (get-in evento [:payload :battleKind])
                               ""))]
               (= "raid" bk))))))

(defn- entregar-evento-jvm!
  "Retorna a promise do sendMessage — ack JVM só depois do WhatsApp aceitar.
   Aceita outbox de raide (:texto) e notificações idle (:text / payload).
   Lembretes raid-reminder-* → PNG ovo local + legenda.
   raid-opened → PNG do chefe (revelação) + legenda; fallback texto.
   Eventos temáticos → JPEG local de abertura ou encerramento + legenda."
  [evento]
  (if-let [whatsapp @cliente-whatsapp]
    (let [texto (or (:texto evento)
                    (:text evento)
                    (get-in evento [:payload :text])
                    (str "⏳ Tempo limite atingido! A batalha foi encerrada por inatividade"
                         " (" config/pokemon-battle-idle-timeout-seconds
                         "s sem ação válida). Sem recompensas de vitória."))
          mention-ids (or (when-let [xs (:mentions evento)]
                            (when (seq xs) (vec xs)))
                          (when-let [pid (or (:playerId evento) (:player-id evento))]
                            [pid]))
          mentions (when (seq mention-ids) (clj->js mention-ids))
          opts (clj->js (cond-> {} mentions (assoc :mentions mentions)))
          kind (str (or (:kind evento) ""))
          enviar-imagem!
          (fn [media-info fallback-name]
            (if media-info
              (let [media (MessageMedia. (or (.-mimeType media-info) "image/png")
                                         (.-base64 media-info)
                                         (or (.-filename media-info) fallback-name))]
                (.sendMessage whatsapp (:chatId evento) media
                              (js/Object.assign #js {} opts
                                                #js {:caption texto})))
              (.sendMessage whatsapp (:chatId evento) texto opts)))]
      (cond
        (.isRaidReminderKind jvm-media kind)
        (-> (p/let [media-info (.renderRaidEggReminder jvm-media kind)
                    _ (enviar-imagem! media-info "raid-egg.png")]
              nil)
            (p/catch (fn [erro]
                       (js/console.warn "[PokemonJVM] Lembrete raid imagem falhou; texto:"
                                        (or (.-message erro) erro))
                       (.sendMessage whatsapp (:chatId evento) texto opts))))

        (.isThematicEventArtwork jvm-media kind (:id evento))
        (-> (p/let [media-info (.loadThematicEventArtwork jvm-media kind (:id evento))
                    _ (enviar-imagem! media-info "evento-tematico.jpg")]
              nil)
            (p/catch (fn [erro]
                       (js/console.warn "[PokemonJVM] Arte de evento temático falhou; texto:"
                                        (or (.-message erro) erro))
                       (.sendMessage whatsapp (:chatId evento) texto opts))))

        (.isRaidOpenedKind jvm-media kind)
        (-> (p/let [media-js (clj->js (or (:media evento) {}))
                    media-info (.renderRaidOpenedReveal jvm-media media-js)
                    _ (enviar-imagem! media-info "raid-revelada.png")]
              nil)
            (p/catch (fn [erro]
                       (js/console.warn "[PokemonJVM] Revelação raid imagem falhou; texto:"
                                        (or (.-message erro) erro))
                       (.sendMessage whatsapp (:chatId evento) texto opts))))

        ;; raid-started: mesmo pipeline do iniciar manual (formatRaidStart + card).
        (= "raid-started" kind)
        (let [prefix (str config/prefix "pk")
              raid (or (:raid evento)
                       (get-in evento [:payload :raid])
                       {})
              tem-snapshot? (or (map? (:chefe raid))
                                (map? (:vezPokemon raid))
                                (map? (:vez-pokemon raid))
                                (some? (or (:hpChefe raid) (:hp-chefe raid))))
              raid-js (clj->js (assoc raid :auto true))
              present (.withRaidTurnMention jvm-present
                        (if tem-snapshot?
                          (.formatRaidStart jvm-present #js {:raid raid-js :auto true} prefix)
                          texto)
                        raid-js)
              caption (.-text present)
              opts (if (seq (array-seq (.-mentions present)))
                     (js/Object.assign #js {} opts #js {:mentions (.-mentions present)})
                     opts)]
          (-> (p/let [_ (log-raid-auto-delivery!
                         "raid-started-render"
                         {:phase "raid-start-auto"
                          :formatter (if tem-snapshot? "formatRaidStart" "outbox-texto")
                          :hasChefe (boolean (or (map? (:chefe raid))
                                                 (some? (or (:hpChefe raid)
                                                            (:hp-chefe raid)))))
                          :hasAtacante (boolean (or (map? (:vezPokemon raid))
                                                    (map? (:vez-pokemon raid))))
                          :golpes (count (or (get-in raid [:vezPokemon :golpes])
                                             (get-in raid [:vez-pokemon :golpes])
                                             []))
                          :tiposChefe (count (or (get-in raid [:chefe :tipos]) []))})
                      media-info (.renderRaidBattleCard jvm-media
                                   #js {:ginasio (or (:nomeGinasio raid) (:nome-ginasio raid)
                                                     (:ginasio raid) "")
                                        :chefe (clj->js (or (:chefe raid) {}))
                                        :atacante (clj->js (or (:vezPokemon raid)
                                                               (:vez-pokemon raid) {}))
                                        :treinador (or (:vezNome raid) (:vez-nome raid) "")
                                        :hpChefe (or (:hpChefe raid) (:hp-chefe raid))
                                        :hpMax (or (:hpMax raid) (:hp-max raid))
                                        :hpAtacante (or (:vezHp raid) (:vez-hp raid))
                                        :fase (or (:fase raid) "combate")
                                        :turnIndex (or (:turnIndex raid)
                                                       (:turn-index raid) 0)
                                        :renderPhase "raid-start-auto"})
                      media (when media-info
                              (MessageMedia. (or (.-mimeType media-info) "image/png")
                                             (.-base64 media-info)
                                             (or (.-filename media-info) "raid-batalha.png")))
                      _ (if media
                          (.sendMessage whatsapp (:chatId evento) media
                                        (js/Object.assign #js {} opts
                                                          #js {:caption caption}))
                          (.sendMessage whatsapp (:chatId evento) caption opts))]
                nil)
              (p/catch (fn [erro]
                         (js/console.warn "[PokemonJVM] raid-started imagem falhou; texto:"
                                          (or (.-message erro) erro))
                         (.sendMessage whatsapp (:chatId evento) caption opts)))))

        (= "egg-auto-hatch" kind)
        (let [prefix (str config/prefix "pk")
              egg-id (or (:eggId evento) (:egg-id evento))
              hatch-id (or (:hatchId evento) (:hatch-id evento) (str "hatch:" egg-id))
              player-id (or (:playerId evento) (:player-id evento))
              chat-id (:chatId evento)
              sealed-save (or (:saveId evento) (:save-id evento))]
          (when (or (str/blank? (str egg-id)) (str/blank? (str player-id)))
            (throw (erro-contrato "egg-auto-hatch sem eggId/playerId")))
          (-> (p/let [jvm (cliente-jvm!)
                      ativo (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
                      adv (.getAdventure jvm #js {:chatId chat-id :playerId player-id})
                      plan (.resolveEggAutoHatchDelivery jvm-present
                             #js {:event (clj->js evento)
                                  :activeSave ativo
                                  :adventure adv})
                      _ (when (.-defer plan)
                          ;; Save carimbado ≠ ativo: preserva outbox (sem ACK) até voltar ao save.
                          (throw (js/Error.
                                  (str "egg-auto-hatch-deferred:"
                                       (or (.-reason plan) "save_mismatch")))))
                      _ (when (.-alreadyHatched plan)
                          ;; Já entregue (manual ou auto): ACK sem reanunciar.
                          nil)
                      data (when-not (.-alreadyHatched plan)
                             (let [op-id (.stableOperationId jvm-transport
                                                             (str "egg-auto-hatch:" egg-id)
                                                             (str "egg-hatch:" egg-id))
                                   save-id (or (.-saveId plan) sealed-save (.-activeSaveId ativo))]
                               (.hatchEgg jvm
                                 #js {:chatId chat-id
                                      :playerId player-id
                                      :saveId save-id
                                      :fenceGeneration (.-fenceGeneration plan)
                                      :operationId op-id
                                      :eggId egg-id
                                      :hatchId (or (.-hatchId plan) hatch-id)})))
                      _ (when-not data nil)
                      caption (when data (.formatEggHatch jvm-present data prefix))
                      pending? (when data (.isEggHatchPending jvm-present data))
                      media-info (when (and data (not pending?)
                                            (.shouldRenderHatchReveal jvm-present data))
                                   (render-seguro! {:fase "egg-auto-hatch"} "pokemon_jvm_media_hatch"
                                     #(.renderHatchRevealCard jvm-media data
                                                              #js {:filename "ovo-chocou.png"})))
                      media (when media-info
                              (MessageMedia. (or (.-mimeType media-info) "image/png")
                                             (.-base64 media-info)
                                             (or (.-filename media-info) "ovo-chocou.png")))
                      _ (when caption
                          (if media
                            (.sendMessage whatsapp chat-id media
                                          (js/Object.assign #js {} opts #js {:caption caption}))
                            (.sendMessage whatsapp chat-id caption opts)))]
                nil)
              (p/catch (fn [erro]
                         (let [msg (str (or (.-message erro) erro))]
                           (when (str/starts-with? msg "egg-auto-hatch-deferred:")
                             (throw erro))
                           (js/console.warn "[PokemonJVM] egg-auto-hatch imagem/envio; texto:" msg)
                           ;; Nascimento pode estar confirmado; reusa save carimbado (não o ativo).
                           (p/let [jvm (cliente-jvm!)
                                   ativo (.getActiveSave jvm #js {:chatId chat-id :playerId player-id})
                                   adv (.getAdventure jvm #js {:chatId chat-id :playerId player-id})
                                   plan (.resolveEggAutoHatchDelivery jvm-present
                                          #js {:event (clj->js evento)
                                               :activeSave ativo
                                               :adventure adv})
                                   _ (when (.-defer plan)
                                       (throw (js/Error.
                                               (str "egg-auto-hatch-deferred:"
                                                    (or (.-reason plan) "save_mismatch")))))
                                   data (when-not (.-alreadyHatched plan)
                                          (.hatchEgg jvm
                                            #js {:chatId chat-id
                                                 :playerId player-id
                                                 :saveId (.-saveId plan)
                                                 :fenceGeneration (.-fenceGeneration plan)
                                                 :operationId (.stableOperationId
                                                                jvm-transport
                                                                (str "egg-auto-hatch:" egg-id)
                                                                (str "egg-hatch:" egg-id))
                                                 :eggId egg-id
                                                 :hatchId (or (.-hatchId plan) hatch-id)}))
                                   caption (when data (.formatEggHatch jvm-present data prefix))]
                             (when caption
                               (.sendMessage whatsapp chat-id caption opts))))))))
        (= "raid-turn-skip" kind)
        (let [prefix (str config/prefix "pk")
              raid (or (:raid evento)
                       (get-in evento [:payload :raid])
                       {})
              formatted (.formatRaidTurnSkip jvm-present
                            (clj->js (cond-> {:raid raid
                                              :timeoutSeconds (or (:timeout-seconds evento)
                                                                  (get-in evento [:payload :timeout-seconds])
                                                                  60)
                                              :skippedPlayer (or (:skipped-player evento)
                                                                 (get-in evento [:payload :skipped-player]))
                                              :nextPlayer (or (:next-player evento)
                                                              (get-in evento [:payload :next-player]))}
                                             true identity))
                            prefix)
              caption (or (.-text formatted) texto)
              skip-mentions (array-seq (or (.-mentions formatted) #js []))
              opts (if (seq skip-mentions)
                     (js/Object.assign #js {} opts #js {:mentions (clj->js (vec skip-mentions))})
                     opts)]
          (.sendMessage whatsapp (:chatId evento) caption opts))

        (= "battle-idle-timeout" kind)
        (let [payload (or (:payload evento) {})
              bk (or (:battle-kind payload) (:battleKind payload) "wild")
              formatted (.formatBattleIdleTimeout jvm-present
                           (clj->js {:battleKind bk
                                     :timeoutSeconds (or (:timeout-seconds payload)
                                                         (:timeoutSeconds payload)
                                                         config/pokemon-battle-idle-timeout-seconds)
                                     :wildName (or (:wild-name payload) (:wildName payload))
                                     :bossName (or (:boss-name payload) (:bossName payload))}))
              caption (or formatted texto)]
          (.sendMessage whatsapp (:chatId evento) caption opts))

        :else
        (.sendMessage whatsapp (:chatId evento) texto opts)))
    (p/rejected (js/Error. "WhatsApp client ausente no envio de evento JVM."))))

(defn- consultar-eventos-jvm! []
  (when (and @cliente-whatsapp (jvm-configurado?)
             (compare-and-set! consultando-eventos? false true))
    (-> (p/let [jvm (cliente-jvm!)
                resposta (.pendingEvents jvm #js {:limit 50})
                eventos (js->clj (.-events resposta) :keywordize-keys true)
                falhas-sistema (atom #{})]
          (when-not (vector? eventos) (throw (erro-contrato "Lista de eventos JVM inválida.")))
          (reduce
           (fn [anterior evento]
             (p/then anterior
                     (fn [_]
                       (when (and @cliente-whatsapp
                                  ;; Ovos são independentes; os demais eventos de sistema
                                  ;; preservam a ordem do próprio chat se um envio falhar.
                                  (or (= "egg-auto-hatch" (:kind evento))
                                      (not (contains? @falhas-sistema (:chatId evento))))
                                  (config/chat-autorizado? (:chatId evento))
                                  ;; Outbox de sistema (raid auto/lembrete) não tem playerId.
                                  (or (evento-sistema-outbox? evento)
                                      (config/usuario-autorizado?
                                       (or (:playerId evento) (:player-id evento)))))
                         (enfileirar!
                          (:chatId evento)
                          #(-> (p/let [bloqueado? (bloqueio/pokemon-gameplay-bloqueado?
                                                   (:chatId evento))
                                       _ (when-not (and (string? (:id evento)) (string? (:chatId evento)))
                                           (throw (erro-contrato "Identidade de evento JVM inválida.")))
                                       ;; Ovo é uma entrega de gameplay, não um anúncio descartável.
                                       ;; Preserve o evento durante bloqueio para retomada segura.
                                       _ (when (and bloqueado? (= "egg-auto-hatch" (:kind evento)))
                                           (throw (js/Error. "egg-auto-hatch-deferred:blocked_chat")))
                                       ;; Outros anúncios bloqueados: ACK sem enviar.
                                       _ (when-not bloqueado?
                                           (entregar-evento-jvm! evento))
                                       _ (when bloqueado?
                                           (log-raid-auto-delivery!
                                            "raid_auto_delivery_suppressed_blocked"
                                            {:chatId (:chatId evento)
                                             :eventId (:id evento)
                                             :kind (:kind evento)}))
                                       _ (.ackEvent (cliente-jvm!) (:id evento) #js {})]
                                 nil)
                               (p/catch (fn [erro]
                                          (log-raid-auto-delivery!
                                           "raid_auto_delivery_failed"
                                           {:chatId (:chatId evento)
                                            :eventId (:id evento)
                                            :kind (:kind evento)
                                            :result (or (.-code erro) "DELIVERY")})
                                          ;; Sem ACK: nova tentativa no próximo ciclo. Uma falha
                                          ;; não deve bloquear ovos ou eventos de outro chat.
                                          (when-not (= "egg-auto-hatch" (:kind evento))
                                            (swap! falhas-sistema conj (:chatId evento)))
                                          nil)))
                          nil)))))
           (p/resolved nil) eventos))
        (p/catch (fn [erro]
                   (js/console.warn "[PokemonJVM] Eventos pendentes, nova tentativa no próximo ciclo:"
                                    (or (.-code erro) "DELIVERY"))))
        (p/finally #(reset! consultando-eventos? false)))))

(defn- tick-raid-auto-jvm! []
  (when (and (jvm-configurado?) config/pokemon-raid-auto-tick?)
    (-> (p/let [jvm (cliente-jvm!)
                blocked (clj->js (bloqueio/chats-com-pokemon-bloqueado))
                _ (.tickRaidAuto jvm #js {:blockedChatIds blocked})]
          nil)
        (p/catch (fn [erro]
                   (js/console.warn "[PokemonJVM] Tick raid-auto falhou:"
                                    (or (.-code erro) "TICK") (.-message erro)))))))

(defn suspend-gameplay-chat!
  "Congela prazos do chat após !bloquear jogos/pokemon (idempotente)."
  [chat-id]
  (when (and (jvm-configurado?) (string? chat-id) (not (str/blank? chat-id)))
    (-> (p/let [jvm (cliente-jvm!)
                _ (.suspendChatGameplay jvm #js {:chatId (str chat-id)})]
          nil)
        (p/catch (fn [erro]
                   (js/console.warn "[PokemonJVM] Suspend gameplay falhou:"
                                    (or (.-code erro) "SUSPEND") (.-message erro)))))))

(defn resume-gameplay-chat!
  "Retoma prazos após !desbloquear (sem skip/derrota imediata)."
  [chat-id]
  (when (and (jvm-configurado?) (string? chat-id) (not (str/blank? chat-id)))
    (-> (p/let [jvm (cliente-jvm!)
                _ (.resumeChatGameplay jvm #js {:chatId (str chat-id)})]
          nil)
        (p/catch (fn [erro]
                   (js/console.warn "[PokemonJVM] Resume gameplay falhou:"
                                    (or (.-code erro) "RESUME") (.-message erro)))))))

(defn- tick-thematic-events-jvm! []
  "Tick de eventos temáticos — no-op se flag off no JVM."
  (when (jvm-configurado?)
    (-> (p/let [jvm (cliente-jvm!)
                _ (.tickThematicEvents jvm #js {})]
          nil)
        (p/catch (fn [erro]
                   (js/console.warn "[PokemonJVM] Tick thematic-events falhou:"
                                    (or (.-code erro) "TICK") (.-message erro)))))))

(defn- tick-gym-seasons-jvm! []
  (when (jvm-configurado?)
    (-> (p/let [jvm (cliente-jvm!)
                _ (.tickGymSeasons jvm #js {})]
          nil)
        (p/catch (fn [erro]
                   (js/console.warn "[PokemonJVM] Tick de temporadas falhou:"
                                    (or (.-code erro) "TICK") (.-message erro)))))))

(defn- consultar-eventos-interno! []
  (cond
    (jvm-configurado?)
    (do (tick-raid-auto-jvm!)
        (tick-thematic-events-jvm!)
        (tick-gym-seasons-jvm!)
        (consultar-eventos-jvm!))

    (and @cliente-whatsapp (configurado?) (compare-and-set! consultando-eventos? false true))
    (-> (p/let [http (cliente!)
                resposta (.pendingEvents http)
                eventos (js->clj (.-events resposta) :keywordize-keys true)]
          (when-not (vector? eventos) (throw (erro-contrato "Lista de eventos Pokémon inválida.")))
          (reduce
           (fn [anterior evento]
             (p/then anterior
                     (fn [_]
                       (when (and @cliente-whatsapp
                                  (config/chat-autorizado? (:chatId evento))
                                  (config/usuario-autorizado?
                                   (or (:playerId evento) (:player-id evento))))
                         (enfileirar!
                          (:chatId evento)
                          #(when-let [whatsapp @cliente-whatsapp]
                             (p/let [_ (when-not (and (string? (:id evento)) (string? (:chatId evento)))
                                         (throw (erro-contrato "Identidade de evento Pokémon inválida.")))
                                     _ (entregar! http
                                          (fn [conteudo opcoes] (.sendMessage whatsapp (:chatId evento) conteudo opcoes))
                                          nil (str "event:" (:id evento)) evento)
                                     _ (.ack http (:id evento))]
                               nil)) nil)))))
           (p/resolved nil) eventos))
        (p/catch (fn [erro]
                   (js/console.warn "[PokemonHTTP] Eventos pendentes, nova tentativa no próximo ciclo:"
                                    (or (.-code erro) "DELIVERY"))))
        (p/finally #(reset! consultando-eventos? false)))))

(defn- consultar-eventos! []
  ;; O poller de raids/eventos também é produtor assíncrono. O lease local cobre
  ;; toda a consulta, envio e ACK, permitindo o drain antes do gate Datomic.
  (when (.begin node-maintenance)
    (try
      (let [result (consultar-eventos-interno!)]
        (if (and result (fn? (.-then ^js result)))
          (p/finally result #(.end node-maintenance))
          (do (.end node-maintenance) result)))
      (catch :default err
        (.end node-maintenance)
        (js/console.warn "[PokemonHTTP] Poller falhou de forma isolada:" (or (.-code err) "POLL"))
        nil))))

(defn parar! []
  (reset! cliente-whatsapp nil)
  (when-let [timer @relogio-eventos] (js/clearInterval timer))
  (reset! relogio-eventos nil))

(defn iniciar! [client]
  (parar!)
  (reset! cliente-whatsapp client)
  (bloqueio/registrar-gameplay-hooks!
   {:suspend suspend-gameplay-chat!
    :resume resume-gameplay-chat!})
  (when (or (configurado?) (jvm-configurado?))
    (let [timer (js/setInterval consultar-eventos! config/pokemon-event-poll-ms)]
      (.unref timer)
      (reset! relogio-eventos timer))
    (consultar-eventos!)))
