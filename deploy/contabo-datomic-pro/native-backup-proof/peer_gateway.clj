;; Dedicated restored synthetic app DB only; invoke in fresh JVM, detached,
;; logging none, fixed allowlisted output; never print credential/URI arguments.
(require '[clojure.string :as str] 'datomic.peer-server)
(defn secret [n]
 (let [v (str/trim (slurp (str "/run/secrets/" n)))]
  (when-not (re-matches #"[0-9a-f]{64}" v) (throw (ex-info "secret refused" {}))) v))
(def uri (str "datomic:sql://odisseu-synthetic-app?jdbc:postgresql://postgres:5432/odisseu_staging?user=datomic_staging&password="
              (secret "datomic_password") "&sslmode=verify-full&sslrootcert=/run/secrets/pg_ca"))
(spit "/result/status" "DIAGNOSTIC_PEER_CALLING_OFFICIAL_MAIN\n" :append true)
((ns-resolve 'datomic.peer-server '-main)
 "-h" "0.0.0.0" "-p" "8998"
 "-a" (str (secret "app_peer_access") "," (secret "app_peer_secret"))
 "-d" (str "odisseu-synthetic-app," uri))
