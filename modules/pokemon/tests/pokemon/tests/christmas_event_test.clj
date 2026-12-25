(ns pokemon.tests.christmas-event-test
  (:require [clojure.test :refer [deftest is]]
            [datomic.client.api :as d]
            [odisseu.persistence.datomic :as persistence]
            [pokemon.application.bridge-tx :as tx]
            [pokemon.application.collection :as collection]
            [pokemon.application.mission-queries :as q]
            [pokemon.application.ports :as ports]
            [pokemon.application.thematic-events :as thematic]
            [pokemon.application.trainer :as trainer]
            [pokemon.application.writer :as writer]
            [pokemon.domain.event-missions :as em]
            [pokemon.domain.event-schedule :as sched]
            [pokemon.domain.events :as events]
            [pokemon.domain.hunt :as hunt]
            [pokemon.infrastructure.datomic.mission-events :as mission-events]
            [pokemon.infrastructure.datomic.store :as store]
            [pokemon.infrastructure.datomic.thematic-event-store :as ts]
            [pokemon.infrastructure.http.bridge :as bridge]
            [pokemon.tests.missions-a431-test :as foundation]
            [pokemon.tests.missions-a432-test :as progress]
            [pokemon.tests.missions-a433-test :as economy])
  (:import [java.time Instant]))

(def window (sched/christmas-window sched/default-policy))
(def start (:inicio-ms window))
(def finish (:fim-ms window))
(def hour 3600000)
(defn tick [s chat at] (first (:processed (thematic/tick! s {:chat-id chat :agora-ms at}))))
(defn schedule-future! [s chat]
  (thematic/admin-schedule! s {:chat-id chat :enabled? true :next-at (+ finish hour)}))
(defn state [s conn chat at]
  (first (ts/active-occurrences (d/db conn) chat at)))
(defn claim [s player save op oid]
  (thematic/claim! s (assoc (writer/freeze-writer s "chat" player) :save-id save)
                   {:operation-id op :occurrence-id oid}))
(defn read-missions [s player at]
  (q/read-missions s "chat" player "a" {:instant (Instant/ofEpochMilli at) :timezone "America/Sao_Paulo"}))
