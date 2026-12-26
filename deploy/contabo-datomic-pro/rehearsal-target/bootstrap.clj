;; Fixed private rehearsal target; no source data, no application mutations.
(require '[clojure.string :as str] '[clojure.set :as set] '[datomic.api :as d])
(import '[java.security MessageDigest] '[java.nio.charset StandardCharsets])
(def names ["odisseu-rehearsal-core" "odisseu-rehearsal-platform"])
(def stage (atom "admission"))
(defn phase! [s] (reset! stage s))
(defn need [ok] (when-not ok (throw (ex-info "rehearsal-target-refused" {}))))
(defn secret [name]
  (let [s (str/trim (slurp (str "/run/secrets/rehearsal_" name)))]
    (need (re-matches #"[0-9a-f]{64}" s)) s))
(defn uri [name ro?]
  (need (if ro? (some #{name} names) (contains? (conj (set names) "*") name)))
  (str "datomic:sql://" name (if ro? "?read-only=true#" "?")
       "jdbc:postgresql://rehearsal-postgres:5432/odisseu_rehearsal?user=datomic_rehearsal&password="
       (secret "datomic_password") "&sslmode=verify-full&sslrootcert=/run/secrets/rehearsal_pg_ca"))
(defn list-names! [] (vec (d/get-database-names (uri "*" false))))
(defn sha [s] (format "%064x" (BigInteger. 1 (.digest (MessageDigest/getInstance "SHA-256") (.getBytes s StandardCharsets/UTF_8)))))
;; Match the proven synthetic-history-proof/history.clj row/schema-view
;; kernel: namespace frequencies are entity identities, not raw index rows.
(defn row [datom]
  (let [[e a v tx added] (mapv #(nth datom %) (range 5))]
    (need (every? integer? [e a tx]))
    [(long e) (long a) v (long tx) added]))
(defn genesis-idents [rows]
  (let [ident-id (some (fn [[e _ v _ _]] (when (= v :db/ident) e)) rows)
        pairs (for [[e a v _ _] rows :when (= a ident-id)] [e v])
        idents (into {} pairs)
        by-ident (set/map-invert idents)]
    ;; Separate static failure categories to locate the exact invariant
    ;; without logging native values or relaxing any existing check.
    (phase! "native-bootstrap-ident-id-present")
    (need ident-id)
    (phase! "native-bootstrap-ident-self")
    (need (= :db/ident (idents ident-id)))
    (phase! "native-bootstrap-ident-keyword")
    (need (every? (fn [[_ v]] (keyword? v)) pairs))
    (phase! "native-bootstrap-ident-consistency")
    (need (every? (fn [[e v]] (= v (idents e))) pairs))
    (phase! "native-bootstrap-ident-bijection")
    (need (= (count idents) (count by-ident)))
    idents))
(defn read-genesis [name]
  (phase! "native-connect")
  (let [conn (d/connect (uri name true))]
    (try
      (phase! "native-db")
      (let [db (d/db conn) id (.id ^datomic.Database db) basis (d/basis-t db)
            rows (mapv row (take 273 (d/datoms db :eavt)))
            log (vec (take 2 (d/tx-range (d/log conn) nil nil)))]
        (phase! "native-bootstrap-count-log")
        (need (and (= 272 (count rows)) (empty? log)))
        (phase! "native-bootstrap-identities")
        (let [idents (vals (genesis-idents rows))]
          (phase! "native-bootstrap-namespaces")
          (need (= {"db.tuple" 1 "db.part" 3 "db.type" 16 "db.cardinality" 2 "db.excise" 3
                    "fressian" 1 "db.lang" 2 "db.alter" 1 "db.sys" 2 "db.unique" 2 "db.fn" 2
                    "db" 21 "db.attr" 1 "db.install" 4 "db.bootstrap" 1 "db.entity" 2}
                   (frequencies (map namespace idents)))))
        (phase! "native-identity-basis")
        (need (and (str/starts-with? id (str name "-")) (pos? basis)))
        ;; Full identity is public metadata of isolated rehearsal only, not source data.
        {:name name :id id :basis basis :bootstrap_sha256 (sha (pr-str (vec (sort-by pr-str rows))))
         :datoms 272 :log_count 0})
      (finally (d/release conn)))))
(defn observe! []
  (phase! "native-list")
  (let [xs (list-names!)] (need (and (= (set names) (set xs)) (= 2 (count xs)))))
  (let [r (mapv read-genesis names)]
    (phase! "native-distinct")
    (need (= 2 (count (set (map :id r)))))
    ;; A fixed, strictly validated public evidence grammar, no URI or raw rows.
    (doseq [{:keys [name id basis bootstrap_sha256 datoms log_count]} r]
      (need (re-matches #"[A-Za-z0-9][A-Za-z0-9._:-]{0,255}" id))
      (println "REHEARSAL_GENESIS" name id basis bootstrap_sha256 datoms log_count))))
(defn bootstrap! []
  ;; Poll only read-only listing while transactor starts, no repeated create.
  (phase! "bootstrap-list-ready")
  (loop [tries 60]
    (let [xs (try (list-names!) (catch Exception _ ::unavailable))]
      (if (= xs ::unavailable)
        (do (need (pos? tries)) (Thread/sleep 2000) (recur (dec tries)))
        (need (empty? xs)))))
  (doseq [name names]
    (phase! (if (= name (first names)) "bootstrap-create-core" "bootstrap-create-platform"))
    (need (true? (d/create-database (uri name false)))))
  (observe!))
(try
  (need (= "REHEARSAL_TARGET_EXACT_ADMISSION_V1" (str/trim (slurp "/run/rehearsal-admission"))))
  (case (first *command-line-args*)
    "bootstrap" (bootstrap!)
    "verify" (observe!)
    "peer" (do
             ;; RO only. Operational Client TLS/identity proof is a separate gate.
             (require 'datomic.peer-server)
             (apply (ns-resolve 'datomic.peer-server '-main)
                    (concat ["-h" "0.0.0.0" "-p" "8998" "-a" (str (secret "peer_access") "," (secret "peer_secret"))]
                            (mapcat (fn [n] ["-d" (str n "," (uri n true))]) names)))
             @(promise))
    (need false))
  (System/exit 0)
  (catch Throwable e
    ;; Only static phase and Java exception class. Never print message, URI,
    ;; credentials, stack trace, database rows or arbitrary error data.
    (println "REHEARSAL_TARGET_REFUSED" @stage (.getName (class e)))
    (System/exit 2)))
