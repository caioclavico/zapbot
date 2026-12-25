;; CI-only seed for the real Docker staged-writer fixture. No live path.
(require '[datomic.client.api :as d]
         '[odisseu.persistence.datomic :as persistence]
         '[pokemon.domain.growth :as growth]
         '[pokemon.infrastructure.datomic.store :as store]
         '[pokemon.infrastructure.datomic.profile-store :as profile]
         '[pokemon.infrastructure.datomic.xp-reconciliation :as recon]
         'pokemon.tests.professor-a64-test
         'pokemon.tests.xp-reconciliation-cas-a6-test)

(defn- helper [name] (ns-resolve 'pokemon.tests.professor-a64-test name))

(let [client persistence/client
      ensure-db persistence/ensure-db!]
  ;; Reuse the exact historical synthetic setup, but persist into a unique
  ;; CI-owned /seed bind instead of the test helper's random temporary system.
  (with-redefs [growth/progressive-enabled? (constantly true)
                persistence/client (fn [_]
                                     (client {:system "odisseu-m90-core"
                                              :storage-dir "/seed"}))
                persistence/ensure-db! (fn [c _] (ensure-db c "core"))]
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
          transact d/transact]
      ;; Reproduce exactly the historical single-mirror omission, even when
      ;; the future Professor writer itself has been fixed.
      (with-redefs [d/transact
                    (fn [c arg]
                      (transact c (update arg :tx-data
                                         (fn [tx] (vec (remove #(and (vector? %)
                                                                      (= :db/add (first %))
                                                                      (= :pokemon/xp (nth % 2 nil))) tx))))))]
        (profile/professor-use! conn (assoc ctx :operation-id "fixture-use") 0))
      (println "SYNTHETIC_SEED_READY"))))
(shutdown-agents)
(System/exit 0)
