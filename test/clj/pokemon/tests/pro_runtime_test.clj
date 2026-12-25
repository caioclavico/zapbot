(ns pokemon.tests.pro-runtime-test
  (:require [clojure.test :refer [deftest is testing run-tests]]
            [clojure.java.io :as io] [datomic.client.api :as d]
            [odisseu.bridge.pro-runtime :as runtime]
            [odisseu.platform.infrastructure.datomic.store :as platform]
            [pokemon.application.trainer :as trainer]
            [pokemon.infrastructure.datomic.store :as pokemon]
            [pokemon.infrastructure.http.bridge :as bridge]
            [pokemon.infrastructure.http.maintenance-gate :as gate])
  (:import [java.nio.file Files] [java.util UUID]
           [java.net URI] [java.net.http HttpClient HttpRequest HttpRequest$BodyPublishers HttpResponse$BodyHandlers]))
(defn uuid [] (str (UUID/randomUUID)))
(defn secret [x] (apply str (repeat 64 x)))
(defn tmp [] (.getCanonicalPath (.toFile (Files/createTempDirectory "pro-runtime-" (make-array java.nio.file.attribute.FileAttribute 0)))))
(defn config [dir]
  {:scope :synthetic :endpoint "bridge-peer:8998" :pokemon-db "odisseu-synthetic-http-pokemon"
   :platform-db "odisseu-synthetic-http-platform"
   :pokemon-db-id (str "odisseu-synthetic-http-pokemon-" (uuid))
   :platform-db-id (str "odisseu-synthetic-http-platform-" (uuid))
   :instance-id (uuid) :access-key (secret "a") :peer-secret (secret "b")
   :token (secret "c") :maintenance-token (secret "d") :maintenance-dir dir})
(defn proof [c]
  (merge (select-keys c [:scope :endpoint :pokemon-db-id :platform-db-id :instance-id])
         {:kind :independently-fenced-and-reconciled-v2 :lease-id (uuid) :generation 2
          :pokemon-db-basis 1000 :platform-db-basis 1000
          :valid-until-ns (+ (System/nanoTime) 20000000000)}))
(defn authority [state]
  (reify runtime/PhysicalLeasePort (observation [_] @state)))
(defn frozen! [dir]
  (let [g (gate/create dir)] (gate/enter! g 1000) (gate/freeze! g)))
(defn call [http method path header secret body]
  (let [b (-> (HttpRequest/newBuilder (URI/create (str (:base-url http) path)))
              (.header header secret)
              (.header "Content-Type" "application/json")
              (.method method (if body (HttpRequest$BodyPublishers/ofString body) (HttpRequest$BodyPublishers/noBody))))]
    (.statusCode (.send (HttpClient/newHttpClient) (.build b) (HttpResponse$BodyHandlers/ofString)))))
(defn dbs []
  (let [client (d/client {:server-type :datomic-local :system (uuid) :storage-dir :mem})]
    (d/create-database client {:db-name "pokemon"})
    (d/create-database client {:db-name "platform"})
    [(d/connect client {:db-name "pokemon"}) (d/connect client {:db-name "platform"})]))
