(ns odisseu.staging.application-probe
  "Dedicated no-transport synthetic composition root. Not in default runtime paths."
  (:require [clojure.string :as str]
            [datomic.client.api :as d]
            [pokemon.application.ports :as ports]
            [pokemon.application.reward :as reward]
            [pokemon.application.trainer :as trainer]
            [pokemon.application.writer :as writer]
            [pokemon.domain.errors :as err]
            [pokemon.infrastructure.datomic.store :as store]))

(def ^:private chat "synthetic-contabo-chat")
(def ^:private player "synthetic-contabo-trainer")
(def ^:private operation "synthetic-contabo-gameplay-reward-v1")
(def ^:private stale-operation "synthetic-contabo-stale-writer-v1")
(def ^:private request {:operation-id operation :coins-delta 17})

(defn- require! [ok code]
  (when-not ok (throw (ex-info (name code) {}))))

(defn- secret [path]
  (let [v (str/trim (slurp path))]
    (require! (boolean (re-matches #"[0-9a-f]{64}" v)) :secret-refused)
    v))

(defn- connect-app! [env]
  (require! (and (= "staging" (get env "APP_ENV"))
                 (= "1" (get env "ODISSEU_SYNTHETIC_APP_FIXTURE")))
            :staging-opt-in-required)
  (let [client (d/client {:server-type :peer-server
                         :endpoint "app-peer:8998"
                         :access-key (secret "/run/secrets/app_peer_access")
                         :secret (secret "/run/secrets/app_peer_secret")
                         :validate-hostnames false})]
    ;; Separate fixed database provisioned via isolated Peer API, never the smoke DB.
    (d/connect client {:db-name "odisseu-synthetic-app"})))

(defn- schema-present? [db ident]
  (boolean (seq (d/q {:query '[:find ?e :in $ ?ident :where [?e :db/ident ?ident]]
                     :args [db ident]}))))

(defn- error-code [f]
  (try (f) nil (catch clojure.lang.ExceptionInfo e (err/error-code e))))

(defn- verify! [conn]
  ;; Deliberately no bootstrap or schema install: restart mode only reads.
  (let [s (store/make-store conn)
        db (d/db conn)
        a (trainer/snapshot-save s chat player "a")
        b (trainer/snapshot-save s chat player "b")
        receipt (ports/get-receipt s operation)
        players (set (d/q {:query '[:find ?chat ?player
                                     :where [?e :player/chat-id ?chat]
                                            [?e :player/player-id ?player]]
                            :args [db]}))
        history (set (d/q {:query '[:find ?coins ?added :in $ ?key
                                    :where [?e :save/key ?key]
                                           [?e :save/coins ?coins _ ?added]]
                           :args [(d/history db) (:save-key a)]}))]
    (require! (= players #{[chat player]}) :fixture-player-mismatch)
    (require! (= "b" (:active-save-id (ports/get-player s chat player))) :fixture-active-save)
    (require! (= 17 (get-in a [:save :coins])) :fixture-coins-a)
    (require! (= 0 (get-in b [:save :coins])) :fixture-coins-b)
    (require! (= operation (:operation-id receipt)) :fixture-receipt-missing)
    (require! (= "a" (:save-id receipt)) :fixture-receipt-save)
    (require! (nil? (ports/get-receipt s stale-operation)) :fixture-stale-receipt)
    (require! (and (contains? history [0 true]) (contains? history [0 false])
                   (contains? history [17 true])) :fixture-history)
    :verified))

(defn- initial! [conn]
  ;; A partial attempt (or any existing domain schema) is deliberately refused.
  ;; No delete, reset, replay of unknown writes, or general-purpose migration mode.
  (let [db (d/db conn)]
    (doseq [ident [:player/key :save/key :operation-receipt/id :odisseu.schema/migration-id]]
      (require! (not (schema-present? db ident)) :fixture-database-not-fresh)))
  (let [s (trainer/bootstrap! (store/make-store conn))]
    (trainer/create-trainer! s {:chat-id chat :player-id player})
    (let [w (writer/freeze-writer s chat player)
          first-result (reward/apply-gameplay-reward! s w request)
          duplicate-result (reward/apply-gameplay-reward! s w request)]
      (require! (false? (:duplicate first-result)) :fixture-initial-reward)
      (require! (true? (:duplicate duplicate-result)) :fixture-replay)
      (require! (= :receipt_payload_mismatch
                   (error-code #(reward/apply-gameplay-reward! s w (assoc request :coins-delta 18))))
                :fixture-conflicting-replay)
      (trainer/switch-save! s chat player "b")
      (require! (= :stale_writer_fence
                   (error-code #(reward/apply-gameplay-reward!
                                 s w {:operation-id stale-operation :coins-delta 1})))
                :fixture-stale-writer)))
  (verify! conn))

(defn -main [& args]
  (try
    (require! (contains? #{["initial"] ["verify"]} (vec args)) :fixture-mode-refused)
    (let [conn (connect-app! (System/getenv))]
      (case (first args) "initial" (initial! conn) "verify" (verify! conn)))
    (println "SYNTHETIC_APPLICATION_PORTS_PASS")
    (System/exit 0)
    (catch Throwable _
      ;; Do not print ex-data: provider exceptions can carry connection metadata.
      (println "SYNTHETIC_APPLICATION_PORTS_REFUSED")
      (System/exit 2))))
