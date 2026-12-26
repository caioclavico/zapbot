(require '[datomic.client.api :as d] '[clojure.string :as str])
(defn need [x] (when-not x (throw (ex-info "client-refused" {}))))
(defn secret [s] (let [v (str/trim (slurp (str "/run/secrets/rehearsal_" s)))] (need (re-matches #"[a-f0-9]{64}" v)) v))
(try
  (need (= "hosted-synthetic-protected-ci-v1" (System/getenv "ODISSEU_PROTECTED_SYNTHETIC")))
  (let [c (d/client {:server-type :peer-server :endpoint "rehearsal-peer:8998" :access-key (secret "peer_access") :secret (secret "peer_secret") :validate-hostnames false})
        names ["odisseu-rehearsal-core" "odisseu-rehearsal-platform"]]
    (need (= (set names) (set (d/list-databases c {}))))
    (doseq [name names]
      (let [conn (d/connect c {:db-name name}) db (d/db conn)]
        (need (and (= name (:db-name conn) (:db-name db)) (= (:database-id conn) (:database-id db))
                   (re-matches #"[A-Za-z0-9][A-Za-z0-9._:-]{0,255}" (:database-id db)) (pos-int? (:t db))))
        (println "CI_CLIENT_ID" name (:database-id conn) (:database-id db) (:t db)))))
  (shutdown-agents) (System/exit 0)
  (catch Throwable _ (println "CI_CLIENT_REFUSED") (shutdown-agents) (System/exit 2)))
