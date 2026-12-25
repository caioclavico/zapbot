(require '[clojure.test :refer [deftest is run-tests]]
         '[datomic.client.api :as d]
         '[odisseu.persistence.datomic-pro-staging :as pro])
;; Load definitions only. No operational entrypoint or connection.
(let [forms (with-open [r (java.io.PushbackReader. (clojure.java.io/reader
                       "deploy/contabo-datomic-pro/runtime/staging.clj"))]
              (doall (take-while #(not= % ::eof) (repeatedly #(read r false ::eof)))))]
  (doseq [f (butlast forms)] (eval f)))
(deftest missing-state-restart-never-writes
  (let [writes (atom 0)]
    (with-redefs [pro/connect-staging! (constantly :fixture)
                  d/db (constantly :db)
                  d/q (constantly [])
                  d/transact (fn [& _] (swap! writes inc))]
      (is (thrown? Exception (smoke true)))
      (is (zero? @writes)))))
(deftest restart-exact-history-no-write
  (let [writes (atom 0)]
    (with-redefs [pro/connect-staging! (constantly :fixture)
                  d/db (constantly :db)
                  d/history identity
                  d/q (fn [query]
                        (let [q (:query query)]
                          (cond
                            (= '?e (second q)) [[1]]
                            (= '?added (nth q 2 nil)) [[1 true] [1 false] [2 true]]
                            :else [[2]])))
                  d/transact (fn [& _] (swap! writes inc))]
      (is (nil? (smoke true)))
      (is (zero? @writes)))))
(let [r (run-tests)] (System/exit (if (zero? (+ (:fail r) (:error r))) 0 1)))
