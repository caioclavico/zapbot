(ns odisseu.persistence.datomic-pro-staging
  "Opt-in isolated Pro adapter. Never selected by existing bridge/Local
   constructors; no database creation, deletion or production fallback."
  (:require [clojure.string :as str]
            [datomic.client.api :as d]))

(def ^:private endpoint "peer:8998")
(def ^:private database "odisseu-synthetic-staging")

(defn- refused [] (throw (ex-info "datomic_pro_staging_refused" {})))
(defn- read-secret [path]
  (let [v (str/trim (slurp path))]
    (when-not (re-matches #"[0-9a-f]{64}" v) (refused))
    v))

(defn connect-staging!
  "Explicit opt-in; fixed internal endpoint, fixed synthetic DB, restricted
   secret mounts. Nothing in this namespace starts or enables the bridge."
  [enabled?]
  (when-not (true? enabled?) (refused))
  (try
    (let [client (d/client {:server-type :peer-server
                            :endpoint endpoint
                            :access-key (read-secret "/run/secrets/peer_access")
                            :secret (read-secret "/run/secrets/peer_secret")
                            ;; Official Peer Server client does not support TLS
                            ;; hostname validation; only private clients net.
                            :validate-hostnames false})]
      (d/connect client {:db-name database}))
    (catch Exception _ (refused))))
