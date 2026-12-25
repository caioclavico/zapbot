(ns zapbot.musica-test
  (:require [cljs.test :refer-macros [async deftest is]]
            [clojure.string :as str]
            [promesa.core :as p]
            [zapbot.bloqueio :as bloqueio]
            [zapbot.config :as config]
            [zapbot.musica :as musica]
            [zapbot.router :as router]
            [zapbot.spotify :as spotify]
            [zapbot.telemetria :as telemetria]))

(deftest busca-musical-pelo-router-e-contrato-spotify
  (async done
    (let [old-fetch js/fetch
          old-id config/spotify-client-id
          old-secret config/spotify-client-secret
          requests (atom [])
          mode (atom :success)
          track (fn [n]
                  {:name (str "Holy Diver " n)
                   :artists [{:name "Dio"}]
                   :external_urls {:spotify (str "https://open.spotify.com/track/aaaaaaaaaaaaaaaaaaaaa" n)}})
          tracks (vec (concat [(track 1) (track 1)
                                {:name "invalido" :artists [{:name "Fake"}]
                                 :external_urls {:spotify "https://evil.example/track/123"}}]
                               (map track (range 2 8))))
          respond (fn [code data]
                    (p/resolved #js {:ok (= code 200) :status code
                                     :json (fn [] (p/resolved (clj->js data)))}))
          executar (fn [command]
                     (with-redefs [config/prefix "!"
                                   bloqueio/chat-id (fn [_] "chat@c.us")
                                   bloqueio/bot-bloqueado? (fn [_] false)
                                   bloqueio/comando-bloqueado? (fn [_ _] false)
                                   telemetria/comando-valido! (fn [& _] nil)]
                       (router/processar #js {:body command :from "chat@c.us"})))
          searches (fn [] (filter #(str/starts-with? % "https://api.spotify.com") @requests))]
      (set! config/spotify-client-id "test-id")
      (set! config/spotify-client-secret "test-secret")
      (reset! spotify/token-cache nil)
      (set! js/fetch
            (fn [url opts]
              (swap! requests conj url)
              (is (some? (.-signal opts)))
              (if (str/includes? url "accounts.spotify.com")
                (respond 200 {:access_token "test-token" :expires_in 3600})
                (case @mode
                  :success (respond 200 {:tracks {:items tracks}})
                  :empty (respond 200 {:tracks {:items []}})
                  :rate (respond 429 {:error {:message "rate limit"}})
                  :error (respond 500 {:error {:message "error"}})
                  :malformed (respond 200 {})
                  :timeout (p/rejected (js/DOMException. "timeout" "TimeoutError"))))))
      (-> (p/let [result (executar "!musica Holy Diver | Dio")
                  _ (is (re-find #"Músicas encontradas" result))
                  _ (is (= 5 (count (re-seq #"https://open.spotify.com/track/" result))))
                  _ (is (not (str/includes? result "evil.example")))
                  _ (is (not (str/includes? result "Holy Diver 6")))
                  url (js/URL. (last (searches)))
                  _ (is (= "track:\"Holy Diver\" artist:\"Dio\"" (.get (.-searchParams url) "q")))
                  _ (is (= "10" (.get (.-searchParams url) "limit")))
                  _ (executar "!musica Rock & Roll")
                  _ (is (str/includes? (last (searches)) "%26"))
                  _ (is (= "track:\"Rock & Roll\"" (.get (.-searchParams (js/URL. (last (searches)))) "q")))
                  r (executar "!musica gênero rock")
                  _ (is (re-find #"Música do tio" r))
                  _ (is (= "genre:\"rock\"" (.get (.-searchParams (js/URL. (last (searches)))) "q")))
                  _ (executar "!musica rock")
                  _ (is (= "track:\"rock\"" (.get (.-searchParams (js/URL. (last (searches)))) "q")))
                  _ (executar "!musica")
                  _ (is (str/starts-with? (.get (.-searchParams (js/URL. (last (searches)))) "q") "genre:"))
                  before (count (searches))
                  r (executar "!musica gêneros")
                  _ (is (re-find #"Gêneros" r))
                  r (executar "!musica ajuda")
                  _ (is (re-find #"Holy Diver" r))
                  r (executar "!musica Foo |")
                  _ (is (re-find #"Holy Diver" r))
                  r (executar "!musica Foo | Bar | Baz")
                  _ (is (re-find #"Holy Diver" r))
                  r (executar "!musica Foo\" genre:rock")
                  _ (is (re-find #"Holy Diver" r))
                  r (musica/buscar-musica (str "Foo" (js/String.fromCharCode 0) "Bar"))
                  _ (is (re-find #"Holy Diver" r))
                  _ (is (= before (count (searches))))
                  _ (reset! mode :empty)
                  r (executar "!musica desconhecida")
                  _ (is (re-find #"Não encontrei" r))
                  _ (reset! mode :rate)
                  r (executar "!musica X")
                  _ (is (re-find #"limitando" r))
                  _ (reset! mode :error)
                  r (executar "!musica X")
                  _ (is (re-find #"Não consegui" r))
                  _ (reset! mode :malformed)
                  r (executar "!musica X")
                  _ (is (re-find #"Não consegui" r))
                  _ (reset! mode :timeout)
                  r (executar "!musica X")
                  _ (is (re-find #"demorou" r))]
            (is (= 1 (count (filter #(str/includes? % "accounts.spotify.com") @requests)))))
          (p/catch (fn [e] (is false (str e))))
          (p/finally (fn []
                       (set! js/fetch old-fetch)
                       (set! config/spotify-client-id old-id)
                       (set! config/spotify-client-secret old-secret)
                       (reset! spotify/token-cache nil)
                       (done)))))))
