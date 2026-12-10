(ns pokemon.tests.trainer-character-test
  (:require [clojure.test :refer [deftest is]]
            [odisseu.persistence.datomic :as persistence]
            [pokemon.application.ports :as ports]
            [pokemon.application.trainer :as trainer]
            [pokemon.infrastructure.datomic.store :as store]
            [pokemon.infrastructure.http.bridge :as bridge]
            [pokemon.infrastructure.http.json :as json])
  (:import [java.net URI]
           [java.net.http HttpClient HttpRequest HttpRequest$BodyPublishers HttpResponse$BodyHandlers]
           [java.nio.file Files]
           [java.nio.file.attribute FileAttribute]))

(deftest character-http-persists-and-is-per-trainer
  (let [dir (str (Files/createTempDirectory "odisseu-trainer-character" (make-array FileAttribute 0)))
        db-client (persistence/client {:system "odisseu-avatar-tests" :storage-dir dir})
        s (store/make-store (persistence/ensure-db! db-client "avatar"))
        _ (trainer/bootstrap! s)
        _ (doseq [p ["ash-player" "other-player"]]
            (trainer/create-trainer! s {:chat-id "fixture-chat" :player-id p}))
        _ (trainer/create-trainer! s {:chat-id "other-chat" :player-id "ash-player"})
        srv (bridge/start! {:port 0 :token "fixture-token" :store s})
        client (HttpClient/newHttpClient)
        call (fn [path body actor]
               (let [req (-> (HttpRequest/newBuilder (URI/create (str "http://127.0.0.1:" (:port srv) path)))
                             (.header "Authorization" "Bearer fixture-token")
                             (.header "Content-Type" "application/json"))
                     _ (when actor (.header req "X-Actor-Player-Id" actor))
                     _ (when body (.POST req (HttpRequest$BodyPublishers/ofString (json/write-str body))))
                     resp (.send client (.build req) (HttpResponse$BodyHandlers/ofString))]
                 [(.statusCode resp) (json/read-str (.body resp))]))
        avatar (fn [p] (get-in (second (call (str "/v1/trainer?chatId=fixture-chat&playerId=" p) nil nil))
                               ["data" "trainerCharacter"]))
        req {:chatId "fixture-chat" :playerId "ash-player" :saveId "a"
             :fenceGeneration (:fence-generation (ports/get-player s "fixture-chat" "ash-player"))
             :operationId "avatar-brock" :trainerCharacter "brock"}
        save-before (ports/get-save s "fixture-chat" "ash-player" "a")]
    (try
      (is (= "ash" (avatar "ash-player")))
      (is (= 400 (first (call "/v1/profile/character" req "other-player"))))
      (is (= 400 (first (call "/v1/profile/character" (assoc req :trainerCharacter "../brock") "ash-player"))))
      (is (= 409 (first (call "/v1/profile/character" (update req :fenceGeneration inc) "ash-player"))))
      (is (= 200 (first (call "/v1/profile/character" req "ash-player"))))
      (is (true? (get-in (second (call "/v1/profile/character" req "ash-player")) ["data" "duplicate"])))
      (is (= save-before (ports/get-save s "fixture-chat" "ash-player" "a")))
      (is (= "brock" (avatar "ash-player")))
      (is (= "ash" (avatar "other-player")))
      (is (= "ash" (get-in (second (call "/v1/trainer?chatId=other-chat&playerId=ash-player" nil nil))
                            ["data" "trainerCharacter"])))
      (is (= 409 (first (call "/v1/profile/character" (assoc req :trainerCharacter "misty") "ash-player"))))
      (trainer/switch-save! s "fixture-chat" "ash-player" "b")
      (is (= "brock" (avatar "ash-player")))
      (is (= 200 (first (call "/v1/profile/character"
                         (assoc req :saveId "b"
                                :fenceGeneration (:fence-generation (ports/get-player s "fixture-chat" "ash-player"))
                                :operationId "avatar-misty" :trainerCharacter "misty") "ash-player"))))
      (is (= "misty" (avatar "ash-player")))
      (finally (bridge/stop! srv)))))
