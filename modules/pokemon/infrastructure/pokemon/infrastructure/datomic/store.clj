(ns pokemon.infrastructure.datomic.store
  "Adapter Datomic Local para TrainerStore.
  Efeitos externos (WhatsApp, HTTP, timers) NÃO entram nas transações."
  (:require [clojure.edn :as edn]
            [clojure.string :as str]
            [datomic.client.api :as d]
            [pokemon.application.league :as league]
            [pokemon.application.hunt :as hunt-app]
            [pokemon.application.ports :as ports]
            [pokemon.domain.battle :as battle]
            [pokemon.domain.battle-idle :as battle-idle]
            [pokemon.domain.capacity :as capacity]
            [pokemon.domain.capture :as capture]
            [pokemon.domain.collection :as coll]
            [pokemon.domain.errors :as err]
            [pokemon.domain.egg-activity :as egg-activity]
            [pokemon.domain.evolution :as evo]
            [pokemon.domain.level-evolution :as level-evo]
            [pokemon.domain.gym :as gym]
            [pokemon.domain.hunt :as hunt]
            [pokemon.domain.species-base :as species-base]
            [pokemon.domain.identities :as id]
            [pokemon.domain.model :as model]
            [pokemon.domain.moves :as moves]
            [pokemon.domain.mt-learnset :as mt-learnset]
            [pokemon.domain.mundo :as mundo]
            [pokemon.domain.onboarding :as onboard]
            [pokemon.domain.ops :as ops]
            [pokemon.domain.pvp :as pvp]
            [pokemon.domain.raid :as raid-domain]
            [pokemon.domain.raid-auto :as raid-auto]
            [pokemon.domain.raid-boss :as raid-boss]
            [pokemon.infrastructure.datomic.raid-auto-log :as raid-auto-log]
            [pokemon.domain.reward :as reward]
            [pokemon.domain.shop :as shop]
            [pokemon.domain.xp :as xp]
            [pokemon.domain.growth :as growth]
            [pokemon.domain.status :as status]
            [pokemon.application.mission-queries :as mission-queries]
            [pokemon.application.mission-economy :as mission-economy-app]
            [pokemon.infrastructure.datomic.mission-queries :as mission-reads]
            [pokemon.infrastructure.datomic.mission-events :as mission-events]
            [pokemon.infrastructure.datomic.competitive-pvp :as competitive-events]
            [pokemon.infrastructure.datomic.raid-capture-reference :as raid-ref]
            [pokemon.domain.competitive-pvp :as competitive-pvp]
            [pokemon.infrastructure.datomic.outbreak-captures :as outbreak-captures]
            [pokemon.infrastructure.datomic.mission-economy :as mission-economy]
            [pokemon.infrastructure.datomic.account-provisioning :as provisioning]
            [pokemon.infrastructure.datomic.adventure-store :as adventure-store]
            [pokemon.infrastructure.datomic.battle-idle-store :as battle-idle-store]
            [pokemon.infrastructure.datomic.battle-leave-store :as battle-leave-store]
            [pokemon.infrastructure.datomic.gym-store :as gym-store]
            [pokemon.infrastructure.datomic.onboarding-store :as onboarding-store]
            [pokemon.infrastructure.datomic.bag-store :as bag-store]
            [pokemon.infrastructure.datomic.pvp-store :as pvp-store]
            [pokemon.infrastructure.datomic.raid-store :as raid-store]
            [pokemon.infrastructure.datomic.shop-store :as shop-store]
            [pokemon.infrastructure.datomic.economy-store :as economy-store]
            [pokemon.infrastructure.datomic.trade-store :as trade-store]
            [pokemon.infrastructure.datomic.profile-store :as profile-store]
            [pokemon.infrastructure.datomic.schema :as schema]
            [pokemon.infrastructure.datomic.thematic-event-store :as thematic-store]
            [pokemon.infrastructure.datomic.adventure-activity :as adventure-activity]
            [pokemon.infrastructure.datomic.trainer-progression :as trainer-progression]
            [pokemon.domain.events :as events]))

