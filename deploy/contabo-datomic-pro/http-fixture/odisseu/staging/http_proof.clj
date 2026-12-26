(ns odisseu.staging.http-proof
  "Opt-in, bounded synthetic bridge proof. No production namespace or WA transport."
  (:require [clojure.edn :as edn] [clojure.java.io :as io] [clojure.string :as str]
            [datomic.client.api :as d]
            [odisseu.persistence.datomic :as persistence]
            [odisseu.platform.infrastructure.datomic.store :as platform]
            [pokemon.application.ports :as ports]
            [pokemon.application.raid-auto :as raid-auto]
            [pokemon.application.trainer :as trainer]
            [pokemon.infrastructure.datomic.schema :as schema]
            [pokemon.infrastructure.datomic.store :as store]
            [pokemon.infrastructure.http.bridge :as bridge]
            [pokemon.infrastructure.http.maintenance-gate :as gate])
  (:import [java.nio.channels FileChannel OverlappingFileLockException]
           [java.nio.file Files LinkOption StandardCopyOption StandardOpenOption OpenOption]
           [java.util UUID]
           [java.util.concurrent TimeUnit]))

(def ^:private chat "synthetic-http-trainer-chat")
(def ^:private player "synthetic-http-trainer")
(def ^:private event-chat "synthetic-http-outbox-chat")
(def ^:private kit-op "synthetic-http-kit-v1")
(def ^:private binding-attr :staging.http-proof/binding)
(def ^:private platform-files
  ["migrations/platform/001-bloqueio-admins.edn" "migrations/platform/002-enquetes.edn"
   "migrations/platform/003-quiz-historico.edn" "migrations/platform/004-rank.edn"
   "migrations/platform/005-lembretes.edn" "migrations/platform/006-bugs-participantes.edn"
   "migrations/platform/007-release-announcements.edn"])

