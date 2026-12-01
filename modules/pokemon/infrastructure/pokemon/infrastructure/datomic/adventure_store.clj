(ns pokemon.infrastructure.datomic.adventure-store
  "TX builders Adventure Sync + Joy."
  (:require [clojure.set :as set]
            [clojure.string :as str]
            [pokemon.domain.capacity :as capacity]
            [pokemon.domain.collection :as coll]
            [pokemon.domain.egg-activity :as egg-activity]
            [pokemon.domain.eggs :as eggs]
            [pokemon.domain.errors :as err]
            [pokemon.domain.identities :as id]
            [pokemon.domain.joy :as joy]
            [pokemon.domain.ops :as ops]
            [pokemon.infrastructure.datomic.gym-store :as gym-store]))
(defn- egg->entity
  [account-key o]
  (cond-> {:egg/id (:egg-id o)
           :egg/account-key account-key
           :egg/category (name (:category o))
           :egg/state (name (:state o))
           :egg/species (:species o)
           :egg/points (long (:points o 0))
           :egg/points-goal (long (:points-goal o 0))
           :egg/time-ms (long (:time-ms o 0))
           :egg/time-goal-ms (long (:time-goal-ms o 0))
           :egg/revision (long (:revision o 0))}
    (:due-at o) (assoc :egg/due-at (long (:due-at o)))
    (:incubated-at o) (assoc :egg/incubated-at (long (:incubated-at o)))
    (:incubator-id o) (assoc :egg/incubator-id (:incubator-id o))
    (:save-id o) (assoc :egg/save-id (:save-id o))
    (some? (:fence-generation o))
    (assoc :egg/fence-generation (long (:fence-generation o)))
    (:hatch-id o) (assoc :egg/hatch-id (:hatch-id o))
    (:resultado o) (assoc :egg/resultado-edn (pr-str (:resultado o)))))

(defn egg-entity->map
  [e edn-read present?]
  (when (present? e)
    {:egg-id (:egg/id e)
     :category (keyword (:egg/category e))
     :state (keyword (:egg/state e))
     :species (:egg/species e)
     :points (long (:egg/points e 0))
     :points-goal (long (:egg/points-goal e 0))
     :time-ms (long (:egg/time-ms e 0))
     :time-goal-ms (long (:egg/time-goal-ms e 0))
     :due-at (:egg/due-at e)
     :incubated-at (:egg/incubated-at e)
     :incubator-id (:egg/incubator-id e)
     :save-id (:egg/save-id e)
     :fence-generation (:egg/fence-generation e)
     :hatch-id (:egg/hatch-id e)
     :resultado (edn-read (:egg/resultado-edn e))
     :revision (long (:egg/revision e 0))}))

