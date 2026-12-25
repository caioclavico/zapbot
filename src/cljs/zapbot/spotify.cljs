(ns zapbot.spotify
  "Wrapper fino para a API do Spotify (Client Credentials + busca de faixas),
  usado pelo !musica."
  (:require [promesa.core :as p]
            [zapbot.config :as config]))

;; cache do access token em memória: {:token ... :expira-em epoch-ms}
(defonce ^:private token-cache (atom nil))

(defn- token-valido? [cache]
  (and cache (string? (:token cache)) (seq (:token cache))
       (< (js/Date.now) (:expira-em cache))))

(defn- buscar-json [url opts]
  (-> (js/fetch url (js/Object.assign #js {:signal (js/AbortSignal.timeout 8000)} opts))
      (p/then (fn [res]
                (if (.-ok res)
                  (.json res)
                  (throw (ex-info "Spotify HTTP error" {:status (.-status res)})))))))

(defn- pedir-token []
  (let [credenciais (.toString (js/Buffer.from (str config/spotify-client-id ":" config/spotify-client-secret))
                                "base64")]
    (-> (buscar-json "https://accounts.spotify.com/api/token"
                  #js {:method  "POST"
                       :headers #js {"Authorization" (str "Basic " credenciais)
                                     "Content-Type"  "application/x-www-form-urlencoded"}
                       :body    "grant_type=client_credentials"})
        (p/then (fn [data]
                  (when-not (and (string? (.-access_token data)) (seq (.-access_token data))
                                 (number? (.-expires_in data)))
                    (throw (ex-info "Spotify invalid token response" {})))
                  ;; margem de 60s pra não usar um token perto de expirar
                  (let [cache {:token     (.-access_token data)
                               :expira-em (+ (js/Date.now) (* 1000 (- (.-expires_in data) 60)))}]
                    (reset! token-cache cache)
                    (:token cache)))))))

(defn- obter-token []
  (if (token-valido? @token-cache)
    (p/resolved (:token @token-cache))
    (pedir-token)))

(defn buscar-faixas
  "Busca faixas no Spotify para a query dada. Retorna uma promise com o vetor
  de tracks encontradas (vazio se nenhuma)."
  [query]
  (p/let [token (obter-token)
          ;; a Search API limita "limit" a no máximo 10 (valores maiores dão 400)
          data  (buscar-json (str "https://api.spotify.com/v1/search?q=" (js/encodeURIComponent query)
                                  "&type=track&limit=10")
                             #js {:headers #js {"Authorization" (str "Bearer " token)}})
          tracks (get-in (js->clj data :keywordize-keys true) [:tracks :items])]
    (if (vector? tracks)
      tracks
      (throw (ex-info "Spotify invalid tracks response" {})))))
