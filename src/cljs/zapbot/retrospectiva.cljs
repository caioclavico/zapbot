(ns zapbot.retrospectiva
  (:require [clojure.string :as str]
            [promesa.core :as p]
            [zapbot.bloqueio :as bloqueio]
            [zapbot.config :as config]
            [zapbot.historico :as historico]
            ["node:fs/promises" :as fs]
            ["node:path" :as path]))

(def ^:private ^js live-lib (js/require "../src/js/presentation/odisseu/odisseu-retrospective-live.cjs"))
(def ^:private ^js vinculador
  (.create (js/require "../src/js/presentation/odisseu/odisseu-retrospective-claims.cjs")))
(defonce ^:private live (atom nil))
(def ^:private ^js match-lib (js/require "../src/js/presentation/odisseu/odisseu-retrospective-matches.cjs"))

(defn- match-ledger [diretorio]
  (.createMatchLedger match-lib #js {:directory diretorio
                                    :key (aget (.-env js/process) "ODISSEU_TELEMETRY_HMAC_KEY")}))

(defn painel-matches []
  (when-let [^js ledger (match-ledger config/retrospectiva-diretorio)]
    (.total ledger nil nil)))

(defn iniciar! []
  (when-not @live
    (let [env (.-env js/process)]
      (try
        (reset! live (.createMultiCollector live-lib
                         #js {:group (aget env "RETROSPECTIVA_LIVE_GROUP")
                              :allGroups (= "true" (aget env "RETROSPECTIVA_LIVE_ALL_GROUPS"))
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
      (.observePoll collector message)
      (.observe collector message config/prefix)
      (catch :default _
        (js/console.warn "[retrospectiva] evento não contabilizado")))))

(defn observar-voto! [^js voto]
  (when-let [^js collector @live]
    (.observePoll collector (aget voto "parentMessage") true)))

(defn parar! []
  (when-let [^js collector @live]
    (reset! live nil)
    (.catch (.close collector)
            (fn [_] (js/console.warn "[retrospectiva] não foi possível salvar a última contagem")))))

(defn- automatico [grupo autor ano participantes]
  (if-let [^js collector @live]
    (p/then (.summary collector grupo autor ano (clj->js participantes)) #(js->clj % :keywordize-keys true))
    (p/resolved nil)))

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

(defn- totais-midia [historico automatico cobertura inicio timezone]
  (cond
    (not (seq historico)) automatico
    (and (number? inicio) (= timezone (:timezone cobertura))
         (number? (:antesEventoEpochMs cobertura))
         (<= (:antesEventoEpochMs cobertura) inicio))
    (merge-with + historico automatico)
    :else historico))

(defn consolidar
  "Não soma fontes antigas ou sobrepostas sem um corte verificável."
  [{:keys [grupo pessoas coberturaGrupo coberturaMidias]} autor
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
                      :midias (:midias live-pessoa)
                      :dias (count (set (concat (:diasRegistrados anterior)
                                                (:diasRegistrados live-pessoa))))})]
        {:mensagens (+ (:mensagens grupo) (:mensagens live-grupo))
         :comandos (+ (:comandos grupo) (:comandos live-grupo))
         :diaPico (some-> pico first name) :mensagensPico (second pico)
         :mensagensPorDia dias :pessoa pessoa :midias (totais-midia (:midias grupo) (:midias live-grupo) coberturaMidias inicioEventoEpochMs timezone) :enquetes (:enquetes live-grupo) :incompleto incompleto}))))

(defn- quantidade [n singular plural]
  (str (numero n) " " (if (= n 1) singular plural)))

