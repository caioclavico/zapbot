(ns pokemon.infrastructure.datomic.schema
  "Instala schemas Datomic versionados em migrations/pokemon/."
  (:require [clojure.string :as str]
            [datomic.client.api :as d]
            [odisseu.persistence.datomic :as persistence]))

(def ^:private trainer-character-migration "migrations/pokemon/043-trainer-character.edn")

(def migration-files
  ["migrations/pokemon/001-trainer-saves.edn"
   "migrations/pokemon/002-collection-hp-xp.edn"
   "migrations/pokemon/003-reward-payload-hash.edn"
   "migrations/pokemon/004-capture-moves-evolution.edn"
   "migrations/pokemon/005-battle-engine.edn"
   "migrations/pokemon/006-gyms.edn"
   "migrations/pokemon/007-raids.edn"
   "migrations/pokemon/008-adventure-joy.edn"
   "migrations/pokemon/009-hunt-encounters.edn"
   "migrations/pokemon/010-shop.edn"
   "migrations/pokemon/011-pokemon-location-legado.edn"
   "migrations/pokemon/012-enfermaria-bed-origin.edn"
   "migrations/pokemon/013-onboarding.edn"
   "migrations/pokemon/014-pvp.edn"
   "migrations/pokemon/015-pokedex-favorito.edn"
   "migrations/pokemon/016-missions.edn"
   "migrations/pokemon/017-mission-events.edn"
   "migrations/pokemon/018-mission-events-processed.edn"
   "migrations/pokemon/019-operation-receipt-unique-value.edn"
   "migrations/pokemon/020-trades.edn"
   "migrations/pokemon/021-professor-titles.edn"
   "migrations/pokemon/022-named-teams.edn"
   "migrations/pokemon/023-league-selection.edn"
   "migrations/pokemon/024-gym-history.edn"
   "migrations/pokemon/025-save-slot-metadata.edn"
   "migrations/pokemon/026-battle-idle.edn"
   "migrations/pokemon/027-bag-daily.edn"
   "migrations/pokemon/028-economy-ledger.edn"
   "migrations/pokemon/029-raid-lobby.edn"
   "migrations/pokemon/030-raid-auto.edn"
   "migrations/pokemon/031-raid-capture-frambo.edn"
   "migrations/pokemon/032-thematic-events.edn"
   "migrations/pokemon/033-trade-public-id.edn"
   "migrations/pokemon/034-gym-permanence-daily.edn"
   "migrations/pokemon/035-species-hp-formula.edn"
   "migrations/pokemon/036-trainer-level-rewards.edn"
   "migrations/pokemon/037-pokemon-growth-xp.edn"
   "migrations/pokemon/038-adventure-receipts.edn"
   "migrations/pokemon/039-raid-release-turn-timeout.edn"
   "migrations/pokemon/040-gym-league.edn"
   "migrations/pokemon/041-kanto-league.edn"
   "migrations/pokemon/042-gym-snapshot.edn"
   trainer-character-migration
   "migrations/pokemon/044-raid-capture-frambo-item.edn"
   "migrations/pokemon/045-raid-capture-reference.edn"])

(def schema-meta-attr
  {:db/ident       :odisseu.schema/migration-id
   :db/valueType   :db.type/string
   :db/cardinality :db.cardinality/one
   :db/unique      :db.unique/identity
   :db/doc         "Id de migration já aplicada (ex.: pokemon/001-trainer-saves)"})

(defn- exact-pull-present?
  "Local pode representar ausência como nil; Pro retorna {}. Apenas o valor
   exato solicitado comprova existência; resultados inesperados falham fechados."
  [result attr expected]
  (cond
    (nil? result) false
    (and (map? result) (empty? result)) false
    (and (map? result) (= expected (get result attr))) true
    :else (throw (ex-info "schema_identity_unconfirmed" {}))))

(defn- applied?
  [db migration-id]
  (exact-pull-present?
   (d/pull db '[:odisseu.schema/migration-id]
           [:odisseu.schema/migration-id migration-id])
   :odisseu.schema/migration-id migration-id))

