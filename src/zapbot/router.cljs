(ns zapbot.router
  "Interpreta o texto das mensagens recebidas e despacha para o comando certo."
  (:require [promesa.core :as p]
            [clojure.string :as str]
            [zapbot.config :as config]
            [zapbot.telemetria :as telemetria]
            [zapbot.piadas :as piadas]
            [zapbot.curiosidades :as curiosidades]
            [zapbot.noticias :as noticias]
            [zapbot.cotacao :as cotacao]
            [zapbot.previsao :as previsao]
            [zapbot.horoscopo :as horoscopo]
            [zapbot.filme :as filme]
            [zapbot.dicionario :as dicionario]
            [zapbot.traduza :as traduza]
            [zapbot.resumo :as resumo]
            [zapbot.retrospectiva :as retrospectiva]
            [zapbot.lembretes :as lembretes]
            [zapbot.enquetes :as enquetes]
            [zapbot.apuracao :as apuracao]
            [zapbot.pergunta :as pergunta]
            [zapbot.bola8 :as bola8]
            [zapbot.sorteio :as sorteio]
            [zapbot.velha :as velha]
            [zapbot.naval :as naval]
            [zapbot.adedonha :as adedonha]
            [zapbot.musica :as musica]
            [zapbot.moderacao :as moderacao]
            [zapbot.status :as status]
            [zapbot.quiz :as quiz]
            [zapbot.bloqueio :as bloqueio]
            [zapbot.pokemon.whatsapp.adapter :as pokemon]
            [zapbot.rank :as rank]))

(def ^:private game-info (js/require "../scripts/lib/odisseu-game-info.cjs"))

