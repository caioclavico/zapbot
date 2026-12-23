(ns pokemon.infrastructure.datomic.mission-events
  "Enriquece a TX canônica antes do commit. Nenhum callback ou fila em memória."
  (:require [clojure.edn :as edn]
            [clojure.string :as str]
            [datomic.client.api :as d]
            [pokemon.domain.battle :as battle]
            [pokemon.domain.errors :as err]
            [pokemon.domain.event-missions :as event-missions]
            [pokemon.domain.events :as events]
            [pokemon.domain.identities :as id]
            [pokemon.domain.mission-catalog :as catalog]
            [pokemon.domain.mission-progress :as progress]
            [pokemon.domain.mundo :as mundo]
            [pokemon.domain.profile :as profile]
            [pokemon.infrastructure.datomic.mission-queries :as queries]
            [pokemon.infrastructure.datomic.thematic-event-progress :as thematic-progress]
            [pokemon.infrastructure.datomic.thematic-event-store :as thematic])
  (:import [java.time Instant]))

;; Só o harness JVM pode substituir o relógio; HTTP não recebe esse parâmetro.
(def ^:dynamic *clock* #(Instant/now))

(defn- read-edn [s] (if s (edn/read-string s) {}))

(defn- source-event [db writer built receipt]
  (let [result (:result built)
        kind (:operation-receipt/kind receipt)
        summary (read-edn (:operation-receipt/summary receipt))
        next (or (:battle result) (:encounter result))
        bid (or (:battle-id next) (:battle-id result) (:battle-id summary))
        previous (when bid (d/pull db '[*] [:battle/id bid]))
        ;; state-edn pode ser compactado (odisseu.gz;) — nunca edn/read-string cru.
        before (or (battle/decode-compact-edn (:battle/state-edn previous)) {})
        _ (when (and bid (#{"battle-turn" "encounter-capture" "pvp-turn"} kind))
            (let [side (some (fn [[side pid]] (when (= pid (:player-id writer)) side))
                             (:jogadores before))
                  owner? (if (= kind "pvp-turn")
                           (and side (= (:save-id writer) (get-in before [:saves side])))
                           (and (= (:player-id writer) (:player-id before))
                                (= (:save-id writer) (:save-id before))))]
              (when-not (and (= (:chat-id writer) (:chat-id before)) owner?)
                (throw (err/error :mission_event_identity_conflict {:battle-id bid})))))
        base (select-keys writer [:chat-id :player-id :save-id])
        finished? (and (:active? before) (not (:active? next)))
        winner (:outcome next)]
    (cond
      (and (= kind "encounter-capture") (:capturou? result)
           (:aguardando-captura? before))
      (let [tipos (get-in before [:pokemons :o :tipos])
            species (or (get-in before [:pokemons :o :species])
                        (get-in before [:pokemons :o :nome]))]
        (assoc base :type :wild-captured :source ["wild-captured" bid]
               :values tipos
               :types tipos
               :species species
               :family (when species (profile/family species))))

      ;; API JVM de captura direta: a ação persistente é a própria operação.
      ;; A bridge WhatsApp usa apenas encounter-capture, com battle-id estável.
      (and (= kind "capture") (:capturou? result))
      (let [tipos (get-in result [:registro :tipos])
            species (or (get-in result [:registro :species])
                        (get-in result [:registro :nome]))]
        (assoc base :type :wild-captured
               :source ["direct-capture" (:operation-receipt/id receipt)]
               :values tipos
               :types tipos
               :species species
               :family (when species (profile/family species))))

      (and (= kind "battle-turn") finished? (= winner :win)
           (= :wild (:kind next)))
      (assoc base :type :wild-defeated :source ["wild-defeated" bid])

      (and (= kind "battle-turn") finished? (= winner :win)
           (= :gym (:kind next)))
      (assoc base :type :gym-won :source ["gym-won" bid] :values [(:gym-id next)])

      (and (= kind "gym-resolve") (:venceu? result))
      (assoc base :type :gym-won
             :source ["direct-gym-resolve" (:operation-receipt/id receipt)]
             :values [(:gym-id summary)])

      (and (= kind "pvp-turn") finished? (#{:x :o} winner))
      (assoc base :type :pvp-won :source ["pvp-won" bid]
             :player-id (get-in before [:jogadores winner])
             :save-id (get-in before [:saves winner]))

      (and (= kind "gift-send") (:sent result))
      (assoc base :type :gift-sent :source ["gift-sent" (:operation-receipt/id receipt)])

      (= kind "evolve")
      (let [species (or (get-in result [:registro :species])
                        (:nome-novo summary)
                        (get-in result [:registro :nome]))]
        (assoc base :type :evolved
               :source ["evolve" (:operation-receipt/id receipt)]
               :species species
               :family (when species (profile/family species))
               :types (get-in result [:registro :tipos])))

      ;; Só a 1ª inscrição conta; refresh de mon no lobby não reemite.
      (and (= kind "raid-join") (not (:duplicate result))
           (not (:already summary)) (not (:refreshed result)) (not (:refreshed summary)))
      (let [rid (or (:raid-id summary) (get-in result [:raid :raid-id]))]
        (assoc base :type :raid-joined
               :source ["raid-join" rid (:player-id writer) (:save-id writer)]
               :values [rid]
               :raid-won? false))

      (and (= kind "egg-hatch") (not (:duplicate result)) (= :hatched (get-in result [:egg :state])))
      (assoc base :type :egg-hatched :source ["egg-hatched" (get-in result [:egg :egg-id])]))))

(defn- raid-victory-events [writer built]
  ;; The canonical reward receipts are the authoritative eligibility set, not
  ;; the last-attacking player and not an arbitrary HTTP-provided list.
  (let [rid (get-in built [:result :raid :raid-id])]
    (when (and rid (get-in built [:result :venceu?]))
      (for [r (:tx built)
            :when (and (map? r) (= "raid-reward" (:operation-receipt/kind r))
                       (= "vitoria" (:outcome (read-edn (:operation-receipt/summary r)))))
            :let [[chat pid] (str/split (:operation-receipt/player-key r) #"\|" 2)
                  slot (:operation-receipt/save-id r)]
            :when (= chat (:chat-id writer))]
        {:receipt-id (:operation-receipt/id r)
         :event {:chat-id chat :player-id pid :save-id slot :type :raid-won
                 :source ["raid-won" rid pid slot] :values [rid]
                 :raid-won? true}}))))

(defn- thematic-action [event]
  (select-keys event [:type :types :values :family :species :raid-won? :source]))

(defn- apply-thematic-progress
  "Atualiza missoes-eventos-edn para ocorrências ativas do chat (dentro da janela)."
  [db save event instant]
  (when (and (events/thematic-events-enabled?) event)
    (let [agora (.toEpochMilli instant)
          occs (thematic/active-occurrences db (:chat-id event) agora)
          action (thematic-action event)
          join-instant (when (= :raid-won (:type event))
                         (let [[_ rid pid slot] (:source event)]
                           (some (fn [source]
                                   (let [e (d/pull db '[*] [:mission-event/key (pr-str source)])
                                         data (when (:mission-event/key e) (read-edn (:mission-event/data-edn e)))]
                                     (when (= slot (:save-id data)) (:instant data))))
                                 [["raid-join" rid pid slot] ["raid-join" rid pid]])))
          events0 (thematic-progress/read-state (:save/missoes-eventos-edn save))]
      (when (seq occs)
        {:active-ids (mapv :occurrence-id occs)
         :state
         (reduce
          (fn [edn occ]
           (if-not (event-missions/within-window? occ agora)
             edn
             (let [st0 (event-missions/occurrence-state edn (:occurrence-id occ))
                   join-ms (when join-instant (.toEpochMilli (Instant/parse join-instant)))
                   action (cond-> action
                            (and join-ms (<= (:inicio-ms occ) join-ms) (< join-ms (:fim-ms occ)))
                            (assoc :joined-in-occurrence? true))
                   st' (event-missions/apply-action st0 (:catalog-id occ) action)]
               (event-missions/upsert-occurrence-state edn (:occurrence-id occ) st'))))
          events0
          occs)}))))

(defn- attach-one
  [db built receipt event instant]
  (let [{:keys [chat-id player-id save-id]} event
            sk (id/save-key chat-id player-id save-id)
            pk (id/player-key chat-id player-id)
            save (d/pull db '[*] [:save/key sk])
            player (d/pull db '[*] [:player/key pk])
            key (pr-str (:source event))
            previous-key (when (#{:raid-joined :raid-won} (:type event))
                           (pr-str (vec (take 3 (:source event)))))
            previous (when previous-key (d/pull db '[*] [:mission-event/key previous-key]))
            previous-event (when (:mission-event/key previous) (read-edn (:mission-event/data-edn previous)))
            existing (d/pull db '[*] [:mission-event/key key])
            legacy-same? (and previous-event
                              (= (select-keys previous-event [:chat-id :player-id :save-id :type])
                                 (select-keys event [:chat-id :player-id :save-id :type])))
            ;; Passive entitlement belongs to the exact save already rewarded by
            ;; the canonical raid transaction, even if its owner switched saves.
            ;; Never use this exception for an actor-driven mission event.
            raid-reward? (and (= :raid-won (:type event))
                              (= "raid-reward" (:operation-receipt/kind receipt))
                              (= pk (:operation-receipt/player-key receipt))
                              (= save-id (:operation-receipt/save-id receipt)))]
        (when-not (:save/key save) (throw (err/error :save_not_found {:save-id save-id})))
        (when-not (or raid-reward? (= save-id (:player/active-save-id player)))
          (throw (err/error :stale_writer_fence {:player-id player-id :save-id save-id})))
        (if legacy-same? built
          (if (:mission-event/key existing)
          (let [old (read-edn (:mission-event/data-edn existing))]
            (when-not (= (select-keys event [:chat-id :player-id :save-id :type :source])
                         (select-keys old [:chat-id :player-id :save-id :type :source]))
              (throw (err/error :mission_event_identity_conflict {:source (:source event)})))
            ;; Mesma origem já processada: não reaplicamos progresso.
            ;; A TX canônica (ex.: refresh de raid-join) segue normalmente.
            built)
          (let [timezone (or (not-empty (System/getenv "MISSOES_TIMEZONE")) mundo/default-timezone)
                event (merge event (catalog/periods instant timezone)
                             {:instant (str instant) :timezone timezone
                              :operation-id (:operation-receipt/id receipt)})
                ;; A master calcula o nível após registrar a vitória do treinador.
                ;; Projeta somente os db/add canônicos no save, sem executar efeitos.
                save-after (reduce (fn [s item]
                                     (if (and (vector? item) (= :db/add (first item))
                                              (= [:save/key sk] (second item)))
                                       (assoc s (nth item 2) (nth item 3)) s))
                                   save (:tx built))
                updated (progress/apply-event
                         (read-edn (:save/missoes-diarias-edn save))
                         (read-edn (:save/missoes-semanais-edn save))
                         (queries/trainer-level save-after) (assoc event :instant instant))
                thematic-edn (apply-thematic-progress db save-after event instant)
                lookup [:save/key sk]
                ;; O CAS do ator já está na TX; vencedor PvP pode ser o outro save.
                revision-cas? (some #(and (vector? %) (= :db/cas (first %))
                                         (= lookup (second %)) (= :save/revision (nth % 2 nil)))
                                    (:tx built))
                tx (cond-> [{:mission-event/key key
                             :mission-event/save lookup
                             :mission-event/operation (or (:db/id receipt) (str "mission-source-" (:operation-receipt/id receipt)))
                             :mission-event/data-edn (pr-str event)}]
                     (not raid-reward?)
                     (into [[:db/cas [:player/key pk] :player/active-save-id save-id save-id]
                            [:db/cas [:player/key pk] :player/fence-generation
                             (:player/fence-generation player) (:player/fence-generation player)]])
                     (not revision-cas?)
                     (conj [:db/cas lookup :save/revision (:save/revision save) (inc (:save/revision save 0))])
                     (:daily updated)
                     (conj [:db/add lookup :save/missoes-diarias-edn (pr-str (:daily updated))])
                     (:weekly updated)
                     (conj [:db/add lookup :save/missoes-semanais-edn (pr-str (:weekly updated))])
                     thematic-edn
                     (conj [:db/add lookup :save/missoes-eventos-edn
                            (thematic-progress/write-state (:state thematic-edn)
                                                           (:active-ids thematic-edn))]))
                summary (assoc (read-edn (:operation-receipt/summary receipt)) :mission-event key)
                summary (cond-> summary (map? (:result summary)) (assoc-in [:result :mission-event] key))]
            (-> built
                (update :tx #(into (mapv (fn [item]
                                          (if (= item receipt)
                                            (assoc item :db/id (or (:db/id receipt) (str "mission-source-" (:operation-receipt/id receipt)))
                                                   :operation-receipt/summary (pr-str summary)) item)) %) tx))
                (update-in [:result :mission-event] #(or % key))))))))

(defn attach
  "Eventos, progresso e recibos na mesma transação da ação original."
  [db writer built instant]
  (let [receipt (some #(when (and (map? %) (:operation-receipt/id %)) %) (:tx built))
        regular (when receipt (source-event db writer built receipt))
        fanout (raid-victory-events writer built)
        base (if regular (attach-one db built receipt regular instant) built)]
    (reduce (fn [b {:keys [receipt-id event]}]
              (let [r (some #(when (and (map? %) (= receipt-id (:operation-receipt/id %))) %) (:tx b))]
                (attach-one db b r event instant)))
            base fanout)))
