(ns pokemon.infrastructure.datomic.professor-xp-history
  "Read-only diagnosis over an immutable db value from a separately verified
   isolated physical copy. No client creation, no external I/O, no transactor,
   no HTTP route. The caller must establish physical proof before invoking;
   this namespace does not certify storage or authorize repair."
  (:require [clojure.edn :as edn]
            [datomic.client.api :as d]
            [pokemon.domain.growth :as growth]
            [pokemon.domain.reward :as reward]
            [pokemon.domain.identities :as id]
            [pokemon.infrastructure.datomic.xp-reconciliation :as recon]))

(defn- need! [x]
  (when-not x (throw (ex-info "historical evidence refused" {:code :historical-professor-evidence-refused}))))

(defn- history-rows [db eid attr]
  (d/q '[:find ?v ?tx ?added :in $ ?e ?a
         :where [?e ?a ?v ?tx ?added]] (d/history db) eid attr))

(defn- latest-assertion [db eid attr value]
  (let [rows (history-rows db eid attr)
        latest (when (seq rows) (apply max (map second rows)))
        matching (filter #(= [value latest true] %) rows)]
    (need! (and latest (= 1 (count matching))))
    latest))

(defn- historical-professor-plan [db target-eid]
  (let [attrs [:pokemon/xp :pokemon/xp-desde-nivel :pokemon/xp-total
               :pokemon/level :pokemon/xp-progress-version :pokemon/id-pokemon
               :pokemon/save :pokemon/collection-index]
        receipt-attrs [:operation-receipt/id :operation-receipt/kind
                       :operation-receipt/channel :operation-receipt/payload-hash
                       :operation-receipt/summary :operation-receipt/player-key
                       :operation-receipt/save-id]
        _ (need! (every? (fn [a] (let [s (d/pull db '[:db/ident :db/noHistory] a)]
                                   (and (:db/ident s) (not (:db/noHistory s)))))
                         (concat attrs receipt-attrs)))
        p (d/pull db '[*] target-eid)
        {mirror :pokemon/xp residual :pokemon/xp-desde-nivel total :pokemon/xp-total
         level :pokemon/level version :pokemon/xp-progress-version pokemon-id :pokemon/id-pokemon} p
        _ (need! (and (every? integer? [mirror residual total level])
                      (= version growth/progressive-progress-version)
                      (<= 1 level 100) (<= 0 mirror) (<= 0 residual)
                      (if (= level 100) (zero? residual) (< residual (growth/progressive-xp-por-nivel level)))
                      (= total (growth/progressive-synthetic-total level residual))
                      (not= mirror residual)))
        tx (latest-assertion db target-eid :pokemon/xp-desde-nivel residual)
        mirror-tx (latest-assertion db target-eid :pokemon/xp mirror)
        _ (need! (and (= tx (latest-assertion db target-eid :pokemon/xp-total total))
                      (< mirror-tx tx)
                      (not-any? #(= tx (second %)) (history-rows db target-eid :pokemon/xp))
                      (every? (fn [attr] (not-any? #(> (second %) tx) (history-rows db target-eid attr)))
                              [:pokemon/xp :pokemon/xp-desde-nivel :pokemon/xp-total :pokemon/level :pokemon/xp-progress-version])))
        before-db (d/as-of db (dec (long tx)))
        prior (d/pull before-db '[*] target-eid)
        after-db (d/as-of db tx)
        at-tx (d/pull after-db '[*] target-eid)
        _ (need! (and (= mirror (:pokemon/xp prior) (:pokemon/xp-desde-nivel prior))
                      (every? #(= (get at-tx %) (get p %))
                              (remove #{:pokemon/collection-index} attrs))))
        receipts (d/q '[:find ?e :in $ ?tx
                        :where [?e :operation-receipt/id _ ?tx true]]
                      (d/history db) tx)
        _ (need! (= 1 (count receipts)))
        rid (ffirst receipts)
        receipt (d/pull db '[*] rid)
        historic (d/q '[:find ?tx ?added :in $ ?e
                        :where [?e _ _ ?tx ?added]] (d/history db) rid)
        summary-raw (:operation-receipt/summary receipt)
        _ (need! (and (string? summary-raw) (<= 1 (count summary-raw) 8192)))
        summary (edn/read-string summary-raw)
        ix (:pokemon/collection-index prior)
        save-eid (get-in prior [:pokemon/save :db/id])
        save (d/pull before-db '[*] save-eid)
        owner (:operation-receipt/player-key receipt)
        slot (:operation-receipt/save-id receipt)
        player (d/pull before-db '[*] [:player/key owner])
        _ (need! (and (= [[tx true]] (vec historic))
                      (= "profile" (:operation-receipt/kind receipt))
                      (= "gameplay" (:operation-receipt/channel receipt))
                      (= (reward/payload-hash {:action :professor-use :index ix})
                         (:operation-receipt/payload-hash receipt))
                      (= pokemon-id (:id-pokemon summary))
                      (true? (:used summary))
                      (= level (:level summary))
                      (= slot (:player/active-save-id player))
                      (= (:save/key save) (id/save-key (:player/chat-id player) (:player/player-id player) slot))
                      (= save-eid (get-in p [:pokemon/save :db/id]))))
        live-save (d/pull db '[*] save-eid)
        live-player (d/pull db '[*] [:player/key owner])
        _ (need! (and (= slot (:player/active-save-id live-player))
                      (= (:save/key live-save) (:save/key save))
                      (= (:db/id live-player) (:db/id player))
                      (every? integer? [(:save/revision live-save) (:player/fence-generation live-player)])))]
    [[:db/cas target-eid :pokemon/id-pokemon pokemon-id pokemon-id]
     [:db/cas target-eid :pokemon/save save-eid save-eid]
     [:db/cas target-eid :pokemon/level level level]
     [:db/cas target-eid :pokemon/xp-desde-nivel residual residual]
     [:db/cas target-eid :pokemon/xp-total total total]
     [:db/cas target-eid :pokemon/xp-progress-version version version]
     [:db/cas save-eid :save/revision (:save/revision live-save) (:save/revision live-save)]
     [:db/cas (:db/id live-player) :player/fence-generation (:player/fence-generation live-player) (:player/fence-generation live-player)]
     [:db/cas (:db/id live-player) :player/active-save-id slot slot]
     [:db/cas target-eid :pokemon/xp mirror residual]]))

(defn- inspect-private
  "Private dry-run plan, not an authorization. Audit/history use one db."
  [db historical-id allowed-id]
  (let [audit (recon/audit-post-v3-db db historical-id allowed-id)
        candidates (d/q '[:find ?e :where
                          [?e :pokemon/xp-progress-version "progressive-xp-v3"]
                          [?e :pokemon/xp ?x] [?e :pokemon/xp-desde-nivel ?r]
                          [(not= ?x ?r)]] db)]
    (need! (and (string? (:fullSha256 audit))
                (re-matches #"[0-9a-f]{64}" (:fullSha256 audit))
                (= "BLOCKED" (:status audit)) (= 1 (:blocked audit))
                (= {"partial-v3-progress" 1} (:blockedReasons audit))
                (every? #(true? (get audit %))
                        [:requiredSchemaVerified :pokemonIdentityVerified
                         :historicalReceiptVerified :historicalProvenanceVerified])
                (= 1 (count candidates))))
    (let [plan (historical-professor-plan db (ffirst candidates))]
      {:audit audit :plan plan
       :planSha256 (reward/payload-hash {:audit-sha256 (:fullSha256 audit)
                                        :plan plan})})))


(defn inspect-db
  "Aggregate-only read-only diagnosis. No ids, raw history, receipt or plan
   leave this boundary. An externally verified isolated-copy host wrapper is
   still required; no proof or authority can be supplied or minted here."
  [db historical-id allowed-id]
  (try
    (let [result (inspect-private db historical-id allowed-id)]
      {:status "MIRROR_ONLY_CANDIDATE"
       :blocked 1
       :reason "partial-v3-progress"
       :planSha256 (:planSha256 result)})
    (catch Exception _
      {:status "UNPROVEN"})))
