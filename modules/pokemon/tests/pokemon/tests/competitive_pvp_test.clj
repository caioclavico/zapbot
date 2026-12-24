(ns pokemon.tests.competitive-pvp-test
  (:require [clojure.edn :as edn]
            [clojure.test :refer [deftest is testing]]
            [datomic.client.api :as d]
            [odisseu.persistence.datomic :as persistence]
            [pokemon.application.collection :as collection]
            [pokemon.application.mission-queries :as missions]
            [pokemon.application.ports :as ports]
            [pokemon.application.pvp :as pvp]
            [pokemon.application.trainer :as trainer]
            [pokemon.domain.competitive-pvp :as competitive]
            [pokemon.domain.pvp :as rules]
            [pokemon.infrastructure.datomic.mission-events :as events]
            [pokemon.infrastructure.datomic.store :as store]
            [pokemon.infrastructure.datomic.retrospective :as retrospective]
            [pokemon.infrastructure.http.bridge :as bridge]
            [pokemon.tests.missions-a431-test :as foundation]
            [pokemon.tests.missions-a432-test :as existing])
  (:import [java.time Instant]))

(def saturday (Instant/parse "2026-12-26T14:00:00Z"))
(def sunday (Instant/parse "2026-12-27T14:00:00Z"))
(def monday (Instant/parse "2026-12-28T14:00:00Z"))
(def weak (-> existing/strong
              (assoc :hp 100 :ataque 45 :defesa 70 :veloc 50 :atq-esp 45 :def-esp 70)
              (assoc-in [:golpes 0 :poder] 30)))
(defn- snapshot [s chat player slot instant]
  (:competitive-pvp (missions/read-missions s chat player slot {:instant instant :timezone "America/Sao_Paulo"})))
(defn- introduce! [s chat pid]
  (collection/adicionar-pokemon! s chat pid weak 100 nil))
(defn- restore! [s conn chat pid slot]
  (doseq [poke (ports/list-collection s chat pid slot)]
    (d/transact conn {:tx-data [[:db/add [:pokemon/id-pokemon (:id-pokemon poke)] :pokemon/hp-atual (:hp poke)]]})))
(defn- open! [s chat x o bid]
  (let [r (pvp/open-challenge! s chat x {:operation-id (str bid ":open") :battle-id bid :collection-index 0})
        actual (get-in r [:battle :battle-id])]
    (pvp/accept-challenge! s chat o {:operation-id (str bid ":accept") :battle-id actual :collection-index 0 :first-turn-tie :x})
    actual))
