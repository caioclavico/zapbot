(ns odisseu.bridge.pro-runtime
  "Explicit Pro composition root. No main/launch adapter is provided until the
   host controller can supply independently verified physical writer fencing.
   Never called from the existing Local entrypoint."
  (:require [clojure.edn :as edn] [clojure.java.io :as io] [clojure.string :as str]
            [datomic.client.api :as d]
            [odisseu.persistence.datomic :as persistence]
            [odisseu.platform.infrastructure.datomic.store :as platform]
            [pokemon.infrastructure.datomic.schema :as schema]
            [pokemon.infrastructure.datomic.store :as pokemon]
            [pokemon.infrastructure.http.bridge :as bridge]
            [pokemon.infrastructure.http.maintenance-gate :as gate])
  (:import [java.nio.file Files LinkOption] [java.util UUID]))

(defprotocol PhysicalLeasePort
  (observation [authority]
    "Return the current immutable, verified in-process lease observation or nil.
     MUST be a nonblocking local observation from a trusted host verifier.
     The host must prove exclusive network/credential access and fencing of all
     prior holders before granting authority, and never grant a successor until
     the old process and possible in-flight transactions are reconciled.
     A mutex, marker, caller-supplied JSON/flag or time expiry alone is not proof."))

(def ^:private scopes
  {:synthetic {:endpoint "bridge-peer:8998"
               :pokemon-db "odisseu-synthetic-http-pokemon" :platform-db "odisseu-synthetic-http-platform"
               :validate-hostnames false}
   :contabo {:endpoint "odisseu-pro-peer:8998"
             :pokemon-db "odisseu-pokemon" :platform-db "odisseu-platform"
             :validate-hostnames true}})
(def ^:private platform-files
  ["migrations/platform/001-bloqueio-admins.edn" "migrations/platform/002-enquetes.edn"
   "migrations/platform/003-quiz-historico.edn" "migrations/platform/004-rank.edn"
   "migrations/platform/005-lembretes.edn" "migrations/platform/006-bugs-participantes.edn"
   "migrations/platform/007-release-announcements.edn"])
(def ^:private schema-keys #{:db/valueType :db/cardinality :db/unique})
(def ^:private nofollow (into-array LinkOption [LinkOption/NOFOLLOW_LINKS]))

(defn- need [ok code] (when-not ok (throw (ex-info (name code) {}))))
(defn- uuid-string? [s]
  (and (string? s)
       (try (= s (str (UUID/fromString s))) (catch Exception _ false))))
(defn- opaque-db-id? [name id]
  ;; Datomic Pro Database.id is opaque; actual SQL targets expose the entire
  ;; exact name-prefixed identifier, not a UUID alone. Never normalize suffixes.
  (and (string? name) (string? id) (<= 1 (count id) 256)
       (str/starts-with? id (str name "-"))
       (> (count id) (inc (count name)))
       (not-any? #(Character/isISOControl ^char %) id)))
(defn- basis? [t] (and (integer? t) (pos? t)))
(defn- hex-secret? [s] (and (string? s) (boolean (re-matches #"[0-9a-f]{64}" s))))

(defn- pin-config! [config]
  (let [{:keys [scope endpoint pokemon-db platform-db pokemon-db-id platform-db-id
                access-key peer-secret token maintenance-token instance-id maintenance-dir]} config
        fixed (get scopes scope)]
    (need (and (= (set (keys config))
                  #{:scope :endpoint :pokemon-db :platform-db :pokemon-db-id :platform-db-id
                    :access-key :peer-secret :token :maintenance-token :instance-id :maintenance-dir})
               fixed (= endpoint (:endpoint fixed))
               (= pokemon-db (:pokemon-db fixed)) (= platform-db (:platform-db fixed))
               (uuid-string? instance-id)
               (opaque-db-id? pokemon-db pokemon-db-id)
               (opaque-db-id? platform-db platform-db-id)
               (not= pokemon-db-id platform-db-id)
               (every? hex-secret? [access-key peer-secret token maintenance-token])
               (= 4 (count (set [access-key peer-secret token maintenance-token])))
               (string? maintenance-dir)) :pro_runtime_config_refused)
    fixed))

(defn- lease-observation! [config authority]
  (need (satisfies? PhysicalLeasePort authority) :physical_lease_provider_required)
  (let [o (try (observation authority) (catch Throwable _ nil))
        now (System/nanoTime)]
    (need (and (= #{:kind :scope :endpoint :instance-id :pokemon-db-id :platform-db-id
                    :lease-id :generation :valid-until-ns :pokemon-db-basis :platform-db-basis}
                    (set (keys o)))
               (= :independently-fenced-and-reconciled-v2 (:kind o))
               (= (select-keys config [:scope :endpoint :instance-id :pokemon-db-id :platform-db-id])
                  (select-keys o [:scope :endpoint :instance-id :pokemon-db-id :platform-db-id]))
               (uuid-string? (:lease-id o))
               (integer? (:generation o)) (pos? (:generation o))
               (basis? (:pokemon-db-basis o)) (basis? (:platform-db-basis o))
               (integer? (:valid-until-ns o))
               (< now (:valid-until-ns o) (+ now 30000000001)))
          :physical_lease_refused)
    o))

(defn- lease-stable-pin [o]
  (dissoc o :valid-until-ns :pokemon-db-basis :platform-db-basis))
(defn- native-bases [o] [(:pokemon-db-basis o) (:platform-db-basis o)])
(defn- lease-pin! [config authority]
  (let [o (lease-observation! config authority)]
    {:identity (lease-stable-pin o) :initial-native-bases (native-bases o)}))

(defn- guard-for [config authority pin]
  ;; Both direct observations and gate admissions share the permanent latch.
  ;; A trusted host may renew proof of the SAME holder with fresh, monotonic
  ;; native DB bases. No change of full opaque IDs/holder/generation is accepted.
  (let [lock (Object.) revoked (atom false) last-bases (atom (:initial-native-bases pin))
        observe! (fn []
                   (locking lock
                     (when-not @revoked
                       (let [o (try (lease-observation! config authority) (catch Throwable _ nil))
                             bases (native-bases o)]
                         (if (and o (= (:identity pin) (lease-stable-pin o))
                                  (every? true? (map <= @last-bases bases)))
                           (do (reset! last-bases bases) o)
                           (do (reset! revoked true) nil))))))]
    (fn
      ([] (boolean (observe!)))
      ([purpose] (when (= purpose :observation) (observe!))))))

(defn- frozen-marker! [dir]
  (let [f (io/file dir) marker (io/file f "bridge-maintenance.edn")]
    (need (and (.isDirectory f) (= (.getAbsolutePath f) (.getCanonicalPath f))
               (Files/isRegularFile (.toPath marker) nofollow)
               (not-any? #(str/starts-with? (.getName %) ".bridge-maintenance-")
                         (or (seq (.listFiles f)) []))
               (= :frozen (:phase (edn/read-string (slurp marker)))))
          :preexisting_frozen_maintenance_required)
    (need (= :frozen (:phase (gate/status (gate/create dir)))) :preexisting_frozen_maintenance_required)))

(defn- expected-schema [files]
  ;; Explicitly support schema maps and the currently reviewed schema evolution
  ;; :db/add/:db/retract for uniqueness. New command shapes fail closed.
  (reduce (fn [m op]
            (cond
              (map? op) (if-let [ident (:db/ident op)]
                          (update m ident merge (select-keys op schema-keys)) m)
              (and (vector? op) (= 4 (count op))
                   (#{:db/add :db/retract} (first op))
                   (contains? schema-keys (nth op 2)))
              (let [[action ident attr value] op]
                (need (contains? m ident) :schema_evolution_refused)
                (case action
                  :db/add (assoc-in m [ident attr] value)
                  :db/retract (do (need (= value (get-in m [ident attr])) :schema_evolution_refused)
                                  (update m ident dissoc attr))))
              :else (throw (ex-info "schema_evolution_refused" {}))))
          {} (mapcat persistence/read-edn-resource files)))

(defn- verify-schema! [db expected]
  (let [rows (d/q {:query '[:find ?ident ?type ?card :where
                             [?a :db/ident ?ident] [?a :db/valueType ?t] [?t :db/ident ?type]
                             [?a :db/cardinality ?c] [?c :db/ident ?card]] :args [db] :timeout 3000})
        uniques (into {} (d/q {:query '[:find ?ident ?unique :where
                                        [?a :db/ident ?ident] [?a :db/unique ?u] [?u :db/ident ?unique]]
                               :args [db] :timeout 3000}))
        actual (into {} (map (fn [[i t c]]
                              [i (cond-> {:db/valueType t :db/cardinality c}
                                   (contains? uniques i) (assoc :db/unique (get uniques i)))]) rows))]
    ;; Expected ident, value type, cardinality and uniqueness must all match.
    ;; Additional attrs are not a migration or source parity proof.
    (need (= expected (select-keys actual (keys expected))) :pro_schema_refused)
    actual))

(defn- validate-db-identity! [conn db expected-name expected-id]
  ;; Actual Client Pro connection AND database values carry the full opaque ID.
  ;; A connection's cached :t is not the fresh database basis; never use it.
  (need (and (opaque-db-id? expected-name expected-id)
             (= expected-name (:db-name conn) (:db-name db))
             (= expected-id (:database-id conn) (:database-id db)))
        :pro_database_identity_mismatch))

(defn- inspect-dbs! [config witness pconn qconn]
  ;; The witness's positive bases were observed independently through Native
  ;; Peer Database.id/basisT by the trusted host verifier, not self-reported by
  ;; this Client connection. Use these same fresh immutable DB values for all
  ;; schema/receipt queries, and reject stale or switched values.
  (let [pdb (d/db pconn) qdb (d/db qconn)]
    (validate-db-identity! pconn pdb (:pokemon-db config) (:pokemon-db-id config))
    (validate-db-identity! qconn qdb (:platform-db config) (:platform-db-id config))
    (need (and (basis? (:t pdb)) (basis? (:t qdb))
               (= (native-bases witness) [(:t pdb) (:t qdb)]))
          :pro_database_basis_mismatch)
    (let [p (verify-schema! pdb (expected-schema schema/migration-files))
          q (verify-schema! qdb (expected-schema platform-files))
          expected (set (map #(-> % (str/replace #"^migrations/" "") (str/replace #"\.edn$" "")) schema/migration-files))
          receipts (set (map first (d/q {:query '[:find ?m :where [?e :odisseu.schema/migration-id ?m]]
                                         :args [pdb] :timeout 3000})))]
      (need (and (= expected receipts)
                 (not (contains? p :platform.chat/id)) (not (contains? q :player/key)))
            :pro_migration_or_database_scope_refused))))

(defn- connect-pro! [config fixed]
  ;; No Local fallback, database creation, schema bootstrap, or dynamic endpoint.
  ;; Production must verify the certificate hostname; only the isolated fixture
  ;; reuses its previously reviewed private-network Peer certificate setting.
  (let [client (d/client {:server-type :peer-server :endpoint (:endpoint fixed)
                         :access-key (:access-key config) :secret (:peer-secret config)
                         :validate-hostnames (:validate-hostnames fixed)})]
    [(d/connect client {:db-name (:pokemon-db fixed)})
     (d/connect client {:db-name (:platform-db fixed)})]))

(defn start!
  "Start actual application stores and bridge, always initially FROZEN.
   Only a trusted host composition root may supply PhysicalLeasePort, after
   physical fencing, durable maintenance state and migration reconciliation.
   No CLI/environment activation exists. No WA/session transport, scheduling
   feature activation or implicit migration. Returns the ordinary bridge handle."
  [config authority]
  (let [fixed (pin-config! config)
        pin (lease-pin! config authority)
        guard (guard-for config authority pin)]
    (frozen-marker! (:maintenance-dir config))
    (need (guard) :physical_lease_refused)
    (let [[pconn qconn] (connect-pro! config fixed)
          inspect! #(let [witness (guard :observation)]
                      (need witness :physical_lease_refused)
                      (inspect-dbs! config witness pconn qconn)
                      (let [after (guard :observation)]
                        (need (and after (= (native-bases witness) (native-bases after)))
                              :pro_native_basis_changed_during_inspection)
                        (native-bases witness)))
          resume-guard (fn [seal]
                         (let [fresh (guard :observation)]
                           (and fresh (= seal (native-bases fresh)))))]
      (inspect!)
      (frozen-marker! (:maintenance-dir config))
      (let [http (bridge/start! {:host "127.0.0.1" :port 0 :token (:token config)
                                 :store (pokemon/make-store pconn)
                                 :platform-store (platform/->PlatformStore qconn)
                                 :allow-private-bind false :allow-test-rng false
                                 :raid-auto-tick-enabled? false
                                 :maintenance-dir (:maintenance-dir config)
                                 :maintenance-token (:maintenance-token config)
                                 :admission-guard guard :resume-admission-guard resume-guard
                                 :require-frozen-start? true :before-resume! inspect!})]
        (try
          (need (and (= :frozen (:phase (gate/status (:maintenance-gate http)))) (guard))
                :pro_runtime_initial_admission_refused)
          http
          (catch Throwable e (bridge/stop! http) (throw e)))))))

(defn quiesce-and-stop!
  "Close admission, drain writes and reads within bounded time, then stop the
   bridge. The deadline governs successful drain reporting, not a hard bound
   on acquiring a lock held by a remote read; the host must supervise that.
   Does NOT release physical lease or attest that an unknown Datomic
   commit did not occur; the host verifier must reconcile and fence separately.
   Failure leaves admission closed; never auto-resume."
  [http timeout-ms]
  (need (and (integer? timeout-ms) (<= 1 timeout-ms 30000)
             (:maintenance-gate http)) :pro_shutdown_scope_refused)
  (let [mg (:maintenance-gate http)
        deadline (+ (System/nanoTime) (* 1000000 timeout-ms))]
    ;; Stop admission for both reads and writes even if a drain times out.
    (gate/revoke-admission! mg)
    (need (< (System/nanoTime) deadline) :pro_drain_deadline_exceeded)
    (when-not (= :frozen (:phase (gate/status mg)))
      (let [remaining (max 0 (quot (- deadline (System/nanoTime)) 1000000))]
        (need (and (pos? remaining) (:quiescent? (gate/enter! mg remaining)))
              :pro_write_drain_unconfirmed))
      (gate/freeze! mg))
    (loop []
      (need (< (System/nanoTime) deadline) :pro_drain_deadline_exceeded)
      (let [{:keys [active-writes active-reads phase]} (gate/status mg)]
        (need (< (System/nanoTime) deadline) :pro_drain_deadline_exceeded)
        (if (and (= :frozen phase) (zero? active-writes) (zero? active-reads))
          (do (bridge/stop! http)
              (need (< (System/nanoTime) deadline) :pro_stop_deadline_exceeded)
              {:phase :frozen :read-write-drained true
               :bridge-stop-requested true :lease-released false})
          (do (need (< (System/nanoTime) deadline) :pro_read_drain_unconfirmed)
              (Thread/sleep 20) (recur)))))))
