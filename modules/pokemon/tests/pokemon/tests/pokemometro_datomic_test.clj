(ns pokemon.tests.pokemometro-datomic-test
  (:require [clojure.string :as str]
            [clojure.test :refer [deftest is]]
            [datomic.client.api :as d]
            [odisseu.persistence.datomic :as persistence]
            [pokemon.application.trainer :as trainer]
            [pokemon.infrastructure.datomic.pokemometro :as meter]
            [pokemon.infrastructure.datomic.store :as store]
            [pokemon.infrastructure.http.bridge :as bridge])
  (:import [java.net URI]
           [java.net.http HttpClient HttpRequest HttpResponse$BodyHandlers]))

(defn- fixture! [run]
  (let [client (d/client {:server-type :datomic-local :system "pokemometro-test"
                          :storage-dir :mem})
        db-name (str "pokemometro-" (System/nanoTime))
        conn (persistence/ensure-db! client db-name)
        s (store/make-store conn)]
    (try
      (trainer/bootstrap! s)
      (run conn s)
      (finally (persistence/delete-db! client db-name)))))

(defn- receipt [id kind payload]
  {:operation-receipt/id id :operation-receipt/kind kind
   :operation-receipt/summary (pr-str payload)})

(deftest aggregates-use-one-db-value-and-only-retained-canonical-captures
  (fixture!
   (fn [conn _]
     (d/transact
      conn
      {:tx-data
       [{:db/id "p1" :player/key "group-1|secret-player" :player/player-id "secret-player"}
        {:db/id "p2" :player/key "group-2|secret-player" :player/player-id "secret-player"}
        {:db/id "s1" :save/key "group-1|secret-player|a" :save/player "p1"
         :save/ginasios-edn "{\"fogo\" \"test-day\"}"}
        {:db/id "s2" :save/key "group-1|secret-player|b" :save/player "p1"}
        {:db/id "s3" :save/key "group-2|secret-player|a" :save/player "p2"}
        {:pokemon/key "one" :pokemon/id-pokemon "one" :pokemon/save "s1"
         :pokemon/species "pikachu" :pokemon/nickname "secret-phone"
         :pokemon/shiny true :pokemon/tipos ["electric"] :pokemon/raridade "raro"}
        {:pokemon/key "two" :pokemon/id-pokemon "two" :pokemon/save "s2"
         :pokemon/species "secret-custom-slug" :pokemon/tipos ["secret-custom-type"]}
        {:enfermaria-bed/key "bed-1" :enfermaria-bed/save-key "group-1|secret-player|a"
         :enfermaria-bed/pokemon-edn "{:id-pokemon \"one\" :species \"pikachu\"}"}
        {:enfermaria-bed/key "bed-2" :enfermaria-bed/save-key "group-2|secret-player|a"
         :enfermaria-bed/pokemon-edn "{:id-pokemon \"joy-only\" :species \"mew\" :shiny false}"}
        {:gym-occupation/key "gym-snapshot" :gym-occupation/player-key "group-1|secret-player"
         :gym-occupation/save-id "a" :gym-occupation/custodia "snapshot"
         :gym-occupation/team-edn "[{:id-pokemon \"defense-copy\" :species \"mewtwo\"}]"}
        {:gym-occupation/key "gym-legacy" :gym-occupation/player-key "group-1|secret-player"
         :gym-occupation/save-id "a"
         :gym-occupation/team-edn "[{:id-pokemon \"legacy-custody\" :species \"mewtwo\" :shiny false}]"}
        {:gym-occupation/key "open-slot"}
        (receipt "op1" "encounter-capture" {:battle-id "battle-1" :capturou? true})
        (receipt "op1-replay" "encounter-capture" {:battle-id "battle-1" :capturou? true})
        (receipt "op2" "capture" {:capturou? true})
        (receipt "op-fail" "capture" {:capturou? false})
        (receipt "op-trade" "trade-confirm" {:capturou? true})
        (receipt "op-hatch" "egg-hatch" {:capturou? true})
        (receipt "op-import" "recovery-import" {:capturou? true})
        {:raid-capture/key "raid-win" :raid-capture/capturou true}
        {:raid-capture/key "raid-fail" :raid-capture/capturou false}
        {:raid/id "raid-1"}
        {:battle/id "battle-1"}
        {:egg/id "egg-kept" :egg/state "incubating"}
        {:egg/id "egg-hatched" :egg/state "hatched"}]})
     (let [old (d/db conn)]
       (d/transact conn {:tx-data [[:db/add [:pokemon/id-pokemon "one"]
                                    :pokemon/save [:save/key "group-1|secret-player|b"]]]})
       (let [agg (meter/summarize old)]
         (is (= 1 (:trainers agg)))
         (is (= 3 (:saves agg)))
         (is (= 4 (:pokemon-owned agg)))
         (is (= 3 (:species agg)))
         (is (= 1 (:shiny agg) (:legendary agg) (:mythical agg)))
         (is (= [{:type "electric" :count 1}] (:types agg)))
         (is (= [{:rarity "raro" :count 1}] (:rarity agg)))
         (is (= 2 (:captures-wild agg)))
         (is (= 1 (:captures-raid agg)))
         (is (= 3 (:captures agg)))
         (is (nil? (get-in agg [:coverage :captures-all-time])))
         (is (= "current" (get-in agg [:coverage :ownership])))
         (is (= 1 (:raids agg) (:battles agg) (:eggs agg) (:eggs-hatched agg) (:badges agg)))
         (is (= agg (meter/summarize (d/db conn))) "Trade does not mint or capture.")
         (is (not (str/includes? (pr-str agg) "secret"))))))))

