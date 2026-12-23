(ns zapbot.musica
  "Comando !musica - indica uma música (com link do Spotify), por nome, gênero ou aleatória."
  (:require [promesa.core :as p]
            [clojure.string :as str]
            [zapbot.config :as config]
            [zapbot.spotify :as spotify]))

(def ^:private generos-aleatorios
  ;; brasileiros - todos conferidos ao vivo na Search API (retornam faixas)
  ["pop" "rock" "sertanejo" "funk" "pagode" "samba" "mpb" "forro"
   "bossa nova" "brega" "arrocha" "tecnobrega" "gospel" "rap" "axe"
   ;; internacionais - "piseiro" e "reggaeton" foram trocados por
   ;; "tecnobrega"/"latin urban" por não retornarem nenhuma faixa na busca
   "eletronica" "hip-hop" "reggae" "k-pop" "indie" "trap" "jazz"
   "blues" "classical" "country" "metal" "punk" "r&b" "soul"
   "disco" "house" "techno" "latin urban" "latin"])

(defn- chave-ausente []
  (p/resolved
   (str "⚠️ Comando indisponível: configure SPOTIFY_CLIENT_ID e SPOTIFY_CLIENT_SECRET "
        "no .env (gratuito em https://developer.spotify.com/dashboard).")))

(defn- pedido-de-lista? [genero]
  (contains? #{"generos" "gêneros" "genero" "gênero" "listar"} (str/lower-case (str/trim genero))))

(defn- listar-generos []
  (str "🎵 *Gêneros* (tio " config/bot-name "):\n\n"
       (str/join ", " generos-aleatorios)
       "\n\n⚠️ O Spotify tirou de apps novos o endpoint que listava os gêneros "
       "oficiais (mudança deles de nov/2024), então essa é só uma amostra "
       "sugerida - pode tentar outros gêneros em português ou inglês também, "
       "a busca não se limita a essa lista."))

(defn- formatar [{:keys [name artists external_urls]}]
  (str "🎵 *Música do tio " config/bot-name "*\n\n"
       "*" name "* - " (str/join ", " (map :name artists))
       "\n\n🎧 " (:spotify external_urls)))

(defn- ajuda-busca []
  (str "🎵 *Busque uma música pelo nome*\n\n"
       "• " config/prefix "musica Holy Diver\n"
       "• " config/prefix "musica Holy Diver | Dio\n\n"
       "Para recomendações por gênero, use " config/prefix "musica genero rock. "
       "Sem argumentos, o bot sorteia uma música. " config/prefix "musica generos lista sugestões."))

(defn- campo-valido? [campo limite]
  (and (not (str/blank? campo))
       (<= (count campo) limite)
       ;; Não permita que aspas, barras ou caracteres de controle introduzam
       ;; novos filtros na consulta Spotify.
       (not (re-find #"[\u0000-\u001f\u007f]" campo))
       (not (str/includes? campo "\""))
       (not (str/includes? campo "\\"))))

(defn- parse-busca [entrada]
  (let [partes (mapv str/trim (str/split entrada #"\|" -1))
        [nome artista] partes]
    (when (and (<= 1 (count partes) 2)
               (campo-valido? nome 120)
               (or (nil? artista) (campo-valido? artista 100)))
      {:nome nome :artista artista})))

(defn- texto-seguro [s]
  (when (string? s)
    (let [limpo (-> s (str/replace #"[\u0000-\u001f\u007f]" " ") str/trim)]
      (when-not (str/blank? limpo)
        (subs limpo 0 (min 120 (count limpo)))))))

(defn- faixa-valida [{:keys [name artists external_urls]}]
  (let [nome (texto-seguro name)
        autores (keep #(texto-seguro (:name %)) artists)
        link (:spotify external_urls)]
    (when (and nome (seq autores)
               (string? link)
               (re-matches #"https://open\.spotify\.com/track/[A-Za-z0-9]{22}" link))
      {:nome nome :artistas (str/join ", " (take 4 autores)) :link link})))

(defn- resultados-busca [faixas]
  ;; A ordem de relevância é do Spotify; não sorteie nem invente matches.
  (->> faixas (keep faixa-valida)
       (reduce (fn [acumulado faixa]
                 (if (some #(= (:link %) (:link faixa)) acumulado)
                   acumulado
                   (conj acumulado faixa))) [])
       (take 5)))

(defn- erro-busca [err]
  (cond
    (= 429 (:status (ex-data err)))
    "⏳ O Spotify está limitando as consultas agora. Tente novamente em instantes."

    (contains? #{"TimeoutError" "AbortError"} (.-name err))
    "⏳ O Spotify demorou a responder. Tente novamente em instantes."

    :else
    "❌ Não consegui buscar uma música agora. Tente novamente mais tarde."))

(defn- buscar-por-nome [entrada]
  (if-let [{:keys [nome artista]} (parse-busca entrada)]
    (if (or (str/blank? config/spotify-client-id) (str/blank? config/spotify-client-secret))
      (chave-ausente)
      (-> (spotify/buscar-faixas (str "track:\"" nome "\""
                                     (when artista (str " artist:\"" artista "\""))))
          (p/then (fn [faixas]
                    (let [resultados (resultados-busca faixas)]
                      (if (seq resultados)
                        (str "🎵 *Músicas encontradas no Spotify*\n\n"
                             (str/join "\n\n"
                                       (map-indexed (fn [i {:keys [nome artistas link]}]
                                                      (str (inc i) ". *" nome "* - " artistas
                                                           "\n🎧 " link))
                                                    resultados)))
                        "❓ Não encontrei músicas com esse nome. Tente outro título ou acrescente o artista."))))
          (p/catch erro-busca)))
    (p/resolved (ajuda-busca))))

(defn- recomendar-genero [genero]
  (cond
    (not (campo-valido? genero 120))
    (p/resolved (ajuda-busca))

    (or (str/blank? config/spotify-client-id) (str/blank? config/spotify-client-secret))
    (chave-ausente)

    :else
    (-> (spotify/buscar-faixas (str "genre:\"" (str/lower-case genero) "\""))
        (p/then (fn [faixas]
                  (let [validas (vec (filter faixa-valida faixas))]
                    (if (seq validas)
                      (formatar (rand-nth validas))
                      (str "❓ Não encontrei músicas do gênero \"" genero "\". "
                           "Tente outro (ex.: " config/prefix "musica genero rock).")))))
        (p/catch erro-busca))))

(defn buscar-musica
  ([] (recomendar-genero (rand-nth generos-aleatorios)))
  ([entrada]
   (let [entrada (str/trim entrada)
         [primeiro & resto] (str/split entrada #"\s+")
         prefixo (-> primeiro (.normalize "NFD") (str/replace #"[\u0300-\u036f]" "") str/lower-case)]
     (cond
       (str/blank? entrada) (buscar-musica)
       (= "ajuda" prefixo) (if (empty? resto) (p/resolved (ajuda-busca)) (buscar-por-nome entrada))
       (pedido-de-lista? entrada) (p/resolved (listar-generos))
       (= "genero" prefixo) (recomendar-genero (str/join " " resto))
       :else (buscar-por-nome entrada)))))
