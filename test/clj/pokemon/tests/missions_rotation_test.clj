(ns pokemon.tests.missions-rotation-test
  (:require [clojure.test :refer [deftest is]]
            [datomic.client.api :as d]
            [pokemon.domain.mission-catalog :as c]
            [pokemon.domain.mission-progress :as p]
            [pokemon.domain.mission-rewards :as r]
            [pokemon.domain.event-missions :as e]
            [pokemon.infrastructure.datomic.mission-events :as events]
            [pokemon.tests.missions-a431-test :as foundation]
            [pokemon.tests.missions-a432-test :as progress]
            [pokemon.tests.missions-a433-test :as economy]
            [pokemon.application.mission-queries :as q]
            [pokemon.application.writer :as writer]
            [pokemon.application.bridge-tx :as tx]
            [pokemon.application.ports :as ports])
  (:import [java.time Instant LocalDate]))

(def tz "America/Sao_Paulo")
(def day "2026-12-29")
(def week "2026-12-28")
(def now (Instant/parse "2026-12-29T15:00:00Z"))
(defn apply-action [ds ws event]
  (p/apply-event ds ws 100 (merge {:day day :week week :instant now :timezone tz} event)))
(defn complete [state kind]
  (assoc state "progresso" (into {} (map (juxt :id :meta) (c/definitions kind state)))))