(defn- normalize-team-name
  [value]
  (-> (str value)
      str/lower-case
      (java.text.Normalizer/normalize java.text.Normalizer$Form/NFD)
      (str/replace #"[\\u0300-\\u036f]" "")
      str/trim))

(def ^:private max-cas-attempts 12)

(defn- anomaly-conflict?
  [ex]
  (err/conflict? ex))

(defn- value-too-large?
  "Datomic Local rejeita valores de atributo ~≥4096 com 'Item too large'.
   Não é conflito de CAS/fence — não deve virar :writer_fence_conflict."
  [ex]
  (boolean (re-find #"(?i)item too large|value too large"
                    (str (ex-message ex) " " (ex-data ex)))))

(defn- datoms-conflict-ex?
  [ex]
  (err/datoms-conflict? ex))

(defn- conflicting-add-assertions
  "Detecta [:db/add e a v] duplicados com valores distintos na mesma TX.
  Usado para enriquecer :tx_datoms_conflict (diagnóstico; não altera a TX)."
  [tx]
  (->> tx
       (filter #(and (vector? %)
                     (= :db/add (first %))
                     (= 4 (count %))))
       (group-by (fn [[_ e a _]] [e a]))
       (keep (fn [[[e a] rows]]
               (let [vs (vec (distinct (map #(nth % 3) rows)))]
                 (when (> (count vs) 1)
                   {:entity (pr-str e)
                    :attr (str a)
                    :values vs}))))
       vec))

(defn- player-entity
  [db chat-id player-id]
  (d/pull db '[*] [:player/key (id/player-key chat-id player-id)]))

(defn- save-entity
  [db chat-id player-id save-id]
  (d/pull db '[*] [:save/key (id/save-key chat-id player-id save-id)]))

(defn- save-entities
  [db chat-id player-id]
  (->> (d/q '[:find (pull ?s [*])
              :in $ ?pk
              :where
              [?p :player/key ?pk]
              [?s :save/player ?p]]
            db (id/player-key chat-id player-id))
       (map first)
       (sort-by :save/slot-id)
       vec))

(defn- present?
  [entity]
  (boolean (:db/id entity)))

(defn- edn-read
  "Lê EDN de attrs; battle/state-edn e team-edn podem vir compactados (odisseu.gz;)."
  [s]
  (battle/decode-compact-edn s))

(defn- ->player
  [e]
  (when (present? e)
    {:chat-id (:player/chat-id e)
     :player-id (:player/player-id e)
     :player-key (:player/key e)
     :trainer-character (:player/trainer-character e)
     :active-save-id (:player/active-save-id e)
     :fence-generation (:player/fence-generation e)
     :active-battle-id (:player/active-battle-id e)
     :gym-defense-count (long (:player/gym-defense-count e 0))}))

(defn- battle-entity
  [db battle-id]
  (d/pull db '[*] [:battle/id battle-id]))

(defn- active-battle-id-for
  [db chat-id player-id]
  (:player/active-battle-id (player-entity db chat-id player-id)))

(defn- ->save
  [e]
  (when (present? e)
    (let [base {:save-key (:save/key e)
                :slot-id (:save/slot-id e)
                :display-name (:save/display-name e)
                :origin (:save/origin e)
                :origin-player-id (:save/origin-player-id e)
                :legacy-version (:save/legacy-version e)
                :importer-version (:save/importer-version e)
                :import-id (:save/import-id e)
                :import-status (:save/import-status e)
                :imported-at (:save/imported-at e)
                :original-record-ids (edn-read (:save/original-record-ids e))
                :last-rename-operation-id (:save/last-rename-operation-id e)
                :last-rename-name (:save/last-rename-name e)
                :coins (:save/coins e 0)
                :revision (:save/revision e 0)
                :ativo-index (:save/ativo-index e 0)
                :vitorias-treinador (:save/vitorias-treinador e 0)
                :pe-ginasios (:save/pe-ginasios e 0)
                :pe-raids (:save/pe-raids e 0)
                :xp-missoes (:save/xp-missoes e 0)
                :doacoes-pokemon (long (:save/doacoes-pokemon e 0))
                :economy-status (:save/economy-status e)
                :coins-operational (:save/coins-operational e)
                :coins-operational-earned (:save/coins-operational-earned e)
                :coins-operational-spent (:save/coins-operational-spent e)
                :coins-historical-status (:save/coins-historical-status e)
                :coins-historical-amount (:save/coins-historical-amount e)}
          maior-seq (long (:save/maior-sequencia-capturas e 0))
          ;; Master deriva xp-insignias dos marcos; não usa campo estático solto.
          xp-insignias (xp/xp-insignias-from-metrics
                        {:doacoes-pokemon (:doacoes-pokemon base)
                         :vitorias-treinador (:vitorias-treinador base)
                         :maior-sequencia-capturas maior-seq})
          eco (economy-store/economia-mapa base)
          base (assoc base
                      :xp-insignias xp-insignias
                      :coins-spendable (:coins-spendable eco)
                      :economia-confiavel (:economia-confiavel eco)
                      :coins-status (:coins-status eco))
          ;; Leituras: saldo exibido comprovado = spendable (não vaza placeholder).
          base (assoc base :coins (:coins-spendable eco))
          computed (xp/xp-treinador-total base)
          ;; M3.1: componentes são a fonte. M2 apply-reward ainda grava
          ;; :save/trainer-xp|level direto quando não há vitórias/PE.
          stored-xp (long (:save/trainer-xp e 0))
          stored-level (long (:save/trainer-level e 1))
          perfil (xp/perfil-treinador
                  (assoc base
                         :trainer-xp (max computed stored-xp)
                         :trainer-level stored-level
                         :trainer-xp-level-progress (:save/trainer-xp-level-progress e)))
          trainer-total (:xp perfil)
          nivel (:nivel perfil)]
      (assoc base
             :trainer-xp trainer-total
             :trainer-level nivel
             :trainer-xp-level-progress (:save/trainer-xp-level-progress e)
             :xp-atual (:xp-atual perfil)
             :xp-necessario (:xp-necessario perfil)
             :sequencia-capturas (long (:save/sequencia-capturas e 0))
             :maior-sequencia-capturas maior-seq
             :expansoes-pokemon-50 (long (:save/expansoes-pokemon-50 e 0))
             :capacidade-pokemon-legada (long (:save/capacidade-pokemon-legada e 0))
             :expansoes-mochila-50 (long (:save/expansoes-mochila-50 e 0))
             :capacidade-mochila-legada (long (:save/capacidade-mochila-legada e 50))
             :ultima-cacada-at (long (:save/ultima-cacada-at e 0))
             :kit-inicial-resgatado (boolean (:save/kit-inicial-resgatado e))
             :ultimo-bonus-diario (:save/ultimo-bonus-diario e)
             :sequencia-bonus-diario (long (:save/sequencia-bonus-diario e 0))
             :inicial-escolhido (boolean (:save/inicial-escolhido e))
             :favorito-id-pokemon (:save/favorito-id-pokemon e)
             :title (:save/title e)
             :ginasios (or (edn-read (:save/ginasios-edn e)) {})
             :elite-progress (or (edn-read (:save/elite-progress-edn e)) [])
             :gym-titles (or (edn-read (:save/gym-titles-edn e)) [])
             :time-ginasio (or (edn-read (:save/time-ginasio-edn e)) [])
             :times-prontos (or (edn-read (:save/times-prontos-edn e)) {})
             :time-liga (or (edn-read (:save/time-liga-edn e)) [])
             :liga-id (:save/liga-id e)))))

(defn- ->battle
  [e]
  (when (present? e)
    (let [b (merge (or (edn-read (:battle/state-edn e)) {})
                   (battle-idle-store/idle-fields-from-entity e)
                   {:battle-id (:battle/id e)
                    :kind (keyword (:battle/kind e "wild"))
                    :active? (boolean (:battle/active? e))
                    :turn-index (long (:battle/turn-index e 0))
                    :phase (keyword (:battle/phase e "active"))
                    :save-id (:battle/save-id e)
                    :collection-index (:battle/collection-index e 0)})]
      (if (= :pvp (:kind b))
        (pvp/normalize-battle-sides b)
        b))))

(defn- open-battle-id-fallback
  "Se o ponteiro active-battle-id sumiu mas ainda há batalha aberta do jogador.
  Usa :find relacional — Client API rejeita collection find [?id ...]."
  [db chat-id player-id]
  (let [pk (id/player-key chat-id player-id)
        ids (mapv first
                  (d/q '[:find ?id
                         :in $ ?pk
                         :where
                         [?e :battle/player-key ?pk]
                         [?e :battle/id ?id]]
                       db pk))]
    (->> ids
         (keep (fn [id]
                 (let [b (->battle (battle-entity db id))]
                   (when (and b (or (:active? b)
                                    (:aguardando-captura? b)
                                    (pvp/aguardando? b)))
                     id))))
         first)))

(defn- assert-no-busy-battle!
  "Bloqueia mutações de time/golpes/evolução com caça ou batalha ativa."
  [db chat-id player-id]
  (when-let [bid (active-battle-id-for db chat-id player-id)]
    (let [b (battle-entity db bid)
          st (when (present? b) (->battle b))]
      (when (and st (or (:active? st) (:aguardando-captura? st)))
        (throw (err/error :battle_busy {:battle-id bid}))))))

(defn- ->pokemon
  [e]
  (when (present? e)
    (cond-> {:pokemon-key (:pokemon/key e)
             :id-pokemon (:pokemon/id-pokemon e)
             :species (:pokemon/species e)
             :nome (or (:pokemon/nickname e) (:pokemon/species e))
             :nickname (:pokemon/nickname e)
             :shiny (boolean (:pokemon/shiny e))
             :xp (:pokemon/xp e)
             :level (:pokemon/level e)
             :nivel (:pokemon/level e)
             :in-party (boolean (:pokemon/in-party e))
             :location (or (:pokemon/location e)
                           (when (:pokemon/in-party e) "equipe")
                           "equipe")
             :collection-index (:pokemon/collection-index e)
             :hp (:pokemon/hp e)
             :hp-atual (:pokemon/hp-atual e)
             :status (:pokemon/status e)
             :xp-desde-nivel (:pokemon/xp-desde-nivel e 0)
             :amizade (:pokemon/amizade e 70)
             :ataque (:pokemon/ataque e 0)
             :defesa (:pokemon/defesa e 0)
             :atq-esp (:pokemon/atq-esp e 0)
             :def-esp (:pokemon/def-esp e 0)
             :veloc (:pokemon/veloc e 0)
             :tipos (vec (:pokemon/tipos e))
             :raridade (:pokemon/raridade e "comum")
             :golpes (vec (or (edn-read (:pokemon/golpes-edn e)) []))
             :golpes-removidos (vec (or (edn-read (:pokemon/golpes-removidos-edn e)) []))
             :historico-golpes (or (edn-read (:pokemon/historico-golpes-edn e)) {})}
      (some? (:pokemon/xp-total e)) (assoc :xp-total (:pokemon/xp-total e))
      (some? (:pokemon/xp-progress-version e))
      (assoc :xp-progress-version (:pokemon/xp-progress-version e))
      (some? (:pokemon/xp-legacy-residual e))
      (assoc :xp-legacy-residual (:pokemon/xp-legacy-residual e))
      (some? (:pokemon/xp-legacy-nivel e))
      (assoc :xp-legacy-nivel (:pokemon/xp-legacy-nivel e))
      (some? (:pokemon/growth-rate e))
      (assoc :growth-rate (keyword (:pokemon/growth-rate e)))
      (some? (:pokemon/hp-base e)) (assoc :hp-base (:pokemon/hp-base e))
      (some? (:pokemon/hp-formula-version e))
      (assoc :hp-formula-version (:pokemon/hp-formula-version e))
      (:pokemon/habilidade e) (assoc :habilidade (:pokemon/habilidade e))
      (:pokemon/imagem e) (assoc :imagem (:pokemon/imagem e))
      (:pokemon/imagem-shiny e) (assoc :imagem-shiny (:pokemon/imagem-shiny e))
      (:pokemon/ivs-edn e) (assoc :ivs (edn-read (:pokemon/ivs-edn e)))
      (:pokemon/ofertas-golpes-edn e)
      (assoc :golpes-oferecidos (battle/decode-compact-edn (:pokemon/ofertas-golpes-edn e))
             :ofertas-golpes (battle/decode-compact-edn (:pokemon/ofertas-golpes-edn e)))
      (some? (:pokemon/pronto-em e)) (assoc :pronto-em (:pokemon/pronto-em e))
      (:pokemon/item e) (assoc :item (:pokemon/item e))
      (some? (:pokemon/altura e)) (assoc :altura (:pokemon/altura e))
      (some? (:pokemon/peso e)) (assoc :peso (:pokemon/peso e))
      (some? (:pokemon/taxa-captura e)) (assoc :taxa-captura (:pokemon/taxa-captura e))
      (:pokemon/legado-edn e) (assoc :legado (edn-read (:pokemon/legado-edn e)))
      (:pokemon/origin-edn e) (assoc :origin-edn (:pokemon/origin-edn e)))))
(defn- pokemon-entity-map
  "Mapa de atributos Datomic a partir do registro de domínio.
   Joy collect / readmit: location=equipe; não copia pronto-em."
  [sk registro idx]
  (let [id-poke (:id-pokemon registro)
        poke-key (or id-poke (str sk "|poke|" idx))]
    (cond-> {:pokemon/key poke-key
             :pokemon/id-pokemon id-poke
             :pokemon/save [:save/key sk]
             :pokemon/species (or (:species registro) (:nome registro))
             :pokemon/nickname (or (:nome registro) (:nickname registro)
                                   (:species registro))
             :pokemon/shiny (boolean (:shiny registro))
             :pokemon/xp (long (:xp-desde-nivel registro 0))
             :pokemon/level (long (or (:nivel registro) (:level registro) 1))
             :pokemon/in-party true
             :pokemon/location "equipe"
             :pokemon/collection-index idx
             :pokemon/hp (long (:hp registro 0))
             :pokemon/hp-atual (long (:hp-atual registro 0))
             :pokemon/xp-desde-nivel (long (:xp-desde-nivel registro 0))
             :pokemon/amizade (long (:amizade registro 70))
             :pokemon/ataque (long (:ataque registro 0))
             :pokemon/defesa (long (:defesa registro 0))
             :pokemon/atq-esp (long (:atq-esp registro 0))
             :pokemon/def-esp (long (:def-esp registro 0))
             :pokemon/veloc (long (:veloc registro 0))
             :pokemon/raridade (or (:raridade registro) "comum")
             :pokemon/golpes-edn (pr-str (or (:golpes registro) []))}
      (some? (:xp-total registro))
      (assoc :pokemon/xp-total (long (:xp-total registro)))
      (some? (:xp-progress-version registro))
      (assoc :pokemon/xp-progress-version (str (:xp-progress-version registro)))
      (some? (:xp-legacy-residual registro))
      (assoc :pokemon/xp-legacy-residual (long (:xp-legacy-residual registro)))
      (some? (:xp-legacy-nivel registro))
      (assoc :pokemon/xp-legacy-nivel (long (:xp-legacy-nivel registro)))
      (some? (:growth-rate registro))
      (assoc :pokemon/growth-rate
             (let [gr (:growth-rate registro)]
               (if (keyword? gr) (name gr) (str gr))))
      (seq (:tipos registro)) (assoc :pokemon/tipos (vec (:tipos registro)))
      (:status registro) (assoc :pokemon/status (:status registro))
      (:habilidade registro) (assoc :pokemon/habilidade (:habilidade registro))
      (:imagem registro) (assoc :pokemon/imagem (:imagem registro))
      (:imagem-shiny registro) (assoc :pokemon/imagem-shiny (:imagem-shiny registro))
      (seq (:golpes-removidos registro))
      (assoc :pokemon/golpes-removidos-edn (pr-str (:golpes-removidos registro)))
      (seq (:historico-golpes registro))
      (assoc :pokemon/historico-golpes-edn (pr-str (:historico-golpes registro)))
      (:ivs registro) (assoc :pokemon/ivs-edn (pr-str (:ivs registro)))
      (:origin-edn registro) (assoc :pokemon/origin-edn (:origin-edn registro))
      (seq (:legado registro)) (assoc :pokemon/legado-edn (pr-str (:legado registro)))
      (number? (:altura registro)) (assoc :pokemon/altura (double (:altura registro)))
      (number? (:peso registro)) (assoc :pokemon/peso (double (:peso registro)))
      (number? (:taxa-captura registro))
      (assoc :pokemon/taxa-captura (long (:taxa-captura registro)))
      (and (contains? registro :item) (some? (:item registro)))
      (assoc :pokemon/item (str (:item registro)))
      (number? (:hp-base registro))
      (assoc :pokemon/hp-base (long (:hp-base registro)))
      (string? (:hp-formula-version registro))
      (assoc :pokemon/hp-formula-version (str (:hp-formula-version registro))))))

(defn- inventory-qty
  [db sk item-id]
  (let [ik (id/inventory-item-key sk item-id)
        cur (d/pull db '[:inventory-item/qty] [:inventory-item/key ik])]
    (long (:inventory-item/qty cur 0))))

(defn- inventory-adjust-tx
  "Retorna tx-data para delta de item; lança se qty ficaria negativa."
  [db sk item-id delta]
  (let [ik (id/inventory-item-key sk item-id)
        old-qty (inventory-qty db sk item-id)
        next-qty (+ old-qty (long delta))]
    (when (neg? next-qty)
      (throw (err/error :insufficient_item
                        {:item-id item-id :qty old-qty :delta delta})))
    [{:inventory-item/key ik
      :inventory-item/save [:save/key sk]
      :inventory-item/item-id item-id
      :inventory-item/qty next-qty}]))

(defn- inventory-adjust-ball-tx
  "Débito de bola/fruta: consome canônico primeiro; senão alias legado
  (`great-ball` → `grande-bola`). Crédito (+n) sempre no ID canônico.
  Alinha UI `inv-qty`/`qtyBall` com o que a captura realmente consome."
  [db sk item-id delta]
  (let [canonical (str item-id)
        d (long delta)]
    (if (pos? d)
      (inventory-adjust-tx db sk canonical d)
      (let [ids (capture/bola-alias-ids canonical)
            ordered (into [canonical] (disj ids canonical))
            need (Math/abs d)
            chosen (first (filter #(>= (inventory-qty db sk %) need) ordered))]
        (inventory-adjust-tx db sk (or chosen canonical) d)))))

(defn- evolution-tx-fragments
  "TX de troca de espécie no mesmo id-pokemon (preserva identidade).

  Não reescreve HP/stats/golpes: `apply-pokemon-xp-tx` já emite esses attrs
  uma vez a partir do registro pós-evo. Duplicar `:pokemon/hp-atual` (ou stats)
  com valores divergentes (level-up proporcional × override de combate × evo)
  causa `:db.error/datoms-conflict` na mesma TX."
  [lookup poke evoluido]
  (let [old-tipos (set (:tipos poke))
        new-tipos (set (:tipos evoluido))
        tipo-tx (concat
                 (map (fn [t] [:db/retract lookup :pokemon/tipos t])
                      (remove new-tipos old-tipos))
                 (map (fn [t] [:db/add lookup :pokemon/tipos t])
                      (remove old-tipos new-tipos)))]
    (cond-> (into (vec tipo-tx)
                  [[:db/add lookup :pokemon/species (:species evoluido)]
                   [:db/add lookup :pokemon/nickname (:nome evoluido)]])
      (:habilidade evoluido)
      (conj [:db/add lookup :pokemon/habilidade (:habilidade evoluido)])
      (:imagem evoluido)
      (conj [:db/add lookup :pokemon/imagem (:imagem evoluido)])
      (:imagem-shiny evoluido)
      (conj [:db/add lookup :pokemon/imagem-shiny (:imagem-shiny evoluido)]))))

(defn- apply-pokemon-xp-tx
  "TX fragments para conceder XP a um Pokémon (por id-pokemon).
  Após subidas, tenta evolução por nível via catálogo canônico (sem I/O);
  ramificadas/especiais não entram no catálogo e não evoluem automaticamente.

  `opts`:
  - `:hp-atual-override` — HP canônico pós-combate (vitória/Explosion). Sem isso,
    level-up recalcula `:hp-atual` e conflita com `pokemon-hp-status-tx` na mesma TX
    (`:db.error/datoms-conflict`).
  - `:omit-hp-atual?` — quando true, não emite `:pokemon/hp-atual` (caller já sincroniza
    via `pokemon-hp-status-tx`). Preferir com override em turnos de batalha."
  ([poke quantidade] (apply-pokemon-xp-tx poke quantidade nil))
  ([poke quantidade {:keys [hp-atual-override omit-hp-atual? unidade]
                    :or {unidade :atividade}
                    :as opts}]
   (let [nivel-antes (long (or (:nivel poke) 1))
         xp-opts (cond-> (dissoc (or opts {}) :hp-atual-override :omit-hp-atual?)
                   true (assoc :unidade unidade))
         applied (xp/aplicar-xp-pokemon poke quantidade xp-opts)
         r0 (:registro applied)
         prepared (level-evo/prepare r0)
         r1 (if prepared
              (-> (level-evo/apply-prepared r0 prepared)
                  growth/after-evolution)
              r0)
         r (if (pos? (long (:subidas applied 0)))
             (moves/aplicar-ofertas-por-nivel r1 nivel-antes (:nivel r1))
             r1)
         hp-atual (long (if (some? hp-atual-override)
                          hp-atual-override
                          (:hp-atual r)))
         ;; Alinha registro em memória ao override (Explosion HP 0 / combate).
         r (cond-> r (some? hp-atual-override) (assoc :hp-atual hp-atual))
         lookup [:pokemon/id-pokemon (:id-pokemon poke)]
         ;; Um único writer de hp-atual neste fragmento (nunca evo-tx).
         base-tx (cond-> [[:db/add lookup :pokemon/level (long (:nivel r))]
                          [:db/add lookup :pokemon/xp (long (:xp-desde-nivel r))]
                          [:db/add lookup :pokemon/xp-desde-nivel (long (:xp-desde-nivel r))]
                          [:db/add lookup :pokemon/xp-total (long (:xp-total r 0))]
                          [:db/add lookup :pokemon/xp-progress-version
                           (str (or (:xp-progress-version r) growth/progress-version))]
                          [:db/add lookup :pokemon/growth-rate
                           (name (or (:growth-rate r) :medium-fast))]
                          [:db/add lookup :pokemon/hp (long (:hp r))]
                          [:db/add lookup :pokemon/ataque (long (:ataque r))]
                          [:db/add lookup :pokemon/defesa (long (:defesa r))]
                          [:db/add lookup :pokemon/atq-esp (long (:atq-esp r))]
                          [:db/add lookup :pokemon/def-esp (long (:def-esp r))]
                          [:db/add lookup :pokemon/veloc (long (:veloc r))]
                          [:db/add lookup :pokemon/amizade (long (:amizade r))]]
                   (some? (:xp-legacy-residual r))
                   (conj [:db/add lookup :pokemon/xp-legacy-residual
                          (long (:xp-legacy-residual r))])
                   ;; Nível legado de auditoria: grava na 1ª conversão; retries
                   ;; preservam o valor já persistido no poke (não sobrescrevem).
                   (let [legacy-nv (or (:xp-legacy-nivel poke)
                                       (:xp-legacy-nivel r))]
                     (some? legacy-nv))
                   (conj [:db/add lookup :pokemon/xp-legacy-nivel
                          (long (or (:xp-legacy-nivel poke)
                                    (:xp-legacy-nivel r)))])
                   (not omit-hp-atual?)
                   (conj [:db/add lookup :pokemon/hp-atual hp-atual]))
         oferta-tx (when (not= (or (:ofertas-golpes r) (:golpes-oferecidos r) [])
                               (or (:ofertas-golpes poke) (:golpes-oferecidos poke) []))
                     [[:db/add lookup :pokemon/ofertas-golpes-edn
                       (battle/encode-value-edn :pokemon/ofertas-golpes-edn (or (:ofertas-golpes r) (:golpes-oferecidos r) []))]])
         golpes-tx (when (not= (or (:golpes r) []) (or (:golpes poke) []))
                     [[:db/add lookup :pokemon/golpes-edn (pr-str (or (:golpes r) []))]])
         evo-tx (when prepared (evolution-tx-fragments lookup poke r))]
     {:tx (-> base-tx
              (into (or oferta-tx []))
              (into (or golpes-tx []))
              (into (or evo-tx [])))
      :subida (when (pos? (:subidas applied))
                {:nome (or (:nome r) (:nome applied))
                 :nivel (:nivel-final applied)
                 :niveis-subidos (:subidas applied)
                 :ofertas (or (:ofertas-golpes r) (:golpes-oferecidos r) [])})
      :evolucao (when prepared
                  {:nome-antigo (or (:nome poke) (:species poke))
                   :nome-novo (:nome r)
                   :species (:species r)
                   :nivel (:nivel r)
                   :catalog-version (:catalog-version prepared)})})))

(defn- pokemon-hp-status-tx
  ([poke hp-atual st]
   (pokemon-hp-status-tx poke hp-atual st (:status poke)))
  ([poke hp-atual st previous-status]
   (pokemon-hp-status-tx poke hp-atual st previous-status nil))
  ([poke hp-atual st previous-status {:keys [omit-hp-atual?] :as _opts}]
   (when poke
     (let [lookup [:pokemon/id-pokemon (:id-pokemon poke)]
           st-str (xp/status->str st)]
       (cond-> []
         (not omit-hp-atual?)
         (conj [:db/add lookup :pokemon/hp-atual (long hp-atual)])
         st-str (conj [:db/add lookup :pokemon/status st-str])
         (and (nil? st-str) previous-status)
         (conj [:db/retract lookup :pokemon/status previous-status]))))))

(defn- sync-colecao-from-gym-battle
  "Atualiza HP/status em memória a partir do estado 3×3 (antes do occupy).

  Na derrota, só os índices do time de ginásio (3) ficam a 0 — nunca a coleção
  inteira. Pokémon fora do desafio preservam hp-atual/status."
  [colecao battle]
  (let [fainted (set (map long (or (:fainted-x battle) #{})))
        active-idx (when-let [i (get-in battle [:indices-ativos :x])] (long i))
        team-idxs (set (map long (or (:team-x-indices battle) [])))
        hp-x (long (get-in battle [:hp :x] 0))
        st-x (get-in battle [:status :x])
        defeated? (= :lose (:outcome battle))]
    (mapv (fn [poke]
            (let [idx (long (:collection-index poke))]
              (cond
                ;; Derrota: só o time 3×3 (nunca a box/coleção inteira).
                (and defeated? (contains? team-idxs idx))
                (assoc poke :hp-atual 0 :status nil)
                (contains? fainted idx)
                (assoc poke :hp-atual 0 :status nil)
                (= idx active-idx)
                (assoc poke :hp-atual hp-x :status (status/->kw st-x))
                :else poke)))
          colecao)))

(defn- gym-battle-hp-txs
  ([colecao battle] (gym-battle-hp-txs colecao battle #{}))
  ([colecao battle hp-gravado-pelo-xp]
   (let [synced (sync-colecao-from-gym-battle colecao battle)]
     (mapcat (fn [before after]
               (when (or (not= (:hp-atual before) (:hp-atual after))
                         (not= (:status before) (:status after)))
                 (pokemon-hp-status-tx after (:hp-atual after) (:status after)
                                       (:status before)
                                       {:omit-hp-atual?
                                        (contains? hp-gravado-pelo-xp (:id-pokemon after))})))
             colecao
             synced))))

(defn- enrich-hp-base
  "Completa `:hp-base` pelo catálogo só quando ausente.
  DTOs de teste com HP artificial (ex.: hostile 500) e sem `hp-base` ficam
  intactos — produção Node sempre envia `hp-base` oficial."
  [pokemon]
  (cond
    (and (number? (:hp-base pokemon)) (pos? (long (:hp-base pokemon))))
    pokemon
    ;; Override explícito de combate/teste: não forçar catálogo.
    (true? (:species-hp-skip? pokemon))
    pokemon
    :else
    (let [sp (or (:species pokemon) (:slug-especie pokemon) (:nome pokemon))]
      (if (and sp (species-base/base-hp-known? sp))
        (assoc pokemon :hp-base (species-base/base-hp sp))
        pokemon))))

(defn- scale-npc-team
  [candidates gym]
  (mapv (fn [raw]
          (let [base (-> raw
                         (update :golpes #(or % []))
                         (assoc :status nil)
                         enrich-hp-base)
                ;; Atk/def: escala legada 1.03; HP: species-hp-v1 no nível do ginásio.
                scaled (gym/escalar-nivel base (:nivel gym))
                canon (hunt/canonizar-hp-candidato scaled)]
            (assoc canon :hp-atual (:hp canon))))
        candidates))

(defn- ->item
  [e]
  {:item-id (:inventory-item/item-id e)
   :qty (:inventory-item/qty e)})

(defn- query-party
  [db save-key*]
  (->> (d/q '[:find (pull ?p [*])
              :in $ ?sk
              :where
              [?s :save/key ?sk]
              [?p :pokemon/save ?s]
              [?p :pokemon/in-party true]]
            db save-key*)
       (map (comp ->pokemon first))
       (sort-by :collection-index)
       vec))

(defn- query-collection
  [db save-key*]
  (->> (d/q '[:find (pull ?p [*])
              :in $ ?sk
              :where
              [?s :save/key ?sk]
              [?p :pokemon/save ?s]
              [?p :pokemon/collection-index]]
            db save-key*)
       (map (comp ->pokemon first))
       (sort-by :collection-index)
       vec))

(defn- query-party-hp
  "Lê somente os IDs e campos de HP/status da equipe. Confirma a posse no
  mesmo snapshot e mantém o filtro de pertencimento à coleção do save."
  [db sk ids]
  (into {}
        (keep (fn [id]
                (let [p (d/pull db '[:pokemon/id-pokemon :pokemon/collection-index
                                     :pokemon/hp-atual :pokemon/status
                                     {:pokemon/save [:save/key]}]
                                [:pokemon/id-pokemon id])]
                  (when (and (= id (:pokemon/id-pokemon p))
                             (= sk (get-in p [:pokemon/save :save/key]))
                             (some? (:pokemon/collection-index p)))
                    [id {:id-pokemon id :hp-atual (:pokemon/hp-atual p)
                         :status (:pokemon/status p)}]))))
        ids))

(defn- ->pokedex-entry
  [e]
  (when (present? e)
    (cond-> {:species (:pokedex-entry/species e)
             :seen (boolean (:pokedex-entry/seen e))
             :caught (boolean (:pokedex-entry/caught e))
             :seen-count (long (:pokedex-entry/seen-count e 0))
             :caught-count (long (:pokedex-entry/caught-count e 0))
             :max-level (long (:pokedex-entry/max-level e 0))
             :shiny-caught (long (:pokedex-entry/shiny-caught e 0))
             :raridade (or (:pokedex-entry/raridade e) "comum")
             :tipos (vec (:pokedex-entry/tipos e))}
      (:pokedex-entry/species e)
      (assoc :nome (str/capitalize (:pokedex-entry/species e))))))

(defn- query-pokedex
  [db save-key*]
  (->> (d/q '[:find (pull ?e [*])
              :in $ ?sk
              :where
              [?s :save/key ?sk]
              [?e :pokedex-entry/save ?s]]
            db save-key*)
       (map (comp ->pokedex-entry first))
       (remove nil?)
       (sort-by :species)
       vec))

(defn- pokedex-entity
  [db save-key* species]
  (when (and species (not (str/blank? (str species))))
    (d/pull db '[*] [:pokedex-entry/key (id/pokedex-entry-key save-key* species)])))

(defn- pokedex-seen-tx
  "Upsert avistamento: seen + seen-count."
  [db sk species]
  (let [prev (pokedex-entity db sk species)
        prev-count (long (or (when (present? prev) (:pokedex-entry/seen-count prev)) 0))]
    {:pokedex-entry/key (id/pokedex-entry-key sk species)
     :pokedex-entry/save [:save/key sk]
     :pokedex-entry/species (str species)
     :pokedex-entry/seen true
     :pokedex-entry/seen-count (inc prev-count)}))

(defn- pokedex-caught-tx
  "Upsert captura: seen+caught + contadores/nível/shiny/tipos/raridade."
  [db sk registro]
  (let [species (or (:species registro) (:nome registro))
        prev (pokedex-entity db sk species)
        prev-caught (long (or (when (present? prev) (:pokedex-entry/caught-count prev)) 0))
        prev-seen (long (or (when (present? prev) (:pokedex-entry/seen-count prev)) 0))
        prev-max (long (or (when (present? prev) (:pokedex-entry/max-level prev)) 0))
        prev-shiny (long (or (when (present? prev) (:pokedex-entry/shiny-caught prev)) 0))
        nivel (long (or (:nivel registro) (:level registro) 1))
        shiny? (boolean (or (:shiny registro) (:shiny? registro)))]
    (cond-> {:pokedex-entry/key (id/pokedex-entry-key sk species)
             :pokedex-entry/save [:save/key sk]
             :pokedex-entry/species (str species)
             :pokedex-entry/seen true
             :pokedex-entry/caught true
             :pokedex-entry/seen-count (max prev-seen 1)
             :pokedex-entry/caught-count (inc prev-caught)
             :pokedex-entry/max-level (max prev-max nivel)
             :pokedex-entry/shiny-caught (+ prev-shiny (if shiny? 1 0))
             :pokedex-entry/raridade (or (:raridade registro) "comum")}
      (seq (:tipos registro)) (assoc :pokedex-entry/tipos (vec (:tipos registro))))))

(defn- writer-fence-tx
  "CAS que exige save ativo + fence congelados (operações iniciadas em A
  falham após alternância para B)."
  [chat-id player-id writer-ctx]
  (let [pk (id/player-key chat-id player-id)]
    [[:db/cas [:player/key pk] :player/fence-generation
      (:fence-generation writer-ctx) (:fence-generation writer-ctx)]
     [:db/cas [:player/key pk] :player/active-save-id
      (:save-id writer-ctx) (:save-id writer-ctx)]]))

(defn- transact-with-writer!
  [conn writer-ctx build-tx]
  (let [{:keys [chat-id player-id save-id]} writer-ctx
        mission-instant (mission-events/*clock*)]
    (loop [attempt 0]
      (let [db (d/db conn)
            player (player-entity db chat-id player-id)
            save (save-entity db chat-id player-id save-id)]
        (when-not (present? player)
          (throw (err/error :player_not_found {:chat-id chat-id :player-id player-id})))
        (when-not (present? save)
          (throw (err/error :save_not_found {:save-id save-id})))
        (when (or (not= (:player/active-save-id player) save-id)
                  (not= (:player/fence-generation player) (:fence-generation writer-ctx)))
          (throw (err/error :stale_writer_fence
                            {:expected writer-ctx
                             :active (:player/active-save-id player)
                             :fence (:player/fence-generation player)})))
        (let [built (mission-events/attach db writer-ctx
                                           (build-tx db save) mission-instant)
              built (competitive-events/attach db writer-ctx built mission-instant)
              built (trainer-progression/enrich db built)
              built (adventure-activity/attach db writer-ctx built)
              tx (into (writer-fence-tx chat-id player-id writer-ctx) (:tx built))
              result (try
                       (d/transact conn {:tx-data tx})
                       {:ok true :value (:result built)}
                       (catch Exception ex
                         {:ok false :ex ex}))]
          (if (:ok result)
            (:value result)
            (let [ex (:ex result)]
              (cond
                (value-too-large? ex)
                (throw (err/error :datomic_value_too_large
                                  {:cause (ex-message ex)
                                   :attempt attempt
                                   :writer writer-ctx}))
                ;; Datoms contraditórios na mesma TX: retry não reconstrói a TX
                ;; (build-tx é puro sobre o mesmo db) — falha imediata e rastreável.
                (datoms-conflict-ex? ex)
                (throw (err/error :tx_datoms_conflict
                                  {:cause (ex-message ex)
                                   :attempt attempt
                                   :writer writer-ctx
                                   :conflicts (conflicting-add-assertions tx)}))
                (and (anomaly-conflict? ex) (< attempt max-cas-attempts))
                (recur (inc attempt))
                ;; Após esgotar retries: se o fence mudou, classifica stale
                ;; (mensagem melhor) em vez de conflitar genérico.
                :else
                (let [db2 (d/db conn)
                      player2 (player-entity db2 chat-id player-id)]
                  (if (or (not= (:player/active-save-id player2) save-id)
                          (not= (:player/fence-generation player2)
                                (:fence-generation writer-ctx)))
                    (throw (err/error :stale_writer_fence
                                      {:expected writer-ctx
                                       :active (:player/active-save-id player2)
                                       :fence (:player/fence-generation player2)
                                       :cause (ex-message ex)
                                       :attempt attempt}))
                    (throw (err/error :writer_fence_conflict
                                      {:cause (ex-message ex)
                                       :attempt attempt
                                       :writer writer-ctx}))))))))))))

(defn- query-inventory
  [db save-key*]
  (->> (d/q '[:find (pull ?i [*])
              :in $ ?sk
              :where
              [?s :save/key ?sk]
              [?i :inventory-item/save ?s]]
            db save-key*)
       (map (comp ->item first))
       vec))

(defn- receipt-entity
  [db operation-id]
  (d/pull db '[*] [:operation-receipt/id operation-id]))

(defn- ->receipt
  [e]
  (when (present? e)
    {:operation-id (:operation-receipt/id e)
     :kind (:operation-receipt/kind e)
     :channel (:operation-receipt/channel e)
     :payload-hash (:operation-receipt/payload-hash e)
     :player-key (:operation-receipt/player-key e)
     :save-id (:operation-receipt/save-id e)
     :summary (when-let [s (:operation-receipt/summary e)]
                (edn/read-string s))
     :duplicate true}))

(defn- resolve-receipt
  "Idempotência: mesmo hash → duplicate; hash diferente → erro."
  [e expected-hash operation-id]
  (when (present? e)
    (reward/assert-receipt-payload!
     (:operation-receipt/payload-hash e) expected-hash operation-id)
    (->receipt e)))

(defn- resolve-raid-capture-receipt
  "Recibos de captura de outras identidades não são consultáveis por operação."
  [e expected-hash operation-id writer-ctx]
  (when (present? e)
    (when-not (and (= (:operation-receipt/player-key e)
                      (id/player-key (:chat-id writer-ctx) (:player-id writer-ctx)))
                   (= (:operation-receipt/save-id e) (:save-id writer-ctx)))
      (throw (err/error :raid_capture_unavailable {})))
    (resolve-receipt e expected-hash operation-id)))

(defn- resolve-pvp-receipt
  "Recibo PvP duplicado + batalha reidratada do Datomic (para present HTTP)."
  [conn e expected-hash operation-id]
  (when-let [r (resolve-receipt e expected-hash operation-id)]
    (cond-> r
      (get-in r [:summary :battle-id])
      (assoc :battle (->battle (battle-entity (d/db conn) (get-in r [:summary :battle-id]))))
      (get-in r [:summary :rewards])
      (assoc :rewards (get-in r [:summary :rewards])))))

(defn- activate-save!*
  [conn chat-id player-id save-id]
  (model/validate-save-slot! save-id)
  (let [pk (id/player-key chat-id player-id)
        sk (id/save-key chat-id player-id save-id)]
    (loop [attempt 0]
      (let [db (d/db conn)
            player (player-entity db chat-id player-id)
            save (save-entity db chat-id player-id save-id)
            _ (when-not (present? player)
                (throw (err/error :player_not_found {:chat-id chat-id :player-id player-id})))
            _ (when-not (present? save)
                (throw (err/error :save_not_found {:save-id save-id})))
            active-bid (:player/active-battle-id player)
            _ (when (and active-bid
                         (not= (:player/active-save-id player) save-id))
                (let [b (battle-entity db active-bid)
                      state (when (present? b) (->battle b))]
                  (when (and state (or (:active? state) (:aguardando-captura? state)))
                    (throw (err/error :battle_pending
                                      {:battle-id active-bid
                                       :save-id (:battle/save-id b)
                                       :aguardando-captura? (boolean (:aguardando-captura? state))})))))
            changing-save? (not= (:player/active-save-id player) save-id)
            ;; A posse de território é a fonte da verdade, não um contador stale.
            defense-count (when changing-save? (count (gym-store/occupied-gym-ids db pk)))
            _ (when (and changing-save? (pos? defense-count))
                (throw (err/error :gym_defense_pending
                                  {:count defense-count
                                   :active-save (:player/active-save-id player)})))
            decision (model/assert-activate
                      {:active-save-id (:player/active-save-id player)
                       :fence-generation (:player/fence-generation player)}
                      save-id)]
        (if (= :noop (:action decision))
          {:status :already-active
           :active-save-id save-id
           :fence-generation (:fence-generation decision)}
          (let [expected-fence (long (:expected-fence decision 0))
                next-fence (long (:next-fence decision (inc expected-fence)))
                tx [[:db/cas [:player/key pk] :player/fence-generation
                     expected-fence next-fence]
                    [:db/add [:player/key pk] :player/active-save-id save-id]
                    ;; CAS mantém a decisão/contagem ligada ao mesmo snapshot
                    ;; e corrige cache antigo apenas dentro desta operação normal.
                    (gym-store/defense-count-cas db pk defense-count)]
                result (try
                         {:ok true
                          :value (do
                                   (d/transact conn {:tx-data tx})
                                   {:status (if (= :set-initial (:action decision))
                                              :activated :switched)
                                    :active-save-id save-id
                                    :from (:from decision)
                                    :fence-generation next-fence
                                    :save-key sk})}
                         (catch Exception ex
                           {:ok false :ex ex}))]
            (if (:ok result)
              (:value result)
              (let [ex (:ex result)]
                (if (and (anomaly-conflict? ex) (< attempt max-cas-attempts))
                  (recur (inc attempt))
                  (throw (err/error :activate_conflict
                                    {:cause (ex-message ex)
                                     :attempt attempt
                                     :target save-id})))))))))))

(defn- reward-tx-data
  [db request save channel payload-hash]
  (let [{:keys [operation-id chat-id player-id save-id
                coins-delta pokemon item]} request
        pk (id/player-key chat-id player-id)
        sk (id/save-key chat-id player-id save-id)
        rev (long (:save/revision save 0))
        xp (long (:save/trainer-xp save 0))
        level (long (:save/trainer-level save 1))
        delta (long (or coins-delta 0))
        xp-delta (long (or (:trainer-xp-delta request) 0))
        coin-part (economy-store/apply-delta-tx
                   {:sk sk :save save :delta delta
                    :operation-id operation-id
                    :source (if (= channel "admin") "admin" "reward")
                    :role "primary"})
        next-xp (+ xp xp-delta)
        next-level (long (or (:trainer-level request) level))
        poke pokemon
        poke-key (or (:key poke) (when poke (str operation-id ":pokemon")))
        item-id (:item-id item)
        item-qty (long (or (:qty item) 0))
        summary (model/reward-summary
                 {:coins-delta delta
                  :pokemon-key poke-key
                  :species (:species poke)
                  :shiny (:shiny poke)
                  :item-id item-id
                  :item-qty item-qty})
        base (into [{:operation-receipt/id operation-id
                     :operation-receipt/kind "reward"
                     :operation-receipt/channel channel
                     :operation-receipt/payload-hash payload-hash
                     :operation-receipt/player-key pk
                     :operation-receipt/save-id save-id
                     :operation-receipt/summary (pr-str summary)}
                    [:db/cas [:save/key sk] :save/revision rev (inc rev)]
                    [:db/add [:save/key sk] :save/trainer-xp next-xp]
                    [:db/add [:save/key sk] :save/trainer-level next-level]]
                   (:tx coin-part))
        with-poke (if-not poke
                    base
                    (conj base
                          {:pokemon/key poke-key
                           :pokemon/save [:save/key sk]
                           :pokemon/species (:species poke)
                           :pokemon/nickname (or (:nickname poke) (:species poke))
                           :pokemon/shiny (boolean (:shiny poke))
                           :pokemon/xp (long (or (:xp poke) 0))
                           :pokemon/level (long (or (:level poke) 1))
                           :pokemon/in-party (boolean (get poke :in-party true))}
                          {:pokedex-entry/key (id/pokedex-entry-key sk (:species poke))
                           :pokedex-entry/save [:save/key sk]
                           :pokedex-entry/species (:species poke)
                           :pokedex-entry/seen true
                           :pokedex-entry/caught true}))
        with-item (if-not (and item-id (not (zero? item-qty)))
                    with-poke
                    (let [ik (id/inventory-item-key sk item-id)
                          cur (d/pull db '[:inventory-item/qty] [:inventory-item/key ik])
                          old-qty (long (:inventory-item/qty cur 0))
                          next-qty (+ old-qty item-qty)]
                      (when (neg? next-qty)
                        (throw (err/error :insufficient_item
                                          {:item-id item-id :qty old-qty :delta item-qty})))
                      (conj with-poke
                            {:inventory-item/key ik
                             :inventory-item/save [:save/key sk]
                             :inventory-item/item-id item-id
                             :inventory-item/qty next-qty})))]
    {:tx with-item :summary summary}))

(defn- admin-seed-reward!*
  "Seed/harness: sem fence; com payload-hash."
  [conn request]
  (let [payload (reward/reward-payload request)
        phash (reward/payload-hash payload)
        {:keys [operation-id chat-id player-id save-id]} request
        existing (receipt-entity (d/db conn) operation-id)]
    (or (resolve-receipt existing phash operation-id)
        (loop [attempt 0]
          (let [db (d/db conn)
                again (receipt-entity db operation-id)]
            (or (resolve-receipt again phash operation-id)
                (let [save (save-entity db chat-id player-id save-id)
                      _ (when-not (present? save)
                          (throw (err/error :save_not_found {:save-id save-id})))
                      {:keys [tx summary]} (reward-tx-data db request save "admin" phash)
                      result (try
                               (d/transact conn {:tx-data tx})
                               {:ok true
                                :value {:operation-id operation-id
                                        :duplicate false
                                        :channel "admin"
                                        :payload-hash phash
                                        :summary summary
                                        :save (->save (save-entity (d/db conn) chat-id player-id save-id))}}
                               (catch Exception ex
                                 {:ok false :ex ex}))]
                  (if (:ok result)
                    (:value result)
                    (let [ex (:ex result)
                          dup (receipt-entity (d/db conn) operation-id)]
                      (cond
                        (present? dup)
                        (resolve-receipt dup phash operation-id)

                        (and (anomaly-conflict? ex) (< attempt max-cas-attempts))
                        (recur (inc attempt))

                        :else
                        (throw (err/error :reward_conflict
                                          {:cause (ex-message ex)
                                           :operation-id operation-id}))))))))))))

(defn- apply-gameplay-reward!*
  "Gameplay: fence+ativo na mesma TX; payload-hash no recibo."
  [conn writer-ctx request]
  (let [full (merge request
                    (select-keys writer-ctx
                                 [:chat-id :player-id :save-id :fence-generation]))
        payload (reward/reward-payload full)
        phash (reward/payload-hash payload)
        operation-id (:operation-id full)
        existing (receipt-entity (d/db conn) operation-id)]
    (or (resolve-receipt existing phash operation-id)
        (try
          (transact-with-writer!
           conn writer-ctx
           (fn [db save]
             (let [{:keys [tx summary]} (reward-tx-data db full save "gameplay" phash)]
               {:tx tx
                :result {:operation-id operation-id
                         :duplicate false
                         :channel "gameplay"
                         :payload-hash phash
                         :summary summary}})))
          (catch Exception ex
            (let [dup (receipt-entity (d/db conn) operation-id)]
              (if (present? dup)
                (resolve-receipt dup phash operation-id)
                (throw ex))))))))

(defn- load-raid
  [db raid-id]
  (let [e (d/pull db '[*] [:raid/id raid-id])]
    (when (present? e)
      (let [parts (->> (d/q '[:find (pull ?p [*])
                              :in $ ?rid
                              :where [?p :raid-participant/raid-id ?rid]]
                            db raid-id)
                       (map (comp #(raid-store/participant->map % edn-read present?)
                                  first))
                       (filter some?)
                       vec)
            caps (->> (d/q '[:find (pull ?x [*])
                             :in $ ?rid
                             :where [?x :raid-capture/raid-id ?rid]]
                           db raid-id)
                      (map (fn [[x]]
                             [(:raid-capture/player-id x)
                              {:tentativas (long (:raid-capture/tentativas x 0))
                               :capturou (boolean (:raid-capture/capturou x))
                               :liberou (boolean (:raid-capture/liberou x))
                               :frambo-preparada
                               (boolean (:raid-capture/frambo-preparada x))
                               :frambo-item (:raid-capture/frambo-item x)
                               :frambo-tentativa (:raid-capture/frambo-tentativa x)}])))]
        (raid-store/raid->map e parts caps edn-read present?)))))

(defn- ensure-chat-raid-pointer!
  "Garante entidade do ponteiro (sem raid-id) para CAS nil→id na abertura."
  [conn chat-id]
  (let [e (d/pull (d/db conn) '[*] [:chat-active-raid/chat-id chat-id])]
    (when-not (present? e)
      (try
        (d/transact conn {:tx-data [{:chat-active-raid/chat-id chat-id}]})
        (catch Exception ex
          (when-not (err/conflict? ex)
            (throw ex)))))))

(defn- expire-raid-lobby-conn!
  "Eager expire de lobby vencido no chat (sem timer em memória)."
  ([conn chat-id agora]
   (expire-raid-lobby-conn! conn chat-id agora nil))
  ([conn chat-id agora announce-texto]
   (let [agora (long (or agora (System/currentTimeMillis)))
         db (d/db conn)
         ptr (d/pull db '[*] [:chat-active-raid/chat-id chat-id])
         raid (when (and (present? ptr) (:chat-active-raid/raid-id ptr))
                (load-raid db (:chat-active-raid/raid-id ptr)))]
     (when raid
       (let [built (raid-store/build-expire-lobby-tx
                    (cond-> {:raid raid :agora agora}
                      announce-texto (assoc :announce-texto announce-texto)))]
         (when (seq (:tx built))
           (try
             (d/transact conn {:tx-data (:tx built)})
             (catch Exception ex
               (when-not (err/conflict? ex) (throw ex)))))
         (or (load-raid (d/db conn) (:raid-id raid))
             (:raid (:result built))))))))

(defn- load-intent
  "Próximo slot planejado (categoria/lembretes) — receipt sem migration."
  [db chat-id]
  (let [e (receipt-entity db (raid-auto/intent-receipt-id chat-id))]
    (when (present? e)
      (let [s (:summary (->receipt e))]
        (when (map? s)
          {:next-at (when-let [n (:next-at s)] (long n))
           :categoria (when-let [c (:categoria s)] (str c))
           :reminders? (boolean (:reminders? s))})))))

(defn- load-cadence
  "Overrides de cadência (intervalos + daily-limit + janela 12.8.2) — receipt opcional."
  [db chat-id]
  (let [e (receipt-entity db (raid-auto/cadence-receipt-id chat-id))]
    (when (present? e)
      (let [s (:summary (->receipt e))]
        (when (map? s)
          (cond-> {}
            (or (:category-intervals s)
                (and (map? s) (contains? s "raro")))
            (assoc :category-intervals
                   (raid-auto/normalize-category-intervals
                    (or (:category-intervals s) s)))
            (some? (:daily-limit s))
            (assoc :daily-limit (long (:daily-limit s)))
            (some? (:special-reserve s))
            (assoc :special-reserve (long (:special-reserve s)))
            (some? (:distribution s))
            (assoc :distribution (raid-auto/normalize-distribution (:distribution s)))
            (some? (:window-start-hour s))
            (assoc :window-start-hour (long (:window-start-hour s)))
            (some? (:window-end-hour s))
            (assoc :window-end-hour (long (:window-end-hour s)))
            (some? (:timezone s))
            (assoc :timezone (str (:timezone s)))))))))

(defn- enrich-schedule
  "Mescla intent + cadence no mapa da agenda (campos não-schema)."
  [db schedule]
  (when schedule
    (let [chat-id (:chat-id schedule)
          intent (load-intent db chat-id)
          cadence (load-cadence db chat-id)
          intent-match? (and intent
                             (= (long (:next-at schedule 0))
                                (long (:next-at intent 0))))]
      (cond-> schedule
        (:category-intervals cadence)
        (assoc :category-intervals (:category-intervals cadence))
        (some? (:daily-limit cadence))
        (assoc :daily-limit (:daily-limit cadence))
        (some? (:special-reserve cadence))
        (assoc :special-reserve (:special-reserve cadence))
        (:distribution cadence)
        (assoc :distribution (:distribution cadence))
        (some? (:window-start-hour cadence))
        (assoc :window-start-hour (:window-start-hour cadence))
        (some? (:window-end-hour cadence))
        (assoc :window-end-hour (:window-end-hour cadence))
        (:timezone cadence)
        (assoc :timezone (:timezone cadence))
        intent-match?
        (assoc :next-categoria (:categoria intent)
               :next-reminders? (boolean (:reminders? intent)))))))

(defn- auto-spawns-on-day
  "Spawns auto no dia BRT de `agora` → {:count :specials :rows}."
  [db chat-id agora]
  (let [day (raid-auto/day-key-brt agora)
        rows (->> (d/q '[:find ?criada ?chefe
                         :in $ ?chat
                         :where
                         [?e :raid/chat-id ?chat]
                         [?e :raid/origem "auto"]
                         [?e :raid/criada-em ?criada]
                         [?e :raid/chefe-edn ?chefe]]
                       db (str chat-id))
                  (keep (fn [[criada raw]]
                          (when (= day (raid-auto/day-key-brt criada))
                            (let [c (edn-read raw)
                                  cat (str (or (:raridade c) (get c "raridade") "raro"))]
                              {:at (long criada) :categoria cat}))))
                  vec)]
    {:count (count rows)
     :specials (count (filter #(raid-auto/special-category? (:categoria %)) rows))
     :rows rows}))

(defn- load-schedule
  [db chat-id]
  (enrich-schedule
   db
   (raid-store/schedule->map
    (d/pull db '[*] [:raid-auto-schedule/chat-id chat-id])
    present?)))

(defn- last-auto-by-categoria
  "Último criada-em por raridade do chefe (raids auto). Sem migration."
  [db chat-id]
  (->> (d/q '[:find ?criada ?chefe
              :in $ ?chat
              :where
              [?e :raid/chat-id ?chat]
              [?e :raid/origem "auto"]
              [?e :raid/criada-em ?criada]
              [?e :raid/chefe-edn ?chefe]]
            db (str chat-id))
       (reduce
        (fn [acc [criada raw]]
          (let [c (edn-read raw)
                cat (str (or (:raridade c) (get c "raridade") "raro"))
                prev (get acc cat)]
            (if (or (nil? prev) (> (long criada) (long prev)))
              (assoc acc cat (long criada))
              acc)))
        {})))

(defn- due-schedule-chats
  [db agora limit]
  (->> (d/q '[:find ?chat
              :in $ ?agora
              :where
              [?e :raid-auto-schedule/enabled true]
              [?e :raid-auto-schedule/chat-id ?chat]
              [?e :raid-auto-schedule/next-at ?n]
              [(<= ?n ?agora)]]
            db (long agora))
       (map first)
       (sort)
       (take (long limit))
       vec))

(defn- outbox-entity
  [db event-id]
  (when (string? event-id)
    (d/pull db '[*] [:pokemon-outbox/id event-id])))

(defn- outbox-exists?
  "True se o id já foi materializado (pendente ou acked) — base da idempotência."
  [db event-id]
  (let [e (outbox-entity db event-id)]
    (boolean (and (present? e) (:pokemon-outbox/id e)))))

(defn- reminder-candidate-chats
  "Agendas enabled com next-at no futuro e dentro da janela máxima de lembrete (30 min)."
  [db agora limit]
  (let [agora (long agora)
        horizon (+ agora raid-auto/reminder-offset-30-ms)]
    (->> (d/q '[:find ?chat
                :in $ ?agora ?horizon
                :where
                [?e :raid-auto-schedule/enabled true]
                [?e :raid-auto-schedule/chat-id ?chat]
                [?e :raid-auto-schedule/next-at ?n]
                [(< ?agora ?n)]
                [(<= ?n ?horizon)]]
              db agora horizon)
         (map first)
         (sort)
         (take (long limit))
         vec)))

(defn- intent-planning-candidate-chats
  "12.7.3: enabled com next-at futuro dentro do lead de planejamento (antes de T-30)."
  [db agora limit]
  (let [agora (long agora)
        horizon (+ agora raid-auto/intent-planning-lead-ms)]
    (->> (d/q '[:find ?chat
                :in $ ?agora ?horizon
                :where
                [?e :raid-auto-schedule/enabled true]
                [?e :raid-auto-schedule/chat-id ?chat]
                [?e :raid-auto-schedule/next-at ?n]
                [(< ?agora ?n)]
                [(<= ?n ?horizon)]]
              db agora horizon)
         (map first)
         (sort)
         (take (long limit))
         vec)))

(defn- ensure-intent-for-chat!
  "Persiste intent do slot atual sem spawn. Idempotente; não re-sorteia se já
   houver next-categoria (intent match ou reserva explícita)."
  [conn chat-id agora]
  (let [db (d/db conn)
        schedule (or (load-schedule db chat-id)
                     (raid-auto/default-schedule chat-id agora))]
    (if-not (raid-auto/needs-intent-planning? schedule agora)
      {:acao :noop :chat-id chat-id}
      (let [last-by (last-auto-by-categoria db chat-id)
            day-stats (auto-spawns-on-day db chat-id agora)
            intent (raid-auto/plan-slot-intent
                    schedule last-by
                    (cond-> {:spawns-today (:count day-stats)
                             :specials-today (:specials day-stats)}
                      (:category-intervals schedule)
                      (assoc :category-intervals (:category-intervals schedule))
                      (some? (:daily-limit schedule))
                      (assoc :daily-limit (:daily-limit schedule))
                      (some? (:special-reserve schedule))
                      (assoc :special-reserve (:special-reserve schedule))))
            intent-exists? (present?
                            (receipt-entity
                             db (raid-auto/intent-receipt-id chat-id)))
            tx (raid-store/intent-receipt-tx chat-id intent intent-exists?)]
        (if (nil? tx)
          {:acao :noop :chat-id chat-id}
          (do
            (d/transact conn {:tx-data [tx]})
            (raid-auto-log/emit!
             :raid_auto_intent_planned
             {:chat-id chat-id
              :next-at (:next-at intent)
              :due-at (:next-at intent)
              :result (if (:reminders? intent) "special" "easy")})
            {:acao :planned
             :chat-id chat-id
             :intent intent
             :next-categoria (:categoria intent)
             :next-reminders? (:reminders? intent)}))))))
(defn- pending-reminder-outbox-ids
  [db]
  (->> (d/q '[:find ?id ?k
              :where
              [?e :pokemon-outbox/id ?id]
              [?e :pokemon-outbox/kind ?k]]
            db)
       (keep (fn [[id kind]]
               (let [e (outbox-entity db id)]
                 (when (and (present? e)
                            (nil? (:pokemon-outbox/acked-at e))
                            (raid-auto/reminder-kind? kind))
                   id))))
       vec))

(defn- reminder-still-valid?
  [db chat-id due-at]
  (let [sch (load-schedule db chat-id)]
    (boolean
     (and sch
          (:enabled sch)
          (= (long due-at) (long (:next-at sch 0)))))))

(defn- ack-outbox-now!
  [conn event-id agora]
  (let [db (d/db conn)
        e (outbox-entity db event-id)]
    (when (and (present? e)
               (:pokemon-outbox/id e)
               (nil? (:pokemon-outbox/acked-at e)))
      (try
        (d/transact conn {:tx-data
                          [[:db/add [:pokemon-outbox/id event-id]
                            :pokemon-outbox/acked-at (long agora)]]})
        true
        (catch Exception _
          false)))))

(defn- suppress-stale-reminders!
  "Se agenda desligada ou next-at mudou, não entrega lembretes órfãos pendentes."
  [conn agora]
  (let [db (d/db conn)]
    (->> (pending-reminder-outbox-ids db)
         (keep (fn [event-id]
                 (when-let [parsed (raid-auto/parse-reminder-id event-id)]
                   (when-not (reminder-still-valid? db (:chat-id parsed) (:due-at parsed))
                     (when (ack-outbox-now! conn event-id agora)
                       (raid-auto-log/emit!
                        :raid_auto_reminder_suppressed
                        {:chat-id (:chat-id parsed)
                         :due-at (:due-at parsed)
                         :offset-ms (:offset-ms parsed)
                         :event-id event-id
                         :result "stale"})
                       {:event-id event-id
                        :chat-id (:chat-id parsed)
                        :acao :suppressed})))))
         vec)))

(defn- emit-reminders-for-chat!
  [conn chat-id agora]
  (let [db (d/db conn)
        schedule (or (load-schedule db chat-id)
                     (raid-auto/default-schedule chat-id agora))
        day-stats (auto-spawns-on-day db chat-id agora)
        plans (raid-auto/plan-reminders
               schedule agora
               {:spawns-today (:count day-stats)
                :specials-today (:specials day-stats)})]
    (->> plans
         (mapv
          (fn [plan]
            (if (outbox-exists? (d/db conn) (:event-id plan))
              (do
                (raid-auto-log/emit!
                 :raid_auto_reminder
                 {:chat-id chat-id :event-id (:event-id plan)
                  :due-at (:due-at plan) :offset-ms (:offset-ms plan)
                  :kind (:kind plan) :result "duplicate"})
                {:acao :remind :chat-id chat-id :duplicate true
                 :outbox-id (:event-id plan) :kind (:kind plan)
                 :due-at (:due-at plan) :offset-ms (:offset-ms plan)})
              (let [built (raid-store/build-reminder-outbox-tx
                           {:plan plan :agora agora})]
                (try
                  (d/transact conn {:tx-data (:tx built)})
                  (raid-auto-log/emit!
                   :raid_auto_reminder
                   {:chat-id chat-id :event-id (:event-id plan)
                    :due-at (:due-at plan) :offset-ms (:offset-ms plan)
                    :kind (:kind plan) :result "enqueued"})
                  (assoc (:result built) :duplicate false)
                  (catch Exception ex
                    (if (outbox-exists? (d/db conn) (:event-id plan))
                      {:acao :remind :chat-id chat-id :duplicate true
                       :outbox-id (:event-id plan) :kind (:kind plan)
                       :due-at (:due-at plan) :offset-ms (:offset-ms plan)}
                      (throw ex)))))))))))

(defn- active-raid-chats
  [db]
  (->> (d/q '[:find ?chat
              :where
              [?e :chat-active-raid/chat-id ?chat]
              [?e :chat-active-raid/raid-id _]]
            db)
       (map first)
       vec))

(defn- recent-auto-boss-species
  "Espécies dos últimos spawns auto do chat (anti-repetição sem migration)."
  [db chat-id limit]
  (->> (d/q '[:find ?criada ?chefe
              :in $ ?chat
              :where
              [?e :raid/chat-id ?chat]
              [?e :raid/origem "auto"]
              [?e :raid/criada-em ?criada]
              [?e :raid/chefe-edn ?chefe]]
            db (str chat-id))
       (sort-by first >)
       (take (long limit))
       (keep (fn [[_ raw]]
               (let [c (edn-read raw)]
                 (some-> (or (:species c) (get c "species")) str))))
       vec))

(defn- spawn-auto-for-chat!
  [conn chat-id agora]
  (ensure-chat-raid-pointer! conn chat-id)
  (loop [attempt 0]
    (let [db (d/db conn)
          schedule (or (load-schedule db chat-id)
                       (raid-auto/default-schedule chat-id agora))
          ptr (d/pull db '[*] [:chat-active-raid/chat-id chat-id])
          rid (when (present? ptr) (:chat-active-raid/raid-id ptr))
          active (when rid (load-raid db rid))
          recent (recent-auto-boss-species db chat-id raid-boss/recent-window-default)
          last-by (last-auto-by-categoria db chat-id)
          day-stats (auto-spawns-on-day db chat-id agora)
          plan (raid-auto/plan-spawn
                schedule active agora
                (cond-> {:recent-species recent
                         :last-by-categoria last-by
                         :spawns-today (:count day-stats)
                         :specials-today (:specials day-stats)}
                  (:category-intervals schedule)
                  (assoc :category-intervals (:category-intervals schedule))
                  (some? (:daily-limit schedule))
                  (assoc :daily-limit (:daily-limit schedule))
                  (some? (:special-reserve schedule))
                  (assoc :special-reserve (:special-reserve schedule))
                  (:next-categoria schedule)
                  (assoc :forced-categoria (:next-categoria schedule)
                         :preserve-next-categoria (:next-categoria schedule))))]
      (if (contains? #{:noop :skip-disabled} (:acao plan))
        {:acao (:acao plan) :chat-id chat-id}
        (let [spawn-id (:spawn-id plan)
              existing (when spawn-id (receipt-entity db spawn-id))]
          (if (present? existing)
            ;; Retry/timeout após TX confirmada: não avança agenda de novo.
            (let [kind (:operation-receipt/kind existing)
                  summary (:summary (->receipt existing))
                  acao (case kind
                         "raid-auto-skip" :skip-busy
                         "raid-auto-skip-cap" :skip-daily-cap
                         "raid-auto-skip-outside-window" :skip-outside-window
                         "raid-auto-skip-missed" :skip-missed
                         :spawn)
                  out {:acao acao
                       :chat-id chat-id
                       :duplicate true
                       :spawn-id spawn-id
                       :due-at (:due-at plan)
                       :raid-id (:raid-id summary)
                       :confirmed true}]
              (raid-auto-log/emit!
               (case acao
                 :skip-busy :raid_auto_skip
                 :skip-daily-cap :raid_auto_skip_cap
                 :skip-outside-window :raid_auto_skip_outside_window
                 :skip-missed :raid_auto_skip_missed
                 :raid_auto_spawn)
               {:chat-id chat-id :spawn-id spawn-id :due-at (:due-at plan)
                :raid-id (:raid-id out) :result "duplicate"})
              out)
              (let [announce (when (= :spawn (:acao plan))
                             (raid-auto/format-opened
                              {:ginasio (:ginasio plan)
                               :nome-ginasio (:nome-ginasio plan)
                               :liga (:liga plan)
                               :chefe (:chefe plan)
                               :boss-categoria (:boss-categoria plan)
                               :lobby (:lobby plan)
                               :min-jogadores (:min-jogadores plan)
                               :recomendados (:recomendados plan)
                               :max-jogadores (:max-jogadores plan)
                               :lobby-minutos (get-in plan [:lobby :minutos])
                               :criada-em agora
                               :expira (+ agora (long (:duracao-ms plan
                                                                  raid-domain/duracao-inscricoes)))}))
                  intent-exists? (present?
                                  (receipt-entity
                                   db (raid-auto/intent-receipt-id chat-id)))
                  built (raid-store/build-auto-spawn-tx
                         {:plan plan :schedule schedule :active-raid active
                          :announce-texto announce :agora agora
                          :intent-exists? intent-exists?})]
              (if (empty? (:tx built))
                (assoc (:result built) :chat-id chat-id)
                (let [tx-result
                      (try
                        (d/transact conn {:tx-data (:tx built)})
                        {:ok true}
                        (catch Exception ex
                          {:ok false :ex ex}))]
                  (if (:ok tx-result)
                    (let [out (assoc (:result built) :chat-id chat-id
                                     :due-at (:due-at plan)
                                     :confirmed true)]
                      (raid-auto-log/emit!
                       (case (:acao out)
                         :skip-busy :raid_auto_skip
                         :skip-daily-cap :raid_auto_skip_cap
                         :skip-outside-window :raid_auto_skip_outside_window
                         :skip-missed :raid_auto_skip_missed
                         :raid_auto_spawn)
                       {:chat-id chat-id
                        :spawn-id spawn-id
                        :due-at (:due-at plan)
                        :raid-id (get-in out [:raid :raid-id])
                        :next-at (get-in out [:schedule :next-at])
                        :spawns-today (:spawns-today plan)
                        :daily-limit (:daily-limit plan)
                        :result (name (:acao out))})
                      out)
                    (let [ex (:ex tx-result)]
                      ;; Conflito/incerto: NÃO avança agenda (TX rollback).
                      (if (and (err/conflict? ex) (< attempt 8))
                        (recur (inc attempt))
                        (let [dup (receipt-entity (d/db conn) spawn-id)]
                          (if (present? dup)
                            (let [summary (get-in (->receipt dup) [:summary])
                                  out {:acao :spawn :chat-id chat-id
                                       :duplicate true :spawn-id spawn-id
                                       :due-at (:due-at plan)
                                       :raid-id (:raid-id summary)
                                       :confirmed true}]
                              (raid-auto-log/emit!
                               :raid_auto_spawn
                               {:chat-id chat-id :spawn-id spawn-id
                                :due-at (:due-at plan) :raid-id (:raid-id out)
                                :result "duplicate_after_conflict"})
                              out)
                            (do
                              (raid-auto-log/emit!
                               :raid_auto_spawn
                               {:chat-id chat-id :spawn-id spawn-id
                                :due-at (:due-at plan)
                                :result "persist_failed"})
                              (throw ex))))))))))))))))

(defn- load-eggs-for-account
  [db account-key]
  (->> (d/q '[:find (pull ?e [*])
              :in $ ?ak
              :where [?e :egg/account-key ?ak]]
            db account-key)
       (map (comp #(adventure-store/egg-entity->map % edn-read present?) first))
       (filter some?)
       vec))

(defn- load-adventure
  [db chat-id player-id]
  (let [ak (id/adventure-account-key chat-id player-id)
        e (d/pull db adventure-store/account-pattern [:adventure-account/key ak])]
    (when (present? e)
      (adventure-store/merge-estado
       (dissoc (adventure-store/account-shell e edn-read present?) :persisted-receipts)
       (load-eggs-for-account db ak)))))

(defn- load-enfermaria
  [db save-key*]
  (->> (d/q '[:find (pull ?b [*])
              :in $ ?sk
              :where [?b :enfermaria-bed/save-key ?sk]]
            db save-key*)
       (map (fn [[e]]
              (let [poke (or (edn-read (:enfermaria-bed/pokemon-edn e)) {})
                    poke (cond-> poke
                           (:enfermaria-bed/origin-edn e)
                           (assoc :origin-edn (:enfermaria-bed/origin-edn e))
                           (:enfermaria-bed/legado-edn e)
                           (assoc :legado (edn-read (:enfermaria-bed/legado-edn e))))]
                {:bed-id (:enfermaria-bed/bed-id e)
                 :pokemon poke
                 :pronto-em (:enfermaria-bed/pronto-em e)})))
       vec))

(defn- return-due-joy!
  [conn {:keys [agora limit] :or {limit 32}}]
  (let [agora (long (or agora (System/currentTimeMillis)))
        due (d/q '[:find ?chat ?player ?slot (min ?pronto)
                   :in $ ?agora
                   :where
                   [?bed :enfermaria-bed/pronto-em ?pronto]
                   [(<= ?pronto ?agora)]
                   [?bed :enfermaria-bed/save-key ?sk]
                   [?save :save/key ?sk]
                   [?save :save/slot-id ?slot]
                   [?save :save/player ?p]
                   [?p :player/chat-id ?chat]
                   [?p :player/player-id ?player]]
                 (d/db conn) agora)]
    (reduce
     (fn [returned [chat-id player-id save-id _]]
       (let [db (d/db conn)
             save (save-entity db chat-id player-id save-id)
             sk (id/save-key chat-id player-id save-id)
             beds (load-enfermaria db sk)
             ready (filter #(<= (:pronto-em %) agora) beds)]
         (if (and (present? save) (seq ready))
           (let [phash (ops/payload-hash {:save-key sk :beds (sort (map :bed-id ready))})
                 {:keys [tx result]}
                 (adventure-store/build-joy-collect-tx
                  {:writer-ctx {:chat-id chat-id :player-id player-id :save-id save-id}
                   :request {:operation-id (str "joy-auto:" phash)
                             :payload-hash phash :agora agora}
                   :save save :colecao (query-collection db sk) :enfermaria beds
                   :pokemon-entity-map pokemon-entity-map})]
             (try
               ;; O tratamento pertence ao save de origem; o CAS de revisão do
               ;; coletor serializa com coleta manual, troca de save e outros writes.
               (d/transact conn {:tx-data (vec tx)})
               (+ returned (:n result))
               (catch Exception ex
                 (if (anomaly-conflict? ex)
                   returned
                   (throw ex)))))
           returned)))
     0 (take limit (sort-by peek due)))))

(defn- auto-hatch-deliverable?
  "O evento de outro save continua pendente, mas não ocupa a janela do poller."
  [db ev]
  (if-not (= "egg-auto-hatch" (:kind ev))
    true
    (when (and (id/valid-identity-part? (:chat-id ev))
               (id/valid-identity-part? (:player-id ev))
               (string? (:egg-id ev)) (not (str/blank? (:egg-id ev))))
      (let [egg (d/pull db [:egg/state :egg/save-id :egg/account-key :egg/points :egg/points-goal] [:egg/id (:egg-id ev)])
            player (player-entity db (:chat-id ev) (:player-id ev))
            sealed (:egg/save-id egg)]
        (and (= (:egg/account-key egg) (id/adventure-account-key (:chat-id ev) (:player-id ev)))
             (or (= "hatched" (:egg/state egg))
                 (and (id/valid-slot-id? sealed)
                      (contains? #{"incubating" "ready-to-hatch" "delivery-pending"} (:egg/state egg))
                      (pos? (long (:egg/points-goal egg 0)))
                      (>= (long (:egg/points egg 0)) (long (:egg/points-goal egg 0)))
                      (= sealed (:player/active-save-id player))
                      (or (nil? (:save-id ev)) (= sealed (:save-id ev))))))))))

(defn- reconcile-egg-auto-hatch-outbox!
  "Recupera ovos prontos sem evento (inclusive ACK antigo de chat bloqueado).
   Não concede PI nem cria Pokémon: a entrega segue o writer/hatch canônico."
  [conn {:keys [agora limit blocked-chat-ids blocks-ok?]
         :or {limit 32 blocks-ok? false}}]
  (if-not (and blocks-ok? (egg-activity/auto-hatch-enabled?))
    0
    (let [agora (long (or agora (System/currentTimeMillis)))
          blocked (set blocked-chat-ids)
          snapshot (d/db conn)
          ;; Só ovos com a meta de PI atingida e ainda não entregues.
          candidates (d/q '[:find ?egg-id ?chat ?player ?save
                            :where
                            [?e :egg/id ?egg-id]
                            (or [?e :egg/state "incubating"]
                                [?e :egg/state "ready-to-hatch"])
                            [?e :egg/points ?points]
                            [?e :egg/points-goal ?goal]
                            [(> ?goal 0)]
                            [(>= ?points ?goal)]
                            [?e :egg/save-id ?save]
                            [?e :egg/account-key ?ak]
                            [?a :adventure-account/key ?ak]
                            [?a :adventure-account/chat-id ?chat]
                            [?a :adventure-account/player-id ?player]
                            [?p :player/key ?ak]
                            [?p :player/active-save-id ?save]]
                          snapshot)
          needs-event? (fn [[egg-id chat _ _]]
                         (when-not (contains? blocked chat)
                           (let [e (d/pull snapshot '[*]
                                           [:pokemon-outbox/id (str "egg-auto-hatch:" egg-id)])]
                             (or (not (present? e)) (some? (:pokemon-outbox/acked-at e))))))]
      (reduce
       (fn [n [egg-id chat player save]]
         (let [db (d/db conn)
               egg (adventure-store/egg-entity->map
                    (d/pull db '[*] [:egg/id egg-id]) edn-read present?)
               player-entity* (player-entity db chat player)
               oid (str "egg-auto-hatch:" egg-id)
               outbox (d/pull db '[*] [:pokemon-outbox/id oid])]
           (if (and egg
                    (contains? #{:incubating :ready-to-hatch} (:state egg))
                    (pos? (:points-goal egg))
                    (>= (:points egg) (:points-goal egg))
                    (= save (:save-id egg) (:player/active-save-id player-entity*))
                    (or (not (present? outbox)) (some? (:pokemon-outbox/acked-at outbox))))
             (try
               (d/transact conn
                           {:tx-data (cond-> [[:db/cas [:egg/id egg-id] :egg/revision
                                              (:revision egg) (:revision egg)]
                                             [:db/cas [:player/key (id/player-key chat player)]
                                              :player/fence-generation
                                              (:player/fence-generation player-entity*)
                                              (:player/fence-generation player-entity*)]
                                             (adventure-store/auto-hatch-outbox-entity
                                              chat player egg agora)]
                                       (:pokemon-outbox/acked-at outbox)
                                       (conj [:db/retract [:pokemon-outbox/id oid]
                                              :pokemon-outbox/acked-at
                                              (:pokemon-outbox/acked-at outbox)]))})
               (inc n)
               (catch Exception ex
                 (if (anomaly-conflict? ex) n (throw ex))))
             n)))
       0 (take (max 0 (min 100 (long limit)))
               (sort-by first (filter needs-event? candidates)))))))

(defn- clear-chat-wild-tx
  "Remove trava de caça do chat se ainda apontar para esta batalha."
  [db chat-id battle-id]
  (let [g (d/pull db '[*] [:group/chat-id chat-id])]
    (when (and (present? g) (= battle-id (:group/active-wild-battle-id g)))
      (cond-> []
        (:group/active-wild-battle-id g)
        (conj [:db/retract [:group/chat-id chat-id] :group/active-wild-battle-id battle-id])
        (:group/active-wild-player-id g)
        (conj [:db/retract [:group/chat-id chat-id] :group/active-wild-player-id
               (:group/active-wild-player-id g)])))))

(defn- run-mission-operation!*
  [conn writer kind request]
  (mission-economy-app/validate! writer request)
  (when (= kind :gift) (mission-economy-app/validate-gift! writer request))
  (let [{:keys [chat-id player-id save-id]} writer
        operation-id (:operation-id request)
        payload (merge {:kind kind :chat-id chat-id :player-id player-id :save-id save-id}
                       (select-keys request [:period :target-player-id]))
        phash (reward/payload-hash payload)
        recover (fn [db]
                  (let [receipt (receipt-entity db operation-id)]
                    (when (present? receipt)
                      (when-not (and (= (id/player-key chat-id player-id) (:operation-receipt/player-key receipt))
                                     (= save-id (:operation-receipt/save-id receipt)))
                        (throw (err/error :operation_forbidden {:operation-id operation-id})))
                      (reward/assert-receipt-payload! (:operation-receipt/payload-hash receipt) phash operation-id)
                      (let [result (:result (edn-read (:operation-receipt/summary receipt)))]
                        (when-not result (throw (err/error :receipt_payload_mismatch {:operation-id operation-id})))
                        (assoc result :duplicate true)))))]
    (or (recover (d/db conn))
        (let [instant (mission-events/*clock*)
              target (when (= kind :gift) (mission-economy/freeze-target (d/db conn) chat-id (:target-player-id request)))
              _ (when (= kind :gift)
                  (when-not (some #(and (= "cartao-presente" (:item-id %)) (pos? (:qty %)))
                                  (query-inventory (d/db conn) (id/save-key chat-id player-id save-id)))
                    (throw (err/error :insufficient_item {:item-id "cartao-presente"})))
                  (provisioning/ensure-recipient! conn chat-id (:target-player-id request)))
              draw (memoize (fn [_ n] (mission-economy/*rand-int* n)))]
          (try
            (transact-with-writer!
             conn writer
             (fn [db save]
               (when (recover db)
                 (throw (err/error :mission_operation_already_recorded {:operation-id operation-id})))
               (mission-economy/build {:db db :writer writer :kind kind :save save
                                       :request (assoc request :payload-hash phash)
                                       :instant instant :target target :draw draw
                                       :inventory-query query-inventory :adjust inventory-adjust-tx})))
            (catch Exception ex
              (or (recover (d/db conn)) (throw ex))))))))

(defn- rename-save!*
  [conn {:keys [chat-id player-id save-id display-name expected-fence-generation operation-id]}]
  (model/validate-save-slot! save-id)
  (let [name (model/validate-save-display-name! display-name)
        pk (id/player-key chat-id player-id)
        sk (id/save-key chat-id player-id save-id)]
    (loop [attempt 0]
      (let [db (d/db conn)
            player (player-entity db chat-id player-id)
            save (save-entity db chat-id player-id save-id)]
        (when-not (present? player)
          (throw (err/error :player_not_found {:chat-id chat-id :player-id player-id})))
        (when-not (present? save)
          (throw (err/error :save_not_found {:save-id save-id})))
        ;; Unicidade revalidada sob o snapshot atual (corrida entre renames).
        (model/assert-display-name-available!
         (mapv ->save (save-entities db chat-id player-id))
         save-id name)
        (let [fence (long (:player/fence-generation player 0))
              expected (if (some? expected-fence-generation)
                         (long expected-fence-generation)
                         fence)]
          (when (not= expected fence)
            (throw (err/error :stale_writer_fence {:expected expected :fence fence})))
          (cond
            (and operation-id
                 (= (str operation-id) (:save/last-rename-operation-id save)))
            (if (= name (:save/last-rename-name save))
              {:save-id save-id :display-name name :fence-generation fence :status :already-renamed}
              (throw (err/error :receipt_payload_mismatch
                                {:operation-id operation-id :save-id save-id})))

            (= name (:save/display-name save))
            {:save-id save-id :display-name name :fence-generation fence :status :already-named}

            :else
            (let [result (try
                           (d/transact conn {:tx-data (cond-> [[:db/cas [:player/key pk] :player/fence-generation
                                                                 fence (inc fence)]
                                                                [:db/add [:save/key sk] :save/display-name name]]
                                                         operation-id (conj [:db/add [:save/key sk]
                                                                             :save/last-rename-operation-id
                                                                             (str operation-id)])
                                                         operation-id (conj [:db/add [:save/key sk]
                                                                             :save/last-rename-name name]))})
                           {:ok true}
                           (catch Exception ex {:ok false :ex ex}))]
              (if (:ok result)
                {:save-id save-id :display-name name :fence-generation (inc fence)
                 :status :renamed}
                (let [ex (:ex result)]
                  (if (and (anomaly-conflict? ex) (< attempt max-cas-attempts))
                    (recur (inc attempt))
                    (throw (err/error :writer_fence_conflict
                                      {:cause (ex-message ex) :save-id save-id}))))))))))))

(defn- defer-due-for-admin-block!
  "Chat due mas bloqueado: avança next-at (sem spawn/outbox) para não
   enfileirar catch-up ao desbloquear."
  [conn chat-id agora]
  (let [db (d/db conn)
        schedule (or (load-schedule db chat-id)
                     (raid-auto/default-schedule chat-id agora))
        due (long (:next-at schedule 0))
        next-at' (raid-auto/advance-next-at schedule (max due (long agora)))
        expected-rev (long (:revision schedule 0))
        s' (assoc schedule :next-at next-at' :revision (inc expected-rev))
        built (raid-store/build-upsert-schedule-tx
               {:schedule s' :expected-revision expected-rev})]
    (try
      (d/transact conn {:tx-data (:tx built)})
      (raid-auto-log/emit!
       :raid_auto_skip_admin_block
       {:chat-id chat-id :due-at due :next-at next-at' :result "deferred"})
      {:acao :skip-admin-block :chat-id chat-id :due-at due :next-at next-at'
       :deferred true}
      (catch Exception ex
        (if (err/conflict? ex)
          {:acao :skip-admin-block :chat-id chat-id :duplicate true}
          (throw ex))))))

(defn- pending-raid-captures-db
  [db chat-id player-id save-id fence-generation agora]
      (->> (d/q '[:find ?rid
                  :in $ ?chat ?pk ?slot ?fence ?now
                  :where
                  [?p :raid-participant/player-key ?pk]
                  [?p :raid-participant/save-id ?slot]
                  [?p :raid-participant/fence-generation ?fence]
                  [?p :raid-participant/dano ?damage]
                  [(> ?damage 0)]
                  [?p :raid-participant/raid-id ?rid]
                  [?r :raid/id ?rid]
                  [?r :raid/chat-id ?chat]
                  [?r :raid/fase "vitoria"]
                  [?r :raid/captura-expira ?expires]
                  [(> ?expires ?now)]]
                db chat-id (id/player-key chat-id player-id) save-id
                (long fence-generation) (long agora))
           (map (comp #(load-raid db %) first))
           (filter #(raid-domain/captura-pendente? % player-id agora))
           (sort-by (juxt :captura-expira :raid-id))
           vec))

(defrecord DatomicTrainerStore [conn]
  ports/PendingRaidCaptureStore
  (pending-raid-captures [_ chat-id player-id save-id fence-generation agora]
    (let [db (d/db conn)]
      (mapv (fn [r] (assoc r :capture-ordinal
                             (raid-ref/ordinal db chat-id player-id save-id fence-generation (:raid-id r))))
            (pending-raid-captures-db db chat-id player-id save-id fence-generation agora))))
  hunt-app/OutbreakCaptures
  (outbreak-capture-counts [_ window-start-ms]
    (outbreak-captures/counts-for-window conn window-start-ms))

  mission-queries/MissionQueries
  (read-missions [_ chat-id player-id save-id options]
    (mission-reads/read-missions conn chat-id player-id save-id options))
  (prepare-missions! [_ writer options]
    (mission-reads/prepare! conn writer options))

  ports/TrainerCharacterStore
  (select-trainer-character! [_ request] (profile-store/select-character! conn request))

  ports/TrainerStore

  (create-trade! [_ request]
    (trade-store/create! conn request))
  (get-trade [_ trade-id]
    (trade-store/get-trade conn trade-id))
  (resolve-trade-id [_ chat-id trade-ref]
    (trade-store/resolve-trade-id conn chat-id trade-ref))
  (list-trades [_ chat-id player-id]
    (trade-store/list-trades conn chat-id player-id))
  (accept-trade! [_ request]
    (trade-store/accept! conn request))
  (refuse-trade! [_ request]
    (trade-store/refuse! conn request))
  (cancel-trade! [_ request]
    (trade-store/cancel! conn request))
  (complete-trade! [_ request]
    (trade-store/complete! conn request))
  (get-friendship [_ chat player save idx] (profile-store/friendship conn chat player save idx))
  (list-titles [_ chat player save] (profile-store/titles conn chat player save))
  (select-title! [_ request] (profile-store/select-title! conn request (:title-index request)))
  (professor-cards [_ chat player save] (profile-store/professor-cards conn chat player save))
  (professor-send! [_ request]
    (profile-store/professor-send!
     conn request
     (or (:collection-indexes request) (:collection-index request))
     (:now request)))
  (professor-cancel! [_ request] (profile-store/professor-cancel! conn request))
  (professor-confirm! [_ request] (profile-store/professor-confirm! conn request (:token request) (:now request)))
  (professor-use! [_ request] (profile-store/professor-use! conn request (:collection-index request)))

  (claim-daily-missions! [_ writer request]
    (run-mission-operation!* conn writer :daily request))
  (claim-weekly-missions! [_ writer request]
    (run-mission-operation!* conn writer :weekly request))
  (send-gift! [_ writer request]
    (run-mission-operation!* conn writer :gift request))
  (collect-mission-pending! [_ writer request]
    (run-mission-operation!* conn writer :pending request))

  (thematic-active-events [_ chat-id agora-ms]
    (if-not (events/thematic-events-enabled?)
      []
      (mapv events/occurrence->event-view
            (thematic-store/active-occurrences (d/db conn) chat-id agora-ms))))
  (thematic-event-history [_ chat-id limit]
    (thematic-store/history (d/db conn) chat-id limit))
  (get-thematic-schedule [_ chat-id]
    (thematic-store/load-schedule (d/db conn) chat-id))
  (set-thematic-schedule-enabled! [_ chat-id enabled? agora-ms]
    (thematic-store/set-schedule-enabled! conn chat-id enabled? agora-ms))
  (admin-schedule-thematic! [_ chat-id opts]
    (thematic-store/admin-schedule! conn chat-id opts))
  (cancel-thematic-occurrence! [_ occurrence-id]
    (thematic-store/cancel-occurrence! conn occurrence-id))
  (tick-thematic-events! [_ request]
    (let [agora (long (or (:agora request) (System/currentTimeMillis)))
          draw (or (:draw request) 0)
          limit (long (or (:limit request) 32))
          chats (cond
                  (string? (:chat-id request)) [(:chat-id request)]
                  (seq (:chats request)) (vec (:chats request))
                  :else
                  (->> (d/q '[:find ?chat
                              :where [?e :thematic-event-schedule/chat-id ?chat]
                              [?e :thematic-event-schedule/enabled true]]
                            (d/db conn))
                       (map first)
                       (take limit)
                       vec))]
      {:enabled true
       :agora agora
       :processed (mapv #(thematic-store/tick-chat! conn % agora draw) chats)}))
  (claim-event-missions! [_ writer request]
    (thematic-store/claim-event-missions!
     conn writer
     {:occurrence-id (:occurrence-id request)
      :operation-id (:operation-id request)
      :payload-hash (or (:payload-hash request)
                        (ops/payload-hash
                         {:kind "missions-claim-event"
                          :occurrence-id (:occurrence-id request)
                          :chat-id (:chat-id writer)
                          :player-id (:player-id writer)
                          :save-id (:save-id writer)}))
      :draw (:draw request)
      :inventory-query query-inventory
      :adjust inventory-adjust-tx}))

  (ensure-schema! [_]
    (schema/install! conn)
    :ok)

  (create-player! [_ chat-id player-id]
    (->player (provisioning/ensure-player! conn chat-id player-id)))

  (create-save! [_ chat-id player-id save-id]
    (model/validate-save-slot! save-id)
    (let [db (d/db conn)]
      (when-not (present? (player-entity db chat-id player-id))
        (throw (err/error :player_not_found {:chat-id chat-id :player-id player-id})))
      (when (present? (save-entity db chat-id player-id save-id))
        (throw (err/error :save_already_exists {:save-id save-id})))
      (->save (provisioning/ensure-save! conn chat-id player-id save-id))))

  (list-saves [_ chat-id player-id]
    (mapv ->save (save-entities (d/db conn) chat-id player-id)))

  (rename-save! [_ request]
    (rename-save!* conn request))

  (get-player [_ chat-id player-id]
    (->player (player-entity (d/db conn) chat-id player-id)))

  (get-save [_ chat-id player-id save-id]
    (->save (save-entity (d/db conn) chat-id player-id save-id)))

  (list-party [_ chat-id player-id save-id]
    (query-party (d/db conn) (id/save-key chat-id player-id save-id)))

  (list-collection [_ chat-id player-id save-id]
    (query-collection (d/db conn) (id/save-key chat-id player-id save-id)))

  (list-pokedex-entries [_ chat-id player-id save-id]
    (query-pokedex (d/db conn) (id/save-key chat-id player-id save-id)))

  (list-inventory [_ chat-id player-id save-id]
    (query-inventory (d/db conn) (id/save-key chat-id player-id save-id)))

  (active-save-id [_ chat-id player-id]
    (:player/active-save-id (player-entity (d/db conn) chat-id player-id)))

  (activate-save! [_ chat-id player-id save-id]
    (activate-save!* conn chat-id player-id save-id))

  (apply-gameplay-reward! [_ writer-ctx request]
    (let [result (apply-gameplay-reward!* conn writer-ctx request)]
      (if (:duplicate result)
        result
        (assoc result
               :save (->save (save-entity (d/db conn)
                                          (:chat-id writer-ctx)
                                          (:player-id writer-ctx)
                                          (:save-id writer-ctx)))))))

  (admin-seed-reward! [_ request]
    (admin-seed-reward!* conn request))

  (add-to-collection! [_ writer-ctx registro]
    (transact-with-writer!
     conn writer-ctx
     (fn [db save]
       (let [sk (id/save-key (:chat-id writer-ctx) (:player-id writer-ctx) (:save-id writer-ctx))
             colecao (query-collection db sk)
             idx (coll/next-index colecao)
             entity (pokemon-entity-map sk registro idx)
             rev (long (:save/revision save 0))]
         {:tx [entity
               (pokedex-caught-tx db sk registro)
               [:db/cas [:save/key sk] :save/revision rev (inc rev)]]
          :result {:destino :equipe
                   :indice idx
                   :id-pokemon (:id-pokemon registro)
                   :registro (assoc registro :collection-index idx)}}))))

  (update-hp-status! [_ writer-ctx idx hp-atual status]
    (transact-with-writer!
     conn writer-ctx
     (fn [db save]
       (let [sk (id/save-key (:chat-id writer-ctx) (:player-id writer-ctx) (:save-id writer-ctx))
             colecao (query-collection db sk)
             _ (coll/validate-index! idx (count colecao))
             poke (nth colecao idx)
             status-str (xp/status->str status)
             lookup [:pokemon/id-pokemon (:id-pokemon poke)]
             rev (long (:save/revision save 0))
             tx (cond-> [[:db/add lookup :pokemon/hp-atual (long hp-atual)]
                         [:db/cas [:save/key sk] :save/revision rev (inc rev)]]
                  status-str (conj [:db/add lookup :pokemon/status status-str])
                  (and (nil? status-str) (:status poke))
                  (conj [:db/retract lookup :pokemon/status (:status poke)]))]
         {:tx tx
          :result {:ok true :idx idx :hp-atual (long hp-atual) :status status-str}}))))

  (grant-pokemon-xp! [_ writer-ctx idx quantidade]
    (transact-with-writer!
     conn writer-ctx
     (fn [db save]
       (let [sk (id/save-key (:chat-id writer-ctx) (:player-id writer-ctx) (:save-id writer-ctx))
             colecao (query-collection db sk)
             _ (coll/validate-index! idx (count colecao))
             poke (nth colecao idx)
             ;; API de teste / `ganhar-xp-pokemon!`: unidade oficial.
             ;; Combate/raid/ginásio usam apply-pokemon-xp-tx direto com :atividade.
             xp-part (apply-pokemon-xp-tx poke quantidade {:unidade :oficial})
             rev (long (:save/revision save 0))
             tx (into (:tx xp-part)
                      [[:db/cas [:save/key sk] :save/revision rev (inc rev)]])]
         {:tx tx
          :result (cond-> (or (:subida xp-part) {})
                    (:evolucao xp-part) (assoc :evolucao (:evolucao xp-part)))}))))

  (register-trainer-victory! [_ writer-ctx]
    (transact-with-writer!
     conn writer-ctx
     (fn [db save]
       (let [sk (id/save-key (:chat-id writer-ctx) (:player-id writer-ctx) (:save-id writer-ctx))
             v (long (:save/vitorias-treinador save 0))
             rev (long (:save/revision save 0))]
         {:tx [[:db/add [:save/key sk] :save/vitorias-treinador (inc v)]
               [:db/cas [:save/key sk] :save/revision rev (inc rev)]]
          :result {:vitorias (inc v)}}))))

  (attempt-capture! [_ writer-ctx request]
    (let [payload (ops/capture-payload request)
          phash (ops/payload-hash payload)
          operation-id (:operation-id request)
          existing (receipt-entity (d/db conn) operation-id)]
      (or (resolve-receipt existing phash operation-id)
          (try
            (transact-with-writer!
             conn writer-ctx
             (fn [db save]
               (let [sk (id/save-key (:chat-id writer-ctx) (:player-id writer-ctx) (:save-id writer-ctx))
                     save-m (->save save)
                     colecao (query-collection db sk)
                     bola (:bola request)
                     pokemon (:pokemon request)
                     storage (capacity/resumo-armazenamento-pokemon (count colecao) save-m)
                     _ (when (:cheio? storage)
                         (throw (err/error :collection_full
                                           {:count (:ocupacao storage)
                                            :capacidade (:capacidade storage)
                                            :excesso (:excesso storage)
                                            :nivel (:nivel storage)})))
                     ball-tx (inventory-adjust-ball-tx db sk bola -1)
                     attempt (capture/attempt-capture
                              {:pokemon pokemon
                               :status (:status request)
                               :sequencia-capturas (:sequencia-capturas save-m 0)
                               :bola bola
                               :tentativas-anteriores (:tentativas-anteriores request 0)
                               :roll (:roll request)
                               :fuga-roll (:fuga-roll request)})
                     rev (long (:save/revision save 0))
                     seq-atual (long (:sequencia-capturas save-m 0))
                     maior (long (:maior-sequencia-capturas save-m 0))
                     pk (id/player-key (:chat-id writer-ctx) (:player-id writer-ctx))
                     base-tx (into ball-tx
                                   [[:db/cas [:save/key sk] :save/revision rev (inc rev)]
                                    {:operation-receipt/id operation-id
                                     :operation-receipt/kind "capture"
                                     :operation-receipt/channel "gameplay"
                                     :operation-receipt/payload-hash phash
                                     :operation-receipt/player-key pk
                                     :operation-receipt/save-id (:save-id writer-ctx)
                                     :operation-receipt/summary
                                     (pr-str {:capturou? (:capturou? attempt)
                                              :fugiu? (:fugiu? attempt)
                                              :bola bola
                                              :chance (:chance attempt)})}])
                     resultado
                     (cond
                       (:capturou? attempt)
                       (let [registro (coll/pokemon->registro pokemon
                                                              (or (:hp pokemon) (:hp-atual pokemon) 0)
                                                              nil)
                             idx (coll/next-index colecao)
                             entity (pokemon-entity-map sk registro idx)
                             seq-nova (inc seq-atual)
                             rew (capture/recompensa-pos-captura
                                  {:sequencia-nova seq-nova
                                   :capturou? true})
                             ativo-idx (min (long (:ativo-index save-m 0))
                                            (max 0 (dec (count colecao))))
                             ativo (when (seq colecao) (nth colecao ativo-idx))
                             xp-part (when (and ativo (pos? (:xp rew)))
                                       (apply-pokemon-xp-tx ativo (:xp rew)))
                             pe-tx (when (pos? (long (:pe rew 0)))
                                     (let [v (long (:save/vitorias-treinador save 0))]
                                       [[:db/add [:save/key sk] :save/vitorias-treinador
                                         (+ v (long (:pe rew)))]]))
                             coin-part (economy-store/apply-delta-tx
                                        {:sk sk :save save :delta (long (:moedas rew 0))
                                         :operation-id operation-id :source "capture"
                                         :role "primary"})
                             tx (cond-> (into base-tx
                                              (concat
                                               [entity
                                                [:db/add [:save/key sk] :save/sequencia-capturas seq-nova]
                                                [:db/add [:save/key sk] :save/maior-sequencia-capturas
                                                 (max maior seq-nova)]
                                                (pokedex-caught-tx db sk registro)]
                                               (or pe-tx [])
                                               (:tx coin-part)))
                                  xp-part (into (:tx xp-part)))]
                         {:tx tx
                          :result {:operation-id operation-id
                                   :duplicate false
                                   :channel "gameplay"
                                   :payload-hash phash
                                   :capturou? true
                                   :fugiu? false
                                   :chance (:chance attempt)
                                   :indice idx
                                   :id-pokemon (:id-pokemon registro)
                                   :recompensa rew
                                   :subida (:subida xp-part)
                                   :registro (assoc registro :collection-index idx)}})

                       (:fugiu? attempt)
                       ;; Fuga encerra encontro sem captura: zera sequência selvagem.
                       (let [rew (capture/recompensa-pos-captura
                                  {:sequencia-nova 0
                                   :capturou? false})
                             ativo-idx (min (long (:ativo-index save-m 0))
                                            (max 0 (dec (count colecao))))
                             ativo (when (seq colecao) (nth colecao ativo-idx))
                             xp-part (when (and ativo (pos? (:xp rew)))
                                       (apply-pokemon-xp-tx ativo (:xp rew)))
                             tx (cond-> (into base-tx
                                              [[:db/add [:save/key sk] :save/sequencia-capturas 0]
                                               [:db/add [:save/key sk] :save/maior-sequencia-capturas
                                                (max maior seq-atual)]])
                                  xp-part (into (:tx xp-part)))]
                         {:tx tx
                          :result {:operation-id operation-id
                                   :duplicate false
                                   :channel "gameplay"
                                   :payload-hash phash
                                   :capturou? false
                                   :fugiu? true
                                   :chance (:chance attempt)
                                   :recompensa rew
                                   :subida (:subida xp-part)}})

                       :else
                       {:tx base-tx
                        :result {:operation-id operation-id
                                 :duplicate false
                                 :channel "gameplay"
                                 :payload-hash phash
                                 :capturou? false
                                 :fugiu? false
                                 :chance (:chance attempt)
                                 :tentativa (:tentativa attempt)}})]
                 resultado)))
            (catch Exception ex
              (let [dup (receipt-entity (d/db conn) operation-id)]
                (if (present? dup)
                  (resolve-receipt dup phash operation-id)
                  (throw ex))))))))

  (attempt-encounter-capture! [_ writer-ctx request]
    (let [payload (ops/encounter-capture-payload request)
          phash (ops/payload-hash payload)
          operation-id (:operation-id request)
          existing (receipt-entity (d/db conn) operation-id)]
      (or (resolve-receipt existing phash operation-id)
          (try
            (transact-with-writer!
             conn writer-ctx
             (fn [db save]
               (let [chat-id (:chat-id writer-ctx)
                     player-id (:player-id writer-ctx)
                     sk (id/save-key chat-id player-id (:save-id writer-ctx))
                     pk (id/player-key chat-id player-id)
                     battle-id (or (:battle-id request)
                                   (active-battle-id-for db chat-id player-id))
                     _ (when-not battle-id
                         (throw (err/error :encounter_not_found
                                           {:chat-id chat-id :player-id player-id})))
                     be (battle-entity db battle-id)
                     _ (when-not (present? be)
                         (throw (err/error :encounter_not_found {:battle-id battle-id})))
                     _ (when-not (= (:battle/save-id be) (:save-id writer-ctx))
                         (throw (err/error :battle_save_mismatch
                                           {:battle (:battle/save-id be)
                                            :writer (:save-id writer-ctx)})))
                     agora (long (or (:agora request) (System/currentTimeMillis)))
                     _ (when (and (not (true? (:battle/idle-expired? be)))
                                  (battle-idle/expired? (:battle/idle-expires-at be) agora))
                         (throw (err/error :battle_idle_expired
                                           {:battle-id battle-id
                                            :expires-at (:battle/idle-expires-at be)
                                            :agora agora})))
                     _ (battle-idle-store/assert-battle-not-idle-expired! be agora)
                     state (->battle be)
                     _ (when-not (= player-id (:player-id state))
                         (throw (err/error :encounter_owner_mismatch
                                           {:owner (:player-id state)
                                            :player-id player-id})))
                     _ (when-not (:aguardando-captura? state)
                         (throw (err/error :encounter_not_ready
                                           {:battle-id battle-id
                                            :phase (:phase state)
                                            :active? (:active? state)})))
                     save-m (->save save)
                     colecao (query-collection db sk)
                     bola (:bola request)
                     pokemon (get-in state [:pokemons :o])
                     storage (capacity/resumo-armazenamento-pokemon (count colecao) save-m)
                     _ (when (:cheio? storage)
                         (throw (err/error :collection_full
                                           {:count (:ocupacao storage)
                                            :capacidade (:capacidade storage)
                                            :excesso (:excesso storage)
                                            :nivel (:nivel storage)})))
                     frambo-item (capture/fruta-para-tentativa state (boolean (:frambo request)))
                     frambo? (some? frambo-item)
                     ;; Consome somente a fruta selecionada na captura (prepare só marca).
                     frambo-tx (when frambo?
                                 (inventory-adjust-ball-tx db sk frambo-item -1))
                     ball-tx (into (or frambo-tx []) (inventory-adjust-ball-tx db sk bola -1))
                     tentativas-ant (long (:tentativas-captura state 0))
                     chance-base (or (:chance-base-captura state)
                                     (capture/chance-base-pos-batalha
                                      pokemon
                                      (get-in state [:status :o])
                                      (:sequencia-capturas save-m 0)))
                     attempt (capture/attempt-capture
                              {:pokemon pokemon
                               :status (get-in state [:status :o])
                               :sequencia-capturas (:sequencia-capturas save-m 0)
                               :chance-base chance-base
                               :bola bola
                               :frambo frambo-item
                               :tentativas-anteriores tentativas-ant
                               :roll (:roll request)
                               :fuga-roll (:fuga-roll request)})
                     rev (long (:save/revision save 0))
                     seq-atual (long (:sequencia-capturas save-m 0))
                     maior (long (:maior-sequencia-capturas save-m 0))
                     encerrado? (or (:capturou? attempt) (:fugiu? attempt))
                     turn-now (long (:turn-index state 0))
                     idle-touch (when-not encerrado?
                                  (battle-idle-store/touch-attrs agora))
                     next-state (cond-> (assoc state
                                               :tentativas-captura (:tentativa attempt)
                                               :chance-base-captura chance-base
                                               :turn-index (inc turn-now)
                                               ;; bônus Frambo vale só para a tentativa atual
                                               :frambo-preparada false
                                               :frambo-item nil
                                               :frambo-tentativa nil)
                                  encerrado? (assoc :aguardando-captura? false
                                                    :phase :finished
                                                    :active? false
                                                    :capture-outcome
                                                    (cond
                                                      (:capturou? attempt) :caught
                                                      (:fugiu? attempt) :fled))
                                  idle-touch (assoc :last-activity-at (:battle/last-activity-at idle-touch)
                                                    :idle-expires-at (:battle/idle-expires-at idle-touch)))
                     ;; CAS serializa tentativas concorrentes (espelha turn-index da batalha).
                     battle-tx (cond-> [[:db/cas [:battle/id battle-id] :battle/turn-index
                                         turn-now (inc turn-now)]
                                        [:db/add [:battle/id battle-id] :battle/active?
                                         (boolean (:active? next-state))]
                                        [:db/add [:battle/id battle-id] :battle/phase
                                         (name (:phase next-state))]
                                        [:db/add [:battle/id battle-id] :battle/state-edn
                                         (battle/encode-state-edn next-state)]]
                                 idle-touch (into (map (fn [[k v]]
                                                         [:db/add [:battle/id battle-id] k v])
                                                       idle-touch)))
                     clear-active (when encerrado?
                                    (into [[:db/retract [:player/key pk] :player/active-battle-id battle-id]]
                                          (or (clear-chat-wild-tx db chat-id battle-id) [])))
                     base-tx (into (into ball-tx battle-tx)
                                   (concat
                                    (or clear-active [])
                                    [[:db/cas [:save/key sk] :save/revision rev (inc rev)]
                                     {:operation-receipt/id operation-id
                                      :operation-receipt/kind "encounter-capture"
                                      :operation-receipt/channel "gameplay"
                                      :operation-receipt/payload-hash phash
                                      :operation-receipt/player-key pk
                                      :operation-receipt/save-id (:save-id writer-ctx)
                                      :operation-receipt/summary
                                      (pr-str {:capturou? (:capturou? attempt)
                                               :fugiu? (:fugiu? attempt)
                                               :bola bola
                                               :frambo? frambo?
                                               :frambo-item frambo-item
                                               :chance (:chance attempt)
                                               :battle-id battle-id
                                               :tentativa (:tentativa attempt)})}]))
                     frambo-fields {:frambo frambo?
                                    :frambo-item frambo-item
                                    :chances (:chances attempt)}
                     resultado
                     (cond
                       (:capturou? attempt)
                       (let [registro (coll/pokemon->registro pokemon
                                                              (or (:hp pokemon) (:hp-atual pokemon) 0)
                                                              nil)
                             idx (coll/next-index colecao)
                             entity (pokemon-entity-map sk registro idx)
                             seq-nova (inc seq-atual)
                             rew (capture/recompensa-pos-captura
                                  {:sequencia-nova seq-nova
                                   :capturou? true})
                             ;; Fighter da batalha (não só ativo-index) — preserva HP 0 Explosion.
                             fighter-idx (long (or (:collection-index state)
                                                   (get-in state [:indices-ativos :x])
                                                   (:ativo-index save-m 0)))
                             fighter (when (and (seq colecao) (< fighter-idx (count colecao)))
                                       (nth colecao fighter-idx))
                             fighter-hp (long (or (get-in state [:hp :x])
                                                  (:hp-atual fighter) 0))
                             fighter (when fighter
                                       (assoc fighter :hp-atual fighter-hp))
                             xp-part (when (and fighter (pos? (:xp rew)))
                                       (apply-pokemon-xp-tx fighter (:xp rew)
                                                            {:hp-atual-override fighter-hp}))
                             pe-tx (when (pos? (long (:pe rew 0)))
                                     (let [v (long (:save/vitorias-treinador save 0))]
                                       [[:db/add [:save/key sk] :save/vitorias-treinador
                                         (+ v (long (:pe rew)))]]))
                             coin-part (economy-store/apply-delta-tx
                                        {:sk sk :save save :delta (long (:moedas rew 0))
                                         :operation-id operation-id :source "capture"
                                         :role "primary"})
                             tx (cond-> (into base-tx
                                              (concat
                                               [entity
                                                [:db/add [:save/key sk] :save/sequencia-capturas seq-nova]
                                                [:db/add [:save/key sk] :save/maior-sequencia-capturas
                                                 (max maior seq-nova)]
                                                (pokedex-caught-tx db sk registro)]
                                               (or pe-tx [])
                                               (:tx coin-part)))
                                  xp-part (into (:tx xp-part)))]
                         {:tx tx
                          :result (merge frambo-fields
                                         {:operation-id operation-id
                                          :duplicate false
                                          :channel "gameplay"
                                          :payload-hash phash
                                          :battle-id battle-id
                                          :capturou? true
                                          :fugiu? false
                                          :chance (:chance attempt)
                                          :chance-base chance-base
                                          :tentativa (:tentativa attempt)
                                          :bola bola
                                          :indice idx
                                          :id-pokemon (:id-pokemon registro)
                                          :recompensa rew
                                          :subida (:subida xp-part)
                                          :registro (assoc registro :collection-index idx)
                                          :encounter next-state})})

                       (:fugiu? attempt)
                       ;; Fuga encerra encontro sem captura: zera sequência selvagem.
                       (let [rew (capture/recompensa-pos-captura
                                  {:sequencia-nova 0
                                   :capturou? false})
                             fighter-idx (long (or (:collection-index state)
                                                   (get-in state [:indices-ativos :x])
                                                   (:ativo-index save-m 0)))
                             fighter (when (and (seq colecao) (< fighter-idx (count colecao)))
                                       (nth colecao fighter-idx))
                             fighter-hp (long (or (get-in state [:hp :x])
                                                  (:hp-atual fighter) 0))
                             fighter (when fighter
                                       (assoc fighter :hp-atual fighter-hp))
                             xp-part (when (and fighter (pos? (:xp rew)))
                                       (apply-pokemon-xp-tx fighter (:xp rew)
                                                            {:hp-atual-override fighter-hp}))
                             tx (cond-> (into base-tx
                                              [[:db/add [:save/key sk] :save/sequencia-capturas 0]
                                               [:db/add [:save/key sk] :save/maior-sequencia-capturas
                                                (max maior seq-atual)]])
                                  xp-part (into (:tx xp-part)))]
                         {:tx tx
                          :result (merge frambo-fields
                                         {:operation-id operation-id
                                          :duplicate false
                                          :channel "gameplay"
                                          :payload-hash phash
                                          :battle-id battle-id
                                          :capturou? false
                                          :fugiu? true
                                          :chance (:chance attempt)
                                          :chance-base chance-base
                                          :tentativa (:tentativa attempt)
                                          :bola bola
                                          :recompensa rew
                                          :subida (:subida xp-part)
                                          :encounter next-state})})

                       :else
                       {:tx base-tx
                        :result (merge frambo-fields
                                       {:operation-id operation-id
                                        :duplicate false
                                        :channel "gameplay"
                                        :payload-hash phash
                                        :battle-id battle-id
                                        :capturou? false
                                        :fugiu? false
                                        :chance (:chance attempt)
                                        :chance-base chance-base
                                        :tentativa (:tentativa attempt)
                                        :bola bola
                                        :encounter next-state})})]
                 resultado)))
            (catch Exception ex
              (let [dup (receipt-entity (d/db conn) operation-id)]
                (if (present? dup)
                  (resolve-receipt dup phash operation-id)
                  (throw ex))))))))

  (encounter-release! [_ writer-ctx request]
    (let [payload (ops/encounter-release-payload
                   {:battle-id (or (:battle-id request) "active")})
          phash (ops/payload-hash payload)
          operation-id (:operation-id request)
          existing (receipt-entity (d/db conn) operation-id)]
      (or (resolve-receipt existing phash operation-id)
          (try
            (transact-with-writer!
             conn writer-ctx
             (fn [db save]
               (let [chat-id (:chat-id writer-ctx)
                     player-id (:player-id writer-ctx)
                     sk (id/save-key chat-id player-id (:save-id writer-ctx))
                     pk (id/player-key chat-id player-id)
                     battle-id (or (:battle-id request)
                                   (active-battle-id-for db chat-id player-id))
                     _ (when-not battle-id
                         (throw (err/error :encounter_not_found
                                           {:chat-id chat-id :player-id player-id})))
                     be (battle-entity db battle-id)
                     _ (when-not (present? be)
                         (throw (err/error :encounter_not_found {:battle-id battle-id})))
                     _ (when-not (= (:battle/save-id be) (:save-id writer-ctx))
                         (throw (err/error :battle_save_mismatch
                                           {:battle (:battle/save-id be)
                                            :writer (:save-id writer-ctx)})))
                     state (->battle be)
                     _ (when-not (= player-id (:player-id state))
                         (throw (err/error :encounter_owner_mismatch
                                           {:owner (:player-id state)
                                            :player-id player-id})))
                     _ (when-not (:aguardando-captura? state)
                         (throw (err/error :encounter_not_ready
                                           {:battle-id battle-id
                                            :phase (:phase state)
                                            :active? (:active? state)})))
                     save-m (->save save)
                     seq-atual (long (:sequencia-capturas save-m 0))
                     maior (long (:maior-sequencia-capturas save-m 0))
                     rev (long (:save/revision save 0))
                     turn-now (long (:turn-index state 0))
                     next-state (assoc state
                                       :aguardando-captura? false
                                       :phase :finished
                                       :active? false
                                       :capture-outcome :released
                                       :selvagem-liberado? true
                                       :turn-index (inc turn-now))
                     clear-active (into [[:db/retract [:player/key pk] :player/active-battle-id battle-id]]
                                        (or (clear-chat-wild-tx db chat-id battle-id) []))
                     summary {:liberou? true
                              :battle-id battle-id
                              :sequencia-antes seq-atual
                              :sequencia-depois 0}]
                 {:tx (into [[:db/cas [:battle/id battle-id] :battle/turn-index
                              turn-now (inc turn-now)]
                             [:db/add [:battle/id battle-id] :battle/active? false]
                             [:db/add [:battle/id battle-id] :battle/phase "finished"]
                             [:db/add [:battle/id battle-id] :battle/state-edn
                              (battle/encode-state-edn next-state)]
                             [:db/cas [:save/key sk] :save/revision rev (inc rev)]
                             [:db/add [:save/key sk] :save/sequencia-capturas 0]
                             [:db/add [:save/key sk] :save/maior-sequencia-capturas
                              (max maior seq-atual)]
                             {:operation-receipt/id operation-id
                              :operation-receipt/kind "encounter-release"
                              :operation-receipt/channel "gameplay"
                              :operation-receipt/payload-hash phash
                              :operation-receipt/player-key pk
                              :operation-receipt/save-id (:save-id writer-ctx)
                              :operation-receipt/summary (pr-str summary)}]
                            clear-active)
                  :result {:operation-id operation-id
                           :duplicate false
                           :channel "gameplay"
                           :payload-hash phash
                           :battle-id battle-id
                           :liberou? true
                           :capturou? false
                           :fugiu? false
                           :sequencia-capturas 0
                           :sequencia-antes seq-atual
                           :encounter next-state}})))
            (catch Exception ex
              (let [dup (receipt-entity (d/db conn) operation-id)]
                (if (present? dup)
                  (resolve-receipt dup phash operation-id)
                  (throw ex))))))))

  (encounter-frambo-prepare! [_ writer-ctx request]
    (let [battle-id0 (:battle-id request)
          item (capture/validar-fruta (or (:frambo-item request) capture/frambo-item-id))
          payload (ops/encounter-frambo-prep-payload
                   {:battle-id (or battle-id0 "active") :frambo-item item})
          phash (ops/payload-hash payload)
          operation-id (:operation-id request)
          existing (receipt-entity (d/db conn) operation-id)]
      (or (resolve-receipt existing phash operation-id)
          (try
            (transact-with-writer!
             conn writer-ctx
             (fn [db save]
               (let [chat-id (:chat-id writer-ctx)
                     player-id (:player-id writer-ctx)
                     sk (id/save-key chat-id player-id (:save-id writer-ctx))
                     pk (id/player-key chat-id player-id)
                     battle-id (or battle-id0
                                   (active-battle-id-for db chat-id player-id))
                     _ (when-not battle-id
                         (throw (err/error :encounter_not_found
                                           {:chat-id chat-id :player-id player-id})))
                     be (battle-entity db battle-id)
                     _ (when-not (present? be)
                         (throw (err/error :encounter_not_found {:battle-id battle-id})))
                     _ (when-not (and (= pk (:battle/player-key be))
                                      (= (:save-id writer-ctx) (:battle/save-id be)))
                         (throw (err/error :battle_save_mismatch
                                           {:battle (:battle/save-id be)
                                            :writer (:save-id writer-ctx)})))
                     state (->battle be)
                     _ (when-not (= player-id (:player-id state))
                         (throw (err/error :encounter_owner_mismatch
                                           {:owner (:player-id state)
                                            :player-id player-id})))
                     _ (when-not (:aguardando-captura? state)
                         (throw (err/error :encounter_not_ready
                                           {:battle-id battle-id})))
                     _ (when (capture/fruta-preparada state)
                         (throw (err/error :frambo_already_prepared
                                           {:battle-id battle-id})))
                     ;; Valida estoque sem debitar — consumo só na captura.
                     _ (inventory-adjust-tx db sk item -1)
                     save-m (->save save)
                     chance-base (or (:chance-base-captura state)
                                     (capture/chance-base-pos-batalha
                                      (get-in state [:pokemons :o])
                                      (get-in state [:status :o])
                                      (:sequencia-capturas save-m 0)))
                     next-state (assoc state
                                       ;; Rollback legado nunca interpreta dourada como comum.
                                       :frambo-preparada (= item capture/frambo-item-id)
                                       :frambo-item (when (= item capture/frambo-dourada-item-id) item)
                                       :frambo-tentativa (when (= item capture/frambo-dourada-item-id)
                                                           (long (:tentativas-captura state 0)))
                                       :chance-base-captura chance-base)
                     rev (long (:save/revision save 0))
                     inv-now (query-inventory db sk)
                     frambo-left (long (or (some #(when (= capture/frambo-item-id (:item-id %))
                                                    (:qty %))
                                                 inv-now)
                                           0))
                     summary {:frambo-preparada true
                              :frambo-item item
                              :battle-id battle-id
                              :chance-base chance-base
                              :chances (capture/chances-painel chance-base item)
                              :frambo frambo-left
                              :frambo-dourada (long (or (some #(when (= capture/frambo-dourada-item-id (:item-id %))
                                                                  (:qty %)) inv-now) 0))}]
                 {:tx [[:db/add [:battle/id battle-id] :battle/state-edn
                        (battle/encode-state-edn next-state)]
                       [:db/cas [:save/key sk] :save/revision rev (inc rev)]
                       {:operation-receipt/id operation-id
                        :operation-receipt/kind "encounter-frambo-prep"
                        :operation-receipt/channel "gameplay"
                        :operation-receipt/payload-hash phash
                        :operation-receipt/player-key pk
                        :operation-receipt/save-id (:save-id writer-ctx)
                        :operation-receipt/summary (pr-str summary)}]
                  :result (assoc summary
                                 :operation-id operation-id
                                 :duplicate false
                                 :payload-hash phash)})))
            (catch Exception ex
              (let [dup (receipt-entity (d/db conn) operation-id)]
                (if (present? dup)
                  (resolve-receipt dup phash operation-id)
                  (throw ex))))))))

  (start-hunt! [_ writer-ctx request]
    (let [roll-forte (rand-int 100)
          payload (ops/hunt-start-payload request)
          phash (ops/payload-hash payload)
          operation-id (:operation-id request)
          existing (receipt-entity (d/db conn) operation-id)]
      (or (resolve-receipt existing phash operation-id)
          (try
            (transact-with-writer!
             conn writer-ctx
             (fn [db save]
               (let [chat-id (:chat-id writer-ctx)
                     player-id (:player-id writer-ctx)
                     sk (id/save-key chat-id player-id (:save-id writer-ctx))
                     pk (id/player-key chat-id player-id)
                     save-m (->save save)
                     agora (long (or (:agora-ms request) (System/currentTimeMillis)))
                     _ (when-not (hunt/pode-cacar? (:ultima-cacada-at save-m 0) agora)
                         (throw (err/error :hunt_cooldown
                                           {:restante-ms (hunt/cooldown-restante-ms
                                                          (:ultima-cacada-at save-m 0) agora)})))
                     prev (active-battle-id-for db chat-id player-id)
                     _ (when prev
                         (let [st (->battle (battle-entity db prev))]
                           (when (and st (or (:active? st) (:aguardando-captura? st)))
                             (throw (err/error :battle_already_active {:battle-id prev})))))
                     group-e (d/pull db '[*] [:group/chat-id chat-id])
                     _ (when (and (present? group-e)
                                  (:group/active-wild-battle-id group-e)
                                  (not= player-id (:group/active-wild-player-id group-e)))
                         (throw (err/error :chat_hunt_busy
                                           {:battle-id (:group/active-wild-battle-id group-e)
                                            :owner (:group/active-wild-player-id group-e)})))
                     colecao (query-collection db sk)
                     _ (when (empty? colecao)
                         (throw (err/error :no_active_pokemon {})))
                     ativo-idx (long (:ativo-index save-m 0))
                     pokemon-x (nth colecao (min ativo-idx (dec (count colecao))))
                     _ (when-not (pos? (long (:hp-atual pokemon-x 0)))
                         (throw (err/error :active_pokemon_fainted
                                           {:idx ativo-idx})))
                     candidates (mapv hunt/validar-candidato-basico!
                                      (or (:candidates request) []))
                     tipos (set (:tipos-encontro request))
                     surto? (boolean (:surto? request))
                     selvagem
                     (if surto?
                       (let [c (first candidates)]
                         (when-not c
                           (throw (err/error :hunt_no_candidates {:surto? true})))
                         c)
                       (hunt/selecionar-selvagem-progressivo
                        candidates tipos (:trainer-level save-m 1)
                        (:nivel pokemon-x 1) roll-forte))
                     selvagem (let [base (hunt/com-raridade selvagem)
                                    ;; Produção não manda shinyRoll; nil não pode ir
                                    ;; para (long) — ver NPE doubleValue no !pk caçar.
                                    com-shiny (if (some? (:shiny-roll request))
                                                (hunt/sortear-shiny base (:shiny-roll request))
                                                (hunt/sortear-shiny base))
                                    com-golpes (update com-shiny :golpes
                                                       #(moves/garantir-ataque-do-tipo
                                                         (or % []) (:tipos com-shiny)))]
                                ;; HP canônico JVM (species-hp-v1); atk/def do Node.
                                (-> com-golpes enrich-hp-base hunt/canonizar-hp-candidato))
                     somente-batalha? (not (capacity/cabe-pokemon? (count colecao) save-m))
                     battle-id (or (:battle-id request) operation-id)
                     state (battle/create-wild-battle
                            {:battle-id battle-id
                             :chat-id chat-id
                             :player-id player-id
                             :save-id (:save-id writer-ctx)
                             :fence-generation (:fence-generation writer-ctx)
                             :pokemon-x pokemon-x
                             :pokemon-o selvagem
                             :hp-x (:hp-atual pokemon-x)
                             :hp-o (:hp selvagem)
                             :status-x (:status pokemon-x)
                             :collection-index ativo-idx})
                     state (assoc state
                                  :bioma (:area-id request)
                                  :clima (:clima-id request)
                                  :surto? surto?
                                  :somente-batalha? somente-batalha?
                                  :tipos-encontro (vec tipos))
                     rev (long (:save/revision save 0))
                     species (or (:species selvagem) (:slug-especie selvagem)
                                 (:nome selvagem))
                     group-tx (if (present? group-e)
                                [[:db/add [:group/chat-id chat-id] :group/active-wild-battle-id battle-id]
                                 [:db/add [:group/chat-id chat-id] :group/active-wild-player-id player-id]]
                                [{:group/chat-id chat-id
                                  :group/label "grupo"
                                  :group/active-wild-battle-id battle-id
                                  :group/active-wild-player-id player-id}])
                     idle (battle-idle-store/touch-attrs agora)
                     state (merge state idle
                                  {:last-activity-at (:battle/last-activity-at idle)
                                   :idle-expires-at (:battle/idle-expires-at idle)})
                     tx (into group-tx
                              [(merge {:battle/id battle-id
                                       :battle/save [:save/key sk]
                                       :battle/player-key pk
                                       :battle/save-id (:save-id writer-ctx)
                                       :battle/kind "wild"
                                       :battle/active? true
                                       :battle/turn-index 0
                                       :battle/phase "active"
                                       :battle/collection-index (long ativo-idx)
                                       :battle/state-edn (battle/encode-state-edn state)}
                                      idle)
                               [:db/add [:player/key pk] :player/active-battle-id battle-id]
                               [:db/add [:save/key sk] :save/ultima-cacada-at agora]
                               [:db/cas [:save/key sk] :save/revision rev (inc rev)]
                               (pokedex-seen-tx db sk species)
                               {:operation-receipt/id operation-id
                                :operation-receipt/kind "hunt-start"
                                :operation-receipt/channel "gameplay"
                                :operation-receipt/payload-hash phash
                                :operation-receipt/player-key pk
                                :operation-receipt/save-id (:save-id writer-ctx)
                                :operation-receipt/summary
                                (pr-str {:battle-id battle-id
                                         :species species
                                         :raridade (:raridade selvagem)
                                         :shiny? (boolean (:shiny? selvagem))
                                         :somente-batalha? somente-batalha?})}])]
                 {:tx tx
                  :result {:operation-id operation-id
                           :duplicate false
                           :channel "gameplay"
                           :payload-hash phash
                           :battle-id battle-id
                           :battle state
                           :selvagem selvagem
                           :somente-batalha? somente-batalha?
                           :area-id (:area-id request)
                           :surto? surto?}})))
            (catch Exception ex
              (let [dup (receipt-entity (d/db conn) operation-id)]
                (if (present? dup)
                  (resolve-receipt dup phash operation-id)
                  (throw ex))))))))

  (evolve-pokemon! [_ writer-ctx request]
    (let [payload (ops/evolve-payload request)
          phash (ops/payload-hash payload)
          operation-id (:operation-id request)
          existing (receipt-entity (d/db conn) operation-id)]
      (or (resolve-receipt existing phash operation-id)
          (try
            (transact-with-writer!
             conn writer-ctx
             (fn [db save]
               (assert-no-busy-battle! db (:chat-id writer-ctx) (:player-id writer-ctx))
               (let [sk (id/save-key (:chat-id writer-ctx) (:player-id writer-ctx) (:save-id writer-ctx))
                     colecao (query-collection db sk)
                     idx (long (:idx request))
                     _ (coll/validate-index! idx (count colecao))
                     poke (nth colecao idx)
                     evoluido (evo/aplicar-evolucao poke (:dados request))
                     rev (long (:save/revision save 0))
                     pk (id/player-key (:chat-id writer-ctx) (:player-id writer-ctx))
                     lookup [:pokemon/id-pokemon (:id-pokemon poke)]
                     item-tx (when-let [item-id (:item-id request)]
                               (inventory-adjust-tx db sk item-id -1))
                     old-tipos (set (:tipos poke))
                     new-tipos (set (:tipos evoluido))
                     tipo-tx (concat
                              (map (fn [t] [:db/retract lookup :pokemon/tipos t])
                                   (remove new-tipos old-tipos))
                              (map (fn [t] [:db/add lookup :pokemon/tipos t])
                                   (remove old-tipos new-tipos)))
                     tx (into (or item-tx [])
                              (concat
                               tipo-tx
                               [[:db/cas [:save/key sk] :save/revision rev (inc rev)]
                                [:db/add lookup :pokemon/species (:species evoluido)]
                                [:db/add lookup :pokemon/nickname (:nome evoluido)]
                                [:db/add lookup :pokemon/hp (long (:hp evoluido))]
                                [:db/add lookup :pokemon/hp-atual (long (:hp-atual evoluido))]
                                [:db/add lookup :pokemon/ataque (long (:ataque evoluido))]
                                [:db/add lookup :pokemon/defesa (long (:defesa evoluido))]
                                [:db/add lookup :pokemon/atq-esp (long (:atq-esp evoluido))]
                                [:db/add lookup :pokemon/def-esp (long (:def-esp evoluido))]
                                [:db/add lookup :pokemon/veloc (long (:veloc evoluido))]
                                [:db/add lookup :pokemon/golpes-edn (pr-str (:golpes evoluido))]
                                {:operation-receipt/id operation-id
                                 :operation-receipt/kind "evolve"
                                 :operation-receipt/channel "gameplay"
                                 :operation-receipt/payload-hash phash
                                 :operation-receipt/player-key pk
                                 :operation-receipt/save-id (:save-id writer-ctx)
                                 :operation-receipt/summary
                                 (pr-str {:idx idx :nome-novo (:nome evoluido)})}]))
                     tx (cond-> tx
                          (:habilidade evoluido)
                          (conj [:db/add lookup :pokemon/habilidade (:habilidade evoluido)])
                          (:imagem evoluido)
                          (conj [:db/add lookup :pokemon/imagem (:imagem evoluido)])
                          (:imagem-shiny evoluido)
                          (conj [:db/add lookup :pokemon/imagem-shiny (:imagem-shiny evoluido)])
                          (number? (:hp-base evoluido))
                          (conj [:db/add lookup :pokemon/hp-base (long (:hp-base evoluido))])
                          (string? (:hp-formula-version evoluido))
                          (conj [:db/add lookup :pokemon/hp-formula-version
                                 (str (:hp-formula-version evoluido))]))]
                 {:tx tx
                  :result {:operation-id operation-id
                           :duplicate false
                           :channel "gameplay"
                           :payload-hash phash
                           :idx idx
                           :registro evoluido}})))
            (catch Exception ex
              (let [dup (receipt-entity (d/db conn) operation-id)]
                (if (present? dup)
                  (resolve-receipt dup phash operation-id)
                  (throw ex))))))))

  (learn-move! [_ writer-ctx request]
    (let [payload (ops/learn-move-payload request)
          phash (ops/payload-hash payload)
          operation-id (:operation-id request)
          existing (receipt-entity (d/db conn) operation-id)
          enrich-dup (fn [r]
                       (let [s (:summary r)]
                         (cond-> r
                           (map? s)
                           (merge (select-keys s [:idx :golpe-anterior :golpe-novo
                                                  :consume-item-id :item-qty-after
                                                  :id-pokemon :catalog-version])
                                  (when (:registro s) {:registro (:registro s)})
                                  {:duplicate true}))))]
      (or (some-> (resolve-receipt existing phash operation-id) enrich-dup)
          (try
            (transact-with-writer!
             conn writer-ctx
             (fn [db save]
               (assert-no-busy-battle! db (:chat-id writer-ctx) (:player-id writer-ctx))
               (let [sk (id/save-key (:chat-id writer-ctx) (:player-id writer-ctx) (:save-id writer-ctx))
                     colecao (query-collection db sk)
                     want-id (when-not (str/blank? (str (:id-pokemon request)))
                               (str (:id-pokemon request)))
                     idx-req (when (some? (:idx request)) (long (:idx request)))
                     indexed (mapv (fn [i p] (assoc p :collection-index i))
                                   (range) colecao)
                     poke (cond
                            want-id
                            (or (first (filter #(= (str (:id-pokemon %)) want-id) indexed))
                                (throw (err/error :pokemon_identity_mismatch
                                                  {:id-pokemon want-id
                                                   :reason "not-in-active-collection"})))
                            (some? idx-req)
                            (do (coll/validate-index! idx-req (count colecao))
                                (nth indexed idx-req))
                            :else
                            (throw (err/error :invalid_collection_index {:idx idx-req})))
                     idx (long (:collection-index poke))
                     ;; Se o cliente ainda manda idx, exige que bata com o id canônico.
                     _ (when (and want-id (some? idx-req) (not= idx idx-req))
                         (throw (err/error :pokemon_identity_mismatch
                                           {:id-pokemon want-id
                                            :idx idx-req
                                            :actual-idx idx
                                            :reason "collection-reordered"})))
                     oferta? (boolean (:oferta? request))
                     slot (:slot request)
                     golpes-antes (mapv moves/registro->golpe (or (:golpes poke) []))
                     golpe-anterior (when (some? slot)
                                      (when (and (integer? (long slot))
                                                 (<= 0 (long slot))
                                                 (< (long slot) (count golpes-antes)))
                                        (nth golpes-antes (long slot))))
                     expected-slug (when-not (str/blank? (str (:expected-slot-slug request)))
                                     (moves/identificador (:expected-slot-slug request)))
                     _ (when (and expected-slug (some? slot))
                         (let [atual (some-> golpe-anterior moves/chave)]
                           (when (not= expected-slug atual)
                             (throw (err/error :mt_slot_changed
                                               {:slot slot
                                                :expected expected-slug
                                                :actual atual})))))
                     consume-id (when-let [item-id (:consume-item-id request)]
                                  (str item-id))
                     mt? (= "mt" consume-id)
                     golpe* (if mt?
                              (mt-learnset/assert-mt-eligible!
                               poke (:golpe request) slot
                               {:catalog-version (:catalog-version request)
                                :consume-item-id consume-id})
                              (:golpe request))
                     atualizado (moves/aplicar-aprendizado poke golpe* slot oferta?)
                     golpe-novo (moves/registro->golpe (moves/golpe->registro golpe*))
                     rev (long (:save/revision save 0))
                     pk (id/player-key (:chat-id writer-ctx) (:player-id writer-ctx))
                     lookup [:pokemon/id-pokemon (:id-pokemon poke)]
                     item-tx (when consume-id
                               (inventory-adjust-tx db sk consume-id -1))
                     item-qty-after (when consume-id
                                      (dec (inventory-qty db sk consume-id)))
                     catalog-ver (when mt? (mt-learnset/catalog-version*))
                     summary {:idx idx
                              :slug (moves/chave golpe*)
                              :id-pokemon (:id-pokemon poke)
                              :golpe-anterior (when golpe-anterior
                                                (moves/golpe->registro golpe-anterior))
                              :golpe-novo (moves/golpe->registro golpe-novo)
                              :consume-item-id consume-id
                              :item-qty-after item-qty-after
                              :catalog-version catalog-ver
                              :registro (select-keys atualizado
                                                     [:id-pokemon :nome :species :nivel
                                                      :golpes :tipos :shiny :hp :hp-atual])}
                     tx (cond-> (vec (concat (or item-tx [])
                                             [[:db/cas [:save/key sk] :save/revision rev (inc rev)]
                                 [:db/add lookup :pokemon/golpes-edn (pr-str (:golpes atualizado))]
                                 [:db/add lookup :pokemon/historico-golpes-edn
                                  (pr-str (:historico-golpes atualizado))]
                                 [:db/add lookup :pokemon/golpes-removidos-edn
                                  (pr-str (:golpes-removidos atualizado))]
                                 {:operation-receipt/id operation-id
                                  :operation-receipt/kind "learn-move"
                                  :operation-receipt/channel "gameplay"
                                  :operation-receipt/payload-hash phash
                                  :operation-receipt/player-key pk
                                  :operation-receipt/save-id (:save-id writer-ctx)
                                  :operation-receipt/summary (pr-str summary)}]))
                           oferta?
                           (conj [:db/add lookup :pokemon/ofertas-golpes-edn
                                  (battle/encode-value-edn :pokemon/ofertas-golpes-edn (or (:ofertas-golpes atualizado)
                                              (:golpes-oferecidos atualizado) []))]))]
                 {:tx tx
                  :result {:operation-id operation-id
                           :duplicate false
                           :channel "gameplay"
                           :payload-hash phash
                           :idx idx
                           :id-pokemon (:id-pokemon poke)
                           :golpe-anterior golpe-anterior
                           :golpe-novo golpe-novo
                           :consume-item-id consume-id
                           :item-qty-after item-qty-after
                           :catalog-version catalog-ver
                           :registro atualizado}})))
            (catch Exception ex
              (let [dup (receipt-entity (d/db conn) operation-id)]
                (if (present? dup)
                  (enrich-dup (resolve-receipt dup phash operation-id))
                  (throw ex))))))))

  (set-active-pokemon! [_ writer-ctx request]
    (let [payload (ops/set-active-payload request)
          phash (ops/payload-hash payload)
          operation-id (:operation-id request)
          existing (receipt-entity (d/db conn) operation-id)]
      (or (resolve-receipt existing phash operation-id)
          (try
            (transact-with-writer!
             conn writer-ctx
             (fn [db save]
               (assert-no-busy-battle! db (:chat-id writer-ctx) (:player-id writer-ctx))
               (let [sk (id/save-key (:chat-id writer-ctx) (:player-id writer-ctx) (:save-id writer-ctx))
                     colecao (query-collection db sk)
                     idx (long (:idx request))
                     _ (coll/validate-index! idx (count colecao))
                     poke (nth colecao idx)
                     rev (long (:save/revision save 0))
                     pk (id/player-key (:chat-id writer-ctx) (:player-id writer-ctx))
                     tx [[:db/cas [:save/key sk] :save/revision rev (inc rev)]
                         [:db/add [:save/key sk] :save/ativo-index idx]
                         {:operation-receipt/id operation-id
                          :operation-receipt/kind "set-active"
                          :operation-receipt/channel "gameplay"
                          :operation-receipt/payload-hash phash
                          :operation-receipt/player-key pk
                          :operation-receipt/save-id (:save-id writer-ctx)
                          :operation-receipt/summary
                          (pr-str {:idx idx :nome (:nome poke)})}]]
                 {:tx tx
                  :result {:operation-id operation-id
                           :duplicate false
                           :channel "gameplay"
                           :payload-hash phash
                           :idx idx
                           :ativo-index idx
                           :pokemon poke}})))
            (catch Exception ex
              (let [dup (receipt-entity (d/db conn) operation-id)]
                (if (present? dup)
                  (resolve-receipt dup phash operation-id)
                  (throw ex))))))))

  (set-favorite-pokemon! [_ writer-ctx request]
    (let [clear? (boolean (:clear? request))
          payload (ops/set-favorite-payload request)
          phash (ops/payload-hash payload)
          operation-id (:operation-id request)
          existing (receipt-entity (d/db conn) operation-id)]
      (or (resolve-receipt existing phash operation-id)
          (try
            (transact-with-writer!
             conn writer-ctx
             (fn [db save]
               (let [sk (id/save-key (:chat-id writer-ctx) (:player-id writer-ctx) (:save-id writer-ctx))
                     colecao (query-collection db sk)
                     rev (long (:save/revision save 0))
                     pk (id/player-key (:chat-id writer-ctx) (:player-id writer-ctx))
                     save-m (->save save)
                     atual-id (:favorito-id-pokemon save-m)]
                 (if clear?
                   (let [tx (cond-> [[:db/cas [:save/key sk] :save/revision rev (inc rev)]
                                     {:operation-receipt/id operation-id
                                      :operation-receipt/kind "set-favorite"
                                      :operation-receipt/channel "gameplay"
                                      :operation-receipt/payload-hash phash
                                      :operation-receipt/player-key pk
                                      :operation-receipt/save-id (:save-id writer-ctx)
                                      :operation-receipt/summary (pr-str {:clear? true})}]
                              atual-id
                              (conj [:db/retract [:save/key sk] :save/favorito-id-pokemon atual-id]))]
                     {:tx tx
                      :result {:operation-id operation-id
                               :duplicate false
                               :channel "gameplay"
                               :payload-hash phash
                               :clear? true
                               :favorito nil}})
                   (let [idx (long (:idx request))
                         _ (coll/validate-index! idx (count colecao))
                         poke (nth colecao idx)
                         poke-id (:id-pokemon poke)
                         _ (when (str/blank? (str poke-id))
                             (throw (err/error :invalid_collection_index
                                               {:reason "missing-id-pokemon" :idx idx})))
                         tx [[:db/cas [:save/key sk] :save/revision rev (inc rev)]
                             [:db/add [:save/key sk] :save/favorito-id-pokemon poke-id]
                             {:operation-receipt/id operation-id
                              :operation-receipt/kind "set-favorite"
                              :operation-receipt/channel "gameplay"
                              :operation-receipt/payload-hash phash
                              :operation-receipt/player-key pk
                              :operation-receipt/save-id (:save-id writer-ctx)
                              :operation-receipt/summary
                              (pr-str {:idx idx :id poke-id :nome (:nome poke)})}]
                         ativo-idx (long (:ativo-index save-m 0))
                         ativou? (and (pos? (long (:hp-atual poke 0)))
                                      (not= ativo-idx idx))]
                     {:tx (cond-> tx
                            ativou?
                            (conj [:db/add [:save/key sk] :save/ativo-index idx]))
                      :result {:operation-id operation-id
                               :duplicate false
                               :channel "gameplay"
                               :payload-hash phash
                               :clear? false
                               :idx idx
                               :ativado? ativou?
                               :favorito {:id poke-id
                                          :nome (:nome poke)
                                          :collection-index idx}
                               :pokemon poke}})))))
            (catch Exception ex
              (let [dup (receipt-entity (d/db conn) operation-id)]
                (if (present? dup)
                  (resolve-receipt dup phash operation-id)
                  (throw ex))))))))

  (forget-move! [_ writer-ctx request]
    (let [payload (ops/forget-move-payload request)
          phash (ops/payload-hash payload)
          operation-id (:operation-id request)
          existing (receipt-entity (d/db conn) operation-id)]
      (or (resolve-receipt existing phash operation-id)
          (try
            (transact-with-writer!
             conn writer-ctx
             (fn [db save]
               (assert-no-busy-battle! db (:chat-id writer-ctx) (:player-id writer-ctx))
               (let [sk (id/save-key (:chat-id writer-ctx) (:player-id writer-ctx) (:save-id writer-ctx))
                     colecao (query-collection db sk)
                     idx (long (:idx request))
                     _ (coll/validate-index! idx (count colecao))
                     poke (nth colecao idx)
                     atualizado (moves/remover-golpe poke (:slot request))
                     removido (nth (mapv moves/registro->golpe (:golpes poke))
                                   (long (:slot request)))
                     rev (long (:save/revision save 0))
                     pk (id/player-key (:chat-id writer-ctx) (:player-id writer-ctx))
                     lookup [:pokemon/id-pokemon (:id-pokemon poke)]
                     tx [[:db/cas [:save/key sk] :save/revision rev (inc rev)]
                         [:db/add lookup :pokemon/golpes-edn (pr-str (:golpes atualizado))]
                         [:db/add lookup :pokemon/historico-golpes-edn
                          (pr-str (:historico-golpes atualizado))]
                         [:db/add lookup :pokemon/golpes-removidos-edn
                          (pr-str (:golpes-removidos atualizado))]
                         {:operation-receipt/id operation-id
                          :operation-receipt/kind "forget-move"
                          :operation-receipt/channel "gameplay"
                          :operation-receipt/payload-hash phash
                          :operation-receipt/player-key pk
                          :operation-receipt/save-id (:save-id writer-ctx)
                          :operation-receipt/summary
                          (pr-str {:idx idx :slug (moves/chave removido)})}]]
                 {:tx tx
                  :result {:operation-id operation-id
                           :duplicate false
                           :channel "gameplay"
                           :payload-hash phash
                           :idx idx
                           :removido removido
                           :registro atualizado}})))
            (catch Exception ex
              (let [dup (receipt-entity (d/db conn) operation-id)]
                (if (present? dup)
                  (resolve-receipt dup phash operation-id)
                  (throw ex))))))))

  (offer-move! [_ writer-ctx request]
    (let [payload (ops/offer-move-payload request)
          phash (ops/payload-hash payload)
          operation-id (:operation-id request)
          existing (receipt-entity (d/db conn) operation-id)]
      (or (resolve-receipt existing phash operation-id)
          (try
            (transact-with-writer!
             conn writer-ctx
             (fn [db save]
               (assert-no-busy-battle! db (:chat-id writer-ctx) (:player-id writer-ctx))
               (let [sk (id/save-key (:chat-id writer-ctx) (:player-id writer-ctx) (:save-id writer-ctx))
                     colecao (query-collection db sk)
                     idx (long (:idx request))
                     _ (coll/validate-index! idx (count colecao))
                     poke (nth colecao idx)
                     offered (moves/oferecer-golpe poke (:golpe request))
                     atualizado (:registro offered)
                     rev (long (:save/revision save 0))
                     pk (id/player-key (:chat-id writer-ctx) (:player-id writer-ctx))
                     lookup [:pokemon/id-pokemon (:id-pokemon poke)]
                     tx [[:db/cas [:save/key sk] :save/revision rev (inc rev)]
                         [:db/add lookup :pokemon/golpes-edn (pr-str (:golpes atualizado))]
                         [:db/add lookup :pokemon/historico-golpes-edn
                          (pr-str (:historico-golpes atualizado))]
                         [:db/add lookup :pokemon/golpes-removidos-edn
                          (pr-str (or (:golpes-removidos atualizado) []))]
                         [:db/add lookup :pokemon/ofertas-golpes-edn
                          (battle/encode-value-edn :pokemon/ofertas-golpes-edn (or (:ofertas-golpes atualizado)
                                      (:golpes-oferecidos atualizado) []))]
                         {:operation-receipt/id operation-id
                          :operation-receipt/kind "offer-move"
                          :operation-receipt/channel "gameplay"
                          :operation-receipt/payload-hash phash
                          :operation-receipt/player-key pk
                          :operation-receipt/save-id (:save-id writer-ctx)
                          :operation-receipt/summary
                          (pr-str {:idx idx
                                   :resultado (:resultado offered)
                                   :slug (moves/chave (:golpe request))})}]]
                 {:tx tx
                  :result {:operation-id operation-id
                           :duplicate false
                           :channel "gameplay"
                           :payload-hash phash
                           :idx idx
                           :resultado (:resultado offered)
                           :registro atualizado}})))
            (catch Exception ex
              (let [dup (receipt-entity (d/db conn) operation-id)]
                (if (present? dup)
                  (resolve-receipt dup phash operation-id)
                  (throw ex))))))))

  (refuse-offer! [_ writer-ctx request]
    (let [payload (ops/refuse-offer-payload request)
          phash (ops/payload-hash payload)
          operation-id (:operation-id request)
          existing (receipt-entity (d/db conn) operation-id)]
      (or (resolve-receipt existing phash operation-id)
          (try
            (transact-with-writer!
             conn writer-ctx
             (fn [db save]
               (assert-no-busy-battle! db (:chat-id writer-ctx) (:player-id writer-ctx))
               (let [sk (id/save-key (:chat-id writer-ctx) (:player-id writer-ctx) (:save-id writer-ctx))
                     colecao (query-collection db sk)
                     idx (long (:idx request))
                     _ (coll/validate-index! idx (count colecao))
                     poke (nth colecao idx)
                     atualizado (moves/recusar-oferta poke)
                     rev (long (:save/revision save 0))
                     pk (id/player-key (:chat-id writer-ctx) (:player-id writer-ctx))
                     lookup [:pokemon/id-pokemon (:id-pokemon poke)]
                     tx [[:db/cas [:save/key sk] :save/revision rev (inc rev)]
                         [:db/add lookup :pokemon/ofertas-golpes-edn
                          (battle/encode-value-edn :pokemon/ofertas-golpes-edn (or (:ofertas-golpes atualizado) []))]
                         {:operation-receipt/id operation-id
                          :operation-receipt/kind "refuse-offer"
                          :operation-receipt/channel "gameplay"
                          :operation-receipt/payload-hash phash
                          :operation-receipt/player-key pk
                          :operation-receipt/save-id (:save-id writer-ctx)
                          :operation-receipt/summary
                          (pr-str {:idx idx})}]]
                 {:tx tx
                  :result {:operation-id operation-id
                           :duplicate false
                           :channel "gameplay"
                           :payload-hash phash
                           :idx idx
                           :registro atualizado}})))
            (catch Exception ex
              (let [dup (receipt-entity (d/db conn) operation-id)]
                (if (present? dup)
                  (resolve-receipt dup phash operation-id)
                  (throw ex))))))))

  (relearn-move! [_ writer-ctx request]
    (let [payload (ops/relearn-move-payload request)
          phash (ops/payload-hash payload)
          operation-id (:operation-id request)
          existing (receipt-entity (d/db conn) operation-id)]
      (or (resolve-receipt existing phash operation-id)
          (try
            (transact-with-writer!
             conn writer-ctx
             (fn [db save]
               (assert-no-busy-battle! db (:chat-id writer-ctx) (:player-id writer-ctx))
               (let [sk (id/save-key (:chat-id writer-ctx) (:player-id writer-ctx) (:save-id writer-ctx))
                     colecao (query-collection db sk)
                     idx (long (:idx request))
                     _ (coll/validate-index! idx (count colecao))
                     poke (nth colecao idx)
                     slug (str (:slug request))
                     golpe (or (moves/golpe-do-historico poke slug)
                               (throw (err/error :move_not_in_history {:slug slug})))
                     atualizado (moves/preparar-aprendizado poke golpe (:slot request))
                     save-eco (economy-store/entity->economy-save save)
                     preco (long moves/preco-reaprender)
                     _ (economy-store/assert-debit! save-eco preco)
                     coin-part (economy-store/apply-delta-tx
                                {:sk sk :save save :delta (- preco)
                                 :operation-id operation-id :source "relearn"
                                 :role "primary"})
                     rev (long (:save/revision save 0))
                     pk (id/player-key (:chat-id writer-ctx) (:player-id writer-ctx))
                     lookup [:pokemon/id-pokemon (:id-pokemon poke)]
                     tx (into [[:db/cas [:save/key sk] :save/revision rev (inc rev)]
                               [:db/add lookup :pokemon/golpes-edn (pr-str (:golpes atualizado))]
                               [:db/add lookup :pokemon/historico-golpes-edn
                                (pr-str (:historico-golpes atualizado))]
                               [:db/add lookup :pokemon/golpes-removidos-edn
                                (pr-str (:golpes-removidos atualizado))]
                               {:operation-receipt/id operation-id
                                :operation-receipt/kind "relearn-move"
                                :operation-receipt/channel "gameplay"
                                :operation-receipt/payload-hash phash
                                :operation-receipt/player-key pk
                                :operation-receipt/save-id (:save-id writer-ctx)
                                :operation-receipt/summary
                                (pr-str {:idx idx :slug slug :coins (- preco)})}]
                              (:tx coin-part))]
                 {:tx tx
                  :result {:operation-id operation-id
                           :duplicate false
                           :channel "gameplay"
                           :payload-hash phash
                           :idx idx
                           :slug slug
                           :preco preco
                           :coins-depois (:operational-after coin-part)
                           :registro atualizado}})))
            (catch Exception ex
              (let [dup (receipt-entity (d/db conn) operation-id)]
                (if (present? dup)
                  (resolve-receipt dup phash operation-id)
                  (throw ex))))))))

  (start-wild-battle! [_ writer-ctx request]
    (let [payload (ops/start-battle-payload request)
          phash (ops/payload-hash payload)
          operation-id (:operation-id request)
          battle-id (or (:battle-id request) operation-id)
          existing (receipt-entity (d/db conn) operation-id)]
      (or (resolve-receipt existing phash operation-id)
          (try
            (transact-with-writer!
             conn writer-ctx
             (fn [db save]
               (let [pk (id/player-key (:chat-id writer-ctx) (:player-id writer-ctx))
                     sk (id/save-key (:chat-id writer-ctx) (:player-id writer-ctx) (:save-id writer-ctx))
                     prev (active-battle-id-for db (:chat-id writer-ctx) (:player-id writer-ctx))
                     _ (when prev
                         (let [b (battle-entity db prev)
                               st (when (present? b) (->battle b))]
                           (when (and st (or (:active? st) (:aguardando-captura? st)))
                             (throw (err/error :battle_already_active {:battle-id prev})))))
                     agora (long (or (:agora request) (System/currentTimeMillis)))
                     idle (battle-idle-store/touch-attrs agora)
                     state (merge (battle/create-wild-battle
                                   (merge request
                                          {:battle-id battle-id
                                           :chat-id (:chat-id writer-ctx)
                                           :player-id (:player-id writer-ctx)
                                           :save-id (:save-id writer-ctx)
                                           :fence-generation (:fence-generation writer-ctx)}))
                                  {:last-activity-at (:battle/last-activity-at idle)
                                   :idle-expires-at (:battle/idle-expires-at idle)})
                     rev (long (:save/revision save 0))]
                 {:tx [(merge {:battle/id battle-id
                               :battle/save [:save/key sk]
                               :battle/player-key pk
                               :battle/save-id (:save-id writer-ctx)
                               :battle/kind "wild"
                               :battle/active? true
                               :battle/turn-index 0
                               :battle/phase "active"
                               :battle/collection-index (long (:collection-index state 0))
                               :battle/state-edn (battle/encode-state-edn state)}
                              idle)
                       [:db/add [:player/key pk] :player/active-battle-id battle-id]
                       [:db/cas [:save/key sk] :save/revision rev (inc rev)]
                       {:operation-receipt/id operation-id
                        :operation-receipt/kind "start-battle"
                        :operation-receipt/channel "gameplay"
                        :operation-receipt/payload-hash phash
                        :operation-receipt/player-key pk
                        :operation-receipt/save-id (:save-id writer-ctx)
                        :operation-receipt/summary (pr-str {:battle-id battle-id})}]
                  :result {:operation-id operation-id
                           :duplicate false
                           :channel "gameplay"
                           :payload-hash phash
                           :battle state}})))
            (catch Exception ex
              (let [dup (receipt-entity (d/db conn) operation-id)]
                (if (present? dup)
                  (resolve-receipt dup phash operation-id)
                  (throw ex))))))))

  (confirm-battle-turn! [_ writer-ctx request]
    (let [payload (ops/battle-turn-payload request)
          phash (ops/payload-hash payload)
          operation-id (:operation-id request)
          existing (receipt-entity (d/db conn) operation-id)
          player-key (id/player-key (:chat-id writer-ctx) (:player-id writer-ctx))
          assert-owner! (fn [be]
                          (when (present? be)
                            (when-not (= player-key (:battle/player-key be))
                              (throw (err/error :encounter_owner_mismatch {})))
                            (when (= "pvp" (:battle/kind be))
                              (throw (err/error :battle_not_active {:kind :pvp})))))
          _ (when (and (present? existing)
                       (not= player-key (:operation-receipt/player-key existing)))
              (throw (err/error :encounter_owner_mismatch {})))
          agora-pre (long (or (:agora request) (System/currentTimeMillis)))
          battle-id (:battle-id request)
          ;; Eager expire se prazo já passou — impede ação e limpa ponteiros.
          _ (when battle-id
              (let [be0 (battle-entity (d/db conn) battle-id)]
                (assert-owner! be0)
                (when (and (present? be0)
                           (not (true? (:battle/idle-expired? be0)))
                           (battle-idle/expired? (:battle/idle-expires-at be0) agora-pre))
                  (battle-idle-store/expire-battle! conn battle-id agora-pre)
                  (throw (err/error :battle_idle_expired
                                    {:battle-id battle-id
                                     :expires-at (:battle/idle-expires-at be0)
                                     :agora agora-pre})))))]
      (or (resolve-receipt existing phash operation-id)
          (try
            (transact-with-writer!
             conn writer-ctx
             (fn [db save]
               (let [battle-id (:battle-id request)
                     be (battle-entity db battle-id)
                     _ (when-not (present? be)
                         (throw (err/error :battle_not_found {:battle-id battle-id})))
                     _ (assert-owner! be)
                     _ (when-not (= (:battle/save-id be) (:save-id writer-ctx))
                         (throw (err/error :battle_save_mismatch
                                           {:battle (:battle/save-id be)
                                            :writer (:save-id writer-ctx)})))
                     agora (long (or (:agora request) (System/currentTimeMillis)))
                     _ (battle-idle-store/assert-battle-not-idle-expired! be agora)
                     state (->battle be)
                     expected (long (:expected-turn-index request (:turn-index state)))
                     _ (when-not (= expected (long (:turn-index state)))
                         (throw (err/error :stale_turn_index
                                           {:expected expected
                                            :actual (:turn-index state)})))
                     action (keyword (:action request))
                     item-id (when (= :item action)
                               (shop/normalizar-item (str (:item-id request))))
                     ;; Poção/cura mid-caça: valida inventário antes do turno (legado).
                     inv-tx (when (= :item action)
                              (inventory-adjust-tx db
                                                   (id/save-key (:chat-id writer-ctx)
                                                                (:player-id writer-ctx)
                                                                (:save-id writer-ctx))
                                                   item-id -1))
                     next-state (battle/apply-player-turn
                                 state
                                 {:action action
                                  :move-index (:move-index request)
                                  :item-id item-id}
                                 (:rng request))
                     pk (id/player-key (:chat-id writer-ctx) (:player-id writer-ctx))
                     sk (id/save-key (:chat-id writer-ctx) (:player-id writer-ctx) (:save-id writer-ctx))
                     rev (long (:save/revision save 0))
                     gym? (= :gym (:kind next-state))
                     gym-finished? (and gym? (not (:active? next-state)))
                     idx (long (or (get-in next-state [:indices-ativos :x])
                                   (:collection-index next-state 0)))
                     ;; XP/HP sempre pelo id do combatente — collection-index pode
                     ;; divergir da posição no vetor ordenado (gaps/releases).
                     id-fighter (or (get-in next-state [:pokemons :x :id-pokemon])
                                    (get-in next-state [:pokemons :x "id-pokemon"]))
                     ;; Ataque comum só persiste HP/status do combatente. Vitória,
                     ;; derrota, captura, ginásio e snapshots sem ID mantêm o fluxo anterior.
                     poke-direto (when (and (= :attack action)
                                            (= :wild (:kind next-state))
                                            (:active? next-state)
                                            (not (:aguardando-captura? next-state))
                                            id-fighter)
                                   (get (query-party-hp db sk [id-fighter]) id-fighter))
                     colecao (when-not poke-direto (query-collection db sk))
                     poke (or poke-direto
                              (when id-fighter
                                (some #(when (= (:id-pokemon %) id-fighter) %)
                                      colecao))
                              (when (and (seq colecao) (< idx (count colecao)))
                                (nth colecao idx)))
                     save-m (->save save)
                     next-state (if (:aguardando-captura? next-state)
                                  (let [o' (capture/assegurar-raridade
                                            (get-in next-state [:pokemons :o]))
                                        st' (assoc-in next-state [:pokemons :o] o')]
                                    (assoc st'
                                           :tentativas-captura 0
                                           :chance-base-captura
                                           (capture/chance-base-pos-batalha
                                            o'
                                            (get-in st' [:status :o])
                                            (:sequencia-capturas save-m 0))))
                                  next-state)
                     ;; Bolsa cheia na vitória (somente-batalha ou capacidade esgotada):
                     ;; libera selvagem — recompensa de batalha abaixo; sequência zera.
                     next-state (if (and (:aguardando-captura? next-state)
                                         (or (:somente-batalha? next-state)
                                             (not (capacity/cabe-pokemon?
                                                   (count colecao) save-m))))
                                  (assoc next-state
                                         :aguardando-captura? false
                                         :phase :finished
                                         :selvagem-liberado-bolsa-cheia? true)
                                  next-state)
                     ;; Vitória de caça: XP/PE de batalha na hora (capturar ou liberar).
                     ;; Flag no estado evita duplicar em retry/captura.
                     grant-battle?
                     (and (not gym?)
                          (= :win (:outcome next-state))
                          (not (true? (:recompensas-batalha-concedidas? state)))
                          (or (:aguardando-captura? next-state)
                              (:selvagem-liberado-bolsa-cheia? next-state)))
                     battle-rew (when grant-battle?
                                  (capture/recompensa-batalha-caca
                                   {:raridade (capture/raridade-de
                                               (get-in next-state [:pokemons :o]))}))
                     rew (cond
                           grant-battle?
                           {:pokemon-xp (long (:xp battle-rew))
                            :pe (long (:pe battle-rew 0))
                            :coins 0
                            :bonus-xp (:bonus-xp battle-rew)
                            :battle-reward? true}
                           :else
                           (battle/reward-for-outcome (:outcome next-state)))
                     next-state (cond-> next-state
                                  grant-battle?
                                  (assoc :recompensas-batalha-concedidas? true))
                     ;; XP de batalha também com aguardando-captura (antes era deferido).
                     battle-hp-x (long (get-in next-state [:hp :x] 0))
                     xp-part (when (and (not gym?) poke (pos? (long (:pokemon-xp rew 0)))
                                        (not (:active? next-state))
                                        (or (not (:aguardando-captura? next-state))
                                            (:battle-reward? rew)))
                               ;; Override + omit: HP de combate fica só em hp-sync
                               ;; (um writer). XP/evo não reemitem :pokemon/hp-atual.
                               ;; flat9: derrota mín. 1 e vitória de caça já são pontos
                               ;; flat canônicos — não reinterpretar como :atividade.
                               (apply-pokemon-xp-tx
                                (assoc poke :hp-atual battle-hp-x)
                                (long (:pokemon-xp rew 0))
                                {:hp-atual-override battle-hp-x
                                 :omit-hp-atual? true
                                 :unidade (if (:battle-reward? rew) :atividade :flat9)}))
                     exp-share-parts
                     (when (and grant-battle? xp-part (= shop/exp-share-id (:item poke)))
                       (into []
                             (comp (filter :in-party)
                                   (remove #(= (:id-pokemon poke) (:id-pokemon %)))
                                   (filter #(and (pos? (:hp-atual %))
                                                 (< (:nivel %) growth/nivel-maximo)
                                                 (not (growth/ambiguous-legacy? %))))
                                   (map #(apply-pokemon-xp-tx % 1 {:unidade :flat9})))
                             colecao))
                     pe-batalha-tx
                     (when (and grant-battle? (pos? (long (:pe rew 0))))
                       (let [v (long (:save/vitorias-treinador save 0))]
                         [[:db/add [:save/key sk] :save/vitorias-treinador
                           (+ v (long (:pe rew)))]]))
                     ;; Liberação automática (bolsa cheia) zera sequência de capturas.
                     seq-liberar-tx
                     (when (:selvagem-liberado-bolsa-cheia? next-state)
                       (let [seq-atual (long (:sequencia-capturas save-m 0))
                             maior (long (:maior-sequencia-capturas save-m 0))]
                         [[:db/add [:save/key sk] :save/sequencia-capturas 0]
                          [:db/add [:save/key sk] :save/maior-sequencia-capturas
                           (max maior seq-atual)]]))
                     ;; Derrota ou fuga durante combate selvagem encerram sem captura.
                     seq-fim-sem-captura-tx
                     (when (and (= :wild (:kind next-state))
                                (#{:lose :flee} (:outcome next-state))
                                (not (:active? next-state)))
                       (let [seq-atual (long (:sequencia-capturas save-m 0))
                             maior (long (:maior-sequencia-capturas save-m 0))]
                         [[:db/add [:save/key sk] :save/sequencia-capturas 0]
                          [:db/add [:save/key sk] :save/maior-sequencia-capturas
                           (max maior seq-atual)]]))
                     clear-active (when (and (not (:active? next-state))
                                             (not (:aguardando-captura? next-state)))
                                    (into [[:db/retract [:player/key pk] :player/active-battle-id battle-id]]
                                          (or (clear-chat-wild-tx db (:chat-id writer-ctx) battle-id) [])))
                     colecao' (if gym-finished?
                                (sync-colecao-from-gym-battle colecao next-state)
                                colecao)
                     venceu? (= :win (:outcome next-state))
                     agora (long (or (:agora request) (System/currentTimeMillis)))
                     dia (or (:dia request)
                             (mundo/dia-atual (java.time.Instant/ofEpochMilli agora)))
                     pedra-roll (or (:pedra-roll request)
                                    (get-in request [:rng :pedra])
                                    (rand-int 100))
                     gk (when gym-finished?
                          (id/gym-occupation-key (:chat-id writer-ctx) (:gym-id next-state)))
                     slot (when gym-finished?
                            (d/pull db '[*] [:gym-occupation/key gk]))
                     statistics (when gym-finished?
                                  (d/pull db '[*]
                                          [:gym-statistics/key
                                           (gym-store/statistics-key
                                            (:chat-id writer-ctx) (:gym-id next-state))]))
                     ocup (when gym-finished?
                            (gym-store/occupation->map slot edn-read present?))
                     resolve-part
                     (when gym-finished?
                       (gym-store/build-resolve-tx
                        {:db db :save save :writer-ctx writer-ctx
                         :omit-receipt? true
                         :request {:operation-id operation-id
                                   :payload-hash phash
                                   :gym-id (:gym-id next-state)
                                   :venceu? venceu?
                                   :dia dia
                                   :agora agora
                                   :pedra-roll pedra-roll
                                   :nome (:desafiante-nome next-state)
                                   :participacao (or (get-in next-state [:participacao :x]) {})
                                   :ginasios (:ginasios save-m {})
                                   :indices (when venceu? (:team-x-indices next-state))
                                   :modo (some-> (:modo next-state) name)
                                   :expected-revision (:expected-revision next-state 0)}
                         :ocupacao ocup :colecao colecao'
                         :statistics-entity statistics
                         :slot-revision (long (or (:gym-occupation/revision slot) 0))
                         :query-collection query-collection
                         :save-entity save-entity
                         :player-entity player-entity
                         :pokemon-entity-map pokemon-entity-map
                         :apply-pokemon-xp-tx apply-pokemon-xp-tx
                         :inventory-adjust-tx inventory-adjust-tx}))
                     ;; No encerramento do ginásio, o XP já parte do HP pós-golpe
                     ;; (colecao') e aplica a regra canônica de subida/evolução.
                     ;; Para esses IDs, não repetir HP na sincronização, só status.
                     hp-gravado-pelo-xp
                     (into #{}
                           (keep (fn [datom]
                                   (when (vector? datom)
                                     (let [[op lookup attr] datom]
                                       (when (and (= :db/add op)
                                                  (= :pokemon/hp-atual attr)
                                                  (vector? lookup)
                                                  (= :pokemon/id-pokemon (first lookup)))
                                         (second lookup))))))
                           (:tx resolve-part))
                     hp-sync (if gym?
                               (gym-battle-hp-txs colecao next-state hp-gravado-pelo-xp)
                               (pokemon-hp-status-tx
                                poke battle-hp-x
                                (get-in next-state [:status :x])
                                (:status poke)))
                     still-open? (or (:active? next-state) (:aguardando-captura? next-state))
                     idle-touch (when still-open?
                                  (battle-idle-store/touch-attrs agora))
                     next-state (cond-> next-state
                                  idle-touch
                                  (assoc :last-activity-at (:battle/last-activity-at idle-touch)
                                         :idle-expires-at (:battle/idle-expires-at idle-touch)))
                     ;; CAS idle-expired? só quando o attr já é false (legado nil
                     ;; falharia CAS false→false). Expire usa CAS em expires-at.
                     idle-cas (when (false? (:battle/idle-expired? be))
                                [[:db/cas [:battle/id battle-id] :battle/idle-expired?
                                  false false]])
                     battle-core (cond-> (into [[:db/cas [:battle/id battle-id] :battle/turn-index
                                                 expected (long (:turn-index next-state))]
                                                [:db/add [:battle/id battle-id] :battle/active?
                                                 (boolean (:active? next-state))]
                                                [:db/add [:battle/id battle-id] :battle/phase
                                                 (name (:phase next-state))]
                                                [:db/add [:battle/id battle-id] :battle/state-edn
                                                 (battle/encode-state-edn next-state)]
                                                {:operation-receipt/id operation-id
                                                 :operation-receipt/kind "battle-turn"
                                                 :operation-receipt/channel "gameplay"
                                                 :operation-receipt/payload-hash phash
                                                 :operation-receipt/player-key pk
                                                 :operation-receipt/save-id (:save-id writer-ctx)
                                                 :operation-receipt/summary
                                                 (pr-str {:battle-id battle-id
                                                          :turn (:turn-index next-state)
                                                          :outcome (:outcome next-state)
                                                          :kind (:kind next-state)
                                                          :gym-id (:gym-id next-state)})}]
                                          (or idle-cas []))
                                   idle-touch (into (map (fn [[k v]]
                                                           [:db/add [:battle/id battle-id] k v])
                                                         idle-touch)))
                     ;; Ginásio finalizado: revision CAS vem do resolve.
                     rev-tx (when-not gym-finished?
                              [[:db/cas [:save/key sk] :save/revision rev (inc rev)]])
                     tx (into (into battle-core (or rev-tx []))
                              (concat (or inv-tx [])
                                      (or hp-sync [])
                                      (or pe-batalha-tx [])
                                      (or seq-liberar-tx [])
                                      (or seq-fim-sem-captura-tx [])
                                      (or clear-active [])
                                      (or (:tx xp-part) [])
                                      (mapcat :tx exp-share-parts)
                                      (or (:tx resolve-part) [])))]
                 {:tx tx
                  :result {:operation-id operation-id
                           :duplicate false
                           :channel "gameplay"
                           :payload-hash phash
                           :battle next-state
                           :subida (:subida xp-part)
                           :reward (if gym-finished?
                                     (:reward (:result resolve-part))
                                     (let [applied (if (seq (:tx xp-part))
                                                     (long (:pokemon-xp rew 0))
                                                     0)]
                                       (cond-> (assoc rew :pokemon-xp applied)
                                         (seq exp-share-parts)
                                         (assoc :exp-share-count (count exp-share-parts)))))
                           :gym-resolve (when gym-finished? (:result resolve-part))}})))
            (catch Exception ex
              (let [dup (receipt-entity (d/db conn) operation-id)]
                (if (present? dup)
                  (do
                    (when-not (= player-key (:operation-receipt/player-key dup))
                      (throw (err/error :encounter_owner_mismatch {})))
                    (resolve-receipt dup phash operation-id))
                  (throw ex))))))))

  (get-battle [_ battle-id]
    (->battle (battle-entity (d/db conn) battle-id)))

  (active-battle [_ chat-id player-id]
    (when-let [bid (active-battle-id-for (d/db conn) chat-id player-id)]
      (let [b (->battle (battle-entity (d/db conn) bid))]
        (when (or (:active? b) (:aguardando-captura? b))
          b))))

  (get-gym-occupation [_ chat-id gym-id]
    (let [e (d/pull (d/db conn) '[*] [:gym-occupation/key (id/gym-occupation-key chat-id gym-id)])]
      (gym-store/occupation->map e edn-read present?)))

  (get-gym-statistics [_ chat-id gym-id]
    (let [e (d/pull (d/db conn) '[*]
                    [:gym-statistics/key (gym-store/statistics-key chat-id gym-id)])]
      (gym-store/statistics->map e edn-read present?)))

  (list-gym-occupations-for-player [_ chat-id player-id]
    (let [pk (id/player-key chat-id player-id)
          rows (d/q '[:find (pull ?g [*])
                      :in $ ?pk
                      :where [?g :gym-occupation/player-key ?pk]]
                    (d/db conn) pk)]
      (mapv (fn [[e]] (gym-store/occupation->map e edn-read present?)) rows)))

  (set-gym-team! [_ writer-ctx selection]
    (transact-with-writer!
     conn writer-ctx
     (fn [db save]
       (let [{:keys [chat-id player-id save-id]} writer-ctx
             sk (id/save-key chat-id player-id save-id)
             pk (id/player-key chat-id player-id)
             scoped? (map? selection)
             gym-id (:gym-id selection)
             supplied (if scoped? (:indices selection) selection)
             reuse? (and gym-id (nil? supplied))
             idxs (mapv long (or (if reuse? (edn-read (:save/time-ginasio-edn save)) supplied) []))
             _ (when-not (and (= 3 (count idxs)) (= 3 (count (set idxs))))
                 (throw (err/error :invalid_gym_team {:indices idxs})))
             colecao (query-collection db sk)
             _ (doseq [i idxs] (coll/validate-index! i (count colecao)))
             registros (mapv #(nth colecao %) idxs)
             g (when gym-id
                 (or (gym/obter-ginasio gym-id)
                     (throw (err/error :unknown_gym {:gym-id gym-id}))))
             _ (when g (gym/validar-especializacao! g registros))
             gk (when g (id/gym-occupation-key chat-id (:id g)))
             slot (when gk (d/pull db '[*] [:gym-occupation/key gk]))
             own? (and (= pk (:gym-occupation/player-key slot))
                       (= save-id (:gym-occupation/save-id slot)))
             _ (when (and own? (not= "snapshot" (:gym-occupation/custodia slot)))
                 (throw (err/error :gym_legacy_defense {})))
             rev (long (:save/revision save 0))
             occ-rev (long (:gym-occupation/revision slot 0))]
         {:tx (concat
               [[:db/cas [:save/key sk] :save/revision rev (if reuse? rev (inc rev))]]
               (when-not reuse?
                 [[:db/add [:save/key sk] :save/time-ginasio-edn (pr-str idxs)]])
               (cond
                 own? [[:db/cas [:gym-occupation/key gk] :gym-occupation/revision occ-rev (inc occ-rev)]
                       [:db/add [:gym-occupation/key gk] :gym-occupation/team-edn
                        (battle/encode-gym-team-edn registros)]]
                 (not scoped?) (gym-store/snapshot-refresh-tx db chat-id pk save-id registros)))
          :result {:time-ginasio idxs :defense-updated (boolean own?)}}))))

  (list-named-teams [_ chat-id player-id save-id]
    (let [db (d/db conn)
          _ (when-not (present? (player-entity db chat-id player-id))
              (throw (err/error :player_not_found {:chat-id chat-id :player-id player-id})))
          e (save-entity db chat-id player-id save-id)
          _ (when-not (present? e)
              (throw (err/error :save_not_found {:save-id save-id})))
          teams (or (edn-read (:save/times-prontos-edn e)) {})
          collection (query-collection db (id/save-key chat-id player-id save-id))
          by-id (into {} (map (juxt :id-pokemon identity) collection))]
      (mapv (fn [[name team]]
              (let [ids (vec (:pokemon-ids team []))]
                {:name name
                 :pokemon-ids ids
                 :indices (mapv #(some-> (get by-id %) :collection-index) ids)
                 :available? (every? #(contains? by-id %) ids)}))
            (sort-by key teams))))

  (save-named-team! [_ writer-ctx request]
    (let [op (:operation-id request)
          payload (select-keys request [:name :indices :pokemon-ids])
          phash (reward/payload-hash payload)
          existing (receipt-entity (d/db conn) op)]
      (or (resolve-receipt existing phash op)
          (try
            (transact-with-writer!
             conn writer-ctx
             (fn [db save]
               (let [name (normalize-team-name (:name request))
                     idxs (mapv long (or (:indices request) []))
                     _ (when (str/blank? name) (throw (err/error :invalid_team {:reason :blank_name})))
                     _ (when-not (and (= 3 (count idxs)) (= 3 (count (set idxs))))
                         (throw (err/error :invalid_team {:indices idxs})))
                     collection (query-collection db (id/save-key (:chat-id writer-ctx) (:player-id writer-ctx) (:save-id writer-ctx)))
                     _ (doseq [i idxs] (coll/validate-index! i (count collection)))
                     ids (mapv #(get (nth collection %) :id-pokemon) idxs)
                     _ (when (some nil? ids) (throw (err/error :invalid_team {:indices idxs})))
                     teams (assoc (or (edn-read (:save/times-prontos-edn save)) {}) name {:pokemon-ids ids})
                     rev (long (:save/revision save 0))
                     result {:operation-id op :duplicate false :name name :pokemon-ids ids :indices idxs}]
                 {:tx [[:db/add [:save/key (id/save-key (:chat-id writer-ctx) (:player-id writer-ctx) (:save-id writer-ctx))] :save/times-prontos-edn (pr-str teams)]
                       [:db/cas [:save/key (id/save-key (:chat-id writer-ctx) (:player-id writer-ctx) (:save-id writer-ctx))] :save/revision rev (inc rev)]
                       {:operation-receipt/id op :operation-receipt/kind "named-team-save"
                        :operation-receipt/channel "gameplay" :operation-receipt/payload-hash phash
                        :operation-receipt/player-key (id/player-key (:chat-id writer-ctx) (:player-id writer-ctx))
                        :operation-receipt/save-id (:save-id writer-ctx)
                        :operation-receipt/summary (pr-str result)}]
                  :result result})))
            (catch Exception ex
              (or (resolve-receipt (receipt-entity (d/db conn) op) phash op) (throw ex)))))))

  (use-named-team! [_ writer-ctx request]
    (let [op (:operation-id request) destination (keyword (str/lower-case (str (or (:destination request) "ginasio"))))
          payload (select-keys request [:name :destination]) phash (reward/payload-hash payload)
          existing (receipt-entity (d/db conn) op)]
      (or (resolve-receipt existing phash op)
          (try
            (transact-with-writer! conn writer-ctx
             (fn [db save]
               (let [name (normalize-team-name (:name request))
                     teams (or (edn-read (:save/times-prontos-edn save)) {})
                     ids (vec (get-in teams [name :pokemon-ids]))
                     collection (query-collection db (id/save-key (:chat-id writer-ctx) (:player-id writer-ctx) (:save-id writer-ctx)))
                     by-id (into {} (map (juxt :id-pokemon identity) collection))
                     idxs (mapv by-id ids)
                     _ (when-not (seq ids) (throw (err/error :team_not_found {:name name})))
                     _ (when-not (= 3 (count ids)) (throw (err/error :invalid_team {:name name})))
                     _ (when-not (= destination :ginasio)
                         (throw (err/error :invalid_destination {:destination destination})))
                     _ (when (some nil? idxs) (throw (err/error :team_pokemon_missing {:name name})))
                     idxs (mapv :collection-index idxs)
                     rev (long (:save/revision save 0))
                     result {:operation-id op :duplicate false :name name :destination (clojure.core/name destination)
                             :pokemon-ids ids :indices idxs}]
                 {:tx [[:db/add [:save/key (id/save-key (:chat-id writer-ctx) (:player-id writer-ctx) (:save-id writer-ctx))] :save/time-ginasio-edn (pr-str idxs)]
                       [:db/cas [:save/key (id/save-key (:chat-id writer-ctx) (:player-id writer-ctx) (:save-id writer-ctx))] :save/revision rev (inc rev)]
                       {:operation-receipt/id op :operation-receipt/kind "named-team-use"
                        :operation-receipt/channel "gameplay" :operation-receipt/payload-hash phash
                        :operation-receipt/player-key (id/player-key (:chat-id writer-ctx) (:player-id writer-ctx))
                        :operation-receipt/save-id (:save-id writer-ctx)
                        :operation-receipt/summary (pr-str result)}]
                  :result result})))
            (catch Exception ex
              (or (resolve-receipt (receipt-entity (d/db conn) op) phash op) (throw ex)))))))

  (delete-named-team! [_ writer-ctx request]
    (let [op (:operation-id request) payload (select-keys request [:name]) phash (reward/payload-hash payload)
          existing (receipt-entity (d/db conn) op)]
      (or (resolve-receipt existing phash op)
          (try
            (transact-with-writer! conn writer-ctx
             (fn [db save]
               (let [name (normalize-team-name (:name request))
                     teams (or (edn-read (:save/times-prontos-edn save)) {})
                     _ (when-not (contains? teams name) (throw (err/error :team_not_found {:name name})))
                     rev (long (:save/revision save 0))
                     result {:operation-id op :duplicate false :name name :deleted true}]
                 {:tx [[:db/add [:save/key (id/save-key (:chat-id writer-ctx) (:player-id writer-ctx) (:save-id writer-ctx))] :save/times-prontos-edn
                        (pr-str (dissoc teams name))]
                       [:db/cas [:save/key (id/save-key (:chat-id writer-ctx) (:player-id writer-ctx) (:save-id writer-ctx))] :save/revision rev (inc rev)]
                       {:operation-receipt/id op :operation-receipt/kind "named-team-delete"
                        :operation-receipt/channel "gameplay" :operation-receipt/payload-hash phash
                        :operation-receipt/player-key (id/player-key (:chat-id writer-ctx) (:player-id writer-ctx))
                        :operation-receipt/save-id (:save-id writer-ctx)
                        :operation-receipt/summary (pr-str result)}]
                  :result result})))
            (catch Exception ex
              (or (resolve-receipt (receipt-entity (d/db conn) op) phash op) (throw ex)))))))

  (start-gym-challenge! [_ writer-ctx request]
    (let [payload (ops/gym-challenge-start-payload request)
          phash (ops/payload-hash payload)
          operation-id (:operation-id request)
          modo0 (gym/modo-desafio (:modo request))
          gym-id (cond
                   (= modo0 :elite)
                   (or (:id (gym/obter-elite (:gym-id request)))
                       (throw (err/error :unknown_gym {:gym-id (:gym-id request)})))
                   (= modo0 :campeao) "campeao"
                   :else (or (:id (gym/obter-ginasio (:gym-id request)))
                             (str (:gym-id request))))
          chat-id (:chat-id writer-ctx)
          gk (id/gym-occupation-key chat-id gym-id)
          _ (when-not (#{:elite :campeao} modo0)
              (let [e (d/pull (d/db conn) '[*] [:gym-occupation/key gk])]
                (when-not (present? e)
                  (try
                    (d/transact conn {:tx-data [{:gym-occupation/key gk
                                                :gym-occupation/chat-id chat-id
                                                :gym-occupation/gym-id gym-id
                                                :gym-occupation/revision 0}]})
                    (catch Exception _)))))
          existing (receipt-entity (d/db conn) operation-id)]
      (or (resolve-receipt existing phash operation-id)
          (try
            (transact-with-writer!
             conn writer-ctx
             (fn [db save]
               (let [modo (gym/modo-desafio (:modo request))
                     g (or (case modo
                             :elite (gym/obter-elite gym-id)
                             :campeao gym/campeao-npc
                             (gym/obter-ginasio gym-id))
                           (throw (err/error :unknown_gym {:gym-id gym-id})))
                     player-id (:player-id writer-ctx)
                     save-id (:save-id writer-ctx)
                     pk (id/player-key chat-id player-id)
                     sk (id/save-key chat-id player-id save-id)
                     save-m (->save save)
                     insignias (:ginasios save-m {})
                     agora (long (or (:agora request) (System/currentTimeMillis)))
                     dia (or (:dia request)
                             (mundo/dia-atual (java.time.Instant/ofEpochMilli agora)))
                     progresso (or (try (edn/read-string (:save/elite-progress-edn save))
                                        (catch Exception _ []))
                                   [])
                     camp (gym-store/champion->map
                           (d/pull db '[*] [:gym-champion/key chat-id]))
                     _ (when (= modo :elite)
                         (when-not (gym/oito-insignias? insignias)
                           (throw (err/error :elite_locked {:insignias (count insignias)})))
                         (when-not (= gym-id (:id (gym/proximo-elite progresso)))
                           (throw (err/error :elite_sequence
                                             {:esperado (:id (gym/proximo-elite progresso))
                                              :pedido gym-id}))))
                     _ (when (= modo :campeao)
                         (when-not (gym/elite-completa? progresso)
                           (throw (err/error :champion_locked {})))
                         (when (= (:player-key camp) pk)
                           (throw (err/error :cannot_challenge_own_gym {:gym-id "campeao"})))
                         (when (and camp (< agora (long (:protecao-ate camp 0))))
                           (throw (err/error :gym_protected
                                             {:gym-id "campeao"
                                              :restante-ms (- (long (:protecao-ate camp)) agora)}))))
                     _ (when-not (#{:elite :campeao} modo)
                         (when-not (gym/desbloqueado? insignias gym-id)
                           (throw (err/error :gym_locked {:gym-id gym-id
                                                         :requisito (:id (last (take-while #(not= gym-id (:id %)) gym/ginasios)))}))))
                     prev (active-battle-id-for db chat-id player-id)
                     _ (when prev
                         (let [st (->battle (battle-entity db prev))]
                           (when (and st (or (:active? st) (:aguardando-captura? st)))
                             (throw (err/error :battle_already_active {:battle-id prev})))))
                     slot (d/pull db '[*] [:gym-occupation/key gk])
                     ocup (gym-store/occupation->map slot edn-read present?)
                     _ (when (and (not= modo :insignia)
                                  ocup (= (:player-key ocup) pk)
                                  (= (:save-id ocup) save-id))
                         (throw (err/error :cannot_challenge_own_gym
                                           {:gym-id gym-id :save-id save-id})))
                     _ (when (and (= modo :legado)
                                  (nil? ocup)
                                  (= dia (get insignias gym-id)))
                         (throw (err/error :gym_daily_limit
                                           {:gym-id gym-id :dia dia})))
                     _ (when (and (= modo :territorio)
                                  (gym/protegido? ocup agora))
                         (throw (err/error :gym_protected
                                           {:gym-id gym-id
                                            :restante-ms (gym/protecao-restante-ms ocup agora)})))
                     held-ids (when (= modo :territorio)
                                (remove #(= gym-id %)
                                        (gym-store/occupied-gym-ids db pk)))
                     _ (when (= modo :territorio)
                         (gym/assert-limite-territorial! held-ids))
                     idxs (vec (or (:time-ginasio save-m) []))
                     colecao (query-collection db sk)
                     _ (when-not (and (= 3 (count idxs)) (= 3 (count (set idxs))))
                         (throw (err/error :invalid_gym_team {:indices idxs})))
                     team-regs (mapv (fn [i]
                                       (coll/validate-index! i (count colecao))
                                       (nth colecao i))
                                     idxs)
                     _ (when-not (every? #(pos? (long (:hp-atual % 0))) team-regs)
                         (throw (err/error :gym_team_unhealthy {:indices idxs})))
                     _ (when (= modo :territorio)
                         (gym/validar-especializacao! g team-regs))
                     team-x (mapv (fn [i poke]
                                    (assoc (if (= modo :territorio)
                                             (gym/normalizar-combate poke (:nivel g))
                                             poke)
                                           :collection-index (long i)))
                                  idxs team-regs)
                     _ (when (and ocup (not (#{:insignia :elite :campeao} modo)))
                         (gym-store/assert-defesa-ainda-e-dele! db ocup))
                     team-o (cond
                              (and (= modo :campeao) (seq (:equipe camp)))
                              (mapv #(gym/normalizar-combate % (:nivel g)) (:equipe camp))
                              (and ocup (not (#{:insignia :elite :campeao} modo)))
                              (gym/time-defensor ocup agora
                                                (when (= modo :territorio) (:nivel g)))
                              :else
                              (let [cands (or (:candidates request) [])]
                                (when-not (= 3 (count cands))
                                  (throw (err/error :invalid_gym_npc_team
                                                    {:count (count cands)
                                                     :expected (:time g)})))
                                (mapv #(gym/normalizar-combate % (:nivel g))
                                      (scale-npc-team cands g))))
                     expected-rev (long (:gym-occupation/revision slot 0))
                     battle-id (or (:battle-id request) operation-id)
                     state (battle/create-gym-battle
                            {:battle-id battle-id
                             :chat-id chat-id
                             :player-id player-id
                             :save-id save-id
                             :fence-generation (:fence-generation writer-ctx)
                             :gym-id gym-id
                             :gym-nome (:nome g)
                             :lider-nome (or (:nome ocup) (:lider g))
                             :desafiante-nome (or (:nome request) player-id)
                             :team-x team-x
                             :team-o team-o
                             :modo modo
                             :expected-revision expected-rev})
                     agora (long (or (:agora request) (System/currentTimeMillis)))
                     idle (battle-idle-store/touch-attrs agora)
                     state (assoc state
                                  :last-activity-at (:battle/last-activity-at idle)
                                  :idle-expires-at (:battle/idle-expires-at idle))
                     rev (long (:save/revision save 0))]
                 {:tx [(merge {:battle/id battle-id
                               :battle/save [:save/key sk]
                               :battle/player-key pk
                               :battle/save-id save-id
                               :battle/kind "gym"
                               :battle/active? true
                               :battle/turn-index 0
                               :battle/phase "active"
                               :battle/collection-index (long (first idxs))
                               :battle/state-edn (battle/encode-state-edn state)}
                              idle)
                       [:db/add [:player/key pk] :player/active-battle-id battle-id]
                       [:db/cas [:save/key sk] :save/revision rev (inc rev)]
                       {:operation-receipt/id operation-id
                        :operation-receipt/kind "gym-challenge-start"
                        :operation-receipt/channel "gameplay"
                        :operation-receipt/payload-hash phash
                        :operation-receipt/player-key pk
                        :operation-receipt/save-id save-id
                        :operation-receipt/summary
                        (pr-str {:battle-id battle-id :gym-id gym-id})}]
                  :result {:operation-id operation-id
                           :duplicate false
                           :channel "gameplay"
                           :payload-hash phash
                           :battle-id battle-id
                           :battle state
                           :gym-id gym-id}})))
            (catch Exception ex
              (let [dup (receipt-entity (d/db conn) operation-id)]
                (if (present? dup)
                  (resolve-receipt dup phash operation-id)
                  (throw ex))))))))

  (resolve-gym-challenge! [_ writer-ctx request]
    (let [payload (ops/gym-resolve-payload request)
          phash (ops/payload-hash payload)
          operation-id (:operation-id request)
          gym-id (:gym-id request)
          chat-id (:chat-id writer-ctx)
          gk (id/gym-occupation-key chat-id gym-id)
          ;; Stub rev=0 para CAS na primeira ocupação (corrida segura).
          _ (let [e (d/pull (d/db conn) '[*] [:gym-occupation/key gk])]
              (when-not (present? e)
                (try
                  (d/transact conn {:tx-data [{:gym-occupation/key gk
                                              :gym-occupation/chat-id chat-id
                                              :gym-occupation/gym-id gym-id
                                              :gym-occupation/revision 0}]})
                  (catch Exception _))))
          existing (receipt-entity (d/db conn) operation-id)]
      (or (resolve-receipt existing phash operation-id)
          (try
            (transact-with-writer!
             conn writer-ctx
             (fn [db save]
               (let [sk (id/save-key chat-id (:player-id writer-ctx) (:save-id writer-ctx))
                     save-m (->save save)
                     slot (d/pull db '[*] [:gym-occupation/key gk])
                     statistics (d/pull db '[*]
                                         [:gym-statistics/key
                                          (gym-store/statistics-key chat-id gym-id)])
                     ocup (gym-store/occupation->map slot edn-read present?)
                     slot-rev (long (:gym-occupation/revision slot 0))
                     colecao (query-collection db sk)]
                 (gym-store/build-resolve-tx
                  {:db db :save save :writer-ctx writer-ctx
                   :request (assoc request
                                   :ginasios (:ginasios save-m {})
                                   :payload-hash phash)
                   :ocupacao ocup :colecao colecao
                   :statistics-entity statistics
                   :slot-revision slot-rev
                   :query-collection query-collection
                   :save-entity save-entity
                   :player-entity player-entity
                   :pokemon-entity-map pokemon-entity-map
                   :apply-pokemon-xp-tx apply-pokemon-xp-tx
                   :inventory-adjust-tx inventory-adjust-tx}))))
            (catch Exception ex
              (let [dup (receipt-entity (d/db conn) operation-id)]
                (if (present? dup)
                  (resolve-receipt dup phash operation-id)
                  (throw ex))))))))

  (heal-gym-motivation! [_ writer-ctx request]
    (let [payload (reward/canonicalize
                   {:gym-id (:gym-id request)
                    :indice (long (:indice request))
                    :item-id (:item-id request)
                    :pontos (long (:pontos request))})
          phash (ops/payload-hash payload)
          operation-id (:operation-id request)
          existing (receipt-entity (d/db conn) operation-id)]
      (or (resolve-receipt existing phash operation-id)
          (try
            (transact-with-writer!
             conn writer-ctx
             (fn [db save]
               (let [ocup (let [e (d/pull db '[*] [:gym-occupation/key
                                                   (id/gym-occupation-key (:chat-id writer-ctx)
                                                                          (:gym-id request))])]
                            (gym-store/occupation->map e edn-read present?))]
                 (gym-store/build-heal-tx
                  {:db db :save save :writer-ctx writer-ctx
                   :request (assoc request :payload-hash phash)
                   :ocupacao ocup
                   :inventory-adjust-tx inventory-adjust-tx}))))
            (catch Exception ex
              (let [dup (receipt-entity (d/db conn) operation-id)]
                (if (present? dup)
                  (resolve-receipt dup phash operation-id)
                  (throw ex))))))))

  (get-raid [_ raid-id]
    (load-raid (d/db conn) raid-id))

  (active-raid [_ chat-id]
    (let [ptr (d/pull (d/db conn) '[*] [:chat-active-raid/chat-id chat-id])]
      (when (and (present? ptr) (:chat-active-raid/raid-id ptr))
        (load-raid (d/db conn) (:chat-active-raid/raid-id ptr)))))

  (expire-raid-lobby! [_ chat-id agora]
    (expire-raid-lobby-conn! conn chat-id agora))

  (get-raid-auto-schedule [_ chat-id]
    (load-schedule (d/db conn) chat-id))

  (upsert-raid-auto-schedule! [_ schedule]
    (let [chat-id (:chat-id schedule)
          db (d/db conn)
          cur (load-schedule db chat-id)
          expected (long (:revision cur 0))
          s (raid-auto/normalize-schedule schedule chat-id
                                          (or (:next-at schedule)
                                              (System/currentTimeMillis)))
          built (raid-store/build-upsert-schedule-tx
                 {:schedule (assoc s :revision expected)
                  :expected-revision expected})
          cadence-exists? (present?
                           (receipt-entity
                            db (raid-auto/cadence-receipt-id chat-id)))
          intent-exists? (present?
                          (receipt-entity
                           db (raid-auto/intent-receipt-id chat-id)))
          cadence-tx (when (or (:category-intervals schedule)
                               (some? (:daily-limit schedule))
                               (some? (:special-reserve schedule))
                               (some? (:distribution schedule))
                               (some? (:window-start-hour schedule))
                               (some? (:window-end-hour schedule))
                               (some? (:timezone schedule)))
                       (raid-store/cadence-receipt-tx
                        chat-id
                        (cond-> {}
                          (:category-intervals schedule)
                          (assoc :category-intervals (:category-intervals schedule))
                          (some? (:daily-limit schedule))
                          (assoc :daily-limit (:daily-limit schedule))
                          (some? (:special-reserve schedule))
                          (assoc :special-reserve (:special-reserve schedule))
                          (some? (:distribution schedule))
                          (assoc :distribution (:distribution schedule))
                          (some? (:window-start-hour schedule))
                          (assoc :window-start-hour (:window-start-hour schedule))
                          (some? (:window-end-hour schedule))
                          (assoc :window-end-hour (:window-end-hour schedule))
                          (some? (:timezone schedule))
                          (assoc :timezone (:timezone schedule)))
                        cadence-exists?))
          intent-tx (when (and (:next-categoria s) (:next-at s))
                      (raid-store/intent-receipt-tx
                       chat-id
                       {:next-at (long (:next-at s))
                        :categoria (str (:next-categoria s))
                        :reminders?
                        (boolean
                         (or (:next-reminders? s)
                             (raid-auto/special-category?
                              (:next-categoria s))))}
                       intent-exists?))
          tx-data (cond-> (:tx built)
                    cadence-tx (conj cadence-tx)
                    intent-tx (conj intent-tx))]
      (try
        (d/transact conn {:tx-data tx-data})
        (enrich-schedule (d/db conn) (:schedule (:result built)))
        (catch Exception ex
          (if (err/conflict? ex)
            (throw (err/error :raid_auto_schedule_conflict
                              {:chat-id chat-id}))
            (throw ex))))))

  (list-chats-with-starter [_]
    (let [db (d/db conn)
          chats (->> (d/q '[:find ?chat
                            :where
                            [?s :save/inicial-escolhido true]
                            [?s :save/player ?p]
                            [?p :player/chat-id ?chat]]
                          db)
                     (map first))]
      (vec (sort (set chats)))))

  (tick-raid-auto! [_ request]
    (let [agora (long (or (:agora request) (System/currentTimeMillis)))
          limit (long (or (:limit request) 32))
          chat-filter (:chat-id request)
          blocks-ok? (not (false? (:blocks-ok? request)))
          blocked (set (map str (or (:blocked-chat-ids request) [])))
          blocked? (fn [cid] (contains? blocked (str cid)))]
      (if-not blocks-ok?
        {:enabled true
         :agora agora
         :fail-closed true
         :planned []
         :spawned []
         :deferred-admin-block []
         :reminded []
         :suppressed []
         :expired []}
        (let [
          ;; 1) Expire lobbies vencidos antes de spawn (libera ponteiro).
          ;;    Chat bloqueado: não expira lobby (suspend/resume).
          expired
          (mapv
           (fn [chat]
             (let [r (let [ptr (d/pull (d/db conn) '[*]
                                       [:chat-active-raid/chat-id chat])
                           rid (when (present? ptr)
                                 (:chat-active-raid/raid-id ptr))]
                       (when rid (load-raid (d/db conn) rid)))
                   blocked-chat? (blocked? chat)]
               (cond
                 ;; Bloqueado: não expira lobby (suspend/resume cuida dos prazos).
                 (and r (= "inscricoes" (str (:fase r))) blocked-chat?)
                 {:chat-id chat :acao :suspended-admin-block
                  :raid-id (:raid-id r) :due-at (:expira r) :origem (:origem r)}

                 (and r (= "inscricoes" (str (:fase r)))
                      (<= (long (:expira r 0)) agora))
                 (let [txt (if (= "auto" (str (:origem r)))
                             (let [preview (raid-domain/expirar-inscricoes r agora)]
                               (case (:acao preview)
                                 :combate (raid-auto/format-started (:raid preview))
                                 :cancelada (raid-auto/format-cancelled r)
                                 nil))
                             nil)
                       after (expire-raid-lobby-conn! conn chat agora txt)
                       acao (cond
                              (nil? after) :gone
                              (= "combate" (:fase after)) :combate
                              (= "cancelada" (:fase after)) :cancelada
                              :else :noop)
                       row {:chat-id chat :acao acao
                            :raid-id (:raid-id r)
                            :due-at (:expira r)
                            :origem (:origem r)}]
                   (raid-auto-log/emit!
                    :raid_auto_lobby_expired
                    {:chat-id chat :raid-id (:raid-id r)
                     :due-at (:expira r) :origem (:origem r)
                     :result (name acao)})
                   (when (= :combate acao)
                     (raid-auto-log/emit!
                      :raid_auto_started
                      {:chat-id chat :raid-id (:raid-id r)
                       :due-at (:expira r) :result "combate"}))
                   (when (= :cancelada acao)
                     (raid-auto-log/emit!
                      :raid_auto_cancelled
                      {:chat-id chat :raid-id (:raid-id r)
                       :due-at (:expira r) :result "cancelada"}))
                   row)

                 :else
                 {:chat-id chat :acao :noop})))
           (active-raid-chats (d/db conn)))
          ;; 2) Lembretes órfãos (enabled:false / nextAt mudou) → ack sem entrega.
          suppressed (suppress-stale-reminders! conn agora)
          db1 (d/db conn)
          ;; 3) 12.7.3 — intent do slot atual antes dos ovos (sem spawn).
          intent-chats
          (vec (remove blocked?
                       (if (string? chat-filter)
                         [chat-filter]
                         (intent-planning-candidate-chats db1 agora limit))))
          planned (mapv #(ensure-intent-for-chat! conn % agora) intent-chats)
          db1b (d/db conn)
          ;; 4) Lembretes T-30/15/5 (antes do spawn oficial).
          reminder-chats
          (if (string? chat-filter)
            (let [s (load-schedule db1b chat-filter)]
              (if (and s (:enabled s)
                       (< agora (long (:next-at s 0)))
                       (<= (long (:next-at s 0))
                           (+ agora raid-auto/reminder-offset-30-ms)))
                [chat-filter]
                []))
            (reminder-candidate-chats db1b agora limit))
          reminder-chats (vec (remove blocked? reminder-chats))
          reminded (vec (mapcat #(emit-reminders-for-chat! conn % agora)
                                reminder-chats))
          db2 (d/db conn)
          ;; 5) Spawns due.
          due-all (if (string? chat-filter)
                    (let [s (load-schedule db2 chat-filter)]
                      (if (and s (raid-auto/due? s agora)) [chat-filter] []))
                    (due-schedule-chats db2 agora limit))
          due-blocked (vec (filter blocked? due-all))
          due (vec (remove blocked? due-all))
          deferred (mapv #(defer-due-for-admin-block! conn % agora) due-blocked)
          spawned (mapv (fn [chat]
                          (try
                            (spawn-auto-for-chat! conn chat agora)
                            (catch clojure.lang.ExceptionInfo e
                              (if (= :raid_boss_no_eligible (err/error-code e))
                                (do
                                  ;; A configuração desse grupo continua pendente. Um erro de
                                  ;; seleção não deve impedir outros grupos de abrir lobbies.
                                  (raid-auto-log/emit! :raid_auto_spawn_blocked
                                                       {:result "raid_boss_no_eligible"})
                                  {:acao :blocked-boss-selection :chat-id chat})
                                (throw e)))))
                        due)]
      {:enabled true
       :agora agora
       :fail-closed false
       :planned (filterv #(not= :noop (:acao %)) planned)
       :spawned spawned
       :deferred-admin-block deferred
       :reminded reminded
       :suppressed suppressed
       :expired (filterv #(not= :noop (:acao %)) expired)}))))
  (list-pokemon-outbox [_ limit-or-opts]
    (let [{:keys [limit blocked-chat-ids]}
          (if (map? limit-or-opts) limit-or-opts {:limit limit-or-opts})
          blocked (set blocked-chat-ids)
          db (d/db conn)
          rows (->> (d/q '[:find ?id ?created
                           :where
                           [?e :pokemon-outbox/id ?id]
                           [?e :pokemon-outbox/created-at ?created]]
                         db)
                    (sort-by second)
                    vec)]
      (->> rows
           (keep (fn [[id _]]
                   (when-let [ev (raid-store/outbox->map
                                  (d/pull db '[*] [:pokemon-outbox/id id])
                                  present?)]
                     (when (and (auto-hatch-deliverable? db ev)
                                (not (and (= "egg-auto-hatch" (:kind ev))
                                          (contains? blocked (:chat-id ev)))))
                       (cond
                       (raid-store/opened-raid-id (:id ev))
                       (let [rid (raid-store/opened-raid-id (:id ev))]
                         (if-let [media (raid-store/opened-media-from-raid
                                         (load-raid db rid))]
                           (assoc ev :media media)
                           ev))

                       (raid-store/started-raid-id (:id ev))
                       (let [rid (raid-store/started-raid-id (:id ev))
                             raid (load-raid db rid)
                             vez (when (map? raid) (:vez raid))
                             combat (raid-store/started-combat-from-raid raid)]
                         (cond-> ev
                           (and (string? vez) (seq vez))
                           (assoc :mentions [vez])
                           (map? combat)
                           (assoc :raid combat)))

                       :else ev)))))
           (take (long (or limit 20)))
           vec)))

  (ack-pokemon-outbox! [_ event-id agora]
    (let [db (d/db conn)
          e (d/pull db '[*] [:pokemon-outbox/id event-id])]
      (cond
        (not (present? e))
        {:acked false :reason "not_found"}

        (some? (:pokemon-outbox/acked-at e))
        {:acked true :duplicate true :id event-id}

        :else
        (try
          (d/transact conn {:tx-data
                            [[:db/add [:pokemon-outbox/id event-id]
                              :pokemon-outbox/acked-at (long agora)]]})
          {:acked true :duplicate false :id event-id}
          (catch Exception ex
            (if (err/conflict? ex)
              {:acked true :duplicate true :id event-id}
              (throw ex)))))))

  (open-raid! [_ writer-ctx request]
    (let [payload (ops/raid-open-payload request)
          phash (ops/payload-hash payload)
          operation-id (:operation-id request)
          existing (receipt-entity (d/db conn) operation-id)
          agora (or (:agora request) (System/currentTimeMillis))
          chat-id (:chat-id writer-ctx)]
      (or (resolve-receipt existing phash operation-id)
          (do
            (expire-raid-lobby-conn! conn chat-id agora)
            (ensure-chat-raid-pointer! conn chat-id)
            (try
              (transact-with-writer!
               conn writer-ctx
               (fn [db _save]
                 (let [ptr (d/pull db '[*] [:chat-active-raid/chat-id chat-id])
                       rid (when (present? ptr) (:chat-active-raid/raid-id ptr))
                       active (when rid (load-raid db rid))]
                   (raid-store/build-open-tx
                    {:active-raid active
                     :request (assoc request
                                     :chat-id chat-id
                                     :payload-hash phash
                                     :agora agora)}))))
              (catch Exception ex
                (let [dup (receipt-entity (d/db conn) operation-id)]
                  (if (present? dup)
                    (resolve-receipt dup phash operation-id)
                    ;; Corrida no CAS do ponteiro → chat busy se já houver raide.
                    (let [ptr (d/pull (d/db conn) '[*]
                                      [:chat-active-raid/chat-id chat-id])
                          rid (when (present? ptr)
                                (:chat-active-raid/raid-id ptr))
                          active (when rid (load-raid (d/db conn) rid))]
                      (if (and active (raid-domain/lobby-ou-combate-vivo? active agora))
                        (throw (err/error :raid_chat_busy
                                          {:raid-id (:raid-id active)
                                           :fase (:fase active)}))
                        (throw ex)))))))))))

  (join-raid! [_ writer-ctx request]
    (let [payload (ops/raid-join-payload request)
          phash (ops/payload-hash payload)
          operation-id (:operation-id request)
          existing (receipt-entity (d/db conn) operation-id)
          agora (or (:agora request) (System/currentTimeMillis))]
      (or (resolve-receipt existing phash operation-id)
          (do
            (expire-raid-lobby-conn! conn (:chat-id writer-ctx) agora)
            (try
              (transact-with-writer!
               conn writer-ctx
               (fn [db save]
                 (let [raid (or (load-raid db (:raid-id request))
                                (throw (err/error :raid_not_found
                                                  {:raid-id (:raid-id request)})))
                       sk (id/save-key (:chat-id writer-ctx)
                                       (:player-id writer-ctx)
                                       (:save-id writer-ctx))
                       colecao (query-collection db sk)]
                   (raid-store/build-join-tx
                    {:db db :save save :writer-ctx writer-ctx
                     :request (assoc request :payload-hash phash :agora agora)
                     :raid raid :colecao colecao}))))
              (catch Exception ex
                (let [dup (receipt-entity (d/db conn) operation-id)]
                  (if (present? dup)
                    (resolve-receipt dup phash operation-id)
                    (throw ex)))))))))

  (leave-raid! [_ writer-ctx request]
    (let [payload (ops/raid-join-payload request)
          phash (ops/payload-hash payload)
          operation-id (:operation-id request)
          existing (receipt-entity (d/db conn) operation-id)
          agora (or (:agora request) (System/currentTimeMillis))]
      (or (resolve-receipt existing phash operation-id)
          (do
            (expire-raid-lobby-conn! conn (:chat-id writer-ctx) agora)
            (try
              (transact-with-writer!
               conn writer-ctx
               (fn [db save]
                 (let [raid (or (load-raid db (:raid-id request))
                                (throw (err/error :raid_not_found
                                                  {:raid-id (:raid-id request)})))]
                   (raid-store/build-leave-tx
                    {:save save :writer-ctx writer-ctx
                     :request (assoc request :payload-hash phash :agora agora)
                     :raid raid}))))
              (catch Exception ex
                (let [dup (receipt-entity (d/db conn) operation-id)]
                  (if (present? dup)
                    (resolve-receipt dup phash operation-id)
                    (throw ex)))))))))

  (start-raid! [_ writer-ctx request]
    (let [payload (reward/canonicalize
                   {:raid-id (:raid-id request) :action "start"})
          phash (ops/payload-hash payload)
          operation-id (:operation-id request)
          existing (receipt-entity (d/db conn) operation-id)
          agora (or (:agora request) (System/currentTimeMillis))]
      (or (resolve-receipt existing phash operation-id)
          (do
            (expire-raid-lobby-conn! conn (:chat-id writer-ctx) agora)
            (try
              (transact-with-writer!
               conn writer-ctx
               (fn [db save]
                 (let [raid (or (load-raid db (:raid-id request))
                                (throw (err/error :raid_not_found
                                                  {:raid-id (:raid-id request)})))]
                   (raid-store/build-start-tx
                    {:save save :writer-ctx writer-ctx
                     :request (assoc request :payload-hash phash :agora agora)
                     :raid raid}))))
              (catch Exception ex
                (let [dup (receipt-entity (d/db conn) operation-id)]
                  (if (present? dup)
                    (resolve-receipt dup phash operation-id)
                    (throw ex)))))))))

  (cancel-raid! [_ writer-ctx request]
    (let [payload (reward/canonicalize
                   {:raid-id (:raid-id request) :action "cancel"})
          phash (ops/payload-hash payload)
          operation-id (:operation-id request)
          existing (receipt-entity (d/db conn) operation-id)
          agora (or (:agora request) (System/currentTimeMillis))]
      (or (resolve-receipt existing phash operation-id)
          (do
            (expire-raid-lobby-conn! conn (:chat-id writer-ctx) agora)
            (try
              (transact-with-writer!
               conn writer-ctx
               (fn [db save]
                 (let [raid (or (load-raid db (:raid-id request))
                                (throw (err/error :raid_not_found
                                                  {:raid-id (:raid-id request)})))]
                   (raid-store/build-cancel-tx
                    {:save save :writer-ctx writer-ctx
                     :request (assoc request :payload-hash phash :agora agora)
                     :raid raid}))))
              (catch Exception ex
                (let [dup (receipt-entity (d/db conn) operation-id)]
                  (if (present? dup)
                    (resolve-receipt dup phash operation-id)
                    (throw ex)))))))))

  (raid-attack! [_ writer-ctx request]
    (let [payload (ops/raid-attack-payload request)
          phash (ops/payload-hash payload)
          operation-id (:operation-id request)
          ;; Retry: devolve dano/variação já persistidos — NÃO re-rola RNG.
          expand-dup (fn [r]
                       (when r
                         (let [s (:summary r)]
                           (merge (dissoc r :summary)
                                  (select-keys s [:dano :acertos :errou? :mensagem
                                                  :revide :golpe :pokemon-atacante
                                                  :hp-chefe-antes :eliminado? :autodesmaio?
                                                  :multiplicador :base
                                                  :base-variada :variacao-pct
                                                  :venceu? :derrota? :trocou?])
                                  {:duplicate true}))))
          existing (receipt-entity (d/db conn) operation-id)]
      (or (expand-dup (resolve-receipt existing phash operation-id))
          (try
            (transact-with-writer!
             conn writer-ctx
             (fn [db save]
               (let [raid (or (load-raid db (:raid-id request))
                              (throw (err/error :raid_not_found
                                                {:raid-id (:raid-id request)})))]
                 (raid-store/build-attack-tx
                  {:db db :save save :writer-ctx writer-ctx
                   :request (assoc request :payload-hash phash)
                   :raid raid
                   :apply-pokemon-xp-tx apply-pokemon-xp-tx
                   :save-entity save-entity
                   :query-collection query-collection
                   :query-party-hp query-party-hp
                   :pending-db pending-raid-captures-db
                   :pokemon-hp-status-tx pokemon-hp-status-tx}))))
            (catch Exception ex
              (let [dup (receipt-entity (d/db conn) operation-id)]
                (if (present? dup)
                  (expand-dup (resolve-receipt dup phash operation-id))
                  (throw ex))))))))

  (raid-use-item! [_ writer-ctx request]
    (let [payload (ops/raid-item-payload request)
          phash (ops/payload-hash payload)
          operation-id (:operation-id request)
          expand-dup (fn [r]
                       (when r
                         (let [s (:summary r)]
                           (merge (dissoc r :summary)
                                  (select-keys s [:item-id :hp-antes :hp-depois :hp-max
                                                  :hp-apos-revide :revide :derrota? :eliminado?])
                                  {:duplicate true}))))
          existing (receipt-entity (d/db conn) operation-id)]
      (or (expand-dup (resolve-receipt existing phash operation-id))
          (try
            (transact-with-writer!
             conn writer-ctx
             (fn [db save]
               (let [raid (or (load-raid db (:raid-id request))
                              (throw (err/error :raid_not_found
                                                {:raid-id (:raid-id request)})))]
                 (raid-store/build-item-tx
                  {:db db :save save :writer-ctx writer-ctx
                   :request (assoc request :payload-hash phash)
                   :raid raid
                   :query-collection query-collection
                   :pokemon-hp-status-tx pokemon-hp-status-tx
                   :inventory-adjust-tx inventory-adjust-tx
                   :apply-pokemon-xp-tx apply-pokemon-xp-tx
                   :save-entity save-entity}))))
            (catch Exception ex
              (let [dup (receipt-entity (d/db conn) operation-id)]
                (if (present? dup)
                  (expand-dup (resolve-receipt dup phash operation-id))
                  (throw ex))))))))

  (raid-capture! [_ writer-ctx request]
    (let [payload (ops/raid-capture-payload request)
          phash (ops/payload-hash payload)
          operation-id (:operation-id request)
          existing (receipt-entity (d/db conn) operation-id)]
      (or (resolve-raid-capture-receipt existing phash operation-id writer-ctx)
          (try
            (transact-with-writer!
             conn writer-ctx
             (fn [db save]
               (let [raid (or (load-raid db (:raid-id request))
                              (throw (err/error :raid_not_found
                                                {:raid-id (:raid-id request)})))
                     _ (when-not (= (:chat-id writer-ctx) (:chat-id raid))
                         (throw (err/error :raid_capture_unavailable {})))
                     sk (id/save-key (:chat-id writer-ctx)
                                     (:player-id writer-ctx)
                                     (:save-id writer-ctx))
                     colecao (query-collection db sk)
                     save-m (->save save)]
                 (raid-store/build-capture-tx
                  {:db db :save save :save-m save-m :writer-ctx writer-ctx
                   :request (assoc request :payload-hash phash)
                   :raid raid :colecao colecao
                   :pokemon-entity-map pokemon-entity-map
                   :inventory-adjust-tx inventory-adjust-ball-tx}))))
            (catch Exception ex
              (let [dup (receipt-entity (d/db conn) operation-id)]
                (if (present? dup)
                  (resolve-raid-capture-receipt dup phash operation-id writer-ctx)
                  (throw ex))))))))

  (raid-release! [_ writer-ctx request]
    (let [payload (ops/raid-release-payload request)
          phash (ops/payload-hash payload)
          operation-id (:operation-id request)
          existing (receipt-entity (d/db conn) operation-id)]
      (or (resolve-raid-capture-receipt existing phash operation-id writer-ctx)
          (try
            (transact-with-writer!
             conn writer-ctx
             (fn [db save]
               (let [raid (or (load-raid db (:raid-id request))
                              (throw (err/error :raid_not_found
                                                {:raid-id (:raid-id request)})))
                     _ (when-not (= (:chat-id writer-ctx) (:chat-id raid))
                         (throw (err/error :raid_capture_unavailable {})))]
                 (raid-store/build-release-tx
                  {:db db :save save :writer-ctx writer-ctx
                   :request (assoc request :payload-hash phash)
                   :raid raid}))))
            (catch Exception ex
              (let [dup (receipt-entity (d/db conn) operation-id)]
                (if (present? dup)
                  (resolve-raid-capture-receipt dup phash operation-id writer-ctx)
                  (throw ex))))))))


  (raid-frambo-prepare! [_ writer-ctx request]
    (let [item (capture/validar-fruta (or (:frambo-item request) capture/frambo-item-id))
          request (assoc request :frambo-item item)
          payload (ops/raid-frambo-prep-payload request)
          phash (ops/payload-hash payload)
          operation-id (:operation-id request)
          existing (receipt-entity (d/db conn) operation-id)]
      (or (resolve-raid-capture-receipt existing phash operation-id writer-ctx)
          (try
            (transact-with-writer!
             conn writer-ctx
             (fn [db save]
               (let [raid (or (load-raid db (:raid-id request))
                              (throw (err/error :raid_not_found
                                                {:raid-id (:raid-id request)})))
                     _ (when-not (= (:chat-id writer-ctx) (:chat-id raid))
                         (throw (err/error :raid_capture_unavailable {})))]
                 (raid-store/build-frambo-prepare-tx
                  {:db db :save save :writer-ctx writer-ctx
                   :request (assoc request :payload-hash phash)
                   :raid raid
                   :inventory-adjust-tx inventory-adjust-tx}))))
            (catch Exception ex
              (let [dup (receipt-entity (d/db conn) operation-id)]
                (if (present? dup)
                  (resolve-raid-capture-receipt dup phash operation-id writer-ctx)
                  (throw ex))))))))

  (ensure-adventure-account! [_ chat-id player-id]
    (let [ak (id/adventure-account-key chat-id player-id)
          e (d/pull (d/db conn) '[*] [:adventure-account/key ak])]
      (if (present? e)
        (load-adventure (d/db conn) chat-id player-id)
        (do
          (d/transact conn {:tx-data (:tx (adventure-store/build-ensure-account-tx
                                           chat-id player-id))})
          (load-adventure (d/db conn) chat-id player-id)))))

  (get-adventure-account [_ chat-id player-id]
    (load-adventure (d/db conn) chat-id player-id))

  (get-egg [_ egg-id]
    (adventure-store/egg-entity->map
     (d/pull (d/db conn) '[*] [:egg/id egg-id]) edn-read present?))

  (grant-egg! [_ writer-ctx request]
    (let [payload (ops/egg-grant-payload request)
          phash (ops/payload-hash payload)
          operation-id (:operation-id request)
          existing (receipt-entity (d/db conn) operation-id)]
      (or (resolve-receipt existing phash operation-id)
          (try
            (transact-with-writer!
             conn writer-ctx
             (fn [db _save]
               (let [ak (id/adventure-account-key (:chat-id writer-ctx)
                                                  (:player-id writer-ctx))
                     e (d/pull db adventure-store/account-pattern [:adventure-account/key ak])
                     _ (when-not (present? e)
                         (throw (err/error :adventure_account_missing {})))
                     shell (adventure-store/account-shell e edn-read present?)
                     eggs (load-eggs-for-account db ak)]
                 (adventure-store/build-grant-tx
                  {:writer-ctx writer-ctx
                   :request (assoc request :payload-hash phash)
                   :account-shell shell :egg-maps eggs}))))
            (catch Exception ex
              (let [dup (receipt-entity (d/db conn) operation-id)]
                (if (present? dup)
                  (resolve-receipt dup phash operation-id)
                  (throw ex))))))))

  (incubate-egg! [_ writer-ctx request]
    (let [payload (ops/egg-incubate-payload request)
          phash (ops/payload-hash payload)
          operation-id (:operation-id request)
          existing (receipt-entity (d/db conn) operation-id)]
      (or (resolve-receipt existing phash operation-id)
          (try
            (transact-with-writer!
             conn writer-ctx
             (fn [db _save]
               (let [ak (id/adventure-account-key (:chat-id writer-ctx)
                                                  (:player-id writer-ctx))
                     e (d/pull db adventure-store/account-pattern [:adventure-account/key ak])
                     shell (adventure-store/account-shell e edn-read present?)
                     eggs (load-eggs-for-account db ak)]
                 (adventure-store/build-incubate-tx
                  {:writer-ctx writer-ctx
                   :request (assoc request :payload-hash phash)
                   :account-shell shell :egg-maps eggs}))))
            (catch Exception ex
              (let [dup (receipt-entity (d/db conn) operation-id)]
                (if (present? dup)
                  (resolve-receipt dup phash operation-id)
                  (throw ex))))))))

  (hatch-egg! [_ writer-ctx request]
    (let [payload (ops/egg-hatch-payload request)
          phash (ops/payload-hash payload)
          operation-id (:operation-id request)
          existing (receipt-entity (d/db conn) operation-id)]
      (or (resolve-receipt existing phash operation-id)
          (try
            (transact-with-writer!
             conn writer-ctx
             (fn [db save]
               (let [ak (id/adventure-account-key (:chat-id writer-ctx)
                                                  (:player-id writer-ctx))
                     e (d/pull db adventure-store/account-pattern [:adventure-account/key ak])
                     shell (adventure-store/account-shell e edn-read present?)
                     eggs (load-eggs-for-account db ak)
                     sk (id/save-key (:chat-id writer-ctx)
                                     (:player-id writer-ctx)
                                     (:save-id writer-ctx))
                     colecao (query-collection db sk)]
                 (adventure-store/build-hatch-tx
                  {:db db :writer-ctx writer-ctx
                   :request (assoc request :payload-hash phash)
                   :account-shell shell :egg-maps eggs
                   :save save :colecao colecao
                   :pokemon-entity-map pokemon-entity-map}))))
            (catch Exception ex
              (let [dup (receipt-entity (d/db conn) operation-id)]
                (if (present? dup)
                  (resolve-receipt dup phash operation-id)
                  (throw ex))))))))

  (list-enfermaria [_ chat-id player-id save-id]
    (load-enfermaria (d/db conn) (id/save-key chat-id player-id save-id)))

  (joy-send! [_ writer-ctx request]
    (let [payload (ops/joy-send-payload request)
          phash (ops/payload-hash payload)
          operation-id (:operation-id request)
          existing (receipt-entity (d/db conn) operation-id)]
      (or (resolve-receipt existing phash operation-id)
          (try
            (transact-with-writer!
             conn writer-ctx
             (fn [db save]
               (assert-no-busy-battle! db (:chat-id writer-ctx) (:player-id writer-ctx))
               (let [sk (id/save-key (:chat-id writer-ctx)
                                     (:player-id writer-ctx)
                                     (:save-id writer-ctx))]
                 (adventure-store/build-joy-send-tx
                  {:writer-ctx writer-ctx
                   :request (assoc request :payload-hash phash)
                   :save save
                   :colecao (query-collection db sk)
                   :enfermaria (load-enfermaria db sk)
                   :pokemon-entity-map pokemon-entity-map}))))
            (catch Exception ex
              (let [dup (receipt-entity (d/db conn) operation-id)]
                (if (present? dup)
                  (resolve-receipt dup phash operation-id)
                  (throw ex))))))))

  (joy-collect! [_ writer-ctx request]
    (let [payload (ops/joy-collect-payload request)
          phash (ops/payload-hash payload)
          operation-id (:operation-id request)
          existing (receipt-entity (d/db conn) operation-id)]
      (or (resolve-receipt existing phash operation-id)
          (try
            (transact-with-writer!
             conn writer-ctx
             (fn [db save]
               (let [sk (id/save-key (:chat-id writer-ctx)
                                     (:player-id writer-ctx)
                                     (:save-id writer-ctx))]
                 (adventure-store/build-joy-collect-tx
                  {:writer-ctx writer-ctx
                   :request (assoc request :payload-hash phash)
                   :save save
                   :colecao (query-collection db sk)
                   :enfermaria (load-enfermaria db sk)
                   :pokemon-entity-map pokemon-entity-map}))))
            (catch Exception ex
              (let [dup (receipt-entity (d/db conn) operation-id)]
                (if (present? dup)
                  (resolve-receipt dup phash operation-id)
                  (throw ex))))))))

  (joy-return-due! [_ opts]
    (return-due-joy! conn opts))

  (reconcile-egg-auto-hatch! [_ opts]
    (reconcile-egg-auto-hatch-outbox! conn opts))

  (buy-item! [_ writer-ctx request]
    (let [payload (ops/shop-buy-payload request)
          phash (ops/payload-hash payload)
          operation-id (:operation-id request)
          existing (receipt-entity (d/db conn) operation-id)]
      (or (resolve-receipt existing phash operation-id)
          (try
            (transact-with-writer!
             conn writer-ctx
             (fn [db save]
               (let [sk (id/save-key (:chat-id writer-ctx)
                                     (:player-id writer-ctx)
                                     (:save-id writer-ctx))]
                 (shop-store/build-buy-tx
                  {:db db
                   :writer-ctx writer-ctx
                   :request (assoc request :payload-hash phash)
                   :save save
                   :inventory (query-inventory db sk)
                   :inventory-adjust-tx inventory-adjust-tx}))))
            (catch Exception ex
              (let [dup (receipt-entity (d/db conn) operation-id)]
                (if (present? dup)
                  (resolve-receipt dup phash operation-id)
                  (throw ex))))))))

  (use-item! [_ writer-ctx request]
    (let [payload (ops/shop-use-payload request)
          phash (ops/payload-hash payload)
          operation-id (:operation-id request)
          existing (receipt-entity (d/db conn) operation-id)]
      (or (resolve-receipt existing phash operation-id)
          (try
            (transact-with-writer!
             conn writer-ctx
             (fn [db save]
               (let [sk (id/save-key (:chat-id writer-ctx)
                                     (:player-id writer-ctx)
                                     (:save-id writer-ctx))]
                 (assert-no-busy-battle! db (:chat-id writer-ctx) (:player-id writer-ctx))
                 (shop-store/build-use-tx
                  {:db db
                   :writer-ctx writer-ctx
                   :request (assoc request :payload-hash phash)
                   :save save
                   :colecao (query-collection db sk)
                   :inventory-adjust-tx inventory-adjust-tx}))))
            (catch Exception ex
              (let [dup (receipt-entity (d/db conn) operation-id)]
                (if (present? dup)
                  (resolve-receipt dup phash operation-id)
                  (throw ex))))))))

  (open-pvp-challenge! [_ writer-ctx request]
    (let [payload (ops/pvp-open-payload request)
          phash (ops/payload-hash payload)
          operation-id (:operation-id request)
          existing (receipt-entity (d/db conn) operation-id)]
      (or (resolve-pvp-receipt conn existing phash operation-id)
          (try
            (transact-with-writer!
             conn writer-ctx
             (fn [db save]
               (let [chat-id (:chat-id writer-ctx)
                     player-id (:player-id writer-ctx)
                     save-id (:save-id writer-ctx)
                     pk (id/player-key chat-id player-id)
                     sk (id/save-key chat-id player-id save-id)
                     _ (pvp-store/assert-player-idle! db chat-id player-id)
                     group-e (d/pull db '[*] [:group/chat-id chat-id])
                     existing-pvp (:group/active-pvp-battle-id group-e)
                     _ (when existing-pvp
                         (let [be (battle-entity db existing-pvp)
                               st (when (present? be) (->battle be))]
                           (when (and st (:active? st)
                                      (or (pvp/aguardando? st)
                                          (= :active (:phase st))))
                             (throw (err/error :pvp_chat_busy
                                               {:battle-id existing-pvp})))))
                     wild (:group/active-wild-battle-id group-e)
                     _ (when wild
                         (throw (err/error :chat_hunt_busy {:battle-id wild})))
                     colecao (query-collection db sk)
                     idx (long (:ativo-index (->save save) 0))
                     _ (coll/validate-index! idx (count colecao))
                     poke (nth colecao idx)
                     _ (pvp/assert-healthy-active! poke (:hp-atual poke))
                     battle-id (or (:battle-id request) operation-id)
                     agora (long (or (:agora request) (System/currentTimeMillis)))
                     state (battle/create-pvp-challenge
                            {:battle-id battle-id
                             :chat-id chat-id
                             :player-id player-id
                             :player-name (:player-name request)
                             :save-id save-id
                             :fence-generation (:fence-generation writer-ctx)
                             :pokemon-x poke
                             :hp-x (:hp-atual poke)
                             :status-x (:status poke)
                             :collection-index idx
                             :agora agora})
                     state (competitive-pvp/mark-challenge state)
                     idle (battle-idle-store/touch-attrs agora)
                     state (assoc state
                                  :last-activity-at (:battle/last-activity-at idle)
                                  :idle-expires-at (:battle/idle-expires-at idle))
                     rev (long (:save/revision save 0))
                     group-tx (if (present? group-e)
                                [[:db/add [:group/chat-id chat-id]
                                  :group/active-pvp-battle-id battle-id]]
                                [{:group/chat-id chat-id
                                  :group/label "grupo"
                                  :group/active-pvp-battle-id battle-id}])]
                 {:tx (into [(merge {:battle/id battle-id
                                     :battle/save [:save/key sk]
                                     :battle/player-key pk
                                     :battle/save-id save-id
                                     :battle/kind "pvp"
                                     :battle/active? true
                                     :battle/turn-index 0
                                     :battle/phase "waiting"
                                     :battle/collection-index idx
                                     :battle/state-edn (battle/encode-state-edn state)}
                                    idle)
                             [:db/add [:player/key pk] :player/active-battle-id battle-id]
                             [:db/cas [:save/key sk] :save/revision rev (inc rev)]
                             {:operation-receipt/id operation-id
                              :operation-receipt/kind "pvp-open"
                              :operation-receipt/channel "gameplay"
                              :operation-receipt/payload-hash phash
                              :operation-receipt/player-key pk
                              :operation-receipt/save-id save-id
                              :operation-receipt/summary
                              (pr-str {:battle-id battle-id :idx idx})}]
                            group-tx)
                  :result {:operation-id operation-id
                           :duplicate false
                           :channel "gameplay"
                           :payload-hash phash
                           :battle state}})))
            (catch Exception ex
              (let [dup (receipt-entity (d/db conn) operation-id)]
                (if (present? dup)
                  (resolve-pvp-receipt conn dup phash operation-id)
                  (throw ex))))))))

  (accept-pvp-challenge! [_ writer-ctx request]
    (let [payload (ops/pvp-accept-payload request)
          phash (ops/payload-hash payload)
          operation-id (:operation-id request)
          existing (receipt-entity (d/db conn) operation-id)]
      (or (resolve-pvp-receipt conn existing phash operation-id)
          (try
            (transact-with-writer!
             conn writer-ctx
             (fn [db save]
               (let [chat-id (:chat-id writer-ctx)
                     player-id (:player-id writer-ctx)
                     save-id (:save-id writer-ctx)
                     pk (id/player-key chat-id player-id)
                     sk (id/save-key chat-id player-id save-id)
                     group-e (d/pull db '[*] [:group/chat-id chat-id])
                     battle-id (or (:battle-id request)
                                   (:group/active-pvp-battle-id group-e))
                     _ (when-not battle-id
                         (throw (err/error :pvp_no_challenge {})))
                     be (battle-entity db battle-id)
                     _ (when-not (present? be)
                         (throw (err/error :battle_not_found {:battle-id battle-id})))
                     state (->battle be)
                     ;; Self-accept antes do idle — desafiante já tem active-battle-id.
                     _ (when (= player-id (get-in state [:jogadores :x]))
                         (throw (err/error :pvp_self_accept {})))
                     _ (pvp-store/assert-player-idle! db chat-id player-id)
                     _ (when-not (pvp/aguardando? state)
                         (throw (err/error :pvp_not_waiting {:phase (:phase state)})))
                     colecao (query-collection db sk)
                     idx (long (:ativo-index (->save save) 0))
                     _ (coll/validate-index! idx (count colecao))
                     poke (nth colecao idx)
                     agora (long (or (:agora request) (System/currentTimeMillis)))
                     _ (battle-idle-store/assert-battle-not-idle-expired! be agora)
                     next (battle/accept-pvp-challenge
                           state
                           {:player-id player-id
                            :player-name (:player-name request)
                            :save-id save-id
                            :fence-generation (:fence-generation writer-ctx)
                            :pokemon-o poke
                            :hp-o (:hp-atual poke)
                            :status-o (:status poke)
                            :collection-index idx
                            :agora agora
                            :first-turn-tie (:first-turn-tie request)})
                     idle (battle-idle-store/touch-attrs agora)
                     next (assoc next
                                 :last-activity-at (:battle/last-activity-at idle)
                                 :idle-expires-at (:battle/idle-expires-at idle))
                     rev (long (:save/revision save 0))]
                 {:tx [(merge {:battle/id battle-id
                               :battle/player-o-key pk
                               :battle/active? true
                               :battle/phase "active"
                               :battle/turn-index 0
                               :battle/state-edn (battle/encode-state-edn next)}
                              idle)
                       [:db/add [:player/key pk] :player/active-battle-id battle-id]
                       [:db/cas [:save/key sk] :save/revision rev (inc rev)]
                       {:operation-receipt/id operation-id
                        :operation-receipt/kind "pvp-accept"
                        :operation-receipt/channel "gameplay"
                        :operation-receipt/payload-hash phash
                        :operation-receipt/player-key pk
                        :operation-receipt/save-id save-id
                        :operation-receipt/summary
                        (pr-str {:battle-id battle-id :vez (:vez next)})}]
                  :result {:operation-id operation-id
                           :duplicate false
                           :channel "gameplay"
                           :payload-hash phash
                           :battle next}})))
            (catch Exception ex
              (let [dup (receipt-entity (d/db conn) operation-id)]
                (if (present? dup)
                  (resolve-pvp-receipt conn dup phash operation-id)
                  (throw ex))))))))

  (cancel-pvp! [_ writer-ctx request]
    (let [payload (ops/pvp-cancel-payload request)
          phash (ops/payload-hash payload)
          operation-id (:operation-id request)
          existing (receipt-entity (d/db conn) operation-id)]
      (or (resolve-pvp-receipt conn existing phash operation-id)
          (try
            (transact-with-writer!
             conn writer-ctx
             (fn [db save]
               (let [chat-id (:chat-id writer-ctx)
                     player-id (:player-id writer-ctx)
                     pk (id/player-key chat-id player-id)
                     sk (id/save-key chat-id player-id (:save-id writer-ctx))
                     battle-id (or (:battle-id request)
                                   (active-battle-id-for db chat-id player-id)
                                   (:group/active-pvp-battle-id
                                    (d/pull db '[*] [:group/chat-id chat-id])))
                     _ (when-not battle-id
                         (throw (err/error :pvp_no_challenge {})))
                     be (battle-entity db battle-id)
                     _ (when-not (present? be)
                         (throw (err/error :battle_not_found {:battle-id battle-id})))
                     state (->battle be)
                     side (pvp/side-of-player state player-id)
                     _ (when-not side
                         (throw (err/error :pvp_not_participant {})))
                     _ (when (and (pvp/aguardando? state) (not= side :x))
                         (throw (err/error :pvp_cancel_forbidden {})))
                     next (battle/forfeit-pvp state side)
                     rev (long (:save/revision save 0))
                     colecao-x (query-collection
                                db (id/save-key chat-id
                                                (get-in state [:jogadores :x])
                                                (get-in state [:saves :x])))
                     colecao-o (when (get-in state [:jogadores :o])
                                 (query-collection
                                  db (id/save-key chat-id
                                                  (get-in state [:jogadores :o])
                                                  (get-in state [:saves :o]))))
                     poke-x (when (seq colecao-x)
                              (nth colecao-x (get-in state [:indices-ativos :x] 0) nil))
                     poke-o (when (and colecao-o (get-in state [:indices-ativos :o]))
                              (nth colecao-o (get-in state [:indices-ativos :o]) nil))
                     ;; HP 0 é legítimo (Explosion/nocaute) — não usar truthiness.
                     sync-x (when (and poke-x (some? (get-in next [:hp :x])))
                              (pvp-store/pokemon-sync-tx
                               poke-x (get-in next [:hp :x]) (get-in next [:status :x])))
                     sync-o (when (and poke-o (some? (get-in next [:hp :o])))
                              (pvp-store/pokemon-sync-tx
                               poke-o (get-in next [:hp :o]) (get-in next [:status :o])))
                     clear-x [[:db/retract
                               [:player/key (id/player-key chat-id (get-in state [:jogadores :x]))]
                               :player/active-battle-id battle-id]]
                     clear-o (when (get-in state [:jogadores :o])
                               [[:db/retract
                                 [:player/key (id/player-key chat-id (get-in state [:jogadores :o]))]
                                 :player/active-battle-id battle-id]])
                     clear-chat (or (pvp-store/clear-chat-pvp-tx db chat-id battle-id) [])]
                 {:tx (into [[:db/add [:battle/id battle-id] :battle/active? false]
                             [:db/add [:battle/id battle-id] :battle/phase "finished"]
                             [:db/add [:battle/id battle-id] :battle/state-edn (battle/encode-state-edn next)]
                             [:db/cas [:save/key sk] :save/revision rev (inc rev)]
                             {:operation-receipt/id operation-id
                              :operation-receipt/kind "pvp-cancel"
                              :operation-receipt/channel "gameplay"
                              :operation-receipt/payload-hash phash
                              :operation-receipt/player-key pk
                              :operation-receipt/save-id (:save-id writer-ctx)
                              :operation-receipt/summary
                              (pr-str {:battle-id battle-id :outcome (:outcome next)})}]
                            (concat clear-x (or clear-o []) clear-chat
                                    (or sync-x []) (or sync-o [])))
                  :result {:operation-id operation-id
                           :duplicate false
                           :channel "gameplay"
                           :payload-hash phash
                           :battle next}})))
            (catch Exception ex
              (let [dup (receipt-entity (d/db conn) operation-id)]
                (if (present? dup)
                  (resolve-pvp-receipt conn dup phash operation-id)
                  (throw ex))))))))

  (confirm-pvp-turn! [_ writer-ctx request]
    (let [payload (ops/pvp-turn-payload request)
          phash (ops/payload-hash payload)
          operation-id (:operation-id request)
          existing (receipt-entity (d/db conn) operation-id)
          agora-pre (long (or (:agora request) (System/currentTimeMillis)))
          battle-id (:battle-id request)
          _ (when battle-id
              (let [be0 (battle-entity (d/db conn) battle-id)]
                (when (and (present? be0)
                           (not (true? (:battle/idle-expired? be0)))
                           (battle-idle/expired? (:battle/idle-expires-at be0) agora-pre))
                  (battle-idle-store/expire-battle! conn battle-id agora-pre)
                  (throw (err/error :battle_idle_expired
                                    {:battle-id battle-id
                                     :expires-at (:battle/idle-expires-at be0)
                                     :agora agora-pre})))))]
      (or (resolve-pvp-receipt conn existing phash operation-id)
          (try
            (transact-with-writer!
             conn writer-ctx
             (fn [db save]
               (let [chat-id (:chat-id writer-ctx)
                     player-id (:player-id writer-ctx)
                     battle-id (:battle-id request)
                     be (battle-entity db battle-id)
                     _ (when-not (present? be)
                         (throw (err/error :battle_not_found {:battle-id battle-id})))
                     agora (long (or (:agora request) (System/currentTimeMillis)))
                     _ (battle-idle-store/assert-battle-not-idle-expired! be agora)
                     state (->battle be)
                     _ (when-not (= :pvp (:kind state))
                         (throw (err/error :not_pvp_battle {:kind (:kind state)})))
                     side (pvp/side-of-player state player-id)
                     _ (when-not side
                         (throw (err/error :pvp_not_participant {})))
                     expected (long (:expected-turn-index request (:turn-index state)))
                     _ (when-not (= expected (long (:turn-index state)))
                         (throw (err/error :stale_turn_index
                                           {:expected expected
                                            :actual (:turn-index state)})))
                     action (keyword (:action request))
                     item-id (when (= :item action)
                               (shop/normalizar-item (str (:item-id request))))
                     sk-actor (id/save-key chat-id player-id (:save-id writer-ctx))
                     switching? (= :switch action)
                     collection-index (:collection-index request)
                     col (when switching?
                           (when-not (= (:save-id writer-ctx) (get-in state [:saves side]))
                             (throw (err/error :battle_save_mismatch {})))
                           (let [col (query-collection db sk-actor)]
                             (when-not (integer? collection-index)
                               (throw (err/error :invalid_collection_index {})))
                             (coll/validate-index! collection-index (count col))
                             col))
                     inv-tx (when (= :item action)
                              (inventory-adjust-tx db sk-actor item-id -1))
                     next-state (battle/apply-pvp-turn
                                 state side
                                 (cond-> {:action action
                                          :move-index (:move-index request)
                                          :item-id item-id}
                                   switching? (assoc :collection-index collection-index
                                                     :pokemon (nth col collection-index)
                                                     :agora agora))
                                 (:rng request))
                     next-state (competitive-pvp/track-turn state next-state side action)
                     ;; Sem apto após nocaute → derrota imediata (1 mon ou 3 esgotados).
                     next-state
                     (let [col-x (query-collection
                                  db (id/save-key chat-id
                                                  (get-in next-state [:jogadores :x])
                                                  (get-in next-state [:saves :x])))
                           col-o (when (get-in next-state [:jogadores :o])
                                   (query-collection
                                    db (id/save-key chat-id
                                                    (get-in next-state [:jogadores :o])
                                                    (get-in next-state [:saves :o]))))]
                       (battle/finalize-pvp-replacement-gate next-state col-x (or col-o [])))
                     switch-tx (when switching?
                                 (pvp-store/pokemon-sync-tx
                                  (nth col (get-in state [:indices-ativos side]))
                                  (get-in state [:hp side])
                                  (get-in state [:status side])))
                     pk (id/player-key chat-id player-id)
                     rev (long (:save/revision save 0))
                     finished? (not (:active? next-state))
                     outcome (:outcome next-state)
                     ;; Sync HP ambos os lados ao encerrar.
                     sync-both
                     (when finished?
                       (mapcat
                        (fn [marca]
                          (let [pid (get-in state [:jogadores marca])
                                sid (get-in state [:saves marca])
                                idx (get-in state [:indices-ativos marca])]
                            (when (and pid sid (some? idx))
                              (let [col (query-collection
                                         db (id/save-key chat-id pid sid))
                                    poke (when (and (seq col) (< idx (count col)))
                                           (nth col idx))]
                                (pvp-store/pokemon-sync-tx
                                 poke
                                 (get-in next-state [:hp marca])
                                 (get-in next-state [:status marca]))))))
                        [:x :o]))
                     winner-side (when (contains? #{:x :o} outcome) outcome)
                     ;; XP de Pokémon nos dois lados (nocautes); bônus só no vencedor.
                     reward-parts
                     (when finished?
                       (let [desafiante {:nivel (- (:max (pvp/faixa-desafio state)) pvp/diferenca-maxima-niveis)}
                             xp-parts
                             (keep
                              (fn [marca]
                                (let [pid (get-in state [:jogadores marca])
                                      sid (get-in state [:saves marca])
                                      idx (get-in state [:indices-ativos marca])
                                      nome (get-in state [:nomes marca])]
                                  (when (and pid sid (some? idx))
                                    (let [sk-side (id/save-key chat-id pid sid)
                                          col (query-collection db sk-side)
                                          poke (when (and (seq col) (< idx (count col)))
                                                 (nth col idx))
                                          kos (long (get-in next-state
                                                            [:participacao marca idx] 0))]
                                      (when poke
                                        (pvp-store/pokemon-xp-tx
                                         (assoc poke :hp-atual
                                                (get-in next-state [:hp marca]))
                                         kos nome))))))
                              [:x :o])
                             bonus
                             (when winner-side
                               (let [wpid (get-in state [:jogadores winner-side])
                                     wsid (get-in state [:saves winner-side])
                                     wsk (id/save-key chat-id wpid wsid)
                                     wsave (save-entity db chat-id wpid wsid)]
                                 (when (present? wsave)
                                   (pvp-store/winner-bonus-tx
                                    db wsk wsave desafiante operation-id))))]
                         {:tx (into (or (:tx bonus) [])
                                    (mapcat #(or (:tx %) []) xp-parts))
                          :summary (cond-> {:pokemon (mapv :summary xp-parts)}
                                     bonus (merge (:summary bonus)))}))
                     reward-tx (or (:tx reward-parts) [])
                     rewards-summary (:summary reward-parts)
                     clear-players
                     (when finished?
                       (vec
                        (keep (fn [marca]
                                (when-let [pid (get-in state [:jogadores marca])]
                                  [:db/retract
                                   [:player/key (id/player-key chat-id pid)]
                                   :player/active-battle-id battle-id]))
                              [:x :o])))
                     clear-chat (when finished?
                                  (or (pvp-store/clear-chat-pvp-tx db chat-id battle-id) []))
                     idle-touch (when-not finished?
                                  (battle-idle-store/touch-attrs agora))
                     next-state (cond-> next-state
                                  idle-touch
                                  (assoc :last-activity-at (:battle/last-activity-at idle-touch)
                                         :idle-expires-at (:battle/idle-expires-at idle-touch)))
                     tx (into (cond-> [[:db/cas [:battle/id battle-id] :battle/turn-index
                                        expected (long (:turn-index next-state))]
                                       [:db/add [:battle/id battle-id] :battle/active?
                                        (boolean (:active? next-state))]
                                       [:db/add [:battle/id battle-id] :battle/phase
                                        (name (:phase next-state))]
                                       [:db/add [:battle/id battle-id] :battle/state-edn
                                        (battle/encode-state-edn next-state)]
                                       [:db/cas [:save/key sk-actor] :save/revision rev (inc rev)]
                                       {:operation-receipt/id operation-id
                                        :operation-receipt/kind "pvp-turn"
                                        :operation-receipt/channel "gameplay"
                                        :operation-receipt/payload-hash phash
                                        :operation-receipt/player-key pk
                                        :operation-receipt/save-id (:save-id writer-ctx)
                                        :operation-receipt/summary
                                        (pr-str {:battle-id battle-id
                                                 :turn (:turn-index next-state)
                                                 :outcome outcome
                                                 :vez (:vez next-state)
                                                 :rewards rewards-summary})}]
                                idle-touch (into (map (fn [[k v]]
                                                        [:db/add [:battle/id battle-id] k v])
                                                      idle-touch)))
                              (concat (or inv-tx [])
                                      (or switch-tx [])
                                      (or sync-both [])
                                      reward-tx
                                      (or clear-players [])
                                      (or clear-chat [])))]
                 {:tx tx
                  :result (cond-> {:operation-id operation-id
                                   :duplicate false
                                   :channel "gameplay"
                                   :payload-hash phash
                                   :battle next-state}
                            rewards-summary (assoc :rewards rewards-summary))})))
            (catch Exception ex
              (let [dup (receipt-entity (d/db conn) operation-id)]
                (if (present? dup)
                  (resolve-pvp-receipt conn dup phash operation-id)
                  (throw ex))))))))

  (active-pvp-battle [_ chat-id]
    (let [db (d/db conn)
          g (d/pull db '[*] [:group/chat-id chat-id])
          bid (:group/active-pvp-battle-id g)]
      (when bid
        (when-let [be (battle-entity db bid)]
          (when (present? be)
            (->battle be))))))

  (ensure-group! [_ chat-id label]
    (let [db (d/db conn)
          e (d/pull db '[*] [:group/chat-id chat-id])]
      (if (present? e)
        {:chat-id (:group/chat-id e) :label (:group/label e)}
        (do
          (d/transact conn {:tx-data [{:group/chat-id chat-id
                                       :group/label (or label "grupo-ficticio")}]})
          {:chat-id chat-id :label (or label "grupo-ficticio")}))))

  (get-group [_ chat-id]
    (let [e (d/pull (d/db conn) '[*] [:group/chat-id chat-id])]
      (when (present? e)
        {:chat-id (:group/chat-id e)
         :label (:group/label e)
         :active-wild-battle-id (:group/active-wild-battle-id e)
         :active-wild-player-id (:group/active-wild-player-id e)
         :active-pvp-battle-id (:group/active-pvp-battle-id e)})))

  (get-receipt [_ operation-id]
    (let [db (d/db conn)
          e (receipt-entity db operation-id)]
      (when (present? e)
        (-> (->receipt e)
            (assoc :summary (adventure-activity/receipt-summary db e))
            (dissoc :duplicate)))))

  (claim-starter-kit! [_ writer-ctx request]
    (let [operation-id (:operation-id request)
          payload (reward/reward-payload
                   {:item {:item-id "pokebola" :qty 10}})
          phash (reward/payload-hash payload)
          existing (receipt-entity (d/db conn) operation-id)
          chat-id (:chat-id writer-ctx)
          player-id (:player-id writer-ctx)
          db0 (d/db conn)
          kit-any? (onboarding-store/kit-claimed-any? db0 chat-id player-id)]
      (or (resolve-receipt existing phash operation-id)
          (try
            (transact-with-writer!
             conn writer-ctx
             (fn [db save]
               (let [sk (id/save-key chat-id player-id (:save-id writer-ctx))
                     inv (query-inventory db sk)]
                 (onboarding-store/build-claim-kit-tx
                  {:db db :writer-ctx writer-ctx :request request :save save
                   :inventory inv
                   :kit-claimed-any? (or kit-any?
                                         (onboarding-store/kit-claimed-any? db chat-id player-id))
                   :inventory-adjust-tx inventory-adjust-tx}))))
            (catch Exception ex
              (let [dup (receipt-entity (d/db conn) operation-id)]
                (if (present? dup)
                  (resolve-receipt dup phash operation-id)
                  (throw ex))))))))

  (claim-bag-daily! [_ writer-ctx request]
    (let [operation-id (:operation-id request)
          existing (receipt-entity (d/db conn) operation-id)
          chat-id (:chat-id writer-ctx)
          player-id (:player-id writer-ctx)]
      (or (when (present? existing)
            (let [sum (:summary (->receipt existing))]
              (merge (dissoc (->receipt existing) :duplicate)
                     {:duplicate true
                      :daily-already-claimed (boolean (:daily-already-claimed sum true))
                      :dia (:dia sum)
                      :sequencia (:sequencia sum)
                      :items (:items sum)
                      :added (:added sum)
                      :pending (:pending sum)
                      :rewards-text (:rewards-text sum)
                      :fruta-dourada? (:fruta-dourada? sum)})))
          (try
            (transact-with-writer!
             conn writer-ctx
             (fn [db save]
               (let [sk (id/save-key chat-id player-id (:save-id writer-ctx))
                     inv (query-inventory db sk)
                     draw (:draw request)]
                 (bag-store/build-claim-daily-tx
                  {:db db :writer-ctx writer-ctx :request request :save save
                   :inventory inv
                   :inventory-adjust-tx inventory-adjust-tx
                   :draw draw
                   :instant (:instant request)
                   :timezone (:timezone request)}))))
            (catch Exception ex
              (let [dup (receipt-entity (d/db conn) operation-id)]
                (if (present? dup)
                  (let [sum (:summary (->receipt dup))]
                    (merge (dissoc (->receipt dup) :duplicate)
                           {:duplicate true
                            :dia (:dia sum)
                            :items (:items sum)
                            :added (:added sum)
                            :pending (:pending sum)}))
                  (throw ex))))))))

  (choose-starter! [_ writer-ctx request]
    (let [operation-id (:operation-id request)
          starter (onboard/resolve-starter (:choice request))
          payload (reward/reward-payload
                   {:pokemon {:key (str operation-id ":starter")
                              :species (:species starter)
                              :nickname (:nome starter)
                              :shiny false :xp 0 :level 1 :in-party true}})
          phash (reward/payload-hash payload)
          existing (receipt-entity (d/db conn) operation-id)
          chat-id (:chat-id writer-ctx)
          player-id (:player-id writer-ctx)
          kit-any? (onboarding-store/kit-claimed-any? (d/db conn) chat-id player-id)]
      (or (resolve-receipt existing phash operation-id)
          (try
            (transact-with-writer!
             conn writer-ctx
             (fn [db save]
               (let [sk (id/save-key chat-id player-id (:save-id writer-ctx))
                     colecao (query-collection db sk)]
                 (onboarding-store/build-choose-starter-tx
                  {:db db :writer-ctx writer-ctx
                   :request (assoc request :kit-claimed-any?
                                   (or kit-any?
                                       (onboarding-store/kit-claimed-any? db chat-id player-id)))
                   :save save
                   :colecao colecao
                   :pokemon-entity-map pokemon-entity-map
                   :inventory-adjust-tx inventory-adjust-tx}))))
            (catch Exception ex
              (let [dup (receipt-entity (d/db conn) operation-id)]
                (if (present? dup)
                  (resolve-receipt dup phash operation-id)
                  (throw ex))))))))

  (leave-battle! [_ writer-ctx request]
    (let [payload (ops/battle-leave-payload
                   (select-keys request [:battle-id :raid-id]))
          phash (ops/payload-hash payload)
          operation-id (:operation-id request)
          existing (receipt-entity (d/db conn) operation-id)
          hydrate (fn [r]
                    (let [sum (:summary r)
                          bid (:battle-id sum)
                          rid (:raid-id sum)]
                      (cond-> (assoc r
                                     :status (or (:status sum) "left")
                                     :modality (:modality sum)
                                     :payload-hash phash)
                        bid (assoc :battle (->battle (battle-entity (d/db conn) bid)))
                        rid (assoc :raid (load-raid (d/db conn) rid)))))]
      (or (some-> (resolve-receipt existing phash operation-id) hydrate)
          (try
            (transact-with-writer!
             conn writer-ctx
             (fn [db save]
               (let [chat-id (:chat-id writer-ctx)
                     player-id (:player-id writer-ctx)
                     sk (id/save-key chat-id player-id (:save-id writer-ctx))
                     agora (long (or (:agora request) (System/currentTimeMillis)))
                     bid (or (:battle-id request)
                             (active-battle-id-for db chat-id player-id)
                             (open-battle-id-fallback db chat-id player-id))
                     be (when bid (battle-entity db bid))
                     battle (when (and be (present? be)) (->battle be))
                     ;; Se idle já persistiu, trata como encerrada (não reabre).
                     idle-done? (or (true? (:battle/idle-expired? be))
                                    (= :idle-timeout (:outcome battle)))
                     open-battle? (and battle (not idle-done?)
                                       (or (:active? battle)
                                           (:aguardando-captura? battle)
                                           (pvp/aguardando? battle)))
                     ;; Leave voluntário prevalece sobre prazo idle ainda não
                     ;; materializado pelo sweeper (sem eager-expire aqui).
                     raid-ptr (d/pull db '[*] [:chat-active-raid/chat-id chat-id])
                     raid (when (present? raid-ptr)
                            (load-raid db (:chat-active-raid/raid-id raid-ptr)))
                     in-raid? (and raid
                                   (not (true? (:idle-expired? raid)))
                                   (get-in raid [:participantes player-id]))
                     req' (assoc request :payload-hash phash :agora agora)]
                 (cond
                   (and open-battle? (= :pvp (:kind battle)))
                   (battle-leave-store/build-leave-pvp-tx
                    {:db db :save save :writer-ctx writer-ctx
                     :request (assoc req'
                                     :colecao-x
                                     (query-collection
                                      db (id/save-key chat-id
                                                      (get-in battle [:jogadores :x])
                                                      (get-in battle [:saves :x])))
                                     :colecao-o
                                     (when (get-in battle [:jogadores :o])
                                       (query-collection
                                        db (id/save-key chat-id
                                                        (get-in battle [:jogadores :o])
                                                        (get-in battle [:saves :o])))))
                     :battle battle
                     :pokemon-sync-tx pvp-store/pokemon-sync-tx})

                   (and open-battle? (contains? #{:wild :gym} (:kind battle)))
                   (battle-leave-store/build-leave-wild-or-gym-tx
                    {:db db :save save :writer-ctx writer-ctx
                     :request (assoc req' :colecao (query-collection db sk)
                                     :be be)
                     :battle battle
                     :pokemon-hp-status-tx pokemon-hp-status-tx
                     :gym-battle-hp-txs gym-battle-hp-txs})

                   (and in-raid? (= "inscricoes" (str (:fase raid))))
                   (let [built (raid-store/build-leave-tx
                                {:save save :writer-ctx writer-ctx
                                 :request req' :raid raid})]
                     (update built :result merge
                             {:status "left" :modality "raid"}))

                   (and in-raid? (= "combate" (str (:fase raid))))
                   (battle-leave-store/build-leave-raid-combat-tx
                    {:db db :save save :writer-ctx writer-ctx
                     :request req' :raid raid
                     :query-collection query-collection
                     :pokemon-hp-status-tx pokemon-hp-status-tx})

                   (and battle (not open-battle?))
                   {:tx [[:db/cas [:save/key sk] :save/revision
                          (long (:save/revision save 0))
                          (inc (long (:save/revision save 0)))]
                         {:operation-receipt/id operation-id
                          :operation-receipt/kind "battle-leave"
                          :operation-receipt/channel "gameplay"
                          :operation-receipt/payload-hash phash
                          :operation-receipt/player-key
                          (id/player-key chat-id player-id)
                          :operation-receipt/save-id (:save-id writer-ctx)
                          :operation-receipt/summary
                          (pr-str {:battle-id bid
                                   :status "already_finished"
                                   :outcome (:outcome battle)})}]
                    :result {:operation-id operation-id
                             :duplicate false
                             :status "already_finished"
                             :battle battle
                             :payload-hash phash}}

                   :else
                   {:tx [[:db/cas [:save/key sk] :save/revision
                          (long (:save/revision save 0))
                          (inc (long (:save/revision save 0)))]
                         {:operation-receipt/id operation-id
                          :operation-receipt/kind "battle-leave"
                          :operation-receipt/channel "gameplay"
                          :operation-receipt/payload-hash phash
                          :operation-receipt/player-key
                          (id/player-key chat-id player-id)
                          :operation-receipt/save-id (:save-id writer-ctx)
                          :operation-receipt/summary
                          (pr-str {:status "no_battle"})}]
                    :result {:operation-id operation-id
                             :duplicate false
                             :status "no_battle"
                             :payload-hash phash}}))))
            (catch Exception ex
              (let [dup (receipt-entity (d/db conn) operation-id)]
                (if (present? dup)
                  (hydrate (resolve-receipt dup phash operation-id))
                  (let [code (err/error-code ex)]
                    ;; CAS active? falhou → batalha já encerrada por idle/ataque.
                    (if (or (= :writer_fence_conflict code)
                            (err/conflict? ex))
                      (let [bid (or (:battle-id request)
                                    (active-battle-id-for (d/db conn)
                                                         (:chat-id writer-ctx)
                                                         (:player-id writer-ctx)))
                            b (when bid (->battle (battle-entity (d/db conn) bid)))]
                        (if (and b (or (:active? b) (:aguardando-captura? b)
                                       (pvp/aguardando? b)))
                          (throw ex)
                          {:operation-id operation-id
                           :duplicate false
                           :status "already_finished"
                           :battle b
                           :payload-hash phash}))
                      (throw ex))))))))))

  (expire-idle-battles! [_ opts]
    (battle-idle-store/expire-due! conn opts))

  (suspend-chat-gameplay! [_ chat-id agora]
    (battle-idle-store/suspend-chat-gameplay! conn chat-id agora))

  (resume-chat-gameplay! [_ chat-id agora]
    (battle-idle-store/resume-chat-gameplay! conn chat-id agora))

  (list-battle-idle-notifications [_ opts]
    (battle-idle-store/list-pending-notifications (d/db conn) (or opts {})))

  (ack-battle-idle-notification! [_ notify-id]
    (battle-idle-store/ack-notification! conn notify-id))

  pokemon.application.league/LeagueStore
  (abandon-gym! [_ writer-ctx request]
    (let [payload (reward/canonicalize
                   {:gym-id (str (:gym-id request)) :acao "abandonar"})
          phash (ops/payload-hash payload)
          operation-id (:operation-id request)
          existing (receipt-entity (d/db conn) operation-id)]
      (or (resolve-receipt existing phash operation-id)
          (try
            (transact-with-writer!
             conn writer-ctx
             (fn [db save]
               (let [chat-id (:chat-id writer-ctx)
                     player-id (:player-id writer-ctx)
                     gym-id (str (:gym-id request))
                     prev (active-battle-id-for db chat-id player-id)
                     _ (when prev
                         (let [st (->battle (battle-entity db prev))]
                           (when (and st (:active? st))
                             (throw (err/error :battle_already_active
                                               {:battle-id prev :gym-id gym-id})))))
                     gk (id/gym-occupation-key chat-id gym-id)
                     slot (d/pull db '[*] [:gym-occupation/key gk])
                     ocup (gym-store/occupation->map slot edn-read present?)
                     stats (d/pull db '[*] [:gym-statistics/key
                                            (gym-store/statistics-key chat-id gym-id)])]
                 (gym-store/build-abandon-tx
                  {:db db :save save :writer-ctx writer-ctx
                   :request (assoc request :payload-hash phash)
                   :ocupacao ocup :slot slot
                   :query-collection query-collection
                   :pokemon-entity-map pokemon-entity-map
                   :player-entity player-entity
                   :statistics-entity stats}))))
            (catch Exception ex
              (let [dup (receipt-entity (d/db conn) operation-id)]
                (if (present? dup)
                  (resolve-receipt dup phash operation-id)
                  (throw ex))))))))

  (resign-championship! [_ writer-ctx request]
    (let [payload (reward/canonicalize {:acao "renunciar-campeao"})
          phash (ops/payload-hash payload)
          operation-id (:operation-id request)
          existing (receipt-entity (d/db conn) operation-id)]
      (or (resolve-receipt existing phash operation-id)
          (try
            (transact-with-writer!
             conn writer-ctx
             (fn [db save]
               (let [chat-id (:chat-id writer-ctx)
                     player-id (:player-id writer-ctx)
                     pk (id/player-key chat-id player-id)
                     sk (id/save-key chat-id player-id (:save-id writer-ctx))
                     e (d/pull db '[*] [:gym-champion/key chat-id])
                     camp (gym-store/champion->map e)
                     _ (when-not (= (:player-key camp) pk)
                         (throw (err/error :not_gym_leader {:gym-id "campeao"})))
                     rev (long (:save/revision save 0))
                     crev (long (:revision camp 0))
                     hist (->> (conj (vec (:history camp))
                                     {:quando (System/currentTimeMillis)
                                      :evento "renuncia" :player-key pk})
                               (take-last 40) vec)]
                 {:tx [[:db/retract [:gym-champion/key chat-id]
                        :gym-champion/player-key (:player-key camp)]
                       [:db/retract [:gym-champion/key chat-id]
                        :gym-champion/save-id (:save-id camp)]
                       [:db/retract [:gym-champion/key chat-id]
                        :gym-champion/nome (:nome camp)]
                       [:db/retract [:gym-champion/key chat-id]
                        :gym-champion/team-edn (:gym-champion/team-edn e)]
                       [:db/add [:gym-champion/key chat-id]
                        :gym-champion/history-edn (pr-str hist)]
                       [:db/cas [:gym-champion/key chat-id]
                        :gym-champion/revision crev (inc crev)]
                       [:db/cas [:save/key sk] :save/revision rev (inc rev)]
                       {:operation-receipt/id operation-id
                        :operation-receipt/kind "champion-resign"
                        :operation-receipt/channel "gameplay"
                        :operation-receipt/payload-hash phash
                        :operation-receipt/player-key pk
                        :operation-receipt/save-id (:save-id writer-ctx)
                        :operation-receipt/summary (pr-str {:renunciou true})}]
                  :result {:operation-id operation-id :duplicate false
                           :renunciou true}})))
            (catch Exception ex
              (let [dup (receipt-entity (d/db conn) operation-id)]
                (if (present? dup)
                  (resolve-receipt dup phash operation-id)
                  (throw ex))))))))

  (tick-gym-seasons! [_ agora-ms]
    (let [agora (long (or agora-ms (System/currentTimeMillis)))
          db0 (d/db conn)
          abertas (mapv first (d/q '[:find ?e
                                     :where [?e :gym-season/closed? false]]
                                   db0))
          fechar (fn [eid]
                   (let [e (d/pull (d/db conn) '[*] eid)
                         estado (try (gym/ajustar-calendario-temporada
                                      (edn/read-string (:gym-season/state-edn e)))
                                     (catch Exception _ nil))
                         fim (long (or (:fim-ms estado) Long/MAX_VALUE))
                         chat (:gym-season/chat-id e)
                         week (:week estado)
                         op (str "season-close|" chat "|" week)]
                     (cond
                       (or (nil? estado) (< agora fim) (:closed? estado)) nil
                       (present? (receipt-entity (d/db conn) op))
                       {:chat-id chat :week week :duplicate true}
                       :else
                       (let [db (d/db conn)
                             occs (mapv (fn [[id]] (d/pull db '[*] id))
                                        (d/q '[:find ?o :in $ ?chat
                                               :where
                                               [?o :gym-occupation/chat-id ?chat]
                                               [?o :gym-occupation/player-key]]
                                             db chat))
                             estado1 (reduce
                                      (fn [st slot]
                                        (let [ocup (gym-store/occupation->map slot edn-read present?)
                                              pts (gym/pontos-dominio (gym/duracao-ms ocup agora))]
                                          (if (pos? pts)
                                            (gym/registrar-pontos-temporada
                                             st {:player-key (:player-key ocup)
                                                 :nome (:nome ocup)
                                                 :pontos pts
                                                 :tipo :permanencia
                                                 :agora agora
                                                 :save-id (:save-id ocup)})
                                            st)))
                                      estado occs)
                             fechada (gym/encerrar-temporada estado1)
                             prox (gym/nova-temporada chat agora)
                             ranking (gym/ranking-ordenado fechada)
                             premios (mapv (fn [i row]
                                             (merge row (or (gym/premio-lugar
                                                             (inc i)
                                                             (gym/permanence-rewards-enabled?))
                                                            {})))
                                           (range) (take 3 ranking))
                             pagos (mapv
                                    (fn [p]
                                      (if-not (and (pos? (long (:moedas p 0)))
                                                   (:save-id p) (:player-key p))
                                        0
                                        (let [prev (id/parse-player-key (:player-key p))
                                              sk (id/save-key (:chat-id prev) (:player-id prev)
                                                              (:save-id p))
                                              atual (d/pull db '[*] [:save/key sk])
                                              day (gym/day-key agora)
                                              daily (or (edn-read (:save/gym-permanence-daily-edn atual)) {})]
                                          (gym/aplicar-teto-diario (:moedas p)
                                                                   (long (get daily day 0))))))
                                    premios)
                             texto (str "🏁 Temporada " week " encerrada.\n"
                                        (or (some->> premios first :nome (str "Vencedor: "))
                                            "Ninguém pontuou.")
                                        "\nOs territórios voltaram aos líderes NPC."
                                        (let [moedas (reduce + 0 pagos)]
                                          (when (pos? moedas)
                                            (str "\nPremiação sazonal creditada: " moedas " moedas.")))
                                        "\n📌 `!pk temporada`")
                             premio-coins (mapcat
                                           (fn [p pay]
                                             (when (pos? (long pay))
                                               (let [prev (id/parse-player-key (:player-key p))
                                                     sk (id/save-key (:chat-id prev)
                                                                     (:player-id prev)
                                                                     (:save-id p))
                                                     atual (d/pull db '[*] [:save/key sk])]
                                                 (gym-store/credit-daily-tx
                                                  {:sk sk :save atual :delta pay
                                                   :operation-id (str "season-prize|" chat "|" week
                                                                      "|" (:lugar p))
                                                   :source "season-prize" :agora agora}))))
                                           premios pagos)
                             titulo-tx (mapcat
                                        (fn [p]
                                          (when (and (:titulo p) (:save-id p) (:player-key p))
                                            (let [prev (id/parse-player-key (:player-key p))
                                                  sk (id/save-key (:chat-id prev) (:player-id prev)
                                                                  (:save-id p))
                                                  atual (d/pull db '[*] [:save/key sk])
                                                  titles (or (edn-read (:save/gym-titles-edn atual)) [])]
                                              [[:db/add [:save/key sk] :save/gym-titles-edn
                                                (pr-str (vec (distinct (conj (vec titles)
                                                                             (:titulo p)))))]])))
                                        premios)
                             libera-tx (mapcat
                                        (fn [slot]
                                          (let [ocup (gym-store/occupation->map slot edn-read present?)]
                                            (concat
                                             (gym-store/return-team-tx
                                              db ocup (gym/xp-permanencia ocup agora)
                                              query-collection pokemon-entity-map)
                                             (gym-store/clear-occupation-tx
                                              slot (inc (long (:gym-occupation/revision slot 0)))))))
                                        occs)
                             ;; Um único CAS por treinador. Antes emitíamos o
                             ;; mesmo n→n-1 duas vezes ao liberar dois ginásios.
                             defense-tx (mapv
                                         (fn [[pk slots]]
                                           (let [removed (set (map :gym-occupation/gym-id slots))
                                                 remaining (remove removed (gym-store/occupied-gym-ids db pk))]
                                             (gym-store/defense-count-cas db pk (count remaining))))
                                         (group-by :gym-occupation/player-key occs))]
                         (d/transact
                          conn
                          {:tx-data
                           (concat
                            libera-tx
                            defense-tx
                            premio-coins
                            titulo-tx
                            [[:db/add [:gym-season/key (:gym-season/key e)]
                              :gym-season/state-edn (pr-str (assoc fechada :premios premios))]
                             [:db/add [:gym-season/key (:gym-season/key e)]
                              :gym-season/closed? true]
                             [:db/cas [:gym-season/key (:gym-season/key e)]
                              :gym-season/revision
                              (long (:gym-season/revision e 0))
                              (inc (long (:gym-season/revision e 0)))]
                             {:gym-season/key (str chat "|" (:week prox))
                              :gym-season/chat-id chat
                              :gym-season/week (:week prox)
                              :gym-season/state-edn (pr-str prox)
                              :gym-season/revision 1
                              :gym-season/closed? false}
                             {:pokemon-outbox/id (str "outbox|" op)
                              :pokemon-outbox/chat-id chat
                              :pokemon-outbox/kind "season-close"
                              :pokemon-outbox/texto texto
                              :pokemon-outbox/created-at agora}
                             {:operation-receipt/id op
                              :operation-receipt/kind "season-close"
                              :operation-receipt/channel "scheduler"
                              :operation-receipt/payload-hash op
                              :operation-receipt/player-key (str chat "|sistema")
                              :operation-receipt/save-id "a"
                              :operation-receipt/summary (pr-str {:week week})}])})
                         {:chat-id chat :week week :premios premios :duplicate false}))))]
      {:processed (vec (keep fechar abertas))}))

  (get-gym-champion [_ chat-id]
    (gym-store/champion->map
     (d/pull (d/db conn) '[*] [:gym-champion/key chat-id])))

  (get-gym-season [_ chat-id agora-ms]
    (let [agora (long (or agora-ms (System/currentTimeMillis)))
          semana (gym/semana-territorial agora)
          e (d/pull (d/db conn) '[*] [:gym-season/key (str chat-id "|" (:week semana))])]
      (or (gym-store/season->map e)
          {:chat-id chat-id
           :week (:week semana)
           :closed? false
           :estado (gym/nova-temporada chat-id agora)})))

  (reconcile-gym-custody! [_ chat-id]
    (let [db (d/db conn)
          rows (map first
                    (d/q '[:find (pull ?o [*])
                           :in $ ?chat
                           :where [?o :gym-occupation/chat-id ?chat]]
                         db chat-id))]
      (reduce
       (fn [acc e]
         (let [occ (gym-store/occupation->map e edn-read present?)]
           (if-not occ
             acc
             (let [prev (id/parse-player-key (:player-key occ))
                   sk (id/save-key (:chat-id prev) (:player-id prev) (:save-id occ))
                   presentes (gym-store/ids-na-colecao db [:save/key sk])
                   plano (gym-store/decidir-reconciliacao db occ presentes)
                   colecao (query-collection db sk)
                   limite (capacity/capacidade-pokemon-save (->save (save-entity db (:chat-id prev) (:player-id prev) (:save-id occ))))
                   cabe? (<= (+ (count colecao) (count (:entidades plano))) limite)]
               (cond
                 (and (= :restaurar (:acao plano)) (not cabe?))
                 (update acc :bloqueios conj
                         {:gym-id (:gym-id occ)
                          :motivo "restauração ultrapassaria a capacidade da coleção"
                          :faltando (mapv :pokemon/id-pokemon (:entidades plano))})
                 (= :restaurar (:acao plano))
                 (do (d/transact conn
                                 {:tx-data
                                  (conj (vec (map-indexed
                                              (fn [i ent]
                                                (-> ent
                                                    (dissoc :pokemon/save)
                                                    (assoc :pokemon/save [:save/key sk]
                                                           :pokemon/collection-index
                                                           (+ (count colecao) i))))
                                              (:entidades plano)))
                                        [:db/add [:gym-occupation/key (:key occ)]
                                         :gym-occupation/custodia "snapshot"])})
                     (-> acc
                         (update :marcados inc)
                         (update :restaurados (fnil + 0) (count (:entidades plano)))))
                 (= :marcar-snapshot (:acao plano))
                 (do (d/transact conn {:tx-data
                                       [[:db/add [:gym-occupation/key (:key occ)]
                                         :gym-occupation/custodia "snapshot"]]})
                     (update acc :marcados inc))
                 (= :blocked (:status plano))
                 (update acc :bloqueios conj
                         {:gym-id (:gym-id occ)
                          :faltando (:faltando plano)
                          :motivo (:motivo plano)})
                 :else acc)))))
       {:marcados 0 :bloqueios [] :restaurados 0}
       rows)))

  )


(defn make-store
  "Constrói store a partir de uma conexão Datomic já aberta."
  [conn]
  (->DatomicTrainerStore conn))
