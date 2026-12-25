(ns odisseu.staging.application-probe-test
  (:require [clojure.test :refer [deftest is testing run-tests]]
            [datomic.client.api :as d]
            [odisseu.staging.application-probe :as p]
            [pokemon.infrastructure.datomic.schema :as schema]))
(defn- local-conn []
  (let [client (d/client {:server-type :datomic-local
                          :system (str "synthetic-app-" (java.util.UUID/randomUUID))
                          :storage-dir :mem})]
    (d/create-database client {:db-name "synthetic-fixture"})
    (d/connect client {:db-name "synthetic-fixture"})))
(deftest actual-application-ports
  (let [conn (local-conn)]
    (is (= :verified (#'p/initial! conn)))
    (let [before (d/db conn)]
      (is (= :verified (#'p/verify! conn)))
      (is (thrown? clojure.lang.ExceptionInfo (#'p/initial! conn)))
      (is (= (:t before) (:t (d/db conn)))))))
(deftest explicit-fixed-client-selection
  (let [seen (atom [])]
    (with-redefs [clojure.core/slurp (fn [p] (swap! seen conj p) (apply str (repeat 64 "a")))
                  d/client (fn [opts] (swap! seen conj opts) :client)
                  d/connect (fn [client opts] (swap! seen conj [client opts]) :conn)]
      (is (thrown? clojure.lang.ExceptionInfo (#'p/connect-app! {"APP_ENV" "production" "ODISSEU_SYNTHETIC_APP_FIXTURE" "1"})))
      (is (empty? @seen))
      (is (= :conn (#'p/connect-app! {"APP_ENV" "staging" "ODISSEU_SYNTHETIC_APP_FIXTURE" "1"})))
      (is (= "app-peer:8998" (:endpoint (nth @seen 2))))
      (is (= [:client {:db-name "odisseu-synthetic-app"}] (nth @seen 3))))))
(deftest schema-pull-identity-contract
  (doseq [absent [nil {}]]
    (is (false? (#'schema/exact-pull-present? absent :db/ident :odisseu.schema/migration-id)))
    (is (false? (#'schema/exact-pull-present? absent :odisseu.schema/migration-id "pokemon/001-trainer-saves"))))
  (is (true? (#'schema/exact-pull-present? {:db/ident :odisseu.schema/migration-id} :db/ident :odisseu.schema/migration-id)))
  (is (true? (#'schema/exact-pull-present? {:odisseu.schema/migration-id "pokemon/001-trainer-saves"} :odisseu.schema/migration-id "pokemon/001-trainer-saves")))
  (doseq [bad [false {:db/id 42} {:db/ident :wrong}]]
    (is (thrown? clojure.lang.ExceptionInfo
                 (#'schema/exact-pull-present? bad :db/ident :odisseu.schema/migration-id)))))
(deftest actual-application-ports-with-pro-empty-pull-shape
  (let [conn (local-conn)
        original d/pull]
    (with-redefs [d/pull (fn [& args] (or (apply original args) {}))]
      (is (= :verified (#'p/initial! conn)))
      (let [before (d/db conn)]
        (is (= :verified (#'p/verify! conn)))
        (is (thrown? clojure.lang.ExceptionInfo (#'p/initial! conn)))
        (is (= (:t before) (:t (d/db conn))))))))
(defn -main [& _]
  (let [r (run-tests 'odisseu.staging.application-probe-test)]
    (System/exit (if (zero? (+ (:fail r) (:error r))) 0 1))))