(def ^:private comandos
  [{:emoji "🤡" :uso "piada [assunto]"   :desc "Conta uma piada variada, opcionalmente sobre um assunto"}
   {:emoji "🧠" :uso "curiosidade [assunto]" :desc "Conta uma curiosidade variada, opcionalmente sobre um assunto"}
   {:emoji "📰" :uso "noticias"           :desc "Mostra as últimas notícias"}
   {:emoji "💱" :uso "cotacao [PAR ...]"  :desc "Cotação de moedas (padrão: USD-BRL, EUR-BRL, BTC-BRL)"}
   {:emoji "🌦️" :uso "previsao [cidade]"  :desc "Previsão do tempo (também funciona como !tempo, !clima)"}
   {:emoji "🔮" :uso "horoscopo [signo]"  :desc "Horóscopo do dia (ex.: aries, touro, gemeos, cancer... sem signo, sorteia um)"}
   {:emoji "🎬" :uso "filme [nome]"        :desc "Sinopse e nota de um filme, em inglês/título original (sem nome, sugere um aleatório)"}
   {:emoji "🎥" :uso "filmes <nome>"       :desc "Lista até 10 filmes encontrados com esse nome (sem sinopse/capa)"}
   {:emoji "🏅" :uso "oscar [ano]"         :desc "Filme vencedor do Oscar de Melhor Filme daquele ano + concorrentes (sem ano, sorteia um vencedor)"}
   {:emoji "🎭" :uso "genero [nome|listar]" :desc "Indica um filme popular de um gênero (ex.: acao, terror, comedia; 'listar' mostra as opções)"}   {:emoji "📚" :uso "defina <palavra>"    :desc "Mostra o significado de uma palavra (também funciona como !definir)"}   {:emoji "�🌐" :uso "traduza <frase>"    :desc "Traduz uma frase para português"}
   {:emoji "📝" :uso "resuma [30m|8h|hoje|ontem]" :desc "Resume as mensagens do período (sem período, resume todo o histórico disponível)"}
   {:emoji "🎉" :uso "retrospectiva [ano]" :desc "Mostra o ano do grupo e a sua participação"}
   {:emoji "⏰" :uso "lembrete <tempo> <texto>" :desc "Cria um lembrete, ex.: !lembrete 10s caçar ou !lembrete 30m reunião; use !lembretes para listar"}
   {:emoji "📊" :uso "enquete <pergunta> | <opção 1> | <opção 2>" :desc "Cria uma enquete; vote com !votar <número> e encerre com !enquete fechar"}
    {:emoji "🗳️" :uso "apuracao [UF]" :desc "Apuração oficial 2026 pelo TSE: sem UF, o presidente no Brasil; com UF (ex.: SP), presidente, governador, senadores e deputados do estado"}
   {:emoji "🤔" :uso "pergunta <texto>"   :desc "Faz uma pergunta livre para o tio Odisseu responder com IA"}
   {:emoji "🎱" :uso "bola8 [pergunta]"    :desc "Bola 8 mágica: manda uma imagem e uma resposta aleatória"}
   {:emoji "🎲" :uso "sorteio"            :desc "Sorteia uma pessoa conhecida do chat/grupo"}
   {:emoji "⭕" :uso "velha [1-9|sair]"  :desc "Jogo da velha entre duas pessoas: abra/entre numa partida, jogue numa casa (1-9) ou saia"}
   {:emoji "�" :uso "naval [coordenada|sair]" :desc "Batalha naval entre duas pessoas: abra/entre numa partida e atire numa coordenada (ex.: C4) ou saia"}
   {:emoji "�🔤" :uso "adedonha [parar]" :desc "Sorteia uma letra e categorias pro grupo jogar STOP/adedonha - manda todas as respostas numa mensagem só (uma por linha, na ordem) que o bot pontua sozinho (também funciona como !stop)"}
   {:emoji "🎵" :uso "musica [genero|generos]"   :desc "Indica uma música com link do Spotify (sem gênero, sorteia um; 'generos' lista sugestões)"}
   {:emoji "🚫" :uso "ban"                :desc "Remove quem for mencionado/citado do grupo (apenas admins)"}
   {:emoji "📊" :uso "status"             :desc "Mostra versão, últimas mudanças, consumo de recursos e uptime da VM"}
   {:emoji "🧩" :uso "quiz [letra|sair]"  :desc "Pergunta de múltipla escolha: responda com a letra (a/b/c/d) ou cancele com 'sair'"}
   {:emoji "⚡" :uso "pokemon [inicial|cacar [area]|clima|treinador|titulo|amizade|pokedex [n|descobertas]|ginasio|time|mochila|item|saves|save <nome|n>|novo save [nome]|renomear save <nome|n> <novo>|recuperar [v1|v2|ambos]|atacar|sair]" :desc "Batalhe, explore áreas com clima e complete sua Pokédex"}
   {:emoji "🎉" :uso "pk retrospectiva [ano]" :desc "Mostra o ano do seu treinador Pokémon neste chat"}
   {:emoji "🎮" :uso "pk info" :desc "Mostra a versão instalada e as informações do Pokémon Odisseu"}
   {:emoji "📰" :uso "pk novidades [versão]" :desc "Mostra as mudanças recentes ou consulta uma versão publicada"}
   {:emoji "📊" :uso "pk pokemometro" :desc "Mostra as estatísticas do jogo aqui no WhatsApp"}
   {:emoji "🐛" :uso "pk bug" :desc "Registra no Cassandra a mensagem respondida ou a anterior, junto da versão atual"}
   {:emoji "📖" :uso "pokedex [nome|numero]" :desc "Mostra tipo, altura, peso, habilidades e status de um Pokémon em português (sem args, sorteia um)"}
   {:emoji "📚" :uso "pk ajuda [tema]" :desc "Central de ajuda Pokémon; por exemplo: !pk ajuda item, !pk ajuda time ou !pk ajuda raid"}
   {:emoji "🏛️" :uso "pokemon ginasio [nome|time <1,2,3>|desafiar <nome>|fruta <nome> <1-3>]" :desc "Oito ginásios de Kanto: insígnias de NPC e disputa por território"}
   {:emoji "🏛️" :uso "pokemon ginasio ranking [nome]" :desc "Líderes com mais defesas e maior permanência em cada ginásio"}
   {:emoji "🛡️" :uso "pokemon ginasio historico [nome]" :desc "Últimas defesas, desafiantes e resultados"}
   {:emoji "✨" :uso "pokemon shiny" :desc "Coleção shiny histórica; fotos dos disponíveis com pokemon time shiny"}
   {:emoji "📅" :uso "missoes semanais [resgatar]" :desc "Objetivos semanais de ginásios, capturas e PvP com moedas"}
   {:emoji "🤝" :uso "pk raid [abrir <ginasio>|entrar [n]|iniciar|atacar <1-4>|sair|cancelar]" :desc "Enfrente um chefe em grupo; consulte !pk ajuda raid para ver as regras"}
   {:emoji "🪨" :uso "pk item <nome> [txt]" :desc "Lista os Pokémon compatíveis com o item de evolução; use txt para ver sem card"}
   {:emoji "🎒" :uso "pk item equipado [n]" :desc "Mostra o item que o Pokémon segura; sem número, consulta o ativo"}
   {:emoji "💎" :uso "pokemon evoluir <número> <pedra>" :desc "Evolua espécies compatíveis usando uma pedra da mochila"}
   {:emoji "🔄" :uso "pk troca <seu nº> <nº do outro> @pessoa" :desc "Proponha uma troca (#N); aceite/confirme/recuse com !pk troca aceitar|confirmar|recusar N"}
   {:emoji "🎉" :uso "pokemon eventos" :desc "Confira as espécies em destaque nas caçadas e o tempo restante do evento"}
   {:emoji "🎁" :uso "presente @amigo" :desc "Envie um cartão comprado na loja com bolas sorteadas para um amigo"}
   {:emoji "📋" :uso "missoes [resgatar]" :desc "Missões diárias com XP de treinador, Pokébolas e chance de Grande ou Ultra Bola"}
   {:emoji "🎒" :uso "mochila [kit|diario|resgatar]" :desc "Veja itens e os totais de ovos e doces; resgate o kit inicial, o bônus diário ou recompensas pendentes"}
   {:emoji "🏪" :uso "loja [comprar|detalhes <item>]" :desc "Compre curas, MT, itens equipáveis e expansões de mochila; consulte preços e efeitos"}
   {:emoji "🏆" :uso "rank"                :desc "Mostra o rank de pontos desse chat (vitórias em !velha, !naval, !pokemon e !quiz)"}
   {:emoji "🔇" :uso "bloquear [comando|jogos|tudo|listar]" :desc "(admin) Bloqueia um comando, todos os jogos ou o bot inteiro nesse chat"}
   {:emoji "🔊" :uso "desbloquear [comando|jogos|tudo]" :desc "(admin) Libera um comando, todos os jogos ou o bot inteiro nesse chat"}
   {:emoji "🪪" :uso "meuid"              :desc "Mostra seu ID do WhatsApp, pra colocar em ADMIN_NUMBERS no .env"}
   {:emoji "❓" :uso "ajuda"              :desc "Mostra esta mensagem"}])