(deftest stable-versioned-rotation-budget
  (let [days (map #(str (.plusDays (LocalDate/parse day) %)) (range 28))
        sets (map #(c/rotated-daily % 100) days)]
    (is (> (count (distinct (map #(mapv :id %) sets))) 3))
    (doseq [[period missions] (map vector days sets)]
      (is (= 4 (count (distinct (map :id missions)))))
      (is (= missions (c/rotated-daily period 100)))
      (is (= 2 (count (remove :optional missions))))
      (is (every? #(<= (:meta %) 9) missions))
      (is (<= (reduce + (map :xp missions)) (reduce + (map :xp (c/scaled-daily 100))))))
    (let [s (c/daily-state {} day 5 now tz)]
      (is (= s (c/daily-state s day 99 now tz)))
      (is (= 2 (get s "version")))))
  (let [legacy {"dia" day "nivel" 26 "resgatadas" [] "progresso" {"selvagens" 2}}]
    (is (= legacy (c/daily-state legacy day 99 now tz)))
    (is (= 18 (:meta (first (c/definitions :daily legacy))))))
  (let [s (c/weekly-state {} week now tz)
        ready (complete s :weekly)
        result (r/weekly ready (constantly 0))]
    (is (= 220 (:coins result)))
    (is (zero? (:coins (r/weekly (:state result) (constantly 0)))))
    (let [[m1 m2] (c/definitions :weekly s)
          partial (assoc s "progresso" {(:id m1) (:meta m1)})
          first-reward (r/weekly partial (constantly 0))
          second-reward (r/weekly (assoc-in (:state first-reward) ["progresso" (:id m2)] (:meta m2)) (constantly 0))
          evolution-item (first (:trade-evolution-pool c/reward-rules))]
      (is (= 1 (get-in first-reward [:items evolution-item])))
      (is (nil? (get-in second-reward [:items evolution-item]))))))

(deftest typed-progress-and-raid-participation
  (let [ds (c/daily-state {} day 1 now tz)
        ws (assoc (c/weekly-state {} week now tz)
                  "catalog" [{:id "raids-vitoria" :meta 3} {:id "raids-entrada" :meta 3}
                             {:id "tipos" :meta 5} {:id "ovos" :meta 3}])
        a (apply-action ds ws {:type :raid-joined :source ["raid-join" "r1"]})
        b (apply-action (:daily a) (:weekly a) {:type :raid-joined :source ["raid-join" "r1"]})
        c1 (apply-action (:daily b) (:weekly b) {:type :raid-won :source ["raid-won" "r1"]})
        d1 (apply-action (:daily c1) (:weekly c1) {:type :wild-captured :values ["water" "water" "fire"]})
        f (apply-action (:daily d1) (:weekly d1) {:type :egg-hatched :source ["egg-hatched" "egg-1"]})]
    (is (= {"raids-entrada" 1 "raids-vitoria" 1 "tipos" 2 "ovos" 1}
           (get-in f [:weekly "progresso"]))))
  (let [m {:id "r" :acao "raid-participou" :meta 3}]
    (with-redefs [e/mission-defs (constantly [m])]
      (let [j (e/apply-action {} "event" {:type :raid-joined :source ["raid-join" "r1"]})
            w (e/apply-action j "event" {:type :raid-won :source ["raid-won" "r1"]})]
        (is (= 1 (get-in w ["progresso" "r"])))))))

(deftest grace-window-datomic-and-retry
  (let [{s :store :keys [conn]} (progress/fresh)
        old-day "2026-12-28"
        old {"dia" old-day "nivel" 1 "resgatadas" []
             "progresso" {"selvagens" 3 "capturas" 1}}]
    (foundation/seed! conn :save/missoes-diarias-edn old)
    (binding [events/*clock* (constantly now)]
      ;; Read does not mutate; current view includes only ready old missions.
      (let [snapshot (q/read-missions s "chat" "ash" nil {:instant now :timezone tz})]
        (is (= old-day (get-in snapshot [:daily :grace :period])))
        (is (= 1 (get-in snapshot [:daily :grace :ready]))))
      (let [r (economy/claim s :daily "grace-1" old-day)
            replay (economy/claim s :daily "grace-1" old-day)]
        (is (= ["selvagens"] (:ids r)))
        (is (:duplicate replay))
        (is (= :mission_period_conflict
               (economy/error-code #(economy/claim s :daily "grace-new" old-day)))))
      (is (= :mission_period_conflict
             (economy/error-code #(economy/claim s :daily "other" old-day (writer/freeze-writer s "chat" "misty"))))))
    (binding [events/*clock* (constantly (Instant/parse "2026-12-30T03:00:00Z"))]
      (is (= :mission_period_conflict (economy/error-code #(economy/claim s :daily "expired" old-day)))))
    (is (= (Instant/parse "2026-12-29T03:00:00Z") (c/reset-instant :daily old-day tz)))
    (is (= (Instant/parse "2026-12-29T04:00:00Z") (c/reset-instant :daily old-day "America/Campo_Grande")))))

(deftest actual-capture-progress-retry
  (binding [events/*clock* (constantly now)]
    (let [{s :store :keys [conn]} (progress/fresh)]
      (is (:capturou? (progress/caught! s "v2-capture")))
      (progress/caught! s "v2-capture")
      (let [v (q/read-missions s "chat" "ash" nil {:instant now :timezone tz})
            daily (get-in v [:daily :missions])
            m (some #(when (#{"capturas" "tipos"} (:id %)) %) daily)]
        (is (= 1 (progress/event-count conn)))
        (is (= (if (= "tipos" (:id m)) 2 1) (:progresso m)))))))

(deftest grace-overlapping-dst
  (let [z "America/New_York"
        prior (complete (c/daily-state {} "2027-03-13" 1) :daily)
        second (complete (c/daily-state prior "2027-03-14" 1 (Instant/parse "2027-03-14T05:00:00Z") z) :daily)
        now (Instant/parse "2027-03-15T04:30:00Z")
        current (c/daily-state second "2027-03-15" 1 now z)]
    (is (= ["2027-03-13" "2027-03-14"]
           (mapv #(get % "dia") (c/grace-states :daily current "2027-03-15" now z))))
    (is (= ["2027-03-14"]
           (mapv #(get % "dia") (c/grace-states :daily current "2027-03-15" (Instant/parse "2027-03-15T05:00:00Z") z))))))

(deftest grace-concurrent-once-and-restart
  (binding [events/*clock* (constantly now)]
    (let [{s :store :keys [conn client]} (progress/fresh)
          old {"dia" "2026-12-28" "nivel" 1 "resgatadas" [] "progresso" {"selvagens" 3}}
          gate (promise)]
      (foundation/seed! conn :save/missoes-diarias-edn old)
      (let [fs (mapv (fn [i] (future @gate (try (economy/claim s :daily (str "gc-" i) "2026-12-28")
                                               (catch Exception _ nil)))) (range 2))]
        (deliver gate true)
        (is (= 1 (count (remove nil? (map deref fs)))))
        (is (= 2 (:xp-missoes (ports/get-save s "chat" "ash" "a"))))
        (is (= :mission_period_conflict
               (economy/error-code #(economy/claim s :daily "gc-final" "2026-12-28"))))))))

(deftest real-hatch-event-once
  (let [{s :store :keys [conn]} (progress/fresh)
        egg-day (first (filter #(some (fn [m] (= "ovos" (:id m))) (c/rotated-daily % 1))
                               (map #(str (.plusDays (LocalDate/parse day) %)) (range 4))))
        at (Instant/parse (str egg-day "T15:00:00Z"))
        t0 (.toEpochMilli at)
        f (fn [op] {:chat-id "chat" :player-id "ash" :save-id "a"
                    :fence-generation (:fence-generation (writer/freeze-writer s "chat" "ash"))
                    :operation-id op :egg-id "mission-v2-egg"})]
    (binding [events/*clock* (constantly at)]
      (tx/grant-egg! s (merge (f "egg-grant") {:category :comum :species "Pichu" :agora-ms t0}))
      (tx/incubate-egg! s (merge (f "egg-incubate") {:agora-ms t0}))
      (d/transact conn {:tx-data [[:db/add [:egg/id "mission-v2-egg"] :egg/points 100]]})
      (let [req (merge (f "egg-hatch") {:hatch-id "hatch-mission" :agora-ms (+ t0 (* 3 60 60 1000))})]
        (is (not (:duplicate (tx/hatch-egg! s req))))
        (is (:duplicate (tx/hatch-egg! s req)))
        (is (:duplicate (tx/hatch-egg! s (assoc req :operation-id "egg-retry-new"))))
        (is (= 1 (progress/event-count conn)))
        (is (= 1 (:progresso (some #(when (= "ovos" (:id %)) %) (get-in (q/read-missions s "chat" "ash" nil {:instant at :timezone tz}) [:daily :missions])))))))))