(def ^:private formato-media
  (js/Intl.NumberFormat. "pt-BR" #js {:maximumFractionDigits 1}))

(defn- linha-media [mensagens dias]
  (when (and (number? mensagens) (pos? mensagens) (number? dias) (pos? dias))
    (str "\n📊 Média: " (.format formato-media (/ mensagens dias))
         (if (= mensagens dias) " mensagem por dia ativo" " mensagens por dia ativo"))))

(defn- dias-ativos-grupo [mensagens mensagens-por-dia]
  (when (and (map? mensagens-por-dia)
             (= mensagens (reduce + 0 (vals mensagens-por-dia))))
    (count (filter pos? (vals mensagens-por-dia)))))

(def ^:private tipos-midia
  [[:figurinhas "😂" "figurinha" "figurinhas" "Álbum de figurinhas"]
   [:fotos "📸" "foto" "fotos" "Olhar de fotógrafo"]
   [:videos "🎬" "vídeo" "vídeos" "Modo cineasta"]
   [:audios "🎙️" "áudio" "áudios" "Modo podcast"]])

(defn- linha-midia [midias]
  (let [itens (keep (fn [[k emoji singular plural]]
                      (let [n (get midias k 0)]
                        (when (pos? n) (str emoji " " (quantidade n singular plural)))))
                    tipos-midia)]
    (when (seq itens)
      (str "\n" (str/join " · " itens)))))

(defn- destaque-midia [midias]
  (let [[k emoji _ _ titulo] (first (sort-by (fn [[k]] (- (get midias k 0))) tipos-midia))]
    (when (>= (get midias k 0) 3)
      (str "\n" emoji " Seu destaque: *" titulo "*"))))

(defn- linha-enquetes [{:keys [total top tied voters]}]
  (when (pos? (or total 0))
    (str "\n🗳️ " (quantidade total "enquete registrada" "enquetes registradas")
         (when (> (or tied 0) 1)
           (str "\n🏆 " tied " enquetes empataram com " (quantidade voters "votante" "votantes")))
         (when top
           (str "\n🏆 Mais votada"
                (if (seq (:question top)) (str ": “" (:question top) "”") (str " (" (dia (:day top)) ")"))
                " · " (quantidade (:voters top) "votante" "votantes")
                (when (seq (:winners top))
                  (str "\n🥇 " (if (> (count (:winners top)) 1) "Empate: " "Opção mais votada: ")
                       (str/join " / " (:winners top)) " · "
                       (quantidade (:winningVotes top) "voto" "votos"))))))))

(def ^:private aviso-registros "ℹ️ Os números podem estar incompletos, pois dependem do histórico disponível no Odisseu.")

(defn- comando-outro-eu [prefixo acao]
  (str "*" prefixo "retrospectiva outro-eu " acao "*"))

(defn- linha-outro-eu [{:keys [outroEu participaOutroEu recusouOutroEu]}]
  (cond
    outroEu (str "\n\n🪞 *Seu outro eu no grupo: " (:nome outroEu) "*"
                 "\nO que vocês têm em comum? " (if-let [periodo (:periodo outroEu)]
                   (str "Vocês aparecem mais " (if (= "noite" periodo) "à " "de ") periodo)
                   (case (:motivo outroEu)
                   "dias ativos" "vocês aparecem em uma frequência parecida"
                   "ritmo de mensagens" "vocês escrevem em um ritmo parecido"
                   "uso de comandos" "vocês usam comandos com uma frequência parecida"
                   "vocês têm uma atividade parecida")) ".")
    participaOutroEu "\n\n🪞 *Seu outro eu no grupo*\nAinda não encontramos alguém com atividade parecida entre quem aceitou participar."
    recusouOutroEu nil
    :else (str "\n\n🪞 *Quer participar do Outro Eu?* Se aceitar, seu nome poderá aparecer como par neste grupo."
               "\n\n✅ Participar: " (comando-outro-eu config/prefix "participar")
               "\n🙅 Agora não: " (comando-outro-eu config/prefix "agora-nao"))))

(defn- texto [ano {:keys [mensagens comandos diaPico mensagensPico mensagensPorDia midias enquetes]} pessoa live]
  (let [{:keys [entrada primeiroRegistro dias mensagensDiaPicoGrupo]} pessoa]
    (str "🎉 *RETROSPECTIVA " ano "*"
         "\n\n👥 *O ano do grupo*"
         "\n💬 " (quantidade mensagens "mensagem" "mensagens")
         (linha-media mensagens (dias-ativos-grupo mensagens mensagensPorDia))
         "\n🎮 " (quantidade comandos "comando" "comandos")
         (when diaPico
           (str "\n🔥 Dia mais movimentado: " (dia diaPico) ", com "
                (quantidade mensagensPico "mensagem" "mensagens")))
         (linha-midia midias)
         (linha-enquetes enquetes)
         "\n\n✨ *Sua participação*"
         (if pessoa
           (str (when-let [desde (or entrada primeiroRegistro)]
                  (str "\nDesde " (if entrada "sua entrada em " "seu primeiro registro em ") (data-br desde)))
                "\n💬 " (quantidade (:mensagens pessoa) "mensagem vinculada a você" "mensagens vinculadas a você")
                (linha-media (:mensagens pessoa) dias)
                "\n🎮 " (quantidade (:comandos pessoa) "comando enviado" "comandos enviados")
                "\n📅 " (quantidade dias "dia ativo" "dias ativos")
                (linha-midia (:midias pessoa))
                (destaque-midia (:midias pessoa))
                (when (some? mensagensDiaPicoGrupo)
                  (str "\n🔥 No dia mais movimentado: "
                       (quantidade mensagensDiaPicoGrupo "mensagem sua" "mensagens suas"))))
           "\nAinda não há registros vinculados a você.")
         (when live (linha-outro-eu live))
         "\n\n" aviso-registros)))

(defn formatar
  "Exibe um único total por escopo, sem atribuir dados a outro participante."
  [{:keys [schema ano grupo pessoas] :as cartao} autor & [live]]
  (if (not= 2 schema)
    "Esta retrospectiva precisa ser reimportada no formato atual."
    (let [autor (when (and (string? autor) (re-matches #"[0-9]+@(?:c\.us|lid)" autor)) autor)
          live (cond-> live (nil? autor) (dissoc :pessoa))
          anterior (get pessoas autor)
          total (when live (consolidar cartao autor live))
          pessoal (cond
                    (:pessoa total) (merge (select-keys anterior [:entrada :primeiroRegistro]) (:pessoa total))
                    (and anterior total) (-> anterior (dissoc :mensagensDiaPicoGrupo) (assoc :midias (:midias (:pessoa live))))
                    anterior anterior
                    :else (:pessoa live))]
      (texto ano (or total (cond-> (merge grupo (select-keys (:grupo live) [:enquetes]))
                               (not (seq (:midias grupo))) (assoc :midias (get-in live [:grupo :midias])))) pessoal live))))

(defn formatar-automatico [ano {:keys [grupo pessoa] :as live}]
  (texto ano grupo pessoa live))

(defn ano-atual [agora timezone]
  (try
    (.format (js/Intl.DateTimeFormat. "en-US" #js {:year "numeric" :timeZone timezone}) agora)
    (catch :default _ (str (.getUTCFullYear agora)))))

(defn selecionar-ano [args ano-padrao]
  (case (count args)
    0 ano-padrao
    1 (when (re-matches #"[2-9][0-9]{3}" (or (first args) "")) (first args))
    nil))

(defn convite-vinculo [nome prefixo oferecer-outro-eu?]
  (str "📊 *Confirme seu nome na Retrospectiva 2026*"
       "\n\n*Nome identificado:* " (str/replace nome #"[*_~`]" "")
       "\n\n*Você confirma que o nome apresentado é o seu no histórico deste grupo?*"
       "\nSe não tiver certeza ou se outra pessoa usava o mesmo nome, não confirme."
       "\nResponda neste grupo em até 10 minutos."
       (if oferecer-outro-eu?
         (str "\n\n📊 Só vincular meu histórico:\n*" prefixo "retrospectiva confirmar*"
              "\n\n🪞 Vincular e participar do Outro Eu:\n*" prefixo "retrospectiva confirmar participar*"
              "\nAo participar, seu nome pode aparecer como par neste grupo. Você pode sair a qualquer momento.")
         (str "\n\nPara vincular:\n*" prefixo "retrospectiva confirmar*"))
       "\n\nℹ️ Usamos o histórico deste grupo exportado do WhatsApp para contar mensagens anteriores à coleta do Odisseu. Guardamos só as contagens, não o texto das mensagens."
       "\nO histórico pode não cobrir todo o período. Se você mudou de nome, algumas mensagens antigas podem ficar de fora. Se outra pessoa usava o mesmo nome, a contagem pode incluir mensagens dela."
       "\nO vínculo vale só para o histórico importado de 2026. As mensagens novas são contadas pelo ID da sua conta, mesmo se você mudar de nome."
       (when oferecer-outro-eu?
         (str "\n\nSe não quiser vincular o histórico, dá pra entrar só no Outro Eu:\n"
              (comando-outro-eu prefixo "participar")))))

(defn- escolher-outro-eu [grupo autor escolha]
  (if-let [^js collector @live]
    (-> (.setTwin collector grupo autor escolha)
        (p/catch (constantly false)))
    (p/resolved false)))

(defn confirmar-com-outro-eu
  "A adesão combinada só é tentada após o vínculo ter sido confirmado."
  [status combinar? salvar]
  (if (and (= "confirmed" status) combinar?)
    (-> (p/resolved nil)
        (p/then (fn [_] (salvar)))
        (p/catch (constantly false)))
    (p/resolved nil)))

(defn- nome-whatsapp [^js message]
  (if (fn? (.-getContact message))
    (-> (p/let [^js contato (.getContact message)]
          (when contato (.-pushname contato)))
        (p/timeout 2500)
        (p/catch (constantly nil)))
    (p/resolved nil)))

(defn- renderizar-com-vinculo [^js message grupo ano autor raw cartao live-data confirmar? combinar? diretorio prefixo]
  (let [normal #(formatar cartao autor live-data)
        pode-convidar? (and live-data (not (:participaOutroEu live-data)) (not (:recusouOutroEu live-data)))
        somente-atual? (and (:pessoa live-data) (not (get-in cartao [:pessoas autor])))
        parcial #(str (normal)
                      (when somente-atual?
                        "\n\n🔎 Seu resumo pessoal inclui só mensagens desde o início da contagem automática."))]
    (if (and (= ano "2026") (consolidar cartao autor live-data))
      (-> (.run vinculador
                #js {:directory diretorio :group grupo :year ano
                     :author autor :rawCard raw :card (clj->js cartao)
                     :liveCut (:inicioEventoEpochMs live-data) :timezone (:timezone live-data)
                     :confirm confirmar? :contactName #(nome-whatsapp message)})
          (p/then (fn [resultado]
                    (let [{:keys [status aggregate name]} (js->clj resultado :keywordize-keys true)]
                      (case status
                        "offer" (convite-vinculo name prefixo pode-convidar?)
                        "confirmed"
                        (p/let [aderiu? (confirmar-com-outro-eu status combinar?
                                          #(escolher-outro-eu grupo autor true))
                                recusou? (when (and (not combinar?) pode-convidar?)
                                           (escolher-outro-eu grupo autor "later"))
                                dados (cond
                                        aderiu? (assoc live-data :participaOutroEu true)
                                        recusou? (assoc live-data :recusouOutroEu true)
                                        :else live-data)]
                          (str "✅ Histórico vinculado."
                               (when combinar?
                                 (if aderiu?
                                   "\n🪞 Você entrou no Outro Eu deste grupo."
                                   (str "\nNão consegui ativar o Outro Eu. Para tentar de novo: "
                                        (comando-outro-eu prefixo "participar"))))
                               "\n\n" (formatar (assoc-in cartao [:pessoas autor] aggregate) autor dados)))
                        "linked" (str (when (and combinar? (not (:participaOutroEu live-data)))
                                        (str "Seu histórico já está vinculado. Para entrar no Outro Eu: "
                                             (comando-outro-eu prefixo "participar") "\n\n"))
                                      (formatar (assoc-in cartao [:pessoas autor] aggregate) autor live-data))
                        "already" (str "Seu histórico já está vinculado.\n\n" (normal))
                        "expired" (str "O prazo de 10 minutos expirou. Envie *" prefixo "retrospectiva* para pedir uma nova confirmação.")
                        "conflict" (if confirmar?
                                     "Não vinculei o histórico: esse nome já está associado a outra conta."
                                     (parcial))
                        (if confirmar?
                          (str "Nenhuma confirmação válida. Envie *" prefixo "retrospectiva* para conferir se há histórico disponível.")
                          (parcial))))))
          (p/catch (fn [_] (if confirmar? "Não consegui confirmar seu histórico agora." (parcial)))))
      (p/resolved (if confirmar? "Este grupo não tem uma confirmação de histórico disponível." (parcial))))))

(def ^:private aviso-historico-pendente
  "A retrospectiva de 2026 deste grupo ainda não foi liberada. Falta validar o histórico próprio do grupo.")

(defn- historico-proprio-valido? [cartao autor live-data]
  (let [grupo (:grupo cartao)
        dias (:mensagensPorDia grupo)
        cobertura (:coberturaGrupo cartao)]
    (and (= 2 (:schema cartao)) (number? (:mensagens grupo)) (pos? (:mensagens grupo))
         (map? dias) (every? number? (vals dias))
         (= (:mensagens grupo) (reduce + 0 (vals dias)))
         (number? (:fimEventoEpochMs cobertura))
         (or (nil? live-data) (consolidar cartao autor live-data)))))

(defn- consentir-outro-eu [grupo autor entrar? prefixo]
  (if-let [^js collector @live]
    (-> (.setTwin collector grupo autor entrar?)
        (p/then (fn [ok]
                  (cond
                    (not ok) "Não consegui alterar sua participação agora."
                    entrar? (str "🪞 Você entrou no Outro Eu deste grupo. Use *" prefixo
                                 "retrospectiva* para ver se já encontramos um par. Para sair, envie:\n\n"
                                 (comando-outro-eu prefixo "sair"))
                    :else "Você saiu do Outro Eu deste grupo.")))
        (p/catch (constantly "Não consegui alterar sua participação agora.")))
    (p/resolved "O Outro Eu ainda não está disponível neste grupo.")))

(defn- registrar-match [resposta grupo ano live-data diretorio]
  ;; Keep the receipt private. The WhatsApp reply displays only the current match.
  (let [par (get-in live-data [:outroEu :pair])]
    (if-let [^js ledger (when (and par (string? resposta)
                                  (str/includes? resposta "🪞 *Seu outro eu no grupo: "))
                         (match-ledger diretorio))]
      (-> (.record ledger grupo ano (clj->js par))
          (p/then (constantly resposta))
          (p/catch (constantly resposta)))
      (p/resolved resposta))))

(defn com-mencao-do-outro-eu [resposta outro-eu autor]
  (let [id (:mentionId outro-eu)
        nome (:nome outro-eu)
        destaque (str "🪞 *Seu outro eu no grupo: " nome "*")]
    (if (and (string? resposta) (seq nome) (string? id)
             (not= autor id) (re-matches #"[0-9]+@(?:c\.us|lid)" id)
             (str/includes? resposta destaque))
      {:texto (str/replace-first resposta destaque
                (str "🪞 *Seu outro eu no grupo:* @" (first (str/split id #"@"))))
       :mentions [id]}
      resposta)))

(defn executar [^js message args]
  (let [grupo (bloqueio/chat-id message)
        diretorio config/retrospectiva-diretorio
        prefixo config/prefix
        combinar? (= ["confirmar" "participar"] (vec args))
        confirmar? (or combinar? (= ["confirmar"] (vec args)))
        outro-eu (when (and (= 2 (count args)) (= "outro-eu" (first args))
                            (#{"participar" "sair" "agora-nao"} (second args)))
                   (second args))
        ano (if confirmar? "2026" (selecionar-ano args (ano-atual (js/Date.) config/retrospectiva-timezone)))
        exige-historico? (and (= ano "2026") (contains? config/retrospectiva-historico-obrigatorio grupo))
        autor-campo (.-author message)
        autor (if (string? autor-campo) autor-campo (some-> autor-campo (aget "_serialized")))]
    (cond
      (not (and (string? grupo) (re-matches #"[0-9]+(?:-[0-9]+)?@g\.us" grupo)))
      (p/resolved "A retrospectiva está disponível dentro do grupo.")
      (= "agora-nao" outro-eu)
      (p/then (escolher-outro-eu grupo autor "later")
              (fn [ok] (if ok
                         (str "Tudo bem. Isso não altera sua participação atual. Se quiser entrar depois: "
                              (comando-outro-eu prefixo "participar"))
                         "Não consegui salvar sua escolha agora.")))
      outro-eu (consentir-outro-eu grupo autor (= "participar" outro-eu) prefixo)
      (= "outro-eu" (first args))
      (p/resolved (str "🪞 Para participar, copie e envie o comando inteiro, incluindo *participar*:\n\n"
                       (comando-outro-eu prefixo "participar")
                       "\n\nPara sair:\n\n" (comando-outro-eu prefixo "sair")))
      (nil? ano) (p/resolved (str "Use " config/prefix "retrospectiva ou " config/prefix "retrospectiva 2025."))
      :else
      (p/let [live-data (automatico grupo autor ano (historico/participantes-conhecidos message))
              resposta (-> (fs/readFile (path/join diretorio (str grupo "-" ano ".json")) "utf8")
          (p/then (fn [raw]
                    (let [r (js->clj (js/JSON.parse raw) :keywordize-keys true)
                          cartao (update r :pessoas (fn [xs] (into {} (map (fn [[id v]] [(name id) v])) xs)))]
                      (cond
                        (not= ano (str (:ano cartao))) "Não consegui carregar a retrospectiva agora."
                        (and exige-historico? (not (historico-proprio-valido? cartao autor live-data))) aviso-historico-pendente
                        :else (renderizar-com-vinculo message grupo ano autor raw cartao live-data confirmar? combinar? diretorio prefixo)))))
          (p/catch (fn [erro]
                     (if (= "ENOENT" (.-code erro))
                       (cond
                         exige-historico? aviso-historico-pendente
                         confirmar? "Este grupo não tem uma confirmação de histórico disponível."
                         live-data (str (formatar-automatico ano live-data)
                                        (when (:pessoa live-data)
                                          "\n\n🔎 Seu resumo pessoal inclui só mensagens desde o início da contagem automática."))
                         :else (str "Este grupo ainda não tem uma retrospectiva para " ano ".\n\n" aviso-registros))
                       "Não consegui carregar a retrospectiva agora."))))]
        (p/then (registrar-match resposta grupo ano live-data diretorio)
          #(com-mencao-do-outro-eu % (:outroEu live-data) autor))))))
