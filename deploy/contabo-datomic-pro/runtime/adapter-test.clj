(require '[clojure.test :refer [deftest is run-tests]]
         '[datomic.client.api :as d]
         '[odisseu.persistence.datomic-pro-staging :as pro])
(deftest explicit-only
  (with-redefs [d/client (fn [_] (throw (Exception. "must not run")))]
    (doseq [value [nil false "true" 1]]
      (is (thrown? clojure.lang.ExceptionInfo (pro/connect-staging! value))))))
(deftest fixed-private-client
  (let [calls (atom [])
        key (apply str (repeat 64 "a"))]
    (with-redefs [clojure.core/slurp (fn [path]
                                     (is (contains? #{"/run/secrets/peer_access" "/run/secrets/peer_secret"} path)) key)
                  d/client (fn [cfg] (swap! calls conj cfg) :client)
                  d/connect (fn [client db] (swap! calls conj [client db]) :connected)]
      (is (= :connected (pro/connect-staging! true)))
      (is (= [{:server-type :peer-server :endpoint "peer:8998" :access-key key :secret key :validate-hostnames false}
              [:client {:db-name "odisseu-synthetic-staging"}]] @calls)))))
(deftest fail-closed
  (with-redefs [clojure.core/slurp (constantly "invalid")
                d/client (fn [_] (throw (Exception. "must not run")))]
    (is (thrown? clojure.lang.ExceptionInfo (pro/connect-staging! true)))))
(let [r (run-tests)] (System/exit (if (zero? (+ (:fail r) (:error r))) 0 1)))
