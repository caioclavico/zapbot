;; SYNTHETIC ONLY: exercises the historical omitted mirror against disposable Datomic.
(ns a6.test-repair-professor-xp-apply
  (:require [clojure.test :refer [deftest is run-tests]]
            [datomic.client.api :as d]
            [pokemon.domain.growth :as growth]
            [pokemon.application.ports :as ports]
            [pokemon.infrastructure.datomic.store :as store]
            [pokemon.infrastructure.datomic.profile-store :as profile]
            [pokemon.infrastructure.datomic.xp-reconciliation :as recon]
            [pokemon.tests.professor-a64-test]
            [pokemon.tests.xp-reconciliation-cas-a6-test]))

(load-file "scripts/a6_repair_xp_reconciliation.clj")
(load-file "scripts/a6_repair_professor_xp_history.clj")
(load-file "scripts/a6_repair_professor_xp_apply.clj")
(require '[a6.repair-professor-xp-apply :as apply-repair]
         '[pokemon.infrastructure.datomic.professor-xp-history :as inspect])

(defn- helper [name] (ns-resolve 'pokemon.tests.professor-a64-test name))
(defn- seed []
  (with-redefs [growth/progressive-enabled? (constantly true)]
    (let [conn ((ns-resolve 'pokemon.tests.xp-reconciliation-cas-a6-test 'seeded))
          historical-id (var-get (ns-resolve 'pokemon.tests.xp-reconciliation-cas-a6-test 'id))
          preview (recon/preview conn historical-id historical-id)
          _ (recon/reconcile! conn historical-id historical-id (:snapshot-sha256 preview))
          s (store/make-store conn)
          ctx0 ((helper 'boot!) s "fixture-chat" "fixture-user")
          pidgey (var-get (helper 'pidgey))
          ctx1 ((helper 'add!) s ctx0 pidgey)
          ctx ((helper 'add!) s ctx1 (assoc pidgey :id-pokemon "fixture-target"))
          sent (profile/professor-send! conn (assoc ctx :operation-id "fixture-send") 0 1000)
          _ (profile/professor-confirm! conn (assoc ctx :operation-id "fixture-confirm") (:token sent) 1001)
          ;; Reproduce exactly the historical omission even when the normal
          ;; runtime writer later gains its mirror fix. Only this disposable
          ;; fixture drops that single datom, during actual Professor use.
          transact d/transact
          _ (with-redefs [d/transact
                          (fn [c arg]
                            (transact c (update arg :tx-data
                                               (fn [tx] (vec (remove #(and (vector? %) (= :db/add (first %))
                                                                            (= :pokemon/xp (nth % 2 nil))) tx))))))]
              (profile/professor-use! conn (assoc ctx :operation-id "fixture-use") 0))]
      {:conn conn :historical-id historical-id :store s :ctx ctx})))
(defn- pre [conn] (dissoc (apply-repair/derive (d/db conn)) :status))
(def mode "APPLY_EXACT_PROFESSOR_MIRROR_V1")

(deftest exact-origin-and-apply-after-unrelated-gameplay
  (let [{:keys [conn historical-id store ctx]} (seed)
        old-db (d/db conn)
        orig (apply-repair/derive old-db)
        _ (is (= "MIRROR_ONLY_CANDIDATE" (:status orig)))
        _ (is (= (:planSha256 orig) (:planSha256 (inspect/inspect-db old-db historical-id historical-id))))
        _ (d/transact conn {:tx-data [[:db/add [:pokemon/id-pokemon historical-id] :pokemon/nickname "unrelated-gameplay"]]})
        _ (ports/register-trainer-victory! store (assoc ctx :operation-id "fixture-other-gameplay"))
        fresh (apply-repair/derive (d/db conn))
        expected (dissoc fresh :status)]
    (is (= "MIRROR_ONLY_CANDIDATE" (:status fresh)))
    (is (= (:originSha256 orig) (:originSha256 fresh)))
    (is (not= (:planSha256 orig) (:planSha256 fresh)))
    (is (not= (:currentDatomsSha256 orig) (:currentDatomsSha256 fresh)))
    (is (not= (:historyDatomsSha256 orig) (:historyDatomsSha256 fresh)))
    (is (thrown? Exception (apply-repair/apply-exact! conn mode (dissoc orig :status))))
    (is (thrown? Exception (apply-repair/apply-exact! conn "wrong-mode" expected)))
    (is (thrown? Exception (apply-repair/apply-exact! conn mode (assoc expected :originSha256 (apply str (repeat 64 "0"))))))
    (is (= fresh (apply-repair/derive (d/db conn))))
    (is (= (assoc expected :status "NO_WRITE_VERIFIED") (apply-repair/verify-after (d/db conn) expected)))
    (is (= {:status "UNPROVEN"} (apply-repair/verify-after (d/db conn) (dissoc orig :status))))
    (let [result (apply-repair/apply-exact! conn mode expected)]
      (is (= "APPLIED_VERIFIED" (:status result)))
      (is (= result (apply-repair/verify-after (d/db conn) expected)))
      (is (= "PASS" (:status (recon/audit-post-v3 conn historical-id historical-id))))
      (is (= {:status "UNPROVEN"} (apply-repair/derive (d/db conn))))
      (is (thrown? Exception (apply-repair/apply-exact! conn mode expected)))
      (is (= result (apply-repair/verify-after (d/db conn) expected)))
      (d/transact conn {:tx-data [[:db/add [:pokemon/id-pokemon historical-id] :pokemon/nickname "later-write"]]})
      (is (= {:status "UNPROVEN"} (apply-repair/verify-after (d/db conn) expected))))))

(deftest different-writer-or-second-defect-denied
  (let [{:keys [conn historical-id]} (seed)
        expected (pre conn)]
    (d/transact conn {:tx-data [[:db/add [:pokemon/id-pokemon historical-id] :pokemon/xp 0]
                                [:db/add [:pokemon/id-pokemon historical-id] :pokemon/xp-progress-version "progressive-xp-v3"]]})
    (is (= {:status "UNPROVEN"} (apply-repair/derive (d/db conn))))
    (is (thrown? Exception (apply-repair/apply-exact! conn mode expected)))))

(deftest ambiguous-command-outcome-is-never-retried
  (let [{:keys [conn]} (seed)
        expected (pre conn)
        transact d/transact]
    ;; Transport failure before committing: only read-only NO_WRITE proof.
    (with-redefs [d/transact (fn [& _] (throw (ex-info "synthetic before commit" {})))]
      (is (thrown? Exception (apply-repair/apply-exact! conn mode expected))))
    (is (= (assoc expected :status "NO_WRITE_VERIFIED") (apply-repair/verify-after (d/db conn) expected)))
    ;; Simulate a lost/malformed transaction report AFTER actual synthetic
    ;; commit. No second transaction: reconstruct exact history proof instead.
    (with-redefs [d/transact (fn [c args] (assoc (transact c args) :tx-data []))]
      (is (thrown? Exception (apply-repair/apply-exact! conn mode expected))))
    (let [result (apply-repair/verify-after (d/db conn) expected)]
      (is (= "APPLIED_VERIFIED" (:status result)))
      (is (= result (apply-repair/verify-after (d/db conn) expected)))
      (is (thrown? Exception (apply-repair/apply-exact! conn mode expected))))))

(deftest exact-cli-schema-refuses-invalid-before-connection
  (let [parse (ns-resolve 'a6.repair-professor-xp-apply 'cli-args)
        h (apply str (repeat 64 "a"))
        good ["apply" h h h h "123"]]
    (is (= :derive (:mode (parse ["derive"]))))
    (is (= :apply (:mode (parse good))))
    (is (= 123 (get-in (parse good) [:expected :preBasisTx])))
    (is (= :verify-after (:mode (parse (assoc good 0 "verify-after")))))
    (doseq [args [["derive" "extra"] ["apply"] ["verify-after"] ["wrong"]
                  (assoc good 1 "bad") (assoc good 5 "0") (assoc good 5 "0123")
                  (assoc good 5 "9007199254740992") (conj good "extra")]]
      (is (thrown? Exception (parse args))))))

(deftest derive-cli-static-stage-faults
  (let [{:keys [conn]} (seed)
        ns-name 'a6.repair-professor-xp-apply
        cli (ns-resolve ns-name 'derive-cli)
        open (ns-resolve ns-name 'open-fixed-connection)
        hist (ns-resolve 'pokemon.infrastructure.datomic.professor-xp-history 'inspect-private)
        origin (ns-resolve ns-name 'origin)
        finish (ns-resolve ns-name 'finish-stream)
        datoms d/datoms
        expected (apply-repair/derive (d/db conn))
        bad (fn [& _] (throw (ex-info "DO-NOT-EXPOSE" {:private "DO-NOT-EXPOSE"})))]
    (is (= {:status "UNPROVEN" :stage "cli"} (cli ["derive" "extra"])))
    (is (= {:status "UNPROVEN" :stage "connection"}
           (with-redefs-fn {open bad} #(cli ["derive"]))))
    (is (= {:status "UNPROVEN" :stage "db-value"}
           (with-redefs-fn {open (constantly conn) #'d/db bad} #(cli ["derive"]))))
    (with-redefs-fn
      {open (constantly conn)}
      (fn []
        (is (= expected (cli ["derive"])))
        (is (= {:status "UNPROVEN" :stage "historical-plan"}
               (with-redefs-fn {hist bad} #(cli ["derive"]))))
        (is (= {:status "UNPROVEN" :stage "resource-failure"}
               (with-redefs-fn {hist (fn [& _] (throw (OutOfMemoryError. "DO-NOT-EXPOSE")))}
                 #(cli ["derive"]))))
        (is (= {:status "UNPROVEN" :stage "origin"}
               (with-redefs-fn {origin bad} #(cli ["derive"]))))
        (is (= {:status "UNPROVEN" :stage "current-hash"}
               (with-redefs-fn {finish bad} #(cli ["derive"]))))
        (let [calls (atom 0) actual @finish]
          (is (= {:status "UNPROVEN" :stage "history-hash"}
                 (with-redefs-fn {finish (fn [& args] (if (= 3 (swap! calls inc)) (bad) (apply actual args)))}
                   #(cli ["derive"])))))
        ;; Replace only the historical inspector result, so the explicit
        ;; full EAVT current/history scan boundaries are exercised.
        (let [proof (hist (d/db conn) "abb8955f-7ebe-4084-a634-fd74cfa9bf62" "abb8955f-7ebe-4084-a634-fd74cfa9bf62")]
          (is (= {:status "UNPROVEN" :stage "row-metadata"}
                 (with-redefs-fn {hist (constantly proof) #'d/pull bad} #(cli ["derive"]))))
          (is (= {:status "UNPROVEN" :stage "plan-shape"}
                 (with-redefs-fn {hist (constantly (assoc proof :plan []))} #(cli ["derive"]))))
          (is (= {:status "UNPROVEN" :stage "current-scan"}
                 (with-redefs-fn {hist (constantly proof) #'d/datoms bad} #(cli ["derive"]))))
          (let [calls (atom 0)]
            (is (= {:status "UNPROVEN" :stage "history-scan"}
                   (with-redefs-fn {hist (constantly proof)
                                    #'d/datoms (fn [& args] (if (= 2 (swap! calls inc)) (bad) (apply datoms args)))}
                     #(cli ["derive"]))))))))))

(deftest stream-fails-closed-on-duplicate-reorder-shape
  (let [scan (ns-resolve 'a6.repair-professor-xp-apply 'scan-datoms)
        two [[1 1 "a" 3 true] [2 1 "b" 3 true]]
        run (fn [rows kind]
              (with-redefs [d/datoms (constantly rows) d/history identity]
                (scan :synthetic kind 1 nil 0)))]
    (is (= (run two :current) (run two :current)))
    (is (not= (:sha (run two :current)) (:sha (run two :history))))
    (is (not= (:sha (run two :current)) (:sha (run (assoc-in two [1 2] "changed") :current))))
    (is (thrown? Exception (run (conj two (last two)) :current)))
    (is (thrown? Exception (run (conj two (last two)) :history)))
    (is (thrown? Exception (run [(first two) (assoc (first two) 4 false) (first two)] :history)))
    (is (thrown? Exception (run (assoc-in two [1 2] (str (char 0xD800))) :history)))
    (is (thrown? Exception (run (vec (reverse two)) :history)))
    (is (thrown? Exception (run (assoc-in two [1 4] false) :current)))
    (is (thrown? Exception (run (assoc-in two [1 4] nil) :history)))
    (is (thrown? Exception (run (assoc-in two [1 2] {:not "scalar"}) :history)))
    (is (thrown? Exception (run (assoc two 1 [2 1 "missing-added" 3]) :history)))
    (is (= 2 (:count (run (assoc-in two [1 4] false) :history))))))

(let [r (run-tests 'a6.test-repair-professor-xp-apply)]
  (System/exit (if (zero? (+ (:fail r) (:error r))) 0 1)))