(defn- ensure-meta!
  [conn]
  (let [db (d/db conn)]
    (when-not (exact-pull-present?
               (d/pull db '[:db/ident] :odisseu.schema/migration-id)
               :db/ident :odisseu.schema/migration-id)
      (d/transact conn {:tx-data [schema-meta-attr]}))))

(defn- install-one! [conn path]
  (let [migration-id (-> path
                         (str/replace #"^migrations/" "")
                         (str/replace #"\.edn$" ""))]
    (when-not (applied? (d/db conn) migration-id)
      (let [tx (persistence/read-edn-resource path)]
        (d/transact conn {:tx-data (conj (vec tx)
                                         {:odisseu.schema/migration-id migration-id})})))))

(defn install!
  "Aplica migrations pendentes em ordem. Idempotente."
  [conn]
  (ensure-meta! conn)
  (doseq [path migration-files]
    (install-one! conn path))
  conn)

(defn ensure-trainer-character!
  "Instala somente a preferência cosmética pela conexão da bridge, antes de retomar."
  [conn]
  (let [id "pokemon/043-trainer-character"
        db (d/db conn)]
    (when-not (applied? db id)
      (when-not (applied? db "pokemon/042-gym-snapshot")
        (throw (ex-info "trainer_character_schema_prerequisite_missing" {})))
      (install-one! conn trainer-character-migration))
    (let [db (d/db conn)
          attr (d/pull db '[:db/ident {:db/valueType [:db/ident]} {:db/cardinality [:db/ident]}]
                       :player/trainer-character)]
      (when-not (and (applied? db id)
                     (= :player/trainer-character (:db/ident attr))
                     (= :db.type/string (get-in attr [:db/valueType :db/ident]))
                     (= :db.cardinality/one (get-in attr [:db/cardinality :db/ident])))
        (throw (ex-info "trainer_character_schema_unconfirmed" {}))))))


(defn ensure-raid-capture-frambo-item!
  "Instala explicitamente o schema aditivo de fruta preparada antes de retomar."
  [conn]
  (let [id "pokemon/044-raid-capture-frambo-item"]
    (when-not (applied? (d/db conn) id)
      (when-not (applied? (d/db conn) "pokemon/043-trainer-character")
        (throw (ex-info "raid_frambo_schema_prerequisite_missing" {})))
      (install-one! conn "migrations/pokemon/044-raid-capture-frambo-item.edn"))
    (let [db (d/db conn)]
      (doseq [[ident tipo] [[:raid-capture/frambo-item :db.type/string]
                            [:raid-capture/frambo-tentativa :db.type/long]]]
        (let [attr (d/pull db '[:db/ident {:db/valueType [:db/ident]} {:db/cardinality [:db/ident]}] ident)]
          (when-not (and (applied? db id)
                         (= ident (:db/ident attr))
                         (= tipo (get-in attr [:db/valueType :db/ident]))
                         (= :db.cardinality/one (get-in attr [:db/cardinality :db/ident])))
            (throw (ex-info "raid_frambo_schema_unconfirmed" {:attribute ident}))))))))


(defn ensure-raid-capture-reference!
  "Migration aditiva antes de retomar tráfego; não altera capturas existentes."
  [conn]
  (let [id "pokemon/045-raid-capture-reference"]
    (when-not (applied? (d/db conn) id)
      (when-not (applied? (d/db conn) "pokemon/044-raid-capture-frambo-item")
        (throw (ex-info "raid_capture_reference_schema_prerequisite_missing" {})))
      (install-one! conn "migrations/pokemon/045-raid-capture-reference.edn"))
    (doseq [[ident tipo] [[:raid-capture-ref/key :db.type/string]
                          [:raid-capture-ref/slot-key :db.type/string]
                          [:raid-capture-ref/cohort :db.type/string]
                          [:raid-capture-ref/ordinal :db.type/long]]]
      (let [attr (d/pull (d/db conn) '[:db/ident {:db/valueType [:db/ident]}
                                      {:db/cardinality [:db/ident]} {:db/unique [:db/ident]}] ident)]
        (when-not (and (= ident (:db/ident attr))
                       (= tipo (get-in attr [:db/valueType :db/ident]))
                       (= :db.cardinality/one (get-in attr [:db/cardinality :db/ident]))
                       (or (not (#{:raid-capture-ref/key :raid-capture-ref/slot-key} ident))
                           (= :db.unique/value (get-in attr [:db/unique :db/ident]))))
          (throw (ex-info "raid_capture_reference_schema_unconfirmed" {:ident ident})))))))