(def account-pattern
  '[* (limit :adventure-account/receipts nil)])

(defn account-shell
  [e edn-read present?]
  (when (present? e)
    (let [shell (or (edn-read (:adventure-account/state-edn e))
                    (eggs/estado-inicial))
          persisted (set (:adventure-account/receipts e))]
      (assoc shell
             :receipts (into persisted (:receipts shell))
             :persisted-receipts persisted
             :account-key (:adventure-account/key e)
             :revision (long (:adventure-account/revision e 0))))))

(defn merge-estado
  "Combina shell (incubadoras/receipts) + ovos das entidades."
  [shell egg-maps]
  (assoc (or shell (eggs/estado-inicial))
         :eggs (vec egg-maps)))

(defn shell-edn
  "Serializa o shell Adventure (incubadoras/PI/pending). Sem ovos (entidades)."
  [estado]
  (pr-str (select-keys estado [:incubators
                               :pending-egg-grants
                               :pending-incubator-grants
                               :daily-mission-claims
                               :pi-daily])))

(defn receipt-txs
  [account-ref shell estado]
  (mapv (fn [receipt]
          [:db/add account-ref :adventure-account/receipts receipt])
        (set/difference (:receipts estado #{}) (:persisted-receipts shell #{}))))

(defn build-ensure-account-tx
  [chat-id player-id]
  (let [ak (id/adventure-account-key chat-id player-id)
        init (eggs/estado-inicial)]
    {:tx [{:adventure-account/key ak
           :adventure-account/chat-id chat-id
           :adventure-account/player-id player-id
           :adventure-account/revision 0
           :adventure-account/state-edn (shell-edn init)}]
     :result {:account-key ak}}))

(defn build-grant-tx
  [{:keys [writer-ctx request account-shell egg-maps]}]
  (let [chat-id (:chat-id writer-ctx)
        player-id (:player-id writer-ctx)
        ak (id/adventure-account-key chat-id player-id)
        agora (long (or (:agora request) (System/currentTimeMillis)))
        ovo (eggs/novo-ovo (:egg-id request) (:category request) agora (:species request))
        estado (eggs/conceder-ovo (merge-estado account-shell egg-maps) ovo)
        rev (long (:revision account-shell 0))
        operation-id (:operation-id request)
        phash (:payload-hash request)]
    {:tx (into [(egg->entity ak (assoc ovo :revision 0))
               [:db/add [:adventure-account/key ak]
                :adventure-account/state-edn (shell-edn estado)]
               [:db/cas [:adventure-account/key ak]
                :adventure-account/revision rev (inc rev)]
               {:operation-receipt/id operation-id
                :operation-receipt/kind "egg-grant"
                :operation-receipt/channel "gameplay"
                :operation-receipt/payload-hash phash
                :operation-receipt/player-key (id/player-key chat-id player-id)
                :operation-receipt/save-id (:save-id writer-ctx)
                :operation-receipt/summary (pr-str {:egg-id (:egg-id ovo)})}]
               (receipt-txs [:adventure-account/key ak] account-shell estado))
     :result {:operation-id operation-id :duplicate false :egg ovo}}))

(defn build-incubate-tx
  [{:keys [writer-ctx request account-shell egg-maps]}]
  (let [chat-id (:chat-id writer-ctx)
        player-id (:player-id writer-ctx)
        ak (id/adventure-account-key chat-id player-id)
        agora (long (or (:agora request) (System/currentTimeMillis)))
        estado0 (merge-estado account-shell egg-maps)
        estado (eggs/incubar estado0
                             (:egg-id request)
                             (or (:incubator-id request) "permanente")
                             agora
                             (:save-id writer-ctx)
                             (:fence-generation writer-ctx))
        ovo (some #(when (= (:egg-id request) (:egg-id %)) %) (:eggs estado))
        prev (some #(when (= (:egg-id request) (:egg-id %)) %) egg-maps)
        expected-rev (long (:revision prev 0))
        rev (long (:revision account-shell 0))
        operation-id (:operation-id request)
        phash (:payload-hash request)]
    {:tx (into [(egg->entity ak (assoc ovo :revision (inc expected-rev)))
               [:db/cas [:egg/id (:egg-id ovo)] :egg/revision expected-rev (inc expected-rev)]
               [:db/add [:adventure-account/key ak]
                :adventure-account/state-edn (shell-edn estado)]
               [:db/cas [:adventure-account/key ak]
                :adventure-account/revision rev (inc rev)]
               {:operation-receipt/id operation-id
                :operation-receipt/kind "egg-incubate"
                :operation-receipt/channel "gameplay"
                :operation-receipt/payload-hash phash
                :operation-receipt/player-key (id/player-key chat-id player-id)
                :operation-receipt/save-id (:save-id writer-ctx)
                :operation-receipt/summary
                (pr-str {:egg-id (:egg-id ovo) :due-at (:due-at ovo)
                         :save-id (:save-id ovo)})}]
               (receipt-txs [:adventure-account/key ak] account-shell estado))
     :result {:operation-id operation-id :duplicate false :egg ovo}}))
(defn- json-escape
  [s]
  (-> (str s)
      (str/replace "\\" "\\\\")
      (str/replace "\"" "\\\"")))

(defn build-hatch-tx
  "Avança tempo se preciso, fixa resultado uma vez, entrega na coleção do save
  carimbado. Coleção cheia: persiste :delivery-pending sem consumir o ovo e
  sem recibo egg-hatch (retry entrega o mesmo resultado).
  Ovo já :hatched → duplicate idempotente antes das validações de pending."
  [{:keys [db writer-ctx request account-shell egg-maps save colecao
           pokemon-entity-map]}]
  (let [chat-id (:chat-id writer-ctx)
        player-id (:player-id writer-ctx)
        ak (id/adventure-account-key chat-id player-id)
        agora (long (or (:agora request) (System/currentTimeMillis)))
        estado0 (eggs/avancar-tempo (merge-estado account-shell egg-maps) agora)
        ovo0 (some #(when (= (:egg-id request) (:egg-id %)) %) (:eggs estado0))
        _ (when-not ovo0 (throw (err/error :egg_not_found {:egg-id (:egg-id request)})))
        prev (some #(when (= (:egg-id request) (:egg-id %)) %) egg-maps)
        operation-id (:operation-id request)
        phash (:payload-hash request)
        ;; Idempotência manual↔auto: reconhecer :hatched antes de assert-hatch-save!
        ;; (evita egg_not_ready e outbox preso). Conta já é do player autenticado.
        already-hatched? (= :hatched (:state ovo0))]
    (if already-hatched?
      {:tx []
       :result {:operation-id operation-id :duplicate true
                :egg ovo0
                :pokemon-id (get-in ovo0 [:resultado :pokemon-id])
                :registro (get-in ovo0 [:resultado :registro])}}
      (do
        (eggs/assert-hatch-save! ovo0 writer-ctx)
        (let [hatch-id (or (:hatch-id request)
                           (:hatch-id ovo0)
                           (str "hatch-" (:egg-id ovo0)))
              pokemon-id (or (get-in ovo0 [:resultado :pokemon-id])
                             (coll/new-id-pokemon))
              ovo1 (eggs/fixar-resultado ovo0 hatch-id pokemon-id)
              save-m {:expansoes-pokemon-50 (long (:save/expansoes-pokemon-50 save 0))
                      :capacidade-pokemon-legada (long (:save/capacidade-pokemon-legada save 0))
                      :trainer-level (long (:save/trainer-level save 1))
                      :vitorias-treinador (long (:save/vitorias-treinador save 0))
                      :pe-ginasios (long (:save/pe-ginasios save 0))
                      :pe-raids (long (:save/pe-raids save 0))
                      :xp-insignias (long (:save/xp-insignias save 0))
                      :xp-missoes (long (:save/xp-missoes save 0))}
              cabe? (capacity/cabe-pokemon? (count colecao) save-m)
              expected-rev (long (:revision prev 0))
              rev (long (:revision account-shell 0))
              sk (id/save-key chat-id player-id (:save-id writer-ctx))
              save-rev (long (:save/revision save 0))
              reg (get-in ovo1 [:resultado :registro])]
          (cond
            (not cabe?)
            ;; Fixa resultado + delivery-pending; ovo e incubadora permanecem.
            (let [estado-pend (assoc estado0 :eggs
                                     (mapv #(if (= (:egg-id %) (:egg-id ovo0)) ovo1 %)
                                           (:eggs estado0)))]
              {:tx (into [(egg->entity ak (assoc ovo1 :revision (inc expected-rev)))
                          [:db/cas [:egg/id (:egg-id ovo0)] :egg/revision expected-rev (inc expected-rev)]
                          [:db/add [:adventure-account/key ak]
                           :adventure-account/state-edn (shell-edn estado-pend)]
                          [:db/cas [:adventure-account/key ak]
                           :adventure-account/revision rev (inc rev)]]
                         (receipt-txs [:adventure-account/key ak] account-shell estado-pend))
               :result {:operation-id operation-id
                        :duplicate false
                        :pending true
                        :collection-full true
                        :egg ovo1
                        :pokemon-id pokemon-id
                        :registro reg}})

            :else
            (let [estado1 (eggs/concluir-hatch
                           (assoc estado0 :eggs
                                  (mapv #(if (= (:egg-id %) (:egg-id ovo0)) ovo1 %)
                                        (:eggs estado0)))
                           (:egg-id ovo0) agora)
                  drained (egg-activity/materialize-pending estado1 agora)
                  estado2 (:estado drained)
                  delivered (:delivered drained)
                  ovo-final (some #(when (= (:egg-id ovo0) (:egg-id %)) %) (:eggs estado2))
                  delivered-tx (mapv #(egg->entity ak (assoc % :revision 0)) delivered)]
              {:tx (into
                    [(egg->entity ak (assoc ovo-final :revision (inc expected-rev)))
                     [:db/cas [:egg/id (:egg-id ovo0)] :egg/revision expected-rev (inc expected-rev)]
                     [:db/add [:adventure-account/key ak]
                      :adventure-account/state-edn (shell-edn estado2)]
                     [:db/cas [:adventure-account/key ak]
                      :adventure-account/revision rev (inc rev)]
                     (pokemon-entity-map sk reg (count colecao))
                     [:db/cas [:save/key sk] :save/revision save-rev (inc save-rev)]
                     {:operation-receipt/id operation-id
                      :operation-receipt/kind "egg-hatch"
                      :operation-receipt/channel "gameplay"
                      :operation-receipt/payload-hash phash
                      :operation-receipt/player-key (id/player-key chat-id player-id)
                      :operation-receipt/save-id (:save-id writer-ctx)
                      :operation-receipt/summary
                      (pr-str {:hatch-id hatch-id
                               :pokemon-id pokemon-id
                               :pending-delivered (mapv :egg-id delivered)})}]
                    (into delivered-tx
                          (receipt-txs [:adventure-account/key ak] account-shell estado2)))
               :result {:operation-id operation-id
                        :duplicate false
                        :egg ovo-final
                        :pokemon-id pokemon-id
                        :registro reg
                        :pending-delivered delivered}})))))))


(defn- auto-hatch-outbox-entity
  "Outbox idempotente por eggId. Carimba saveId do ovo — nunca o save ativo
  do momento do PI (A→B não pode redirecionar a entrega)."
  [chat-id player-id egg agora]
  (let [egg-id (str (:egg-id egg))
        hatch-id (str (or (:hatch-id egg) (str "hatch:" egg-id)))
        save-id (str (or (:save-id egg) ""))
        oid (str "egg-auto-hatch:" egg-id)
        texto (str "{\"v\":1"
                   ",\"playerId\":\"" (json-escape player-id) "\""
                   ",\"eggId\":\"" (json-escape egg-id) "\""
                   ",\"hatchId\":\"" (json-escape hatch-id) "\""
                   ",\"saveId\":\"" (json-escape save-id) "\"}")]
    {:pokemon-outbox/id oid
     :pokemon-outbox/chat-id chat-id
     :pokemon-outbox/kind "egg-auto-hatch"
     :pokemon-outbox/texto texto
     :pokemon-outbox/created-at (long agora)}))

(defn build-activity-enrich-tx
  "Aplica PI/ovo da atividade sobre a conta Adventure na mesma TX canônica.
  Garante conta se ausente. Drena pending se houver vaga. Sem fence (caller)."
  [{:keys [writer-ctx account-shell egg-maps activity-opts ensure-tx?]}]
  (let [chat-id (:chat-id writer-ctx)
        player-id (:player-id writer-ctx)
        ak (id/adventure-account-key chat-id player-id)
        shell0 (or account-shell (eggs/estado-inicial))
        rev (long (:revision shell0 0))
        agora (long (or (:agora activity-opts) (System/currentTimeMillis)))
        estado0 (merge-estado shell0 egg-maps)
        applied (egg-activity/apply-activity estado0 activity-opts)
        drained (egg-activity/materialize-pending (:estado applied) agora)
        drained-inc (egg-activity/materialize-pending-incubators (:estado drained))
        estado (cond-> (:estado drained-inc)
                 (:first-daily-marker activity-opts)
                 (update :receipts conj (:first-daily-marker activity-opts)))
        egg (:egg-grant applied)
        delivered (:delivered drained)
        delivered-inc (:delivered drained-inc)
        auto-hatch-eggs (when (egg-activity/auto-hatch-enabled?)
                          (egg-activity/newly-ready-eggs estado0 estado))
        auto-hatch-tx (mapv #(auto-hatch-outbox-entity chat-id player-id % agora)
                            (or auto-hatch-eggs []))
        prev-eggs (into {} (map (juxt :egg-id identity)) egg-maps)
        progress-tx (mapcat (fn [updated]
                              (let [egg-id (:egg-id updated)
                                    prev (get prev-eggs egg-id)]
                                (when (and prev (not= updated prev))
                                  (let [revision (long (:revision prev 0))
                                        next-revision (inc revision)]
                                    [(egg->entity ak (assoc updated :revision next-revision))
                                     [:db/cas [:egg/id egg-id] :egg/revision revision next-revision]]))))
                            (:eggs estado))
        egg-tx (into (mapv #(egg->entity ak (assoc % :revision 0))
                           (cond-> delivered egg (conj egg)))
                     progress-tx)
        account-ref (if ensure-tx? (str "new-adventure-account:" ak) [:adventure-account/key ak])
        account-tx (if ensure-tx?
                     [{:db/id account-ref
                       :adventure-account/key ak
                       :adventure-account/chat-id chat-id
                       :adventure-account/player-id player-id
                       :adventure-account/revision 1
                       :adventure-account/state-edn (shell-edn estado)}]
                     [[:db/add [:adventure-account/key ak]
                       :adventure-account/state-edn (shell-edn estado)]
                      [:db/cas [:adventure-account/key ak]
                       :adventure-account/revision rev (inc rev)]])]
    {:tx (into (into (into egg-tx account-tx) auto-hatch-tx)
               (receipt-txs account-ref shell0 estado))
     :result {:adventure-activity (assoc (:summary applied)
                                         :pending-delivered
                                         (mapv :egg-id delivered)
                                         :pending-incubators-delivered
                                         (mapv :event-id delivered-inc)
                                         :auto-hatch-queued
                                         (mapv :egg-id (or auto-hatch-eggs [])))
              :egg egg
              :deferred-egg (:deferred-egg applied)
              :pending-delivered delivered
              :pending-incubators-delivered delivered-inc
              :auto-hatch-queued (mapv :egg-id (or auto-hatch-eggs []))
              :pi-granted (:pi-granted applied)}}))

(defn build-joy-send-tx
  [{:keys [db writer-ctx request save colecao enfermaria pokemon-entity-map]}]
  (let [chat-id (:chat-id writer-ctx)
        player-id (:player-id writer-ctx)
        save-id (:save-id writer-ctx)
        sk (id/save-key chat-id player-id save-id)
        agora (long (or (:agora request) (System/currentTimeMillis)))
        idx (long (:idx request))
        out (joy/enviar colecao enfermaria idx agora)
        removed (:registro out)
        rem-id (:id-pokemon removed)
        _ (when db
            (gym-store/assert-nao-defensor!
             db (id/player-key chat-id player-id) rem-id))
        remaining (:colecao out)
        ativo (:save/ativo-index save 0)
        novo-ativo (if (= idx ativo) 0 (if (< idx ativo) (dec ativo) ativo))
        reindex (map-indexed
                 (fn [i poke]
                   [:db/add [:pokemon/id-pokemon (:id-pokemon poke)]
                    :pokemon/collection-index (long i)])
                 remaining)
        bed (:entrada out)
        bed-key (id/enfermaria-bed-key sk (:bed-id bed))
        bed-entity (joy/bed-write-attrs bed-key sk bed)
        rev (long (:save/revision save 0))
        operation-id (:operation-id request)
        phash (:payload-hash request)]
    {:tx (concat
          [[:db/retractEntity [:pokemon/id-pokemon rem-id]]]
          reindex
          [bed-entity
           [:db/add [:save/key sk] :save/ativo-index novo-ativo]
           [:db/cas [:save/key sk] :save/revision rev (inc rev)]
           {:operation-receipt/id operation-id
            :operation-receipt/kind "joy-send"
            :operation-receipt/channel "gameplay"
            :operation-receipt/payload-hash phash
            :operation-receipt/player-key (id/player-key chat-id player-id)
            :operation-receipt/save-id save-id
            :operation-receipt/summary
            (pr-str {:bed-id (:bed-id bed) :pronto-em (:pronto-em bed)})}])
     :result {:operation-id operation-id
              :duplicate false
              :entrada bed
              :pronto-em (:pronto-em bed)}}))

(defn build-joy-collect-tx
  [{:keys [writer-ctx request save colecao enfermaria pokemon-entity-map]}]
  (let [chat-id (:chat-id writer-ctx)
        player-id (:player-id writer-ctx)
        save-id (:save-id writer-ctx)
        sk (id/save-key chat-id player-id save-id)
        agora (long (or (:agora request) (System/currentTimeMillis)))
        part (joy/curados enfermaria agora)
        start (count colecao)
        add-tx (map-indexed
                (fn [i reg]
                  (pokemon-entity-map sk
                                      (assoc reg :id-pokemon
                                             (or (:id-pokemon reg)
                                                 (coll/new-id-pokemon)))
                                      (+ start i)))
                (:registros part))
        retract-tx (map (fn [e]
                          [:db/retractEntity
                           [:enfermaria-bed/key
                            (id/enfermaria-bed-key sk (:bed-id e))]])
                        (:prontos part))
        rev (long (:save/revision save 0))
        operation-id (:operation-id request)
        phash (:payload-hash request)]
    (when (empty? (:prontos part))
      (throw (err/error :joy_nothing_ready {:agora agora})))
    {:tx (concat add-tx retract-tx
                 [[:db/cas [:save/key sk] :save/revision rev (inc rev)]
                  {:operation-receipt/id operation-id
                   :operation-receipt/kind "joy-collect"
                   :operation-receipt/channel "gameplay"
                   :operation-receipt/payload-hash phash
                   :operation-receipt/player-key (id/player-key chat-id player-id)
                   :operation-receipt/save-id save-id
                   :operation-receipt/summary
                   (pr-str {:n (count (:prontos part))})}])
     :result {:operation-id operation-id
              :duplicate false
              :curados (:registros part)
              :n (count (:prontos part))}}))