(deftest lease-guard-latches-and-local-default-remains
  (let [a (atom true) g (gate/create (tmp) #(deref a))]
    (is (gate/acquire-write! g)) (gate/release-write! g)
    (reset! a false)
    (is (false? (:physical-admission-valid? (gate/status g))))
    (is (true? (:physical-admission-revoked? (gate/status g))))
    (is (not (gate/acquire-read! g)))
    (is (not (gate/acquire-write! g)))
    (reset! a true)
    (is (not (gate/acquire-write! g)))
    (gate/enter! g 1000) (gate/freeze! g)
    (is (thrown? Exception (gate/resume! g))))
  (let [g (gate/create (tmp) #(throw (ex-info "unavailable" {})))]
    (is (not (gate/acquire-write! g))))
  (let [g (gate/create (tmp))]
    (is (gate/acquire-write! g)) (gate/release-write! g)
    (gate/enter! g 1000) (gate/freeze! g)
    (is (= :open (:phase (gate/resume! g)))))
  (let [state (atom true) g (gate/create (tmp) #(deref state))]
    (gate/enter! g 1000) (gate/freeze! g)
    (is (thrown? Exception (gate/resume! g #(reset! state false))))
    (is (= :frozen (:phase (gate/status g))))))
(deftest rejects-foreign-endpoint-stale-lease-and-open-marker-before-connect
  (let [c (config (tmp)) p (atom (proof c)) calls (atom 0)
        stop (fn [& _] (swap! calls inc) (throw (ex-info "unexpected-connect" {})))]
    (with-redefs-fn {#'runtime/connect-pro! stop}
      #(do
        (is (thrown? Exception (runtime/start! (assoc c :endpoint "foreign:8998") (authority p))))
        (is (thrown? Exception (runtime/start! c nil)))
        (is (thrown? Exception (runtime/start! c (authority p))))
        (frozen! (:maintenance-dir c))
        (swap! p assoc :valid-until-ns (dec (System/nanoTime)))
        (is (thrown? Exception (runtime/start! c (authority p))))
        (swap! p assoc :valid-until-ns (+ (System/nanoTime) 60000000000))
        (is (thrown? Exception (runtime/start! c (authority p))))
        (is (zero? @calls))))))
(deftest actual-bridge-store-synthetic-and-revocation
  (let [[pconn qconn] (dbs) c (config (tmp)) evidence (atom (proof c))]
    ;; Creation/bootstrap is only in the synthetic test; runtime itself must be
    ;; read-only before admission and refuse crossed or unprovisioned databases.
    (frozen! (:maintenance-dir c))
    (let [before [(:t (d/db pconn)) (:t (d/db qconn))]]
      (swap! evidence assoc :pokemon-db-basis (first before) :platform-db-basis (second before))
      (with-redefs-fn {#'runtime/connect-pro! (fn [& _] [pconn qconn])
                       #'runtime/validate-db-identity! (fn [& _] nil)}
        #(is (thrown? Exception (runtime/start! c (authority evidence)))))
      (is (= before [(:t (d/db pconn)) (:t (d/db qconn))])))
    (trainer/bootstrap! (pokemon/make-store pconn))
    (platform/make-store qconn)
    (let [before [(:t (d/db pconn)) (:t (d/db qconn))]
          observed (fn [conn _ _ expected-id]
                     (when-not (= expected-id (if (identical? conn pconn) (:pokemon-db-id c) (:platform-db-id c)))
                       (throw (ex-info "synthetic swapped DB" {}))))]
      (swap! evidence assoc :pokemon-db-basis (first before) :platform-db-basis (second before))
      (with-redefs-fn {#'runtime/connect-pro! (fn [& _] [qconn pconn]) #'runtime/validate-db-identity! observed}
        #(is (thrown? Exception (runtime/start! c (authority evidence)))))
      (is (= before [(:t (d/db pconn)) (:t (d/db qconn))]))
      (with-redefs-fn {#'runtime/connect-pro! (fn [& _] [pconn qconn]) #'runtime/validate-db-identity! observed}
        #(let [http (runtime/start! c (authority evidence))
               post (fn [key] (call http "POST" "/v1/trainer/ensure" "Authorization" (str "Bearer " key)
                                    "{\"chatId\":\"proof-chat\",\"playerId\":\"proof-player\"}"))
               resume (fn [] (call http "POST" "/ops/maintenance/resume" "X-A6-Maintenance-Token" (:maintenance-token c) nil))]
           (try
             (is (= before [(:t (d/db pconn)) (:t (d/db qconn))]))
             (is (= :frozen (:phase (gate/status (:maintenance-gate http)))))
             ;; The legacy feature check simulates enabled flags but must not
             ;; even be reached by the guarded runtime maintenance routes.
             (with-redefs-fn {#'bridge/legacy-xp-reconciliation-enabled? (fn [] (throw (ex-info "legacy bypass" {})))}
               (fn [] (doseq [[method path] [["GET" "a6-v3-xp-preview"] ["GET" "a6-v3-xp-audit"]
                                       ["GET" "a6-v3-xp-post-audit"] ["POST" "a6-v3-xp-reconcile"]
                                       ["GET" "a6-gym-state-audit"]]]
                  (is (= 404 (call http method (str "/ops/maintenance/" path)
                                   "X-A6-Maintenance-Token" (:maintenance-token c) nil))))))
             (is (= 401 (post "bad")))
             (is (= 503 (post (:token c))))
             (is (= 200 (resume)))
             (is (= 200 (post (:token c))))
             (let [after [(:t (d/db pconn)) (:t (d/db qconn))]]
               (reset! evidence nil)
               (is (= 503 (post (:token c))))
               (is (= 503 (call http "GET" "/v1/events/pending?limit=10" "Authorization" (str "Bearer " (:token c)) nil)))
               (is (= 503 (call http "POST" "/v1/events/synthetic-event/ack" "Authorization" (str "Bearer " (:token c)) "{}")))
               (is (= 503 (call http "GET" "/v1/trainer?chatId=proof-chat&playerId=proof-player" "Authorization" (str "Bearer " (:token c)) nil)))
               ;; Restored observation cannot reopen this JVM after revocation.
               (reset! evidence (proof c))
               (is (= 503 (post (:token c))))
               (is (= after [(:t (d/db pconn)) (:t (d/db qconn))])))
             (is (= {:phase :frozen :read-write-drained true :bridge-stop-requested true :lease-released false}
                    (runtime/quiesce-and-stop! http 1000)))
             (finally (bridge/stop! http))))))))
(deftest exact-full-opaque-pro-identity-and-native-basis
  (let [c (config (tmp))
        n1 (:pokemon-db c) n2 (:platform-db c)
        i1 (str n1 "-same-suffix") i2 (str n2 "-same-suffix")
        a {:db-name n1 :database-id i1 :t 900}
        b {:db-name n1 :database-id i1 :t 1000}]
    (is (nil? (#'runtime/validate-db-identity! a b n1 i1)))
    (is (thrown? Exception (#'runtime/validate-db-identity! a (assoc b :database-id i2) n1 i1)))
    (is (thrown? Exception (#'runtime/validate-db-identity! a (assoc b :db-name n2) n1 i1)))
    (is (thrown? Exception (#'runtime/validate-db-identity! a b n1 (str n1 "-different"))))
    (is (thrown? Exception (#'runtime/pin-config! (assoc c :pokemon-db-id i2))))
    (is (thrown? Exception (#'runtime/pin-config! (assoc c :pokemon-db-id (uuid)))))
    (is (nil? (#'runtime/validate-db-identity! {:db-name n2 :database-id i2 :t 100}
                                             {:db-name n2 :database-id i2 :t 1000} n2 i2)))
    ;; Stub only schema reads; db basis and actual opaque metadata are real-shaped.
    (let [conn2 {:db-name n2 :database-id i2 :t 900}
          cfg (assoc c :pokemon-db-id i1 :platform-db-id i2)
          dbs {a b, conn2 {:db-name n2 :database-id i2 :t 1000}}
          w {:pokemon-db-basis 1000 :platform-db-basis 1000}]
      (with-redefs [d/db (fn [conn] (get dbs conn))]
        ;; Stale native basis must fail BEFORE schema reads.
        (is (thrown-with-msg? Exception #"pro_database_basis_mismatch"
              (#'runtime/inspect-dbs! cfg (assoc w :pokemon-db-basis 999) a conn2)))))))
(deftest witness-native-basis-renewal-and-regression
  (let [c (config (tmp)) p (atom (proof c)) a (authority p) g (#'runtime/guard-for c a (#'runtime/lease-pin! c a))]
    (is (true? (g)))
    (swap! p update :pokemon-db-basis inc)
    (is (true? (g)))
    (is (= 1001 (:pokemon-db-basis (g :observation))))
    (swap! p update :pokemon-db-basis dec)
    (is (false? (g)))
    (swap! p update :pokemon-db-basis inc)
    (is (false? (g))))
  (let [c (config (tmp)) state (atom (proof c)) a (authority state)
        pin (#'runtime/lease-pin! c a)]
    ;; A stale proof cannot replace even the initial observation before the
    ;; first admission check.
    (swap! state update :pokemon-db-basis dec)
    (is (false? ((#'runtime/guard-for c a pin))))))
(deftest guard-pin-revocation-is-permanent-across-direct-inspection
  (let [c (config (tmp)) p (proof c) state (atom p)
        a (authority state) guard (#'runtime/guard-for c a (#'runtime/lease-pin! c a))]
    (is (true? (guard)))
    (reset! state nil)
    (is (false? (guard)))
    (reset! state p)
    (is (false? (guard)))))
(deftest stop-timeout-latches-all-admission-without-release
  (let [g (gate/create (tmp) (constantly true))]
    (is (gate/acquire-write! g))
    (is (thrown? Exception (runtime/quiesce-and-stop! {:maintenance-gate g} 5)))
    (is (= :draining (:phase (gate/status g))))
    (is (not (gate/acquire-read! g)))
    (is (not (gate/acquire-write! g)))
    (is (= 1 (:active-writes (gate/status g))))
    (gate/release-write! g)
    (gate/enter! g 1000) (gate/freeze! g)
    (is (thrown? Exception (gate/resume! g)))
    (is (thrown? Exception (gate/thaw! g)))
    (is (= :frozen (:phase (gate/status g))))))
(deftest shutdown-revocation-wins-concurrent-resume
  (let [g (gate/create (tmp) (constantly true))
        entered (promise) release (promise) stopped (atom false)]
    (gate/enter! g 1000) (gate/freeze! g)
    (let [resume (future (try (gate/resume! g #(do (deliver entered true) @release))
                              :unexpected-open (catch Exception _ :refused)))]
      (is (= true (deref entered 1000 :timeout)))
      (let [stop (future (runtime/quiesce-and-stop!
                          {:maintenance-gate g :stop! #(reset! stopped true)} 2000))]
        (loop [n 100]
          (when (and (pos? n) (not @(:admission-revoked g))) (Thread/sleep 5) (recur (dec n))))
        (is (true? @(:admission-revoked g)))
        (deliver release true)
        (is (= :refused (deref resume 1000 :timeout)))
        (is (= true (:read-write-drained (deref stop 2000 {}))))
        (is @stopped)
        (is (= :frozen (:phase (gate/status g))))
        (is (not (gate/acquire-write! g)))))))
(deftest elapsed-status-or-stop-never-reports-deadline-success
  (let [g (gate/create (tmp) (constantly true))
        calls (atom 0) stopped (atom false) genuine gate/status]
    (gate/enter! g 1000) (gate/freeze! g)
    (with-redefs [gate/status (fn [x]
                                (when (= 2 (swap! calls inc)) (Thread/sleep 100))
                                (genuine x))]
      (is (thrown? Exception (runtime/quiesce-and-stop!
                             {:maintenance-gate g :stop! #(reset! stopped true)} 50))))
    (is (false? @stopped))
    (is (not (gate/acquire-read! g))))
  (let [g (gate/create (tmp) (constantly true))]
    (gate/enter! g 1000) (gate/freeze! g)
    (is (thrown? Exception (runtime/quiesce-and-stop!
                           {:maintenance-gate g :stop! #(Thread/sleep 100)} 50)))
    (is (not (gate/acquire-write! g)))))
(deftest final-resume-witness-must-equal-just-inspected-bases
  (let [[pconn qconn] (dbs)
        c (config (tmp))
        calls (atom 0) armed? (atom false)]
    (frozen! (:maintenance-dir c))
    (trainer/bootstrap! (pokemon/make-store pconn))
    (platform/make-store qconn)
    (let [before [(:t (d/db pconn)) (:t (d/db qconn))]
          evidence (atom (assoc (proof c)
                                :pokemon-db-basis (first before)
                                :platform-db-basis (second before)))
          ;; Frozen HTTP resume observations: initial guard, inspected witness,
          ;; after-inspection witness, FINAL admission. Advance only at final.
          auth (reify runtime/PhysicalLeasePort
                 (observation [_]
                   (when (and @armed? (= 4 (swap! calls inc)))
                     (swap! evidence update :pokemon-db-basis inc))
                   @evidence))]
      (with-redefs-fn
        {#'runtime/connect-pro! (fn [& _] [pconn qconn])
         #'runtime/validate-db-identity! (fn [& _] nil)}
        #(let [http (runtime/start! c auth)
               mg (:maintenance-gate http)
               resume (fn [] (call http "POST" "/ops/maintenance/resume"
                                   "X-A6-Maintenance-Token" (:maintenance-token c) nil))]
           (try
             (reset! armed? true)
             (is (>= (resume) 400))
             (reset! armed? false)
             (is (= 4 @calls))
             (is (= :frozen (:phase (gate/status mg))))
             (is (not (gate/acquire-write! mg)))
             (is (= before [(:t (d/db pconn)) (:t (d/db qconn))]))
             ;; Independent native observer can now attest a freshly inspected
             ;; new basis (synthetic transaction is solely on disposable Local).
             (d/transact pconn {:tx-data [{:db/ident :synthetic.resume-proof/advance}]})
             (let [updated (:t (d/db pconn))]
               (is (> updated (first before)))
               (swap! evidence assoc :pokemon-db-basis updated)
               (is (= 200 (resume)))
               (is (= :open (:phase (gate/status mg))))
               (is (gate/acquire-write! mg))
               (gate/release-write! mg)
               (is (= [updated (second before)] [(:t (d/db pconn)) (:t (d/db qconn))])))
             (finally (bridge/stop! http))))))))
(deftest sealed-final-resume-still-loses-to-concurrent-revocation
  (let [entered (promise) release (promise)
        g (gate/create (tmp) (constantly true)
                       (fn [seal]
                         (deliver entered true)
                         @release
                         (= seal [1000 1000])))]
    (gate/enter! g 1000) (gate/freeze! g)
    (let [resume (future (try (gate/resume! g (constantly [1000 1000]))
                              :unexpected-open (catch Exception _ :refused)))]
      (is (= true (deref entered 1000 :timeout)))
      (let [revoke (future (gate/revoke-admission! g))]
        (loop [n 100]
          (when (and (pos? n) (not @(:admission-revoked g)))
            (Thread/sleep 5) (recur (dec n))))
        (is (true? @(:admission-revoked g)))
        (deliver release true)
        (is (= :refused (deref resume 1000 :timeout)))
        (is (= true (deref revoke 1000 :timeout)))
        (is (= :frozen (:phase (gate/status g))))
        (is (not (gate/acquire-read! g)))
        (is (not (gate/acquire-write! g)))))))
(defn -main [& _]
  (let [r (run-tests 'pokemon.tests.pro-runtime-test)]
    (shutdown-agents)
    (System/exit (if (zero? (+ (:fail r) (:error r))) 0 1))))
