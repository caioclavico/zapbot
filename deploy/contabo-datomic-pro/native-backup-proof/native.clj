(require '[clojure.string :as str] '[clojure.edn :as edn] '[datomic.api :as d] 'datomic)
(def db-name "odisseu-synthetic-app")
(defn secret [n]
 (let [v (str/trim (slurp (str "/run/secrets/" n)))]
  (when-not (re-matches #"[0-9a-f]{64}" v) (throw (ex-info "secret refused" {}))) v))
(defn uri [] (str "datomic:sql://" db-name "?jdbc:postgresql://postgres:5432/odisseu_staging?user=datomic_staging&password="
                   (secret "datomic_password") "&sslmode=verify-full&sslrootcert=/run/secrets/pg_ca"))
(def backup-uri "file:/backup/data")
(defn read-t [n]
 (let [v (edn/read-string (slurp (str "/proof/" n)))]
  (when-not (and (integer? v) (pos? v)) (throw (ex-info "t refused" {}))) v))
(defn proof [db]
 (let [p (d/q '[:find ?chat ?player ?active :where [?e :player/chat-id ?chat] [?e :player/player-id ?player] [?e :player/active-save-id ?active]] db)
       s (d/q '[:find ?slot ?coins :where [?e :save/slot-id ?slot] [?e :save/coins ?coins]] db)
       r (d/q '[:find ?id ?kind ?channel ?hash ?slot :where [?e :operation-receipt/id ?id] [?e :operation-receipt/kind ?kind] [?e :operation-receipt/channel ?channel] [?e :operation-receipt/payload-hash ?hash] [?e :operation-receipt/save-id ?slot]] db)
       h (d/q '[:find ?coins ?added :where [?e :save/slot-id "a"] [?e :save/coins ?coins _ ?added]] (d/history db))]
  (when-not (and (= p #{["synthetic-contabo-chat" "synthetic-contabo-trainer" "b"]}) (= s #{["a" 17] ["b" 0]})
                 (= 1 (count r))
                 (let [[id kind channel hash slot] (first r)]
                   (and (= id "synthetic-contabo-gameplay-reward-v1") (= kind "reward") (= channel "gameplay") (= slot "a") (string? hash) (re-matches #"[0-9a-f]{64}" hash)))
                 (= h #{[0 true] [0 false] [17 true]}))
   (throw (ex-info "fixture proof refused" {})))
  {:t (d/basis-t db) :players (vec (sort p)) :saves (vec (sort s)) :receipts (vec (sort r)) :history (vec (sort-by pr-str h))}))
(try
 (case (first *command-line-args*)
  "source" (let [p (proof (d/db (d/connect (uri))))] (spit "/proof/source.edn" (pr-str p)) (spit "/proof/source-t" (str (:t p))))
  "backup" (datomic/-main "backup-db" (uri) backup-uri)
  "list" (let [t (read-t "source-t") r (d/list-backups backup-uri)]
           (when-not (= [t] (mapv :t (:backups r))) (throw (ex-info "backup t mismatch" {}))) (spit "/proof/backup-t" (str t)))
  "verify" (datomic/-main "verify-backup" backup-uri "true" (str (read-t "backup-t")))
  "inspect" (let [t (read-t "backup-t") p (proof (d/db (d/connect (str "datomic:backup:file:/backup/data?t=" t))))]
              (when-not (= p (edn/read-string (slurp "/proof/source.edn"))) (throw (ex-info "backup parity failed" {}))))
  "restore" (datomic/-main "restore-db" backup-uri (uri) (str (read-t "backup-t")))
  (throw (ex-info "mode refused" {})))
 (System/exit 0) (catch Throwable _ (System/exit 2)))
