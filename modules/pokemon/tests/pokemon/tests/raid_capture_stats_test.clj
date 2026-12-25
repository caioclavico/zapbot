(ns pokemon.tests.raid-capture-stats-test
  (:require [clojure.edn :as edn]
            [clojure.test :refer [deftest is testing]]
            [datomic.client.api :as d]
            [odisseu.persistence.datomic :as persistence]
            [pokemon.application.bridge-tx :as tx]
            [pokemon.application.collection :as collection]
            [pokemon.application.ports :as ports]
            [pokemon.application.raid :as raids]
            [pokemon.application.raid-auto :as auto]
            [pokemon.application.reward :as reward]
            [pokemon.application.trainer :as trainer]
            [pokemon.domain.errors :as err]
            [pokemon.domain.gym :as gym]
            [pokemon.domain.hunt :as hunt]
            [pokemon.domain.raid :as raid]
            [pokemon.domain.raid-boss :as boss]
            [pokemon.domain.species-hp :as hp]
            [pokemon.domain.xp :as xp]
            [pokemon.infrastructure.datomic.store :as store]
            [pokemon.infrastructure.http.bridge :as bridge]
            [pokemon.infrastructure.http.json :as json])
  (:import [java.net URI]
           [java.net.http HttpClient HttpRequest HttpRequest$BodyPublishers HttpResponse$BodyHandlers]
           [java.util UUID]))

(def ^:private player "trainer-synthetic")
(def ^:private chat "raid-stats-synthetic")
(def ^:private now 1000000)
(def ^:private fields [:hp :ataque :defesa :atq-esp :def-esp :veloc])

(defn- with-store! [f]
  (let [client (persistence/client {:system "raid-capture-stats-test"
                                    :storage-dir ".datomic-local/raid-capture-stats-test"})
        name (str (UUID/randomUUID))
        conn (persistence/ensure-db! client name)
        s (store/make-store conn)]
    (try
      (trainer/bootstrap! s)
      (trainer/create-trainer! s {:chat-id chat :player-id player})
      ;; Legitimately separate high-level synthetic participant; boss generation
      ;; is still based on gym schedule, not copied from this participant.
      (collection/adicionar-pokemon!
       s chat player
       {:nome "Machamp" :species "machamp" :nivel 90 :hp 600 :ataque 600
        :defesa 300 :atq-esp 300 :def-esp 300 :veloc 300
        :tipos ["fighting"] :raridade "raro"
        :golpes [{:nome-exibicao "Brick Break" :tipo "fighting" :poder 80 :classe :fisico}]}
       600 nil)
      (doseq [[item qty] [["ultra-bola" 8] ["fruta" 3]]]
        (reward/admin-seed-reward!
         s {:operation-id (str "seed-" item) :chat-id chat :player-id player
            :save-id "a" :item {:item-id item :qty qty}}))
      (f s conn)
      (finally (persistence/delete-db! client name)))))

(defn- request [s op time]
  {:chat-id chat :player-id player :save-id "a"
   :fence-generation (:fence-generation (ports/get-player s chat player) 0)
   :operation-id op :agora-ms time})