(defn- require! [ok code] (when-not ok (throw (ex-info (name code) {}))))
(defn- secret [path]
  (let [v (str/trim (slurp path))]
    (require! (boolean (re-matches #"[0-9a-f]{64}" v)) :synthetic-secret-refused) v))
(defn- connect-dbs! [env]
  (require! (and (= "staging" (get env "APP_ENV"))
                 (= "1" (get env "ODISSEU_PRO_HTTP_FIXTURE"))) :staging-opt-in-required)
  (let [client (d/client {:server-type :peer-server :endpoint "bridge-peer:8998"
                         :access-key (secret "/run/secrets/bridge_peer_access")
                         :secret (secret "/run/secrets/bridge_peer_secret")
                         :validate-hostnames false})]
    ;; Peer cannot create databases. Both fixed synthetic names must be preprovisioned.
    [(d/connect client {:db-name "odisseu-synthetic-http-pokemon"})
     (d/connect client {:db-name "odisseu-synthetic-http-platform"})]))

(defn- state-dir! [dir]
  (let [f (io/file dir)]
    (require! (and (.isDirectory f) (= (.getAbsolutePath f) (.getCanonicalPath f))
                   (not (Files/isSymbolicLink (.toPath f)))) :unsafe-staging-state-dir)
    f))
(defn- exclusive! [dir f]
  (let [p (.toPath (io/file (state-dir! dir) "bridge-fixture.lock"))]
    (with-open [ch (FileChannel/open p (into-array OpenOption
                                     [StandardOpenOption/CREATE StandardOpenOption/WRITE
                                      LinkOption/NOFOLLOW_LINKS]))]
      (let [lock (try (.tryLock ch) (catch OverlappingFileLockException _ nil))]
        (require! (some? lock) :staging-writer-lock-held)
        (try (f) (finally (.release lock)))))))
(defn- marker-file [dir] (io/file dir "bridge-fixture.edn"))
(defn- read-marker [dir]
  (let [f (marker-file dir)]
    (require! (not-any? #(re-matches #"\.fixture-.*\.tmp" (.getName %)) (or (seq (.listFiles (io/file dir))) []))
              :fixture-interrupted-marker)
    (require! (not (Files/isSymbolicLink (.toPath f))) :invalid-fixture-marker)
    (when (.exists f)
      (require! (and (.isFile f) (not (Files/isSymbolicLink (.toPath f)))) :invalid-fixture-marker)
      (let [m (edn/read-string (slurp f))]
        (require! (and (= #{:version :phase :pokemon-binding :platform-binding} (set (keys m)))
                       (= 1 (:version m))
                       (contains? #{:initializing :prepared :running :initial-complete :verified} (:phase m))
                       (every? string? [(:pokemon-binding m) (:platform-binding m)])
                       (re-matches #"synthetic-http-pokemon-[0-9a-f-]{36}" (:pokemon-binding m))
                       (re-matches #"synthetic-http-platform-[0-9a-f-]{36}" (:platform-binding m)))
                  :invalid-fixture-marker)
        m))))
(defn- persist! [dir marker]
  (let [tmp (io/file dir (str ".fixture-" (UUID/randomUUID) ".tmp"))]
    (spit tmp (pr-str marker))
    (with-open [ch (FileChannel/open (.toPath tmp) (into-array OpenOption [StandardOpenOption/WRITE]))]
      (.force ch true))
    (Files/move (.toPath tmp) (.toPath (marker-file dir))
                (into-array StandardCopyOption [StandardCopyOption/ATOMIC_MOVE StandardCopyOption/REPLACE_EXISTING]))
    marker))

(defn- schema-ident? [db ident]
  (boolean (seq (d/q {:query '[:find ?e :in $ ?ident :where [?e :db/ident ?ident]]
                     :args [db ident]}))))
(defn- fresh! [pconn platconn]
  (require! (not (identical? pconn platconn)) :synthetic-db-crossed)
  (let [p (:database-id (d/db pconn)) q (:database-id (d/db platconn))]
    (require! (or (nil? p) (nil? q) (not= p q)) :synthetic-db-crossed))
  (doseq [conn [pconn platconn] ident [binding-attr :player/key :platform.chat/id :odisseu.schema/migration-id]]
    (require! (not (schema-ident? (d/db conn) ident)) :synthetic-db-not-fresh)))
(defn- bind-db! [conn value]
  (d/transact conn {:tx-data [{:db/ident binding-attr :db/valueType :db.type/string
                              :db/cardinality :db.cardinality/one :db/unique :db.unique/identity}]})
  (d/transact conn {:tx-data [{:staging.http-proof/binding value}]}))
(defn- binding-values [conn]
  (set (map first (d/q {:query '[:find ?v :where [?e :staging.http-proof/binding ?v]]
                        :args [(d/db conn)]}))))
(defn- migration-idents [files]
  (->> files (mapcat persistence/read-edn-resource) (keep #(when (map? %) (:db/ident %))) set))
(defn- verify-schema! [pconn platconn marker]
  (require! (and (= #{(:pokemon-binding marker)} (binding-values pconn))
                 (= #{(:platform-binding marker)} (binding-values platconn))
                 (not= (:pokemon-binding marker) (:platform-binding marker))) :synthetic-db-binding-mismatch)
  (let [pdb (d/db pconn) qdb (d/db platconn)
        expected (set (map #(-> % (str/replace #"^migrations/" "") (str/replace #"\.edn$" "")) schema/migration-files))
        migrations (set (map first (d/q {:query '[:find ?v :where [?e :odisseu.schema/migration-id ?v]] :args [pdb]})))]
    (require! (= expected migrations) :pokemon-migration-receipts-mismatch)
    (require! (every? #(schema-ident? pdb %) (migration-idents schema/migration-files)) :pokemon-schema-incomplete)
    (require! (every? #(schema-ident? qdb %) (migration-idents platform-files)) :platform-schema-incomplete)
    (require! (and (not (schema-ident? pdb :platform.chat/id)) (not (schema-ident? qdb :player/key))) :synthetic-db-crossed)))

(defn- freeze! [g]
  (when-not (= :frozen (:phase (gate/status g)))
    (require! (:quiescent? (gate/enter! g 5000)) :staging-drain-timeout)
    (gate/freeze! g))
  (loop [n 100]
    (let [{:keys [active-writes active-reads phase]} (gate/status g)]
      (if (and (= :frozen phase) (zero? active-writes) (zero? active-reads))
        true
        (if (pos? n) (do (Thread/sleep 50) (recur (dec n)))
            (throw (ex-info "staging-read-drain-timeout" {})))))))

(defn- preflight-source!
  "Fail before marker, bindings or migrations if a staged source package is incomplete."
  []
  (let [root (persistence/project-root)]
    (doseq [path (concat schema/migration-files platform-files)]
      (require! (seq (persistence/read-edn-resource path)) :fixture-package-migration-empty))
    (doseq [path ["deploy/contabo-datomic-pro/http-fixture/synthetic-transport.cjs"
                  "src/js/adapters/http/pokemon-jvm-client.cjs"
                  "src/js/observability/odisseu-telemetry.cjs"]]
      (require! (.isFile (io/file root path)) :fixture-package-node-source-missing))
    true))

(defn- prepare! [pconn platconn dir]
  (require! (nil? (read-marker dir)) :fixture-initial-already-claimed)
  (fresh! pconn platconn)
  (let [m {:version 1 :phase :initializing
           :pokemon-binding (str "synthetic-http-pokemon-" (UUID/randomUUID))
           :platform-binding (str "synthetic-http-platform-" (UUID/randomUUID))}]
    (persist! dir m)
    (bind-db! pconn (:pokemon-binding m))
    (bind-db! platconn (:platform-binding m))
    (let [s (trainer/bootstrap! (store/make-store pconn))]
      (platform/make-store platconn)
      ;; Explicit fixture-only event; no runtime auto-tick flag is activated.
      (let [now (System/currentTimeMillis)]
        (raid-auto/upsert-schedule! s {:chat-id event-chat :enabled true :interval-ms 3600000
                                      :next-at now :ginasio-index 0 :agora-ms now})
        (require! (= 1 (count (:spawned (raid-auto/tick! s {:agora-ms now :global-enabled? true :chat-id event-chat}))))
                  :fixture-outbox-seed-failed)
        (raid-auto/upsert-schedule! s {:chat-id event-chat :enabled false :interval-ms 3600000 :agora-ms now})))
    (verify-schema! pconn platconn m)
    (freeze! (gate/create (str dir)))
    (persist! dir (assoc m :phase :prepared))))

(defn- node! [http mode token-file maintenance-file]
  (let [args ["node" "deploy/contabo-datomic-pro/http-fixture/synthetic-transport.cjs"
              mode (str (:port http)) (str token-file) (str maintenance-file)]
        pb (ProcessBuilder. ^java.util.List args)
        env (.environment pb)
        _ (.put env "APP_ENV" "staging")
        _ (.put env "ODISSEU_PRO_HTTP_FIXTURE" "1")
        proc (.start (.inheritIO pb))]
    (when-not (.waitFor proc 90 TimeUnit/SECONDS)
      (.destroyForcibly proc)
      (throw (ex-info "synthetic-node-timeout" {})))
    (require! (zero? (.exitValue proc)) :synthetic-node-failed)))

(defn- confirm-state! [pconn]
  (let [s (store/make-store pconn)
        receipt (ports/get-receipt s kit-op)
        inv (ports/list-inventory s chat player "a")]
    (require! (= kit-op (:operation-id receipt)) :fixture-kit-receipt-missing)
    (require! (= 10 (:qty (first (filter #(= "pokebola" (:item-id %)) inv)))) :fixture-kit-duplicate)
    (require! (empty? (raid-auto/pending-events s {:limit 10})) :fixture-outbox-not-acked)))

(defn- run-mode! [mode pconn platconn dir token-file maintenance-file]
  (preflight-source!)
  (exclusive! dir
   (fn []
    (let [token (secret token-file) maintenance (secret maintenance-file)
          _ (require! (not= token maintenance) :fixture-token-separation)
          m (case mode
              "initial" (prepare! pconn platconn dir)
              "verify" (let [m (read-marker dir)]
                         (require! (= :initial-complete (:phase m)) :fixture-restart-not-admitted) m)
              (throw (ex-info "fixture-mode-refused" {})))]
      (verify-schema! pconn platconn m)
      (require! (= :frozen (:phase (gate/status (gate/create (str dir))))) :fixture-gate-not-frozen)
      (let [_ (persist! dir (assoc m :phase :running))
            s (store/make-store pconn)
            ;; Schema verified above; no unconditional platform schema writes on restart.
            ps (platform/->PlatformStore platconn)
            http (bridge/start! {:host "127.0.0.1" :port 0 :token token :store s :platform-store ps
                                 :allow-private-bind false :allow-test-rng false :raid-auto-tick-enabled? false
                                 :maintenance-dir (str dir) :maintenance-token maintenance
                                 :before-resume! #(verify-schema! pconn platconn m)})]
        (try
          (node! http mode token-file maintenance-file)
          (freeze! (:maintenance-gate http))
          (confirm-state! pconn)
          (finally
            (try (freeze! (:maintenance-gate http)) (finally (bridge/stop! http)))))
      (persist! dir (assoc m :phase (if (= mode "initial") :initial-complete :verified)))
      :verified)))))

(defn -main [& args]
  (try
    (require! (contains? #{["initial"] ["verify"]} (vec args)) :fixture-mode-refused)
    (let [[pconn platconn] (connect-dbs! (System/getenv))]
      (run-mode! (first args) pconn platconn "/staging-state"
                 "/run/secrets/bridge_http_token" "/run/secrets/bridge_maintenance_token"))
    (println "SYNTHETIC_PRO_HTTP_PASS") (System/exit 0)
    (catch Throwable _ (println "SYNTHETIC_PRO_HTTP_REFUSED") (System/exit 2))))