(defn- complete! [s chat bid & [limit race?]]
  (loop [n 0]
    (let [b (ports/get-battle s bid)]
      (if-not (:active? b)
        {:battle b}
        (let [side (:vez b)
              pid (get-in b [:jogadores side])
              request {:operation-id (str bid ":turn:" n) :battle-id bid
                       :expected-turn-index (:turn-index b) :actor-side side
                       :action :attack :move-index 0 :rng existing/rng}
              r (if race?
                  (let [gate (promise)
                        tasks (mapv (fn [_] (future @gate (pvp/confirm-turn! s chat pid request))) (range 2))]
                    (deliver gate true)
                    (let [results (mapv deref tasks)]
                      (is (= [false true] (sort (mapv #(boolean (:duplicate %)) results))))
                      (first (remove :duplicate results))))
                  (pvp/confirm-turn! s chat pid request))]
          (cond
            (not (get-in r [:battle :active?])) (assoc r :pid pid :request request)
            (>= n (or limit 80)) (throw (ex-info "fixture did not finish" {:battle bid}))
            :else (recur (inc n))))))))
(defn- competitive-events [conn]
  (->> (d/q '[:find ?data :where [?e :mission-event/data-edn ?data]] (d/db conn))
       (map (comp edn/read-string first))
       (filter #(contains? #{:pvp-competitive-result :pvp-competitive-pair} (:type %)))))
(defn- normal-fight! [s conn chat x o bid]
  (doseq [pid [x o]] (restore! s conn chat pid "a"))
  (complete! s chat (open! s chat x o bid)))

(deftest flags-and-authoritative-eligible-pair
  (binding [competitive/*enabled-override* true events/*clock* (constantly saturday)]
    (let [{s :store :keys [conn client]} (foundation/fresh)]
      (doseq [pid ["ash" "misty"]] (introduce! s "chat" pid))
      (let [coins (into {} (map (fn [p] [p (:coins (ports/get-save s "chat" p "a"))]) ["ash" "misty"]))
            bid (open! s "chat" "ash" "misty" "competitive-1")
            r (complete! s "chat" bid 80 true)
            winner (get-in r [:battle :jogadores (get-in r [:battle :outcome])])
            loser (first (remove #{winner} ["ash" "misty"]))]
        (is (competitive/engaged? (:battle r)))
        (is (= 3 (count (competitive-events conn))))
        (is (some? (:mission-event/key (d/pull (d/db conn) '[:mission-event/key] [:mission-event/key (pr-str (competitive/completion-source bid))]))))
        (is (= 1 (get-in (snapshot s "chat" winner "a" saturday) [:daily :eligible-wins])))
        (is (= 0 (get-in (snapshot s "chat" loser "a" saturday) [:daily :eligible-wins])))
        (doseq [pid [winner loser]]
          (is (= 1 (get-in (snapshot s "chat" pid "a" saturday) [:weekly :eligible-battles])))
          (is (= 1 (get-in (snapshot s "chat" pid "a" saturday) [:weekly :distinct-opponents]))))
        (is (= (+ (get coins winner) rules/moedas-por-vitoria) (:coins (ports/get-save s "chat" winner "a"))))
        (is (= (get coins loser) (:coins (ports/get-save s "chat" loser "a"))))
        (is (:duplicate (pvp/confirm-turn! s "chat" (:pid r) (:request r))))
        (is (= 3 (count (competitive-events conn))))
        (is (thrown? Exception (pvp/confirm-turn! s "chat" (:pid r) (assoc (:request r) :operation-id "new-id-after-terminal"))))
        (is (= 3 (count (competitive-events conn))))
        (let [reopen (trainer/bootstrap! (store/make-store (persistence/ensure-db! client "missions")))]
          (is (= 1 (get-in (snapshot reopen "chat" winner "a" saturday) [:daily :eligible-wins])))))
      (normal-fight! s conn "chat" "misty" "ash" "competitive-2")
      (is (= 5 (count (competitive-events conn))))
      (doseq [pid ["ash" "misty"]]
        (is (= 2 (get-in (snapshot s "chat" pid "a" saturday) [:daily :completed])))
        (is (= 1 (get-in (snapshot s "chat" pid "a" saturday) [:daily :eligible-battles]))))
      ;; Switching both accounts to another slot must not reset pair/day cap.
      (doseq [pid ["ash" "misty"]]
        (trainer/switch-save! s "chat" pid "b")
        (introduce! s "chat" pid))
      (complete! s "chat" (open! s "chat" "ash" "misty" "competitive-slot-b"))
      (doseq [pid ["ash" "misty"]]
        (is (= 1 (get-in (snapshot s "chat" pid "b" saturday) [:daily :completed])))
        (is (= 0 (get-in (snapshot s "chat" pid "b" saturday) [:daily :eligible-battles])))
        (trainer/switch-save! s "chat" pid "a"))
      ;; Different chat/save universe is independent, not a global identity assumption.
      (doseq [pid ["ash" "misty"]]
        (trainer/create-trainer! s {:chat-id "other" :player-id pid})
        (introduce! s "other" pid))
      (complete! s "other" (open! s "other" "ash" "misty" "competitive-other"))
      (is (= 1 (get-in (snapshot s "other" "ash" "a" saturday) [:daily :eligible-battles])))
      (is (= 1 (get-in (snapshot s "chat" "ash" "a" saturday) [:daily :eligible-battles])))
      ;; Same unordered pair is blocked only within that local day, not across
      ;; days; a second distinct day does not invent a second rival.
      (binding [events/*clock* (constantly sunday)]
        (normal-fight! s conn "chat" "ash" "misty" "competitive-3"))
      (is (= 2 (get-in (snapshot s "chat" "ash" "a" sunday) [:weekly :eligible-battles])))
      (is (= 1 (get-in (snapshot s "chat" "ash" "a" sunday) [:weekly :distinct-opponents])))
      (trainer/create-trainer! s {:chat-id "chat" :player-id "brock"})
      (introduce! s "chat" "brock")
      (binding [events/*clock* (constantly sunday)]
        (normal-fight! s conn "chat" "ash" "brock" "competitive-third-rival"))
      (is (= 2 (get-in (snapshot s "chat" "ash" "a" sunday) [:weekly :distinct-opponents])))
      (is (= 3 (get-in (snapshot s "chat" "ash" "a" sunday) [:weekly :eligible-battles])))
      (binding [events/*clock* (constantly monday)]
        (normal-fight! s conn "chat" "ash" "misty" "competitive-4"))
      (is (= 1 (get-in (snapshot s "chat" "ash" "a" monday) [:weekly :eligible-battles])))
      (is (= 0 (get-in (snapshot s "chat" "ash" "b" monday) [:weekly :eligible-battles])))
      (is (false? (:rewards-enabled (snapshot s "chat" "ash" "a" monday)))))))

(deftest excluded-abandon-legacy-and-one-sided
  (binding [competitive/*enabled-override* true events/*clock* (constantly saturday)]
    (let [{s :store :keys [conn]} (foundation/fresh)]
      (collection/adicionar-pokemon! s "chat" "ash" existing/strong 200 nil)
      (collection/adicionar-pokemon! s "chat" "misty" (assoc existing/strong :hp 1 :veloc 1) 1 nil)
      (let [bid (open! s "chat" "ash" "misty" "one-sided")
            r (complete! s "chat" bid)]
        (is (not (competitive/engaged? (:battle r))))
        (is (= 2 (count (competitive-events conn))))
        (is (= 0 (get-in (snapshot s "chat" "misty" "a" saturday) [:daily :eligible-battles])))
        (is (= 1 (get-in (snapshot s "chat" "misty" "a" saturday) [:daily :completed]))))
      (restore! s conn "chat" "misty" "a")
      (restore! s conn "chat" "ash" "a")
      (let [bid (open! s "chat" "ash" "misty" "forfeit")]
        (pvp/cancel! s "chat" "ash" {:operation-id "forfeit-command" :battle-id bid})
        (is (= 2 (count (competitive-events conn)))))
      (restore! s conn "chat" "misty" "a")
      (restore! s conn "chat" "ash" "a")
      (let [bid (binding [competitive/*enabled-override* false] (open! s "chat" "ash" "misty" "legacy"))]
        (complete! s "chat" bid)
        (is (= 2 (count (competitive-events conn)))))
      (restore! s conn "chat" "misty" "a")
      (restore! s conn "chat" "ash" "a")
      (let [bid (open! s "chat" "ash" "misty" "expired")
            deadline (:idle-expires-at (ports/get-battle s bid))]
        (is (number? deadline))
        (is (= 1 (:expired-battles (ports/expire-idle-battles! s {:agora (inc deadline) :limit 4}))))
        (is (= 2 (count (competitive-events conn)))))
      (binding [competitive/*enabled-override* false]
        (is (nil? (snapshot s "chat" "ash" "a" saturday)))))))

(deftest pair-key-and-mission-read-pure
  (is (= (competitive/pair-source "chat" "2026-12-26" "ash" "misty")
         (competitive/pair-source "chat" "2026-12-26" "misty" "ash")))
  (is (not= (competitive/pair-source "chat" "2026-12-26" "ash" "misty")
            (competitive/pair-source "other" "2026-12-26" "ash" "misty")))
  (binding [competitive/*enabled-override* true events/*clock* (constantly saturday)]
    (let [{s :store :keys [conn]} (foundation/fresh)
          t (:t (d/db conn))
          result (snapshot s "chat" "ash" "a" saturday)]
      (is (= 0 (get-in result [:daily :eligible-battles])))
      (is (= t (:t (d/db conn))))
      ;; Actual HTTP thread gets env flag via with-redefs only (dynamic bindings
      ;; do not propagate to HTTP worker). Pure read, no arbitrary event route.
      (with-redefs [competitive/enabled? (constantly true)]
        (let [server (bridge/start! {:store s :port 0 :token "pvp-test"})]
          (try
            (let [[status body] (foundation/http (:base-url server)
                                                  "/v1/missions?chatId=chat&playerId=ash" "GET" nil "pvp-test")]
              (is (= 200 status))
              (is (= 0 (get-in body ["data" "competitivePvp" "daily" "eligibleBattles"])))
              (is (= false (get-in body ["data" "competitivePvp" "rewardsEnabled"]))))
            (finally (bridge/stop! server))))))))

(deftest competitive-rows-do-not-consume-retrospective-budget
  (binding [competitive/*enabled-override* true events/*clock* (constantly saturday)]
    (let [{s :store :keys [conn]} (foundation/fresh)]
      (doseq [pid ["ash" "misty"]] (introduce! s "chat" pid))
      (let [bid (open! s "chat" "ash" "misty" "retrospective-budget")
            winner (get-in (complete! s "chat" bid) [:battle :outcome])
            b (ports/get-battle s bid)
            pid (get-in b [:jogadores winner])
            db (d/db conn)
            n (count (remove #(clojure.string/starts-with? (first %) "[\"pvp-competitive-")
                      (d/q '[:find ?key :where [?e :mission-event/key ?key]] db)))]
        (is (pos? n))
        (is (pos? (count (competitive-events conn))))
        (with-redefs-fn {(ns-resolve 'pokemon.infrastructure.datomic.retrospective 'max-rows) n}
          #(is (= 1 (get-in (retrospective/summarize db "chat" pid "2026" saturday "America/Sao_Paulo")
                            [:stats :pvp-wins]))))))))
