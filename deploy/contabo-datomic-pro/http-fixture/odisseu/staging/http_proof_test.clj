(ns odisseu.staging.http-proof-test
  (:require [clojure.test :refer [deftest is run-tests testing]]
            [clojure.java.io :as io]
            [datomic.client.api :as d]
            [odisseu.staging.http-proof :as p]
            [odisseu.persistence.datomic :as persistence]
            [pokemon.infrastructure.http.maintenance-gate :as gate])
  (:import [java.nio.file Files]))
(defn- fresh []
  (let [c (d/client {:server-type :datomic-local :system (str "http-fixture-" (java.util.UUID/randomUUID)) :storage-dir :mem})]
    (d/create-database c {:db-name "pokemon"})
    (d/create-database c {:db-name "platform"})
    [c (d/connect c {:db-name "pokemon"}) (d/connect c {:db-name "platform"})]))
(defn- tmp-dir [] (.getCanonicalFile (.toFile (Files/createTempDirectory "pro-http-proof-" (make-array java.nio.file.attribute.FileAttribute 0)))))
(deftest actual-bridge-node-synthetic-restart
  (let [[c pconn platconn] (fresh) dir (tmp-dir)
        token (io/file dir "token") maint (io/file dir "maintenance")]
    (spit token (apply str (repeat 64 "a"))) (spit maint (apply str (repeat 64 "b")))
    (is (= :verified (#'p/run-mode! "initial" pconn platconn dir token maint)))
    (is (= :initial-complete (:phase (#'p/read-marker dir))))
    (is (= :frozen (:phase (gate/status (gate/create (str dir))))))
    (let [p2 (d/connect c {:db-name "pokemon"}) pl2 (d/connect c {:db-name "platform"})
          before [(:t (d/db p2)) (:t (d/db pl2))]]
      (is (= :verified (#'p/run-mode! "verify" p2 pl2 dir token maint)))
      (is (= :verified (:phase (#'p/read-marker dir))))
      (is (= before [(:t (d/db p2)) (:t (d/db pl2))]))
      (is (thrown? Exception (#'p/run-mode! "initial" p2 pl2 dir token maint)))
      (is (thrown? Exception (#'p/run-mode! "verify" p2 pl2 dir token maint))))))
(deftest binding-and-exclusive-fail-closed
  (let [[_ pconn platconn] (fresh) dir (tmp-dir)]
    (is (thrown? Exception (#'p/connect-dbs! {"APP_ENV" "production" "ODISSEU_PRO_HTTP_FIXTURE" "1"})))
    (is (= :locked (#'p/exclusive! dir #(do (is (thrown? Exception (#'p/exclusive! dir (constantly :bad)))) :locked))))
    ;; Do not create schema on a claimed/unknown fixture or on crossed databases.
    (spit (io/file dir "bridge-fixture.edn") "{:version 1 :phase :running}")
    (is (thrown? Exception (#'p/run-mode! "verify" pconn platconn dir "unused" "unused")))
    (is (= 6 (:t (d/db pconn))))))
(deftest malformed-credentials-and-markers-before-write
  (let [[_ pconn platconn] (fresh) dir (tmp-dir)
        token (io/file dir "token") maint (io/file dir "maintenance")
        before [(:t (d/db pconn)) (:t (d/db platconn))]]
    (spit token "invalid") (spit maint (apply str (repeat 64 "b")))
    (is (thrown? Exception (#'p/run-mode! "initial" pconn platconn dir token maint)))
    (is (nil? (#'p/read-marker dir)))
    (spit token (apply str (repeat 64 "a")))
    (is (thrown? Exception (#'p/run-mode! "initial" pconn pconn dir token maint)))
    (is (nil? (#'p/read-marker dir)))
    (spit (io/file dir ".fixture-broken.tmp") "interrupted")
    (is (thrown? Exception (#'p/run-mode! "initial" pconn platconn dir token maint)))
    (is (= before [(:t (d/db pconn)) (:t (d/db platconn))]))))
(deftest package-fails-before-marker-or-mutation
  (let [[_ pconn platconn] (fresh) dir (tmp-dir)
        before [(:t (d/db pconn)) (:t (d/db platconn))]]
    (with-redefs [persistence/project-root (fn [] (throw (ex-info "missing deps.edn" {})))]
      (is (thrown? Exception (#'p/run-mode! "initial" pconn platconn dir "unused" "unused"))))
    (with-redefs [persistence/read-edn-resource (constantly nil)]
      (is (thrown? Exception (#'p/run-mode! "initial" pconn platconn dir "unused" "unused"))))
    (is (nil? (#'p/read-marker dir)))
    (is (not (.exists (io/file dir "bridge-fixture.lock"))))
    (is (= before [(:t (d/db pconn)) (:t (d/db platconn))]))))
(defn -main [& _]
  (let [r (run-tests 'odisseu.staging.http-proof-test)]
    (System/exit (if (zero? (+ (:fail r) (:error r))) 0 1))))
