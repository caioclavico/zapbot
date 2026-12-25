(require '[clojure.string :as str]
         '[datomic.api :as peer]
         '[datomic.client.api :as d]
         '[odisseu.persistence.datomic-pro-staging :as pro])
(defn secret [name]
  (let [v (str/trim (slurp (str "/run/secrets/" name)))]
    (when-not (re-matches #"[0-9a-f]{64}" v) (throw (ex-info "secret refused" {})))
    v))
(def db-name "odisseu-synthetic-staging")
(defn uri []
  (str "datomic:sql://" db-name "?jdbc:postgresql://postgres:5432/odisseu_staging"
       "?user=datomic_staging&password=" (secret "datomic_password")
       "&sslmode=verify-full&sslrootcert=/run/secrets/pg_ca"))
(defn bootstrap []
  ;; Peer API alone creates DB; bounded readiness attempts, no deletion/reset.
  (let [deadline (+ (System/currentTimeMillis) 120000)]
    (loop []
      (let [ready (try (peer/create-database (uri)) (peer/connect (uri)) true
                       (catch Exception _ false))]
        (if ready (println "SYNTHETIC_DB_READY")
            (if (< (System/currentTimeMillis) deadline)
              (do (Thread/sleep 3000) (recur))
              (throw (ex-info "bootstrap unavailable" {}))))))))
(defn serve []
  ;; In-memory argv only; no credential in OS command line.
  (require 'datomic.peer-server)
  ((ns-resolve 'datomic.peer-server '-main)
   "-h" "0.0.0.0" "-p" "8998" "-a" (str (secret "peer_access") "," (secret "peer_secret"))
   "-d" (str db-name "," (uri))))
(defn smoke [restart?]
  (let [conn (pro/connect-staging! true)
        attr :staging.probe/id
        value-attr :staging.probe/value
        id "synthetic-only-probe"
        q (fn [db] (ffirst (d/q {:query '[:find ?v :in $ ?id :where [?e :staging.probe/id ?id] [?e :staging.probe/value ?v]]
                                  :args [db id]})))]
    (when-not (seq (d/q {:query '[:find ?e :where [?e :db/ident :staging.probe/id]] :args [(d/db conn)]}))
      (when restart? (throw (ex-info "restart schema missing" {})))
      (d/transact conn {:tx-data [{:db/ident attr :db/valueType :db.type/string
                                  :db/cardinality :db.cardinality/one :db/unique :db.unique/identity}
                                 {:db/ident value-attr :db/valueType :db.type/long
                                  :db/cardinality :db.cardinality/one}]}))
    (let [before (q (d/db conn))]
      (when-not (if restart? (= before 2) (nil? before))
        (throw (ex-info "unexpected sample state" {})))
      (if (nil? before)
        (do (d/transact conn {:tx-data [{attr id value-attr 1}]})
            (when-not (= 1 (q (d/db conn))) (throw (ex-info "query mismatch" {})))
            (d/transact conn {:tx-data [[:db/cas [attr id] value-attr 1 2]]}))
        (println "SYNTHETIC_RESTART_STATE_PRESENT"))
      (when-not (= 2 (q (d/db conn))) (throw (ex-info "current mismatch" {})))
      (let [h (set (d/q {:query '[:find ?v ?added :in $ ?id
                                   :where [?e :staging.probe/id ?id] [?e :staging.probe/value ?v _ ?added]]
                         :args [(d/history (d/db conn)) id]}))]
        (when-not (and (contains? h [1 true]) (contains? h [1 false]) (contains? h [2 true]))
          (throw (ex-info "history mismatch" {}))))
      (println "SYNTHETIC_CLIENT_QUERY_HISTORY_PASS"))))
(try
  (case (first *command-line-args*) "bootstrap" (bootstrap) "peer" (serve) "smoke-first" (smoke false) "smoke-restart" (smoke true)
        (throw (ex-info "invalid mode" {})))
  (when-not (= "peer" (first *command-line-args*)) (System/exit 0))
  (catch Throwable _ (println "STAGING_REFUSED") (System/exit 2)))
