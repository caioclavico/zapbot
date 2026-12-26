(ns odisseu.rehearsal.test-aggregate
  (:require [clojure.test :refer [deftest is testing run-tests]]
            [datomic.client.api :as d]))
(load-file "scripts/a6_rehearsal_export_plan.clj")
(load-file "scripts/a6_rehearsal_aggregate.clj")
(require '[odisseu.rehearsal.aggregate :as aggregate])
(load-file "scripts/a6_rehearsal_aggregate_main.clj")
(require '[a6.rehearsal-aggregate-main :as entry]
         '[pokemon.infrastructure.http.json :as json])

(defn- fresh []
  (let [client (d/client {:server-type :datomic-local
                          :system (str "a6-aggregate-synthetic-" (random-uuid))
                          :storage-dir :mem})]
    (d/create-database client {:db-name "fixture"})
    (d/connect client {:db-name "fixture"})))

(defn- seed [conn]
  (d/transact conn {:tx-data [{:db/ident :fixture/name :db/valueType :db.type/string
                              :db/cardinality :db.cardinality/one}
                             {:db/ident :fixture/ref :db/valueType :db.type/ref
                              :db/cardinality :db.cardinality/one}]})
  (let [{:keys [tempids]} (d/transact conn {:tx-data [{:db/id "a" :fixture/name "synthetic-only"}
                                                     {:db/id "b" :fixture/ref "a"}]})]
    (d/transact conn {:tx-data [[:db/add (tempids "a") :fixture/name "{:eid 987654321}"]]})
    (d/transact conn {:tx-data [[:db/retractEntity (tempids "b")]]})))

(deftest actual-local-adapter
  (let [source (fresh) bootstrap (fresh) bootstrap-db (d/db bootstrap)
        _ (seed source) db (d/db source) basis (:t db)
        a (aggregate/observe source db bootstrap bootstrap-db basis 2)
        b (aggregate/observe source db bootstrap bootstrap-db basis 5)]
    (is (= :aggregate-only (:status a)) (pr-str (select-keys a [:status :reason])))
    (is (= (:basis a) basis))
    (is (= (:bootstrap-basis a) (:t bootstrap-db)))
    (is (true? (:bootstrap-matches a)))
    (is (re-matches #"[a-f0-9]{64}" (:bootstrap-commitment a)))
    (is (= 4 (:transactions a)))
    (is (= (:commitment a) (:commitment b)))
    (is (= (:bootstrap-commitment a) (:bootstrap-commitment b)))
    (is (true? (get-in a [:indexes :history-count-matches])))
    (is (pos? (get-in a [:types :db.type/ref])))
    (is (pos? (get-in a [:opaque :structured])))
    (is (= [false false false false false]
           (mapv a [:source-identity-verified :index-equivalence-verified :opaque-semantics-verified
                    :export-authority :release-authority])))
    (is (not (.contains (pr-str a) "synthetic-only")))
    (is (not (.contains (pr-str a) "987654321")))
    (is (not (contains? a :first-tx)))
    (is (= db (d/db source)))
    (is (= bootstrap-db (d/db bootstrap)))))

(deftest refused-source-and-bootstrap
  (let [source (fresh) bootstrap (fresh) bootstrap-db (d/db bootstrap)
        _ (seed source) db (d/db source) basis (:t db)
        other (fresh) _ (seed other) other-db (d/db other)]
    (doseq [[r reason] [[(aggregate/observe source db bootstrap bootstrap-db (inc basis) 3) :immutable-db-drift]
                        [(aggregate/observe source other-db bootstrap bootstrap-db basis 3) :immutable-db-drift]
                        [(aggregate/observe source db source db basis 3) :bootstrap-shape]
                        [(aggregate/observe source db bootstrap bootstrap-db basis 1) :arguments]]]
      (is (= :refused (:status r)))
      (is (= reason (:reason r)))
      (is (= [false false] (mapv r [:export-authority :release-authority]))))
    (d/transact source {:tx-data [{:fixture/name "subsequent-synthetic-write"}]})
    (let [r (aggregate/observe source db bootstrap bootstrap-db basis 3)]
      (is (= :immutable-db-drift (:reason r))))
    ;; A non-fresh bootstrap reference with nonmatching first app history.
    (d/transact bootstrap {:tx-data [{:db/ident :private-marker/fake :db/valueType :db.type/long
                                      :db/cardinality :db.cardinality/one}]})
    (let [new-db (d/db source)
          r (aggregate/observe source new-db bootstrap (d/db bootstrap) (:t new-db) 3)]
      (is (= :bootstrap-mismatch (:reason r)))
      (is (not (.contains (pr-str r) "private-marker"))))))

(deftest exact-aggregate-wire-and-reference-only
  (let [source-dir (str (java.nio.file.Files/createTempDirectory "a6-bootstrap-synthetic-source-"
                                                               (make-array java.nio.file.attribute.FileAttribute 0)))
        source (d/client {:server-type :datomic-local :system (str "aggregate-wire-" (random-uuid)) :storage-dir source-dir})
        _ (d/create-database source {:db-name "core"})
        conn (d/connect source {:db-name "core"}) _ (seed conn) before (d/db conn)
        memory-reference (fresh)
        mixed (aggregate/observe conn before memory-reference (d/db memory-reference) (:t before) 3)
        create! d/create-database client! d/client seen (atom [])
        wire (with-redefs [d/client (fn [opts]
                                     (let [path (:storage-dir opts) dir (java.io.File. path)]
                                       (is (.startsWith path "/tmp/a6-rehearsal-reference-"))
                                       (is (not= source-dir path))
                                       (is (= path (.getCanonicalPath dir)))
                                       (is (= "rwx------" (java.nio.file.attribute.PosixFilePermissions/toString
                                                             (java.nio.file.Files/getPosixFilePermissions
                                                               (.toPath dir) (make-array java.nio.file.LinkOption 0)))))
                                       (client! opts)))
                           d/create-database (fn [client opts]
                                               (is (not= source client))
                                               (is (= {:db-name "reference"} opts))
                                               (swap! seen conj :persistent-reference)
                                               (create! client opts))]
               (entry/observe-source-client source))
        parsed (json/read-str wire)]
    (is (= :refused (:status mixed)))
    (is (= :bootstrap-mismatch (:reason mixed)))
    (is (= [:persistent-reference] @seen))
    (is (= "aggregate-only" (get parsed "status")))
    (is (= 4 (get parsed "transactions")))
    (is (= (:t before) (get parsed "basis")))
    (is (true? (get parsed "bootstrapMatches")))
    (is (false? (get parsed "sourceIdentityVerified")))
    (is (false? (get parsed "indexEquivalenceVerified")))
    (is (false? (get parsed "exportAuthority")))
    (is (false? (get parsed "releaseAuthority")))
    (is (pos? (get-in parsed ["types" "db.type/ref"])))
    (is (not (.contains wire "synthetic-only")))
    (is (not (.contains wire "987654321")))
    (is (= before (d/db conn)))
    ;; Captured local test output is aggregate only; host Python parser also
    ;; checks the exact finite schema, not trusting any status from arbitrary strings.
    (println "SYNTHETIC_HOST_WIRE" wire)))

(let [r (run-tests 'odisseu.rehearsal.test-aggregate)]
  (shutdown-agents)
  (System/exit (if (zero? (+ (:fail r) (:error r))) 0 1)))
