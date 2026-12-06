(ns pokemon.tests.retrospective-datomic-test
  (:require [clojure.string :as str]
            [clojure.test :refer [deftest is]]
            [datomic.client.api :as d]
            [odisseu.persistence.datomic :as persistence]
            [pokemon.application.trainer :as trainer]
            [pokemon.infrastructure.datomic.retrospective :as retrospective]
            [pokemon.infrastructure.datomic.store :as store]
            [pokemon.infrastructure.http.bridge :as bridge])
  (:import [java.time Instant]
           [java.net URI]
           [java.net.http HttpClient HttpRequest HttpResponse$BodyHandlers]))

(defn- event [k save chat player kind date]
  {:mission-event/key k :mission-event/save save
   :mission-event/data-edn (pr-str {:chat-id chat :player-id player :type kind
                                    :instant date :private "not-for-whatsapp"})})

(deftest annual-reads-only-canonical-events-owned-in-the-requesting-chat
  (let [client (d/client {:server-type :datomic-local :system "retrospective-test" :storage-dir :mem})
        db-name (str "retrospective-" (System/nanoTime))
        conn (persistence/ensure-db! client db-name)
        s (store/make-store conn)
        at (Instant/parse "2026-12-06T15:00:00Z")
        timezone "America/Campo_Grande"]
    (try
      (trainer/bootstrap! s)
      (d/transact conn {:tx-data
                        [{:db/id "ash" :player/key "boot|ash" :player/chat-id "boot" :player/player-id "ash"}
                         {:db/id "other" :player/key "outro|ash" :player/chat-id "outro" :player/player-id "ash"}
                         {:db/id "misty" :player/key "boot|misty" :player/chat-id "boot" :player/player-id "misty"}
                         {:db/id "a" :save/key "boot|ash|a" :save/player "ash"}
                         {:db/id "b" :save/key "boot|ash|b" :save/player "ash"}
                         {:db/id "x" :save/key "outro|ash|a" :save/player "other"}
                         {:db/id "m" :save/key "boot|misty|a" :save/player "misty"}
                         (event "capture" "a" "boot" "ash" :wild-captured "2026-01-01T04:00:00Z")
                         (event "gym" "b" "boot" "ash" :gym-won "2026-01-01T04:04:00Z")
                         (event "evolved" "a" "boot" "ash" :evolved "2026-03-01T15:00:00Z")
                         (event "raid" "a" "boot" "ash" :raid-joined "2026-03-01T16:00:00Z")
                         (event "old" "a" "boot" "ash" :pvp-won "2026-01-01T03:59:59Z")
                         (event "other-chat" "x" "outro" "ash" :wild-captured "2026-03-01T16:00:00Z")
                         (event "other-player" "m" "boot" "misty" :wild-captured "2026-03-01T16:00:00Z")
                         (event "misty-evolution" "m" "boot" "misty" :evolved "2026-02-01T12:00:00Z")
                         (event "misty-evolution-2" "m" "boot" "misty" :evolved "2026-02-02T12:00:00Z")
                         (event "future" "a" "boot" "ash" :wild-captured "2026-12-31T18:00:00Z")
                         (event "misattributed" "a" "boot" "misty" :wild-captured "2026-03-01T16:00:00Z")
                         (event "irrelevant" "a" "boot" "ash" :gift-sent "2026-03-01T16:00:00Z")
                         {:mission-event/key "invalid" :mission-event/save "a"
                          :mission-event/data-edn "{garbled"}]})
      (let [db (d/db conn)
            read-year #(retrospective/summarize db "boot" "ash" % at timezone)
            current (read-year "2026")]
        (is (= current (read-year nil)))
        (is (= {:year 2026 :event-count 4 :active-days 2
                :first-recorded-day "2026-01-01" :last-recorded-day "2026-03-01"
                :stats {:wild-captures 1 :gym-wins 1 :evolutions 1 :raids-joined 1}
                :trophies [{:category "wild-captures" :tied true}] :leader-so-far true} current))
        (is (= [{:category "wild-captures" :tied true} {:category "evolutions" :tied false}]
               (:trophies (retrospective/summarize db "boot" "misty" "2026" at timezone))))
        (is (nil? (:trophies (read-year "2025"))))
        (is (= {:pvp-wins 1} (:stats (read-year "2025"))))
        (is (zero? (:event-count (read-year "2024"))))
        (is (thrown? clojure.lang.ExceptionInfo (read-year "2099")))
        (is (thrown? clojure.lang.ExceptionInfo (read-year "invalid"))))
      (let [app (bridge/start! {:port 0 :store s :token "test-bridge-token"})
            http (HttpClient/newHttpClient)
            get! (fn [token actor]
                   (let [req (HttpRequest/newBuilder
                              (URI/create (str (:base-url app) "/v1/trainer/retrospective?chatId=boot&playerId=ash&year=2026")))]
                     (when token (.header req "Authorization" (str "Bearer " token)))
                     (when actor (.header req "X-Actor-Player-Id" actor))
                     (.send http (.build (.GET req)) (HttpResponse$BodyHandlers/ofString))))]
        (try
          (let [response (get! "test-bridge-token" "ash")]
            (is (= 200 (.statusCode response)))
            (is (str/includes? (.body response) "\"wildCaptures\":1"))
            (is (str/includes? (.body response) "\"trophies\""))
            (is (str/includes? (.body response) "\"leaderSoFar\":true"))
            (is (not (re-find #"not-for-whatsapp|misty|playerId|chatId" (.body response)))))
          (is (= 401 (.statusCode (get! nil "ash"))))
          (is (= 400 (.statusCode (get! "test-bridge-token" "misty"))))
          (is (= 400 (.statusCode (get! "test-bridge-token" nil))))
          (finally (bridge/stop! app))))
      (finally (persistence/delete-db! client db-name)))))