(deftest cache-is-single-flight-and-expires-rejected-refreshes
  (let [clock (atom 1000)
        started (promise)
        gate (promise)
        reject-refresh (promise)
        calls (atom 0)
        cache (meter/make-cache
               #(if (= 1 (swap! calls inc))
                  (do (deliver started true) @gate {:pokemon-owned 9})
                  (do @reject-refresh (throw (ex-info "private failure text" {}))))
               {:clock (fn [] @clock) :ttl-ms 100 :stale-ms 300 :retry-ms 100 :refresh-grace-ms 80})
        read! (:read! cache)]
    (try
      (is (nil? (read!)))
      (is (true? (deref started 2000 false)))
      (is (every? nil? (doall (pmap (fn [_] (read!)) (range 20)))))
      (is (= 1 @calls))
      (deliver gate true)
      (let [snap (some identity (for [_ (range 100)]
                                  (or (read!) (do (Thread/sleep 10) nil))))]
        (is (= 9 (:pokemon-owned snap)))
        (is (false? (:stale snap))))
      ;; Crossing the refresh cadence is not a stale-data warning by itself.
      (swap! clock + 150)
      (is (false? (:stale (read!))))
      ;; Failed refreshes are visible even before the grace period runs out.
      (deliver reject-refresh true)
      (is (true? (some (fn [_]
                         (or (:stale (read!)) (do (Thread/sleep 10) nil)))
                       (range 100))))
      (swap! clock + 301)
      (is (nil? (read!)))
      (finally (deliver gate true) (deliver reject-refresh true) ((:close! cache))))))

(deftest refresh-grace-has-a-hard-freshness-limit
  (let [clock (atom 1000)
        calls (atom 0)
        gate (promise)
        cache (meter/make-cache
               #(if (= 1 (swap! calls inc)) {:pokemon-owned 9} (do @gate {:pokemon-owned 10}))
               {:clock (fn [] @clock) :ttl-ms 100 :stale-ms 300 :refresh-grace-ms 80})
        read! (:read! cache)]
    (try
      (is (= 9 (:pokemon-owned
                (some (fn [_] (or (read!) (do (Thread/sleep 10) nil))) (range 100)))))
      (swap! clock + 179)
      (is (false? (:stale (read!))))
      (swap! clock inc)
      (is (true? (:stale (read!))))
      (swap! clock + 121)
      (is (nil? (read!)))
      (deliver gate true)
      (is (false? (:stale
                    (some (fn [_] (or (read!) (do (Thread/sleep 10) nil))) (range 100)))))
      (finally (deliver gate true) ((:close! cache))))))

(deftest bridge-requires-existing-bearer-and-never-writes
  (fixture!
   (fn [conn store]
     (let [http (bridge/start! {:port 0 :token "test-token" :store store
                                :pokemometro-sample! #(meter/summarize (d/db conn))})
           hc (HttpClient/newHttpClient)
           req (fn [token]
                 (let [builder (HttpRequest/newBuilder
                                (URI/create (str (:base-url http) meter/path)))]
                   (when token (.header builder "Authorization" (str "Bearer " token)))
                   (.send hc (.build builder) (HttpResponse$BodyHandlers/ofString))))]
       (try
         (is (= 401 (.statusCode (req nil))))
         (is (= 401 (.statusCode (req "wrong"))))
         (let [before (:t (d/db conn))
               calls (repeatedly 200 #(do (Thread/sleep 25) (req "test-token")))
               response (some (fn [r]
                                (is (contains? #{200 503} (.statusCode r)))
                                (when (= 200 (.statusCode r)) r))
                              calls)]
           (is (some? response))
           (when response
             (is (str/includes? (.body response) "\"pokemonOwned\":0"))
             (is (str/includes? (.body response) "\"capturesAllTime\":null")))
           (is (= before (:t (d/db conn)))))
         (finally (bridge/stop! http)))))))

(deftest disabled-feature-exposes-no-snapshot
  (fixture!
   (fn [_ store]
     (let [http (bridge/start! {:port 0 :token "test-token" :store store})
           client (HttpClient/newHttpClient)
           req (-> (HttpRequest/newBuilder (URI/create (str (:base-url http) meter/path)))
                   (.header "Authorization" "Bearer test-token")
                   (.build))]
       (try
         (let [res (.send client req (HttpResponse$BodyHandlers/ofString))]
           (is (= 503 (.statusCode res)))
           (is (str/includes? (.body res) "snapshot_unavailable"))
           (is (not (str/includes? (.body res) "pokemonOwned"))))
         (finally (bridge/stop! http)))))))
