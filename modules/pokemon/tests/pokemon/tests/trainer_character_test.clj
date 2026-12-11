(ns pokemon.tests.trainer-character-test
  (:require [clojure.test :refer [deftest is]]
            [odisseu.persistence.datomic :as persistence]
            [datomic.client.api :as d]
            [pokemon.application.ports :as ports]
            [pokemon.application.trainer :as trainer]
            [pokemon.infrastructure.datomic.store :as store]
            [pokemon.infrastructure.datomic.schema :as schema]
            [pokemon.infrastructure.http.maintenance-gate :as gate]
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

(deftest character-schema-is-applied-on-controlled-resume-after-upgrade
  (let [dir (str (Files/createTempDirectory "odisseu-character-upgrade" (make-array FileAttribute 0)))
        gate-dir (str dir "/.a6-maintenance")
        client (persistence/client {:system "odisseu-avatar-upgrade" :storage-dir dir})
        conn (persistence/ensure-db! client "avatar")
        s (store/make-store conn)
        _ (with-redefs [schema/migration-files (remove #(re-find #"043-trainer-character" %) schema/migration-files)]
            (trainer/bootstrap! s))
        _ (trainer/create-trainer! s {:chat-id "fixture-chat" :player-id "fixture-player"})
        save-before (ports/get-save s "fixture-chat" "fixture-player" "a")
        existing (gate/create gate-dir)
        _ (gate/enter! existing 1000)
        _ (gate/freeze! existing)
        runs (atom 0)
        migrated? #(some? (d/pull (d/db conn) '[:odisseu.schema/migration-id]
                                  [:odisseu.schema/migration-id "pokemon/043-trainer-character"]))
        srv (bridge/start! {:port 0 :token "fixture-token" :store s
                            :maintenance-dir gate-dir :maintenance-token "fixture-operator"
                            :before-resume! #(if (= 1 (swap! runs inc))
                                               (throw (ex-info "injected" {}))
                                               (schema/ensure-trainer-character! conn))})
        http (HttpClient/newHttpClient)
        call (fn [method path body token]
               (let [req (-> (HttpRequest/newBuilder (URI/create (str "http://127.0.0.1:" (:port srv) path)))
                             (.header "Authorization" "Bearer fixture-token")
                             (.header "X-Actor-Player-Id" "fixture-player")
                             (.header "X-A6-Maintenance-Token" token)
                             (.header "Content-Type" "application/json")
                             (.method method (if body (HttpRequest$BodyPublishers/ofString (json/write-str body))
                                                 (HttpRequest$BodyPublishers/noBody))))
                     response (.send http (.build req) (HttpResponse$BodyHandlers/ofString))]
                 [(.statusCode response) (json/read-str (.body response))]))
        resume #(call "POST" "/ops/maintenance/resume" nil %)]
    (try
      (is (= :frozen (:phase (gate/status (:maintenance-gate srv)))))
      (is (not (migrated?)) "Starting the new JVM in maintenance does not write")
      (is (= 401 (first (resume "wrong-token"))))
      (is (= 0 @runs))
      (is (not= 200 (first (resume "fixture-operator"))))
      (is (= :frozen (:phase (gate/status (:maintenance-gate srv)))))
      (is (= :frozen (:phase (gate/status (gate/create gate-dir)))))
      (is (not (migrated?)))
      (is (= 200 (first (resume "fixture-operator"))))
      (is (migrated?))
      (is (= :open (:phase (gate/status (:maintenance-gate srv)))))
      (is (= "ash" (get-in (second (call "GET" "/v1/trainer?chatId=fixture-chat&playerId=fixture-player"
                                         nil "fixture-operator")) ["data" "trainerCharacter"])))
      (let [payload {:chatId "fixture-chat" :playerId "fixture-player" :saveId "a"
                     :operationId "pick-brock-after-upgrade" :trainerCharacter "brock"
                     :fenceGeneration (:fence-generation (ports/get-player s "fixture-chat" "fixture-player"))}]
        (is (= 200 (first (call "POST" "/v1/profile/character" payload "fixture-operator"))))
        (is (= "brock" (get-in (second (call "GET" "/v1/trainer?chatId=fixture-chat&playerId=fixture-player"
                                             nil "fixture-operator")) ["data" "trainerCharacter"])))
        (is (= save-before (ports/get-save s "fixture-chat" "fixture-player" "a")))
        (let [t (:t (d/db conn))]
          (schema/ensure-trainer-character! conn)
          (is (= t (:t (d/db conn))) "Repeated schema confirmation does not transact")))
      (finally (bridge/stop! srv)))))