(defn christmas [s player at]
  (some #(when (= events/christmas-id (:id %)) %) (:events (read-missions s player at))))
(defn errors [f] (economy/error-code f))

(deftest calendar-bias-prizes-and-no-carousel
  (is (= (Instant/parse "2026-12-23T03:00:00Z") (Instant/ofEpochMilli start)))
  (is (= (Instant/parse "2026-12-30T03:00:00Z") (Instant/ofEpochMilli finish)))
  (is (= (* 168 hour) (- finish start)))
  (is (= (Instant/parse "2026-12-23T04:00:00Z")
         (Instant/ofEpochMilli (:inicio-ms (sched/christmas-window (assoc sched/default-policy :timezone "America/Campo_Grande"))))))
  (is (nil? (sched/christmas-plan "chat" (dec start) sched/default-policy)))
  (is (nil? (sched/christmas-plan "chat" finish sched/default-policy)))
  (is (= (inc start) (:inicio-ms (sched/christmas-plan "chat" (inc start) sched/default-policy))))
  (is (not (some #{events/christmas-id} (sched/eligible-catalog-ids nil))))
  (is (every? #(not= events/christmas-id (sched/pick-catalog-id nil %)) (range 100)))
  (let [ev (events/by-id events/christmas-id)
        bands (events/combined-type-roll-bands [ev])
        bioma {:tipos #{"normal"}} clima {:tipos #{"water"}}]
    (is (= [20 35 45] (mapv bands [:evento :clima :bioma])))
    (is (= 20 (count (filter #(= #{"ice"} (hunt/resolver-tipos-encontro bioma clima % [ev])) (range 100)))))
    (is (= 25 (count (filter hunt/surto? (range 100)))))
    (let [st {"progresso" {"natal-capturas" 3 "natal-ovo" 1 "natal-raid" 1}}
          result (em/build-claim events/christmas-id st (constantly 0))]
      (is (= {"pokebola" 4 "grande-bola" 4 "fruta" 2 "ultra-bola" 1 "fruta-dourada" 2} (:items result)))
      (is (= {"snorunt" 2 "spheal" 2} (:doces result)))
      (is (empty? (:ids (em/build-claim events/christmas-id (:state result) (constantly 0))))))))

(deftest seasonal-one-shot-concurrent-and-restart
  (with-redefs [events/thematic-events-enabled? (constantly true)]
    (let [{s :store :keys [conn client]} (foundation/fresh)
          _ (schedule-future! s "chat")
          before (dissoc (thematic/schedule s "chat") :revision)
          gate (promise)
          _ (is (nil? (:started (tick s "chat" (dec start)))))
          _ (is (nil? (:started (tick s "disabled" start))))
          fs (mapv (fn [i] (future @gate (tick s "chat" (+ start i)))) (range 4))]
      (deliver gate true)
      (is (= 1 (count (keep :started (map deref fs)))))
      (let [occ (state s conn "chat" (+ start 4))
            oid (:occurrence-id occ)
            s2 (trainer/bootstrap! (store/make-store (persistence/ensure-db! client "missions")))]
        (is (= (sched/christmas-occurrence-id "chat") oid))
        (is (= finish (:fim-ms occ)))
        (is (= before (dissoc (thematic/schedule s "chat") :revision)))
        (is (nil? (:started (tick s2 "chat" (+ start 5)))))
        (let [t (tick s2 "chat" finish)]
          (is (= [oid] (:ended t)))
          (is (= (sched/seasonal-occurrence-id "chat" events/new-year-id) (:started t))))
        (is (nil? (:started (tick s2 "chat" (+ finish 1)))))
        (is (= before (dissoc (thematic/schedule s2 "chat") :revision)))
        (is (= 3 (count (ports/list-pokemon-outbox s2 20))))
        (is (= [events/new-year-id] (mapv :catalog-id (ts/active-occurrences (d/db conn) "chat" finish))))))))

(deftest wait-existing-and-no-extension-or-forced-entry
  (with-redefs [events/thematic-events-enabled? (constantly true)]
    (let [{s :store :keys [conn]} (foundation/fresh)
          prior (- start hour)
          _ (thematic/admin-schedule! s {:chat-id "chat" :enabled? true :catalog-id "festival-dragoes" :next-at prior})
          _ (tick s "chat" prior)
          normal (state s conn "chat" start)
          old-schedule (dissoc (thematic/schedule s "chat") :revision)]
      (is (= "festival-dragoes" (:catalog-id normal)))
      (is (nil? (:started (tick s "chat" start))))
      (is (= (:occurrence-id normal) (:occurrence-id (state s conn "chat" start))))
      (is (= :invalid_query (errors #(thematic/admin-schedule! s {:chat-id "chat" :enabled? true :catalog-id events/christmas-id :next-at prior}))))
      (let [end (:fim-ms normal)]
        (is (nil? (:started (tick s "chat" end))))
        (is (= (sched/christmas-occurrence-id "chat") (:started (tick s "chat" (inc end)))))
        (is (= (inc end) (:inicio-ms (state s conn "chat" (inc end)))))
        (is (= finish (:fim-ms (state s conn "chat" (inc end)))))
        (is (= old-schedule (dissoc (thematic/schedule s "chat") :revision)))
        (thematic/cancel! s (sched/christmas-occurrence-id "chat"))
        (is (nil? (:started (tick s "chat" (+ end 2)))))
        (is (nil? (:started (tick s "disabled" finish))))))))

(deftest no-retroactive-activation-and-cadence-resumes
  (with-redefs [events/thematic-events-enabled? (constantly true)]
    (let [{s :store :keys [conn]} (foundation/fresh)
          next-at (+ start hour)
          _ (thematic/admin-schedule! s {:chat-id "chat" :enabled? true :next-at next-at})]
      (is (:started (tick s "chat" start)))
      (is (= next-at (:next-at (thematic/schedule s "chat"))))
      (let [ny-end (:fim-ms (sched/seasonal-window events/new-year-id sched/default-policy))]
        (tick s "chat" finish)
        (tick s "chat" (+ ny-end (* 4 hour)))
        (is (> (:next-at (thematic/schedule s "chat")) (+ ny-end (* 4 hour)))))
      (schedule-future! s "other")
      (tick s "other" (+ finish 1))
      (is (nil? (ts/occurrence->map (d/pull (d/db conn) '[*] [:thematic-event-occurrence/id (sched/christmas-occurrence-id "other")])))))))

(deftest real-captures-egg-and-raid-claim-window
  (with-redefs [events/thematic-events-enabled? (constantly true)
                progress/wild (assoc progress/wild :nome "Snorunt" :species "snorunt" :tipos ["ice"])]
    (let [{s :store :keys [conn]} (progress/fresh)
          _ (schedule-future! s "chat")
          oid (:started (tick s "chat" start))
          at (+ start hour)
          f (fn [op] {:chat-id "chat" :player-id "ash" :save-id "a"
                      :fence-generation (:fence-generation (writer/freeze-writer s "chat" "ash"))
                      :operation-id op :agora-ms at})]
      (binding [mission-events/*clock* (constantly (Instant/ofEpochMilli at))]
        (dotimes [i 3] (is (:capturou? (progress/caught! s (str "snow-" i)))))
        (progress/caught! s "snow-0")
        (tx/grant-egg! s (merge (f "egg-grant-xmas") {:egg-id "xmas-egg" :category :comum :species "Pichu"}))
        (tx/incubate-egg! s (merge (f "egg-inc-xmas") {:egg-id "xmas-egg"}))
        (d/transact conn {:tx-data [[:db/add [:egg/id "xmas-egg"] :egg/points 100]]})
        (let [request (merge (f "egg-hatch-xmas") {:egg-id "xmas-egg" :hatch-id "xmas-hatch"
                                                 :agora-ms (+ at (* 3 hour))})]
          (is (not (:duplicate (tx/hatch-egg! s request))))
          (is (:duplicate (tx/hatch-egg! s request))))
        (collection/adicionar-pokemon! s "chat" "ash" progress/strong 200 nil)
        (tx/open-raid! s (merge (f "normal-raid-open") {:raid-id "normal-xmas-raid" :ginasio "pedra" :liga "bronze" :chefe progress/strong}))
        (let [join (merge (f "normal-raid-join") {:raid-id "normal-xmas-raid" :collection-index 0 :nome "Ash"})]
          (tx/join-raid! s join)
          (tx/join-raid! s join))
        (is (= [3 1 1] (mapv :progresso (:missions (christmas s "ash" at))))))
      ;; Deadline ends gameplay even before tick observes expiration.
      (binding [mission-events/*clock* (constantly (Instant/ofEpochMilli finish))]
        (progress/caught! s "snow-after-window" "misty"))
      (is (nil? (christmas s "misty" (inc finish))))
      (is (true? (:claimable (christmas s "ash" (inc finish)))))
      (binding [ts/*claim-clock* (constantly (+ finish hour))]
        (let [gate (promise)
              fs (mapv (fn [_] (future @gate (claim s "ash" "a" "xmas-claim" oid))) (range 2))]
          (deliver gate true)
          (let [results (mapv deref fs)
                result (first (remove :duplicate results))]
            (is (= 1 (count (remove :duplicate results))))
            (is (= 2 (get-in result [:items "fruta-dourada"])))
            (is (= {"snorunt" 2 "spheal" 2} (:doces result)))
            (is (= :operation_forbidden (errors #(claim s "misty" "a" "xmas-claim" oid))))
            (is (= :mission_nothing_to_claim (errors #(claim s "ash" "a" "xmas-claim-again" oid)))))))
      (binding [ts/*claim-clock* (constantly (+ finish (* 24 hour)))]
        (is (= :mission_period_conflict (errors #(claim s "ash" "a" "expired" oid))))))))

(deftest pending-inventory-and-partial-completion-at-end
  (with-redefs [events/thematic-events-enabled? (constantly true)
                pokemon.domain.capacity/capacidade-mochila (fn [& _] 0)]
    (let [{s :store :keys [conn]} (foundation/fresh)
          _ (schedule-future! s "chat")
          oid (:started (tick s "chat" start))]
      (foundation/seed! conn :save/missoes-eventos-edn
                        {"thematic" {oid {"progresso" {"natal-capturas" 2 "natal-ovo" 1}
                                          "premiados" []}}})
      (binding [ts/*claim-clock* (constantly (+ finish hour))]
        (let [r (claim s "ash" "a" "pending-xmas" oid)]
          (is (= ["natal-ovo"] (:ids r)))
          (is (= {"ultra-bola" 1 "fruta-dourada" 1} (:pending r)))
          (is (= {"snorunt" 2} (:doces r)))))
      (is (nil? (christmas s "ash" (+ finish hour)))))))

(deftest http-runtime-clock-cannot-be-backdated
  (let [{s :store} (foundation/fresh)
        captured (atom [])
        real (bridge/start! {:store s :port 0 :token "test"})]
    (try
      (with-redefs [thematic/tick! (fn [_ request] (swap! captured conj request) {:processed []})]
        (is (= 200 (first (foundation/http (:base-url real) "/v1/thematic-events/tick" "POST"
                                            {:chatId "chat" :agoraMs start} "test"))))
        (is (nil? (:agora-ms (first @captured)))))
      (finally (bridge/stop! real)))))

(deftest virada-budget-calendar-disjoint-and-valid-types
  (let [w (sched/seasonal-window events/new-year-id sched/default-policy)
        ev (events/by-id events/new-year-id)
        bioma {:tipos #{"normal"}} clima {:tipos #{"water"}}
        cap (fn [st types] (em/apply-action st events/new-year-id {:type :wild-captured :types types}))
        state (-> {} (cap ["water" "flying"]) (cap ["water" "unknown"]) (cap ["electric"])
                  (em/apply-action events/new-year-id {:type :evolved})
                  (em/apply-action events/new-year-id {:type :raid-joined :source ["raid-join" "r1"]})
                  (em/apply-action events/new-year-id {:type :raid-won :source ["raid-won" "r1"]}))
        reward (em/build-claim events/new-year-id state (constantly 0))]
    (is (= finish (:inicio-ms w)))
    (is (= (Instant/parse "2027-01-04T03:00:00Z") (Instant/ofEpochMilli (:fim-ms w))))
    (is (= (* 120 hour) (- (:fim-ms w) (:inicio-ms w))))
    (is (= events/christmas-id (:catalog-id (sched/seasonal-plan "chat" (dec finish) sched/default-policy))))
    (is (= events/new-year-id (:catalog-id (sched/seasonal-plan "chat" finish sched/default-policy))))
    (is (nil? (sched/seasonal-plan "chat" (:fim-ms w) sched/default-policy)))
    (is (nil? (sched/seasonal-plan "chat" (.toEpochMilli (Instant/parse "2027-12-31T12:00:00Z")) sched/default-policy)))
    (is (= 20 (count (filter #(= #{"electric"} (hunt/resolver-tipos-encontro bioma clima % [ev])) (range 100)))))
    (is (not (some #{events/new-year-id} (sched/eligible-catalog-ids nil))))
    (is (= {"virada-evolucao" 1 "virada-tipos" 3 "virada-raid" 1} (get state "progresso")))
    (is (= ["water" "flying" "electric"] (get-in state ["captured-types" "virada-tipos"])))
    (is (= {"grande-bola" 4 "pedra-trovao" 1 "pokebola" 4 "ultra-bola" 1} (:items reward)))
    (is (= {"pikachu" 2 "voltorb" 2} (:doces reward)))
    (is (empty? (:ids (em/build-claim events/new-year-id (:state reward) (constantly 0)))))
    (is (not (re-find #"Dourada|Natal" (events/announce-start-text ev "120h"))))
    (is (re-find #"resgatar virada" (events/announce-end-text ev)))))

(deftest transition-virada-real-actions-and-independent-grace
  (with-redefs [events/thematic-events-enabled? (constantly true)]
    (let [{s :store :keys [conn]} (progress/fresh)
          _ (schedule-future! s "chat")
          natal-oid (:started (tick s "chat" start))
          virada-oid (sched/seasonal-occurrence-id "chat" events/new-year-id)
          _ (foundation/seed! conn :save/missoes-eventos-edn
                              {"thematic" {natal-oid {"progresso" {"natal-ovo" 1} "premiados" []}}})
          gate (promise)
          fs (mapv (fn [_] (future @gate (tick s "chat" finish))) (range 3))]
      (deliver gate true)
      (let [results (mapv deref fs)]
        (is (= 1 (count (filter #(= virada-oid (:started %)) results))))
        (is (= 1 (count (filter #(= [natal-oid] (:ended %)) results)))))
      (let [at (+ finish hour)
            f (fn [op] {:chat-id "chat" :player-id "ash" :save-id "a"
                        :fence-generation (:fence-generation (writer/freeze-writer s "chat" "ash"))
                        :operation-id op :agora-ms at})
            pika (assoc progress/strong :nome "Pikachu" :species "pikachu" :tipos ["electric"])
            evo (merge (f "year-evolve") {:idx 0 :item-id "pedra-trovao"
                                         :dados {:nome-novo "Raichu" :tipos ["electric"] :habilidade "static"
                                                 :hp 60 :ataque 90 :defesa 55 :atq-esp 90 :def-esp 80 :veloc 110}})]
        (collection/adicionar-pokemon! s "chat" "ash" pika 200 nil)
        (economy/seed s "ash" "pedra-trovao" 1)
        (binding [mission-events/*clock* (constantly (Instant/ofEpochMilli at))]
          (is (false? (:duplicate (tx/evolve-pokemon! s evo))))
          (is (:duplicate (tx/evolve-pokemon! s evo)))
          (progress/caught! s "year-water-1")
          (progress/caught! s "year-water-2")
          (with-redefs [progress/wild (assoc progress/wild :tipos ["electric"] :nome "Voltorb" :species "voltorb")]
            (progress/caught! s "year-electric"))
          (tx/open-raid! s (merge (f "year-raid-open") {:raid-id "year-raid" :ginasio "pedra" :liga "bronze" :chefe progress/strong}))
          (let [j (merge (f "year-raid-join") {:raid-id "year-raid" :collection-index 0 :nome "Ash"})]
            (tx/join-raid! s j)
            (tx/join-raid! s j)))
        (let [events (:events (read-missions s "ash" at))
              new-year (some #(when (= events/new-year-id (:id %)) %) events)
              natal (some #(when (= events/christmas-id (:id %)) %) events)]
          (is (= [1 3 1] (mapv :progresso (:missions new-year))))
          (is (= [0 1 0] (mapv :progresso (:missions natal))))
          (is (= "active" (:status new-year)))
          (is (= "ended" (:status natal)))
          (is (:claimable natal))
          (is (:claimable new-year)))
        (binding [ts/*claim-clock* (constantly at)]
          (let [n (claim s "ash" "a" "year-claim-natal" natal-oid)
                v (claim s "ash" "a" "year-claim-virada" virada-oid)]
            (is (= 1 (get-in n [:items "fruta-dourada"])))
            (is (= {"grande-bola" 4 "pedra-trovao" 1 "pokebola" 4 "ultra-bola" 1} (:items v)))
            (is (nil? (get-in v [:items "fruta-dourada"])))
            (is (= 1 (economy/qty s "ash" "a" "pedra-trovao")))
            (is (= :receipt_payload_mismatch (errors #(claim s "ash" "a" "year-claim-virada" natal-oid)))))))
      (let [ny-end (:fim-ms (sched/seasonal-window events/new-year-id sched/default-policy))]
        (tick s "chat" ny-end)
        (binding [ts/*claim-clock* (constantly (+ ny-end (* 24 hour)))]
          (is (= :mission_period_conflict (errors #(claim s "ash" "a" "year-expired" virada-oid)))))
        (is (empty? (filter #(events/seasonal? (:catalog-id %)) (ts/active-occurrences (d/db conn) "chat" ny-end))))))))

(deftest disabled-flag-preserves-occurrence-without-duplicates
  (let [{s :store :keys [conn]} (foundation/fresh)]
    (schedule-future! s "chat")
    (with-redefs [events/thematic-events-enabled? (constantly true)]
      (is (= (sched/christmas-occurrence-id "chat") (:started (tick s "chat" start)))))
    (with-redefs [events/thematic-events-enabled? (constantly false)]
      (is (false? (:enabled (thematic/tick! s {:agora-ms (+ start hour)}))))
      (is (= 1 (count (ports/list-pokemon-outbox s 20)))))
    (with-redefs [events/thematic-events-enabled? (constantly true)]
      (is (nil? (:started (tick s "chat" (+ start hour)))))
      (is (= 1 (count (ports/list-pokemon-outbox s 20)))))))

(deftest resgate-incompleto-e-premiado-nao-concede-outro-premio
  (with-redefs [events/thematic-events-enabled? (constantly true)]
    (let [{s :store :keys [conn]} (foundation/fresh)
          _ (schedule-future! s "chat")
          oid (:started (tick s "chat" start))
          at (+ start hour)
          sk [:save/key "chat|ash|a"]]
      (binding [ts/*claim-clock* (constantly at)]
        (is (false? (:claimable (christmas s "ash" at))))
        (is (= :mission_nothing_to_claim (errors #(claim s "ash" "a" "nothing-fixture" oid))))
        (is (nil? (ports/get-receipt s "nothing-fixture")))
        ;; Fixture sintética: somente participação completada.
        (d/transact conn {:tx-data [[:db/add sk :save/missoes-eventos-edn
                                     (pr-str {"thematic" {oid {"progresso" {"natal-raid" 1}}}})]]})
        (is (true? (:claimable (christmas s "ash" at))))
        (is (= ["natal-raid"] (:ids (claim s "ash" "a" "claim-one-fixture" oid))))
        (is (:duplicate (claim s "ash" "a" "claim-one-fixture" oid)))
        (is (false? (:claimable (christmas s "ash" at))))
        (is (= :mission_nothing_to_claim (errors #(claim s "ash" "a" "claim-twice-fixture" oid))))
        (is (nil? (ports/get-receipt s "claim-twice-fixture"))))
      (binding [ts/*claim-clock* (constantly (+ finish (* 24 hour)))]
        (is (= :mission_period_conflict (errors #(claim s "ash" "a" "claim-expired-fixture" oid))))))))
