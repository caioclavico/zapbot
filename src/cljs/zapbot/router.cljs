(ns zapbot.router
  "Interpreta o texto das mensagens recebidas e despacha para o comando certo."
  (:require [promesa.core :as p]
            [clojure.string :as str]
            [zapbot.config :as config]
            [zapbot.ajuda :as ajuda]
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

(def ^:private game-info (js/require "../src/js/presentation/odisseu/odisseu-game-info.cjs"))

(def texto-ajuda
  (ajuda/texto config/bot-name config/prefix))

(defn- remover-acentos [s]
  (-> s (.normalize "NFD") (str/replace #"[\u0300-\u036f]" "")))

(def ^:private formato-comando (js/require "../src/js/presentation/odisseu/odisseu-command-format.cjs"))

(def ^:private nomes-comandos
  ;; Inclui atalhos aceitos mesmo quando não aparecem no menu geral.
  (clj->js ["adedonha" "ajuda" "apuracao" "ban" "bloquear" "bola8" "cancelarlembrete"
            "clima" "cotacao" "curiosidade" "defina" "definir" "desbloquear" "dex"
            "enquete" "filme" "filmes" "genero" "horoscopo" "lembrete" "lembretes"
            "loja" "meuid" "missoes" "mochila" "musica" "naval" "noticias"
            "oscar" "pdx" "pergunta" "piada" "pk" "pokedex" "pokemometro"
            "pokemon" "presente" "presentes" "previsao" "quiz" "rank" "resuma"
            "resume" "resumir" "resumo" "retrospectiva" "sorteio" "status" "stop"
            "tempo" "traduza" "velha" "votar"]))

(defn texto-comando [texto]
  (.unwrap formato-comando texto config/prefix nomes-comandos))

(defn formatar-exemplos [texto]
  (.style formato-comando texto config/prefix nomes-comandos))

(defn- comando? [texto]
  (str/starts-with? (str/trim texto) config/prefix))

(defn- tokenizar [texto]
  (-> texto str/trim (subs (count config/prefix)) (str/split #"\s+")))

(def ^:private dashboard (js/require "../src/js/dashboard/odisseu-dashboard.cjs"))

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
