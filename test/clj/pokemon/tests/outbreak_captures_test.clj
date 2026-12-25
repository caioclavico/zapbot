(ns pokemon.tests.outbreak-captures-test
  (:require [clojure.test :refer [deftest is]]
            [datomic.client.api :as d]
            [odisseu.persistence.datomic :as persistence]
            [pokemon.application.hunt :as hunt-app]
            [pokemon.application.trainer :as trainer]
            [pokemon.infrastructure.datomic.outbreak-captures :as captures]
            [pokemon.infrastructure.datomic.store :as store]))

(defn- capture-event! [conn id kind type species]
  (d/transact conn {:tx-data
                    [{:db/id "op" :operation-receipt/id id :operation-receipt/kind kind}
                     {:mission-event/key (str "event-" id)
                      :mission-event/operation "op"
                      :mission-event/data-edn (pr-str {:type type :species species})}]}))

(deftest confirmed-aggregate-is-locked-to-window-start
  (let [client (d/client {:server-type :datomic-local :system "outbreak-tests" :storage-dir :mem})
        db-name (str "outbreak-" (System/nanoTime))
        conn (persistence/ensure-db! client db-name)
        store (store/make-store conn)]
    (try
      (trainer/bootstrap! store)
      (capture-event! conn "success" "encounter-capture" :wild-captured "psyduck")
      (capture-event! conn "hatch" "egg-hatch" :wild-captured "eevee")
      (capture-event! conn "other-action" "capture" :wild-defeated "shellder")
      (let [cutoff (inc (System/currentTimeMillis))]
        (Thread/sleep 10)
        (capture-event! conn "too-late" "capture" :wild-captured "psyduck")
        (is (= {"psyduck" 1} (hunt-app/outbreak-capture-counts store cutoff)))
        (is (= {"psyduck" 2}
               (hunt-app/outbreak-capture-counts store (+ 30 (System/currentTimeMillis))))))
      (finally (persistence/delete-db! client db-name)))))

(deftest aggregate-rejects-unknown-species-and-invalid-edn
  (is (= {"poliwag" 2}
         (captures/summarize-rows
          [[1 "{:type :wild-captured :species \"poliwag\"}"]
           [2 "{:type :wild-captured :species \"poliwag\"}"]
           [3 "{:type :wild-captured :species \"custom-name\"}"]
           [4 "{broken"]
           [5 "{:type :evolved :species \"poliwag\"}"]]))))