(defn- species-catalog [species]
  (let [cat (boss/catalog)
        row (some #(when (= species (:species %)) %) (:species cat))]
    (is (some? row))
    (assoc cat :species [row])))

(defn- auto-fuecoco! [s]
  (let [selected (species-catalog "fuecoco")
        idx (first (keep-indexed #(when (= "terrestre" (:id %2)) %1) gym/ginasios))]
    (is (= 70 (:nivel (nth gym/ginasios idx))))
    (auto/upsert-schedule!
     s {:chat-id chat :enabled true :interval-ms 3600000 :distribution "interval"
        :next-at now :ginasio-index idx :next-categoria "raro" :agora-ms now})
    ;; Narrow selection only, using the original canonical Fuecoco row.
    ;; Scheduler and Datomic spawn logic are production implementations.
    (with-redefs [boss/catalog (constantly selected)]
      (auto/tick! s {:agora-ms now :chat-id chat :global-enabled? true}))
    (let [r (raids/active-raid s chat)]
      (is (= "auto" (:origem r)))
      (is (= "fuecoco" (get-in r [:chefe :species])))
      (is (= 70 (get-in r [:chefe :nivel])))
      r)))

(defn- manual-charizard! [s]
  (let [selected (species-catalog "charizard")]
    (with-redefs [boss/catalog (constantly selected)]
      (tx/open-raid! s (merge (request s "manual-open" now) {:raid-id "manual-1" :ginasio "fogo"})))
    (let [r (raids/active-raid s chat)]
      (is (= "charizard" (get-in r [:chefe :species])))
      (is (= 40 (get-in r [:chefe :nivel])))
      r)))

(defn- win! [s conn rid]
  (tx/join-raid! s (merge (request s "join" (+ now 1))
                         {:raid-id rid :collection-index 0}))
  (tx/start-raid! s (merge (request s "start" (+ now 2)) {:raid-id rid}))
  (let [r (raids/get-raid s rid)]
    (is (= "combate" (:fase r)))
    (is (> (:hp-max r) 1))
    ;; Set only last HP in a disposable fixture; use actual last turn,
    ;; victory rewards, outbox, capture entitlement and writer fence.
    (d/transact conn {:tx-data [[:db/add [:raid/id rid] :raid/hp-chefe 1]]})
    (let [result (tx/raid-attack! s (merge (request s "victory" (+ now 3))
                                          {:raid-id rid :expected-turn-index 0
                                           :move-index 0 :rng {:accuracy 0 :raid-damage-var 15}}))]
      (is (:venceu result) (str result))
      (is (= "vitoria" (:fase (raids/get-raid s rid))))
      (raids/get-raid s rid))))

(defn- qty [s item]
  (reduce + 0 (map :qty (filter #(= item (:item-id %))
                               (ports/list-inventory s chat player "a")))))

(defn- http-capture [s rid op roll]
  (let [srv (bridge/start! {:store s :port 0 :token "synthetic-raid-test"
                            :allow-test-rng true})]
    (try
      (let [body (merge (request s op (+ now 10))
                        {:raid-id rid :bola "ultra-bola" :roll roll})
            req (-> (HttpRequest/newBuilder (URI/create (str (:base-url srv) "/v1/raids/capture")))
                    (.header "Authorization" "Bearer synthetic-raid-test")
                    (.header "Content-Type" "application/json")
                    (.POST (HttpRequest$BodyPublishers/ofString (json/write-str body)))
                    (.build))
            res (.send (HttpClient/newHttpClient) req (HttpResponse$BodyHandlers/ofString))]
        {:status (.statusCode res) :body (json/read-str (.body res))})
      (finally (bridge/stop! srv)))))

(defn- captured [s species]
  (some #(when (= species (:species %)) %)
        (ports/list-collection s chat player "a")))

(defn- assert-new-stats! [record raw expected-species]
  (let [[base-hp & others] raw]
    (is (= expected-species (:species record)))
    (is (= 1 (:nivel record)))
    (is (= (vec (cons (hp/hp-max base-hp 1) (map hunt/suavizar-stat others)))
           (mapv record fields)))
    (is (= (:hp record) (:hp-atual record)))
    (is (= base-hp (:hp-base record)))
    (is (= "species-hp-v1" (:hp-formula-version record)))
    (is (= "flat-9-v2" (:xp-progress-version record)))
    (is (= 0 (:xp-desde-nivel record) (:xp-total record)))
    (is (nil? (:status record)))
    (is (= 70 (:amizade record)))
    (is (string? (:id-pokemon record)))))

(deftest auto-capture-fuecoco-from-level-70-boss
  (with-store!
    (fn [s conn]
      (let [spawn (auto-fuecoco! s)
            rid (:raid-id spawn)
            won (win! s conn rid)
            jefe (:chefe won)
            balls (qty s "ultra-bola")
            result (http-capture s rid "cap-auto" 0)
            record (captured s "fuecoco")
            evolved (:registro (xp/aplicar-xp-pokemon record 18 {:unidade :flat9}))]
        (is (= 200 (:status result)) (str (:body result)))
        (is (true? (get-in result [:body "data" "capturou"])))
        (is (= 70 (get-in result [:body "data" "chance"])))
        (is (= (dec balls) (qty s "ultra-bola")))
        (is (= jefe (:chefe (raids/get-raid s rid))) "boss unchanged")
        (is (= (:hp-max won) (:hp-max (raids/get-raid s rid))))
        (is (= (:golpes jefe) (:golpes record)))
        (is (= (:raridade jefe) (:raridade record)))
        (is (not= (:id-pokemon jefe) (:id-pokemon record)))
        ;; Old bug reproduction evidence: the baseline yields the screenshot's
        ;; exact six inflated stats at Nv3; fixed code must not.
        (println "AUTO_FUECOCO_CAPTURE" (mapv record fields)
                 "NV3" (mapv evolved fields))
        (assert-new-stats! record [67 45 59 63 40 36] "fuecoco")
        (is (= 3 (:nivel evolved)))
        (is (= (hp/hp-max 67 3) (:hp evolved)))
        (is (= [73 64 71 73 62 60] (mapv evolved fields)))
        (is (true? (get-in (http-capture s rid "cap-auto" 0) [:body "data" "duplicate"])))
        (is (= (dec balls) (qty s "ultra-bola")))
        (is (= 2 (count (ports/list-collection s chat player "a"))))
        (let [summary (-> (d/pull (d/db conn) '[:operation-receipt/summary]
                                  [:operation-receipt/id "cap-auto"])
                          :operation-receipt/summary edn/read-string)]
          (is (= (:id-pokemon record) (:pokemon-id summary)))
          (is (= rid (:raid-id summary)))
          (is (= "raid-capture-base-stats-v1" (:stats-catalog-version summary))))))))

(deftest manual-capture-uses-normal-rounding-and-keeps-boss-appearance
  (with-store!
    (fn [s conn]
      (let [spawn (manual-charizard! s)
            rid (:raid-id spawn)
            won (win! s conn rid)
            ;; Synthetic boss variant tests preservation of a documented
            ;; encounter's appearance, while keeping all combat stats unchanged.
            boss-data (assoc (:chefe won) :shiny true :imagem-shiny "synthetic-shiny")
            _ (d/transact conn {:tx-data [[:db/add [:raid/id rid] :raid/chefe-edn
                                           (pr-str boss-data)]]})
            r (http-capture s rid "cap-manual" 0)
            poke (captured s "charizard")]
        (is (= 200 (:status r)) (str (:body r)))
        (assert-new-stats! poke [78 84 78 109 85 100] "charizard")
        ;; Charizard's raw 84 atk → normal Math.round 80, HP/def 78 → 77
        ;; (old Python banker's rounding produces 76 on those .5 boundaries).
        (is (= 77 (:defesa poke)))
        (is (true? (:shiny poke)))
        (is (= "synthetic-shiny" (:imagem-shiny poke)))
        (is (= (:golpes boss-data) (:golpes poke)))
        (is (= boss-data (:chefe (raids/get-raid s rid))))))))

(deftest missing-canonical-species-does-not-consume-or-record-attempt
  (with-store!
    (fn [s conn]
      (let [spawn (manual-charizard! s)
            rid (:raid-id spawn)
            won (win! s conn rid)
            req (merge (request s "prep" (+ now 5)) {:raid-id rid})
            _ (tx/raid-frambo-prepare! s req)
            corrupted (assoc (:chefe won) :species "unknown-synthetic-species")
            _ (d/transact conn {:tx-data [[:db/add [:raid/id rid] :raid/chefe-edn
                                           (pr-str corrupted)]]})
            balls (qty s "ultra-bola")
            berries (qty s "fruta")
            before (raids/get-raid s rid)]
        (doseq [roll [0 99]]
          (let [op (str "invalid-" roll)
                result (http-capture s rid op roll)]
            (is (= 422 (:status result)) (str (:body result)))
            (is (= "raid_capture_species_data_missing"
                   (get-in result [:body "error" "code"])))
            (is (nil? (:operation-receipt/id
                       (d/pull (d/db conn) '[:operation-receipt/id]
                               [:operation-receipt/id op]))))))
        (is (= balls (qty s "ultra-bola")))
        (is (= berries (qty s "fruta")))
        (is (= before (raids/get-raid s rid)))
        (is (= 1 (count (ports/list-collection s chat player "a"))))))))

(deftest authoritative-catalog-covers-all-boss-species-and-fails-closed
  (let [catalog (requiring-resolve 'pokemon.domain.raid-capture-stats/catalog)
        template (requiring-resolve 'pokemon.domain.raid-capture-stats/capture-template)
        base (:species (catalog))
        rows (:species (boss/catalog))]
    (is (= 1025 (count base) (count rows)))
    ;; Verify exact ID, BST, and reproduction of the historical catalog rounding
    ;; for all default species; do not derive stats from the boss scaling.
    (doseq [row rows]
      (let [entry (get base (:species row)) raw (:stats entry)]
        (is (= (:id row) (:id entry)))
        (is (= (:bst-raw row) (reduce + raw)))
        (is (= (mapv row fields)
               (mapv #(long (Math/rint (+ 75.0 (* 0.5 (- % 75.0))))) raw)))))
    (let [base-boss {:species "fuecoco" :nome "Fuecoco" :dex-id 909
                     :hp 9999 :nivel 99 :xp-total 800 :xp-desde-nivel 8
                     :id-pokemon "not-new" :status "poison" :shiny? true
                     :tipos ["fire"] :raridade "raro" :golpes [{:tipo "fire"}]}
          poke (template base-boss)]
      (is (true? (:shiny poke)))
      (is (nil? (:id-pokemon poke)))
      (is (= 0 (:xp-total poke) (:xp-desde-nivel poke)))
      (is (= [69 60 67 69 58 56] (mapv poke fields)))
      (is (= (:golpes base-boss) (:golpes poke)))
      (doseq [invalid [(assoc base-boss :species "not-in-catalog")
                       (assoc base-boss :species 909)
                       (assoc base-boss :dex-id 1)]]
        (is (= :raid_capture_species_data_missing
               (try (template invalid) nil
                    (catch Exception e (err/error-code e))))))
      (with-redefs-fn {catalog (constantly {:species {"fuecoco" {:id 909 :stats [67 45 59 63 40]}}})}
        #(is (= :raid_capture_species_data_missing
                (try (template base-boss) nil
                     (catch Exception e (err/error-code e)))))))))