(defn- formatar-comando [{:keys [emoji uso desc]}]
  (str emoji " *" config/prefix uso "*\n" desc))

(def texto-ajuda
  (str "🤖 *" config/bot-name "*\n"
       "_Seu assistente!_\n\n"
       (str/join "\n\n" (map formatar-comando comandos))
       "\n\n💡 Nos modelos, <campo> é obrigatório e [campo] é opcional. Troque esses campos por valores antes de enviar."
       "\n\n✨ Exemplos prontos pra copiar:\n"
       "*" config/prefix "pk ajuda raid*\n"
       "*" config/prefix "retrospectiva*\n"
       "*" config/prefix "musica rock*"))

(defn- remover-acentos [s]
  (-> s (.normalize "NFD") (str/replace #"[\u0300-\u036f]" "")))

(def ^:private formato-comando (js/require "../scripts/lib/odisseu-command-format.cjs"))

(def ^:private nomes-comandos
  (clj->js (vec (into #{"tempo" "clima" "definir" "resumo" "resumir" "resume"
                   "lembretes" "cancelarlembrete" "votar" "stop" "pokemometro"
                   "dex" "pdx" "presentes"}
                 (map #(first (str/split (:uso %) #"\s+"))) comandos))))

(defn texto-comando [texto]
  (.unwrap formato-comando texto config/prefix nomes-comandos))

(defn formatar-exemplos [texto]
  (.style formato-comando texto config/prefix nomes-comandos))

(defn- comando? [texto]
  (str/starts-with? (str/trim texto) config/prefix))

(defn- tokenizar [texto]
  (-> texto str/trim (subs (count config/prefix)) (str/split #"\s+")))

(def ^:private dashboard (js/require "../scripts/lib/odisseu-dashboard.cjs"))

(defn- despachar [message cmd args]
  (let [reconhecido? (volatile! true)]
    (try
      (case cmd
    "piada"     (piadas/piada-aleatoria (str/join " " args))
    "curiosidade" (curiosidades/curiosidade-aleatoria (str/join " " args))
    "noticias"  (noticias/buscar-noticias)
    "cotacao"   (if (seq args)
                  (cotacao/buscar-cotacoes (map str/upper-case args))
                  (cotacao/buscar-cotacoes))
    ("previsao" "tempo" "clima") (if (seq args)
                                   (previsao/buscar-previsao (str/join " " args))
                                   (previsao/buscar-previsao))
    "horoscopo" (horoscopo/buscar-horoscopo (if (seq args)
                                              (str/join " " args)
                                              (horoscopo/signo-aleatorio)))
    "filme"     (if (seq args)
                  (filme/buscar-filme message (str/join " " args))
                  (filme/buscar-filme message))
    "filmes"    (filme/buscar-filmes (str/join " " args))
    "oscar"     (if (seq args)
                  (filme/buscar-oscar message (str/join " " args))
                  (filme/buscar-oscar message))
    "genero"    (filme/buscar-por-genero message (str/join " " args))
    ("defina" "definir") (dicionario/buscar-definicao (str/join " " args))
    "traduza"   (traduza/traduzir-frase (str/join " " args))
    ("resuma" "resumo" "resumir" "resume") (resumo/resumir-chat message (str/join " " args))
    "retrospectiva" (retrospectiva/executar message args)
    "lembrete" (lembretes/criar! message (str/join " " args))
    "lembretes" (lembretes/listar message)
    "cancelarlembrete" (lembretes/cancelar! message (str/join " " args))
    "enquete" (if (= "fechar" (str/lower-case (str/trim (str/join " " args))))
                (enquetes/fechar! message)
                (if (empty? args) (enquetes/ver message)
                    (enquetes/criar! message (str/join " " args))))
    "votar" (enquetes/votar! message (str/join " " args))
    "apuracao" (apuracao/buscar-apuracao (first args))
    "pergunta"  (pergunta/perguntar message (str/join " " args))
    "bola8"     (bola8/jogar message (str/join " " args))
    "sorteio"   (sorteio/sortear message)
    "velha"     (velha/jogar message (str/join " " args))
    "naval"     (naval/jogar message (str/join " " args))
    ("adedonha" "stop") (adedonha/jogar message (str/join " " args))
    "musica"    (if (seq args)
                  (musica/buscar-musica (str/join " " args))
                  (musica/buscar-musica))
    "ban"       (moderacao/banir message)
    "status"    (status/status-vm)
    "quiz"      (quiz/jogar message (str/join " " args))
    "pokemometro" (.reply message (.commandMessage dashboard))
    ("pokemon" "pk")
    (let [sub (some-> (first args) str/lower-case)
          params (rest args)]
      (cond
        (and (= "info" sub) (empty? params))
        (p/resolved (.message game-info config/prefix))

        (contains? #{"novidades" "changelog"} sub)
        (p/resolved (.changelog game-info config/prefix (str/join " " params)))

        (and (= "pokemometro" sub) (empty? params))
        (.reply message (.commandMessage dashboard))

        :else (pokemon/jogar message (str/join " " args))))
    ("pokedex" "dex" "pdx") (pokemon/executar message "pokedex" (str/join " " args))
    ("presente" "presentes") (pokemon/jogar message (str "presente " (str/join " " args)))
    ("missoes" "missões") (pokemon/jogar message (str "missoes " (str/join " " args)))
    "mochila"   (pokemon/executar message "mochila" (str/join " " args))
    "loja"      (pokemon/executar message "loja" (str/join " " args))
    "rank"      (p/resolved (rank/formatar-rank (bloqueio/chat-id message)))
    "meuid"     (p/resolved (str "🪪 Seu ID: " (or (.-author message) (.-from message))
                                 "\n\nAdicione esse valor em ADMIN_NUMBERS no .env (separado por vírgula, "
                                 "se já tiver outros) pra virar admin do bot."))
    "ajuda"     (p/resolved texto-ajuda)
    (do
      (vreset! reconhecido? false)
      (p/resolved (str "❌ Por que invocou um comando que nem o próprio tio "
                       config/bot-name " reconhece? Digite " config/prefix
                       "ajuda e ilumine-se."))))
      (finally
        (when @reconhecido?
          (telemetria/comando-valido! message cmd))))))

(defn processar
  "Recebe a mensagem do whatsapp-web.js e retorna uma promise com a resposta
  (string) a ser enviada, ou nil caso a mensagem não seja um comando ou o
  bot/comando esteja bloqueado nesse chat (ver zapbot.bloqueio)."
  [message]
  (let [texto (texto-comando (or (.-body message) ""))]
    (when (comando? texto)
      (let [[cmd & args] (tokenizar texto)
            cmd          (-> cmd remover-acentos str/lower-case)
            cmd-bloqueio (if (= cmd "pk") "pokemon" cmd)
            cid          (bloqueio/chat-id message)]
        (cond
          (contains? #{"bloquear" "desbloquear"} cmd)
          (do (telemetria/comando-valido! message cmd)
              (bloqueio/processar-comando message cmd (str/join " " args)))

          (bloqueio/bot-bloqueado? cid)
          nil

          (bloqueio/comando-bloqueado? cid cmd-bloqueio)
          (p/resolved (str "🔇 " config/prefix cmd-bloqueio " está bloqueado nesse chat. Peça a um "
                           "admin para liberar com " config/prefix "desbloquear " cmd-bloqueio "."))

          :else
          (despachar message cmd args))))))
