(ns pokemon.infrastructure.datomic.gym-store
  "Montagem de TX de ginásio (fora do store monolítico)."
  (:require [clojure.edn :as edn]
            [datomic.client.api :as d]
            [pokemon.domain.battle :as battle]
            [pokemon.domain.collection :as coll]
            [pokemon.domain.errors :as err]
            [pokemon.domain.gym :as gym]
            [pokemon.domain.identities :as id]
            [pokemon.domain.xp :as xp]
            [pokemon.infrastructure.datomic.economy-store :as economy-store]))

(declare territorial-followup-tx return-team-tx)

(defn occupied-gym-ids
  "Ocupações atuais do treinador no grupo, independentemente do slot ativo.
  Histórico, insígnias e slots NPC sem player-key não são territórios."
  [db player-key]
  (mapv first
        (d/q '[:find ?gym :in $ ?pk
               :where [?o :gym-occupation/player-key ?pk]
                      [?o :gym-occupation/gym-id ?gym]]
             db player-key)))

(defn defense-count-cas
  "O contador denormalizado é somente um cache/guard de concorrência.
   O valor novo vem das ocupações no mesmo snapshot + a transição de TX."
  [db player-key count-after]
  (let [player (d/pull db [:player/gym-defense-count] [:player/key player-key])]
    [:db/cas [:player/key player-key] :player/gym-defense-count
     (:player/gym-defense-count player)
     (long count-after)]))

(defn statistics-key [chat-id gym-id]
  (str chat-id "|" gym-id))

(defn statistics->map [e edn-read present?]
  (when (and (present? e) (:gym-statistics/key e))
    {:key (:gym-statistics/key e)
     :chat-id (:gym-statistics/chat-id e)
     :gym-id (:gym-statistics/gym-id e)
     :leaders (or (edn-read (:gym-statistics/leader-stats-edn e)) {})
     :history (or (edn-read (:gym-statistics/history-edn e)) [])
     :revision (long (:gym-statistics/revision e 0))}))

(defn build-statistics-tx
  "Registra um desafio dentro da mesma transação de resolução."
  [{:keys [statistics-entity chat-id gym-id agora venceu? ocupacao challenger-id challenger-name evento]}]
  (let [key (statistics-key chat-id gym-id)
        stats (statistics->map statistics-entity edn/read-string some?)
        leaders (or (:leaders stats) {})
        history (or (:history stats) [])
        old-pid (some-> ocupacao :pid str)
        old-name (some-> ocupacao :nome)
        challenger-id (str challenger-id)
        leaders (cond
                  (= evento :abandono)
                  (let [old (or (get leaders old-pid) {})
                        permanencia (max 0 (- (long agora) (long (:desde ocupacao agora))))]
                    (assoc leaders (or old-pid "npc")
                           (merge old {:nome (or (:nome old) old-name old-pid)
                                       :defesas (long (:defesas old 0))
                                       :tempo-ms (+ (long (:tempo-ms old 0)) permanencia)})))
                  (and (not venceu?) old-pid)
                  (let [old (or (get leaders old-pid) {})]
                    (assoc leaders old-pid
                           (merge old {:nome (or (:nome old) old-name old-pid)
                                       :defesas (inc (long (:defesas old 0)))
                                       :tempo-ms (long (:tempo-ms old 0))})))
                  (and venceu? old-pid)
                  (let [old (or (get leaders old-pid) {})
                        permanencia (max 0 (- (long agora) (long (:desde ocupacao agora))))]
                    (assoc leaders old-pid
                           (merge old {:nome (or (:nome old) old-name old-pid)
                                       :defesas (long (:defesas old 0))
                                       :tempo-ms (+ (long (:tempo-ms old 0)) permanencia)})))
                  :else leaders)
        event {:quando (long agora) :desafiante challenger-id
               :nome (or challenger-name challenger-id)
               :lider (or old-name old-pid "Líder NPC") :venceu (boolean venceu?)
               :evento (when evento (name evento))}
        next-history (->> (conj (vec history) event) (take-last 50) vec)
        next-rev (inc (long (:revision stats 0)))
        entity {:gym-statistics/key key :gym-statistics/chat-id chat-id
                :gym-statistics/gym-id gym-id
                :gym-statistics/leader-stats-edn (pr-str leaders)
                :gym-statistics/history-edn (pr-str next-history)
                :gym-statistics/revision next-rev}]
    {:tx (if stats
           [[:db/cas [:gym-statistics/key key] :gym-statistics/revision
             (long (:revision stats 0)) next-rev]
            [:db/add [:gym-statistics/key key] :gym-statistics/leader-stats-edn
             (pr-str leaders)]
            [:db/add [:gym-statistics/key key] :gym-statistics/history-edn
             (pr-str next-history)]]
           [entity])
     :statistics {:leaders leaders :history next-history :revision next-rev}}))

(defn occupation->map
  "Nil se slot vazio (stub rev 0 sem player-key)."
  [e edn-read present?]
  (when (and (present? e) (:gym-occupation/player-key e))
    {:key (:gym-occupation/key e)
     :chat-id (:gym-occupation/chat-id e)
     :gym-id (:gym-occupation/gym-id e)
     :player-key (:gym-occupation/player-key e)
     :pid (when-let [pk (:gym-occupation/player-key e)]
            (:player-id (id/parse-player-key pk)))
     :save-id (:gym-occupation/save-id e)
     :nome (:gym-occupation/nome e)
     :desde (:gym-occupation/desde e)
     :motivacao (or (edn-read (:gym-occupation/motivacao-edn e)) [100 100 100])
     :motivacao-em (:gym-occupation/motivacao-em e)
     :time (or (edn-read (:gym-occupation/team-edn e)) [])
     :politica (:gym-occupation/politica e)
     :protecao-ate (:gym-occupation/protecao-ate e)
     :custodia (:gym-occupation/custodia e)
     :revision (long (:gym-occupation/revision e 0))}))

(defn snapshot?
  "Ocupação nova: o original continua na coleção. Ausência = retirada legada."
  [ocupacao]
  (= "snapshot" (some-> (:custodia ocupacao) str)))

(defn- registro-retorno
  [reg xp-ant]
  (let [base {:id-pokemon (or (:id-pokemon reg) (get reg "id-pokemon") (coll/new-id-pokemon))
              :nome (or (:nome reg) (get reg "nome"))
              :species (or (:species reg) (:nome reg) (get reg "nome"))
              :shiny (boolean (or (:shiny reg) (get reg "shiny")))
              :hp (long (or (:hp reg) (get reg "hp") 0))
              :hp-atual 0
              :ataque (long (or (:ataque reg) (get reg "ataque") 0))
              :defesa (long (or (:defesa reg) (get reg "defesa") 0))
              :atq-esp (long (or (:atq-esp reg) (get reg "atq-esp") 0))
              :def-esp (long (or (:def-esp reg) (get reg "def-esp") 0))
              :veloc (long (or (:veloc reg) (get reg "veloc") 0))
              :nivel (long (or (:nivel reg) (get reg "nivel") 1))
              :xp-desde-nivel (long (or (:xp-desde-nivel reg) (get reg "xp-desde-nivel") 0))
              :amizade (long (or (:amizade reg) (get reg "amizade") 70))
              :tipos (vec (or (:tipos reg) (get reg "tipos") []))
              :golpes (or (:golpes reg) (get reg "golpes") [])
              :habilidade (or (:habilidade reg) (get reg "habilidade"))
              :raridade (or (:raridade reg) (get reg "raridade") "comum")}]
    (if (pos? xp-ant)
      (:registro (xp/aplicar-xp-atividade
                  (assoc base :amizade (min 255 (+ (:amizade base) 10)))
                  xp-ant
                  {:atividade :ginasio}))
      base)))

(defn- participacao-lookup
  "Resolve nocautes para um índice; nil se não participou."
  [parts idx]
  (when (contains? parts (long idx))
    (long (get parts (long idx) 0))))

(defn- pokemon-reward-row
  [idx poke kos applied]
  {:idx (long idx)
   :id-pokemon (:id-pokemon poke)
   :nome (or (:nome poke) (:species poke))
   :nocautes (long (or kos 0))
   :atividade (long (or (:atividade applied) 0))
   :xp-oficial (long (or (:xp-oficial-aplicado applied) 0))
   :subidas (long (or (:subidas applied) 0))
   :nivel-final (long (or (:nivel-final applied)
                          (:nivel (:registro applied))
                          (:nivel poke)
                          1))})

(defn build-resolve-gym-tx
  "Retorna {:tx :result} para resolve-gym-challenge!.
  slot-revision: revisão atual do stub/ocupação (0 se vazio).
  omit-receipt?: quando true (fim de batalha 3×3), o recibo já veio do turno.

  Recompensas imediatas (PE + XP dos participantes) são aplicadas nesta TX,
  independentemente de conquista/defesa. Bônus de conquista/defesa são PE
  adicionais na mesma transação atômica (idempotente via operation-id)."
  [{:keys [db save writer-ctx request ocupacao colecao slot-revision
           query-collection save-entity player-entity
           pokemon-entity-map apply-pokemon-xp-tx inventory-adjust-tx
           omit-receipt? omit-revision-cas? statistics-entity]}]
  (let [chat-id (:chat-id writer-ctx)
        player-id (:player-id writer-ctx)
        save-id (:save-id writer-ctx)
        gym-id (:gym-id request)
        g (or (gym/obter-ginasio gym-id)
              (throw (err/error :unknown_gym {:gym-id gym-id})))
        pk (id/player-key chat-id player-id)
        sk (id/save-key chat-id player-id save-id)
        gk (id/gym-occupation-key chat-id gym-id)
        actual-rev (long (or slot-revision (:revision ocupacao 0)))
        insignias (or (:ginasios request) {})
        modo (gym/modo-desafio (:modo request))
        _ (when-not (gym/desbloqueado? insignias gym-id)
            (throw (err/error :gym_locked {:gym-id gym-id})))
        venceu? (boolean (:venceu? request))
        dia (or (:dia request) "1970-01-01")
        agora (long (or (:agora request) (System/currentTimeMillis)))
        premio (when (and venceu? (not= modo :territorio))
                 (gym/registrar-insignia insignias gym-id dia))
        conquista-forcada? (and (= modo :territorio)
                                venceu?
                                (gym/conquista-territorial? ocupacao pk))
        vit-rew (when premio (gym/recompensa-vitoria premio (:pedra-roll request)))
        participacao-raw (or (:participacao request) {})
        colecao-size (count colecao)
        ;; Valida índices/nocautes antes de qualquer crédito (falha explícita).
        plano (gym/plano-recompensa-batalha
               {:venceu? venceu?
                :participacao participacao-raw
                :premio premio
                :ocupacao ocupacao
                :desafiante-player-key pk
                :collection-size colecao-size
                :conquista-forcada? conquista-forcada?})
        parts (:participacao plano)
        pe-delta (long (:pe-desafiante plano 0))
        coins-delta (long (:moedas vit-rew 0))
        nivel-adv (long (:nivel g))
        xp-opts {:unidade :atividade :atividade :ginasio :nivel-adversario nivel-adv}
        rev (long (:save/revision save 0))
        pe (long (:save/pe-ginasios save 0))
        vitorias (long (:save/vitorias-treinador save 0))
        operation-id (:operation-id request)
        phash (:payload-hash request)
        coin-part (when (pos? coins-delta)
                    (economy-store/apply-delta-tx
                     {:sk sk :save save :delta coins-delta
                      :operation-id operation-id :source "gym" :role "primary"}))
        occupy-indices (when (and venceu?
                                   (not= modo :insignia)
                                   (seq (:indices request)))
                         (set (map long (:indices request))))
        expected-rev (when occupy-indices
                       (long (or (:expected-revision request) 0)))
        _ (when (and occupy-indices (not= expected-rev actual-rev))
            (throw (err/error :gym_cas_conflict
                              {:expected expected-rev :actual actual-rev})))
        _ (when (and occupy-indices ocupacao
                     (nil? (:expected-revision request))
                     (not= (:player-key ocupacao) pk))
            (throw (err/error :gym_cas_conflict
                              {:expected nil :actual (:pid ocupacao)})))
        ;; XP imediato só para índices com participação canônica registrada.
        ;; Reserva que nunca entrou NÃO recebe XP (nem na ocupação).
        xp-grant-parts
        (keep
         (fn [[idx nocautes]]
           (let [i (long idx)
                 poke (nth colecao i)
                 atividade (gym/atividade-participante venceu? nocautes)]
             (when (and poke (not (contains? occupy-indices i)) (pos? atividade))
               (let [part (apply-pokemon-xp-tx poke atividade xp-opts)
                     applied (xp/aplicar-xp-atividade poke atividade
                                                      (dissoc xp-opts :unidade))]
                 {:tx (:tx part)
                  :reward (pokemon-reward-row i poke nocautes
                                              (assoc applied :atividade atividade))}))))
         parts)
        xp-txs (mapcat :tx xp-grant-parts)
        pokemon-rewards-coll (mapv :reward xp-grant-parts)
        insignias' (if premio (assoc insignias gym-id dia) insignias)
        ;; Defesa: +PE ao líder com CAS de :save/revision (e pe) — evita lost
        ;; update sob concorrência; retry de transact-with-writer! relê o save.
        defense-pe-tx
        (when (and (:defendeu? plano) ocupacao (pos? (long (:pe-defensor plano 0))))
          (let [prev (id/parse-player-key (:player-key ocupacao))
                prev-sk (id/save-key (:chat-id prev) (:player-id prev)
                                     (:save-id ocupacao))
                prev-save (save-entity db (:chat-id prev) (:player-id prev)
                                       (:save-id ocupacao))
                prev-rev (long (:save/revision prev-save 0))
                prev-pe (long (:save/pe-ginasios prev-save 0))
                delta (long (:pe-defensor plano))]
            (when (:save/key prev-save)
              [[:db/cas [:save/key prev-sk] :save/revision prev-rev (inc prev-rev)]
               [:db/cas [:save/key prev-sk] :save/pe-ginasios prev-pe (+ prev-pe delta)]])))
        base-tx (cond-> (cond-> []
                          (not omit-revision-cas?)
                          (conj [:db/cas [:save/key sk] :save/revision rev (inc rev)])
                          (pos? pe-delta)
                          (conj [:db/add [:save/key sk] :save/pe-ginasios (+ pe pe-delta)]))
                  (seq defense-pe-tx)
                  (into defense-pe-tx)
                  (not omit-receipt?)
                  (conj {:operation-receipt/id operation-id
                         :operation-receipt/kind "gym-resolve"
                         :operation-receipt/channel "gameplay"
                         :operation-receipt/payload-hash phash
                         :operation-receipt/player-key pk
                         :operation-receipt/save-id save-id
                         :operation-receipt/summary
                         (pr-str {:gym-id gym-id :venceu? venceu? :premio premio
                                  :pe-batalha (:pe-batalha plano)
                                  :pe-nocautes (:pe-nocautes plano)
                                  :pe-conquista (:pe-conquista plano)
                                  :pe-defesa (:pe-defesa plano)})})
                  premio (conj [:db/add [:save/key sk] :save/ginasios-edn (pr-str insignias')])
                  (seq (:tx coin-part))
                  (into (:tx coin-part))
                  (:vitoria-treinador? vit-rew)
                  (conj [:db/add [:save/key sk] :save/vitorias-treinador (inc vitorias)])
                  (and (:pedra? vit-rew) (:item g))
                  (into (inventory-adjust-tx db sk (:item g) 1))
                  (and premio
                       (= 8 (count insignias'))
                       (< (count insignias) 8))
                  (into (inventory-adjust-tx db sk gym/recompensa-liga-completa 1)))
        wear-tx (when (and (not venceu?) ocupacao (not occupy-indices))
                  (let [worn (gym/desgastar-motivacao ocupacao agora)]
                    [[:db/add [:gym-occupation/key gk]
                      :gym-occupation/motivacao-edn (pr-str (:motivacao worn))]
                     [:db/add [:gym-occupation/key gk]
                      :gym-occupation/motivacao-em agora]
                     [:db/cas [:gym-occupation/key gk]
                      :gym-occupation/revision actual-rev (inc actual-rev)]]))
        occupy-tx
        (when occupy-indices
          (let [indices (mapv long (:indices request))
                occupy-built
                (mapv (fn [i]
                        (let [poke (nth colecao i)
                              nk (participacao-lookup parts i)]
                          (if (some? nk)
                            (let [atividade (gym/atividade-participante venceu? nk)
                                  applied (if (pos? atividade)
                                            (xp/aplicar-xp-atividade poke atividade
                                                                     (dissoc xp-opts :unidade))
                                            {:registro poke :xp-oficial-aplicado 0
                                             :subidas 0 :nivel-final (:nivel poke 1)})]
                              {:registro (:registro applied)
                               :reward (pokemon-reward-row i poke nk
                                                           (assoc applied :atividade atividade))})
                            {:registro poke :reward nil})))
                      indices)
                registros (mapv :registro occupy-built)
                occupy-reward-rows (vec (keep :reward occupy-built))
                _ (gym/validar-time-ocupacao! indices registros)
                _ (when (= modo :territorio)
                    (when (gym/protegido? ocupacao agora)
                      (throw (err/error :gym_protected
                                        {:gym-id gym-id
                                         :restante-ms (gym/protecao-restante-ms ocupacao agora)})))
                    (gym/assert-limite-territorial!
                     (remove #(= gym-id %) (occupied-gym-ids db pk)))
                    (gym/validar-especializacao! g registros))
                _ (when (and ocupacao
                             (= (:player-key ocupacao) pk)
                             (= (:save-id ocupacao) save-id))
                    (throw (err/error :cannot_challenge_own_gym
                                      {:save-id save-id :player-id player-id})))
                xp-ant (if ocupacao (gym/xp-permanencia ocupacao agora) 0)
                ;; Permanência: bruta → teto diário → flag (default off).
                permanence-plan
                (when ocupacao
                  (let [prev (id/parse-player-key (:player-key ocupacao))
                        prev-save (save-entity db (:chat-id prev) (:player-id prev)
                                               (:save-id ocupacao))
                        day (gym/day-key agora)
                        daily (or (some-> (:save/gym-permanence-daily-edn prev-save)
                                          edn/read-string)
                                  {})
                        already (long (get daily day 0))]
                    (assoc (gym/plano-recompensa-permanencia
                            {:duration-ms (gym/duracao-ms ocupacao agora)
                             :politica (:politica ocupacao)
                             :already-today already
                             :economy-enabled? (gym/permanence-rewards-enabled?)})
                           :day day
                           :daily daily
                           :already already
                           :prev-save prev-save
                           :prev-parsed prev
                           :reward-op (gym/occupation-reward-id
                                       gk (or (:desde ocupacao) agora)))))
                moedas-ant (long (:payable permanence-plan 0))
                nova (gym/nova-ocupacao
                      {:player-id player-id :save-id save-id
                       :nome (or (:nome request) player-id)
                       :time registros :agora agora
                       :politica (when (= modo :territorio) "v2")
                       :protecao? (= modo :territorio)})
                ;; Snapshot: o original fica na coleção. Só a retirada legada devolve.
                return-tx
                (when (and ocupacao (not (snapshot? ocupacao)))
                  (return-team-tx db ocupacao xp-ant query-collection pokemon-entity-map))
                prev-coins-tx
                (when (and permanence-plan (pos? moedas-ant))
                  (let [prev (:prev-parsed permanence-plan)
                        prev-sk (id/save-key (:chat-id prev) (:player-id prev)
                                             (:save-id ocupacao))
                        prev-save (:prev-save permanence-plan)
                        day (:day permanence-plan)
                        daily' (assoc (:daily permanence-plan) day
                                      (+ (:already permanence-plan) moedas-ant))
                        old-daily (:save/gym-permanence-daily-edn prev-save)
                        coin-tx (:tx (economy-store/apply-delta-tx
                                      {:sk prev-sk :save prev-save :delta moedas-ant
                                       :operation-id (:reward-op permanence-plan)
                                       :source "gym-permanence" :role "permanence"
                                       :agora agora}))
                        daily-cas (if (nil? old-daily)
                                    [[:db/cas [:save/key prev-sk]
                                      :save/gym-permanence-daily-edn nil (pr-str daily')]]
                                    [[:db/cas [:save/key prev-sk]
                                      :save/gym-permanence-daily-edn old-daily (pr-str daily')]])]
                    (into (vec coin-tx) daily-cas)))
                occ-entity (cond-> {:gym-occupation/key gk
                                    :gym-occupation/chat-id chat-id
                                    :gym-occupation/gym-id gym-id
                                    :gym-occupation/player-key pk
                                    :gym-occupation/save-id save-id
                                    :gym-occupation/nome (:nome nova)
                                    :gym-occupation/desde agora
                                    :gym-occupation/motivacao-edn (pr-str (:motivacao nova))
                                    :gym-occupation/motivacao-em agora
                                    :gym-occupation/team-edn
                                    (battle/encode-gym-team-edn (:time nova))
                                    :gym-occupation/custodia "snapshot"}
                             (:politica nova)
                             (assoc :gym-occupation/politica (:politica nova))
                             (:protecao-ate nova)
                             (assoc :gym-occupation/protecao-ate (:protecao-ate nova)))
                occ-tx [occ-entity
                        [:db/cas [:gym-occupation/key gk]
                         :gym-occupation/revision expected-rev (inc expected-rev)]]
                prev-defense-tx
                (when (and ocupacao (not= (:player-key ocupacao) pk))
                  (let [prev-pk (:player-key ocupacao)
                        remaining (remove #(= gym-id %) (occupied-gym-ids db prev-pk))]
                    [(defense-count-cas db prev-pk (count remaining))]))
                ;; Uma ocupação transferida entre saves do mesmo treinador não
                ;; adiciona um segundo território. Limite é por treinador/grupo.
                challenger-defense
                [(defense-count-cas db pk
                                    (count (conj (set (occupied-gym-ids db pk)) gym-id)))]]
            {:tx (concat (or return-tx [])
                         (or prev-coins-tx []) occ-tx
                         (or prev-defense-tx []) challenger-defense)
             :meta {:moedas-permanencia moedas-ant
                    :xp-permanencia xp-ant
                    :permanencia-bruta (long (:gross permanence-plan 0))
                    :permanencia-teto (long (:capped permanence-plan 0))}
             :pokemon-rewards occupy-reward-rows}))
        follow (when (= modo :territorio)
                 (territorial-followup-tx
                  {:db db :chat-id chat-id :agora agora :venceu? venceu?
                   :pk pk :player-id player-id :save-id save-id
                   :nome (or (:nome request) player-id)
                   :ocupacao ocupacao :sk sk :save save}))
        stats-part (build-statistics-tx
                    {:statistics-entity statistics-entity
                     :chat-id chat-id :gym-id gym-id :agora agora
                     :venceu? venceu? :ocupacao ocupacao
                     :challenger-id player-id :challenger-name (:nome request)})
        pokemon-rewards (into (vec pokemon-rewards-coll)
                              (or (:pokemon-rewards occupy-tx) []))
        tx (into (into (into (into base-tx (concat (or xp-txs []) (or wear-tx [])))
                             (or (:tx occupy-tx) []))
                       (or (:tx follow) []))
                 (:tx stats-part))]
    {:tx tx
     :result {:operation-id operation-id
              :duplicate false
              :channel "gameplay"
              :payload-hash phash
              :venceu? venceu?
              :premio premio
              :reward vit-rew
              :pe-delta pe-delta
              :pe-batalha (long (:pe-batalha plano 0))
              :pe-nocautes (long (:pe-nocautes plano 0))
              :pe-conquista (long (:pe-conquista plano 0))
              :pe-defesa (long (:pe-defesa plano 0))
              :pe-defensor (long (:pe-defensor plano 0))
              :conquistou? (boolean (:conquistou? plano))
              :defendeu? (boolean (:defendeu? plano))
              :nocautes-total (gym/total-nocautes parts)
              :pokemon-rewards pokemon-rewards
              :occupied? (boolean occupy-tx)
              :statistics (:statistics stats-part)
              :temporada (or (:meta follow) {})
              :permanencia (or (:meta occupy-tx) {})}}))

(defn build-heal-tx
  [{:keys [db save writer-ctx request ocupacao inventory-adjust-tx]}]
  (let [chat-id (:chat-id writer-ctx)
        player-id (:player-id writer-ctx)
        save-id (:save-id writer-ctx)
        gym-id (:gym-id request)
        pk (id/player-key chat-id player-id)
        sk (id/save-key chat-id player-id save-id)
        _ (when-not ocupacao (throw (err/error :gym_empty {:gym-id gym-id})))
        _ (when-not (and (= (:player-key ocupacao) pk)
                         (= (:save-id ocupacao) save-id))
            (throw (err/error :not_gym_leader
                              {:save-id save-id :occupation-save (:save-id ocupacao)})))
        agora (long (or (:agora request) (System/currentTimeMillis)))
        healed (gym/recuperar-motivacao ocupacao (:indice request) agora (:pontos request))
        item-tx (inventory-adjust-tx db sk (:item-id request) -1)
        rev (long (:save/revision save 0))
        gym-rev (long (:revision ocupacao 0))
        gk (id/gym-occupation-key chat-id gym-id)
        operation-id (:operation-id request)
        phash (:payload-hash request)]
    {:tx (into item-tx
               [[:db/add [:gym-occupation/key gk]
                 :gym-occupation/motivacao-edn
                 (pr-str (get-in healed [:ocupacao :motivacao]))]
                [:db/add [:gym-occupation/key gk] :gym-occupation/motivacao-em agora]
                [:db/cas [:gym-occupation/key gk]
                 :gym-occupation/revision gym-rev (inc gym-rev)]
                [:db/cas [:save/key sk] :save/revision rev (inc rev)]
                {:operation-receipt/id operation-id
                 :operation-receipt/kind "gym-heal"
                 :operation-receipt/channel "gameplay"
                 :operation-receipt/payload-hash phash
                 :operation-receipt/player-key pk
                 :operation-receipt/save-id save-id
                 :operation-receipt/summary
                 (pr-str {:gym-id gym-id :antes (:antes healed)
                          :depois (:depois healed)})}])
     :result {:operation-id operation-id
              :duplicate false
              :antes (:antes healed)
              :depois (:depois healed)}}))

(defn- season-loaded
  [db chat-id agora]
  (let [semana (gym/semana-territorial agora)
        k (str chat-id "|" (:week semana))
        e (d/pull db '[*] [:gym-season/key k])
        presente? (some? (:gym-season/key e))]
    {:key k
     :semana semana
     :entity (when presente? e)
     :estado (if presente?
               (or (try (gym/ajustar-calendario-temporada
                          (edn/read-string (:gym-season/state-edn e)))
                        (catch Exception _ nil))
                   (gym/nova-temporada chat-id agora))
               (gym/nova-temporada chat-id agora))}))

(defn- season-write
  [loaded estado']
  (let [k (:key loaded)
        e (:entity loaded)
        semana (:semana loaded)]
    (if e
      [[:db/cas [:gym-season/key k] :gym-season/revision
        (long (:gym-season/revision e 0))
        (inc (long (:gym-season/revision e 0)))]
       [:db/add [:gym-season/key k] :gym-season/state-edn (pr-str estado')]]
      [{:gym-season/key k
        :gym-season/chat-id (:chat-id estado')
        :gym-season/week (:week semana)
        :gym-season/state-edn (pr-str estado')
        :gym-season/revision 1
        :gym-season/closed? false}])))

(defn- daily-map [save]
  (or (some-> (:save/gym-permanence-daily-edn save) edn/read-string) {}))

(defn credit-daily-tx
  [{:keys [sk save delta operation-id source agora]}]
  (when (and sk (pos? (long (or delta 0))))
    (let [day (gym/day-key agora)
          daily (daily-map save)
          already (long (get daily day 0))
          daily' (assoc daily day (+ already (long delta)))
          old (:save/gym-permanence-daily-edn save)
          coins (:tx (economy-store/apply-delta-tx
                      {:sk sk :save save :delta (long delta)
                       :operation-id operation-id :source source :role source
                       :agora agora}))
          cas (if (some? old)
                [[:db/cas [:save/key sk] :save/gym-permanence-daily-edn old (pr-str daily')]]
                [[:db/cas [:save/key sk] :save/gym-permanence-daily-edn nil (pr-str daily')]])]
      (into (vec coins) cas))))

(defn territorial-followup-tx
  "Pontos de temporada e moedas v2 (flag) na mesma TX da batalha territorial."
  [{:keys [db chat-id agora venceu? pk player-id save-id nome ocupacao sk save]}]
  (let [loaded (season-loaded db chat-id agora)
        estado (:estado loaded)
        defensor (:player-key ocupacao)
        elegivel? (gym/pontuacao-elegivel?
                   {:modo :territorio
                    :pares (:pares estado)
                    :desafiante pk
                    :defensor defensor
                    :agora agora})
        tipo (cond
               (and venceu? (gym/conquista-territorial? ocupacao pk)) :conquista
               (and (not venceu?) defensor) :defesa
               (not venceu?) :derrota
               :else nil)
        pontos (if-not elegivel?
                 0
                 (gym/pontos-resultado
                  {:outcome (if venceu? :win :lose)
                   :conquista? (= tipo :conquista)
                   :defesa? (= tipo :defesa)
                   :elegivel? true}))
        estado1 (gym/registrar-tentativa-par
                 estado {:desafiante pk :defensor defensor :agora agora})
        estado' (if (pos? pontos)
                  (gym/registrar-pontos-temporada
                   estado1 {:player-key (if (= tipo :defesa) defensor pk)
                            :nome (if (= tipo :defesa) (:nome ocupacao) nome)
                            :pontos pontos
                            :tipo (if (= tipo :derrota) :participacao tipo)
                            :agora agora
                            :defensor defensor
                            :save-id (if (= tipo :defesa) (:save-id ocupacao) save-id)})
                  estado1)
        enabled? (gym/permanence-rewards-enabled?)
        plano (when (and elegivel? (#{:conquista :defesa} tipo))
                (let [alvo-save (if (= tipo :defesa)
                                  (let [prev (id/parse-player-key defensor)]
                                    {:sk (id/save-key (:chat-id prev) (:player-id prev)
                                                      (:save-id ocupacao))
                                     :save (d/pull db '[*] [:save/key
                                                            (id/save-key (:chat-id prev)
                                                                         (:player-id prev)
                                                                         (:save-id ocupacao))])})
                                  {:sk sk :save save})
                      already (long (get (daily-map (:save alvo-save))
                                         (gym/day-key agora) 0))]
                  (assoc (gym/plano-moedas-evento
                          {:tipo tipo
                           :already-today already
                           :economy-enabled? enabled?})
                         :sk (:sk alvo-save)
                         :save (:save alvo-save))))
        coins (long (:payable plano 0))
        coin-tx (when (pos? coins)
                  (credit-daily-tx
                   {:sk (:sk plano) :save (:save plano) :delta coins
                    :operation-id (str "gym-moedas|" chat-id "|" (or (:desde ocupacao) agora)
                                       "|" pk "|" tipo)
                    :source (name tipo) :agora agora}))]
    {:tx (concat (season-write loaded estado') (or coin-tx []))
     :meta {:pontos pontos :tipo tipo :moedas coins :elegivel? elegivel?}}))

(defn return-team-tx
  "Devolve Pokémon só de ocupação legada (retirada). Snapshot não duplica."
  [db ocupacao xp-ant query-collection pokemon-entity-map]
  (when (and ocupacao (seq (:time ocupacao)) (not (snapshot? ocupacao)))
    (let [prev (id/parse-player-key (:player-key ocupacao))
          prev-sk (id/save-key (:chat-id prev) (:player-id prev) (:save-id ocupacao))
          start (count (query-collection db prev-sk))]
      (map-indexed
       (fn [i reg]
         (pokemon-entity-map prev-sk (registro-retorno reg xp-ant) (+ start i)))
       (:time ocupacao)))))

(def ^:private occupation-clear-attrs
  [:gym-occupation/player-key
   :gym-occupation/save-id
   :gym-occupation/nome
   :gym-occupation/desde
   :gym-occupation/motivacao-edn
   :gym-occupation/motivacao-em
   :gym-occupation/team-edn
   :gym-occupation/politica
   :gym-occupation/protecao-ate
   :gym-occupation/custodia])

(defn clear-occupation-tx
  [slot next-rev]
  (let [gk (:gym-occupation/key slot)
        rev (long (:gym-occupation/revision slot 0))]
    (into [[:db/cas [:gym-occupation/key gk] :gym-occupation/revision rev next-rev]]
          (for [a occupation-clear-attrs
                :let [v (get slot a)]
                :when (some? v)]
            [:db/retract [:gym-occupation/key gk] a v]))))

(defn build-abandon-tx
  [{:keys [db save writer-ctx request ocupacao slot
           query-collection pokemon-entity-map player-entity statistics-entity]}]
  (let [chat-id (:chat-id writer-ctx)
        player-id (:player-id writer-ctx)
        save-id (:save-id writer-ctx)
        gym-id (:gym-id request)
        pk (id/player-key chat-id player-id)
        sk (id/save-key chat-id player-id save-id)
        agora (long (or (:agora request) (System/currentTimeMillis)))
        _ (when-not ocupacao (throw (err/error :gym_empty {:gym-id gym-id})))
        _ (when-not (and (= (:player-key ocupacao) pk)
                         (= (:save-id ocupacao) save-id))
            (throw (err/error :not_gym_leader {:gym-id gym-id})))
        gk (id/gym-occupation-key chat-id gym-id)
        duration (gym/duracao-ms ocupacao agora)
        day (gym/day-key agora)
        daily (daily-map save)
        already (long (get daily day 0))
        plano (gym/plano-recompensa-permanencia
               {:duration-ms duration
                :politica (:politica ocupacao)
                :already-today already
                :economy-enabled? (gym/permanence-rewards-enabled?)})
        moedas (long (:payable plano 0))
        coin-tx (when (pos? moedas)
                  (credit-daily-tx
                   {:sk sk :save save :delta moedas
                    :operation-id (gym/occupation-reward-id gk (or (:desde ocupacao) agora))
                    :source "gym-permanence" :agora agora}))
        pontos (gym/pontos-dominio duration)
        loaded (season-loaded db chat-id agora)
        estado' (if (pos? pontos)
                  (gym/registrar-pontos-temporada
                   (:estado loaded)
                   {:player-key pk :nome (:nome ocupacao) :pontos pontos
                    :tipo :permanencia :agora agora :save-id save-id})
                  (:estado loaded))
        remaining (remove #(= gym-id %) (occupied-gym-ids db pk))
        stats (build-statistics-tx
               {:statistics-entity statistics-entity
                :chat-id chat-id :gym-id gym-id :agora agora
                :venceu? false :ocupacao ocupacao
                :challenger-id player-id :challenger-name (:nome request)
                :evento :abandono})
        rev (long (:save/revision save 0))]
    {:tx (concat
          (return-team-tx db ocupacao (gym/xp-permanencia ocupacao agora)
                          query-collection pokemon-entity-map)
          (clear-occupation-tx slot (inc (long (:gym-occupation/revision slot 0))))
          [(defense-count-cas db pk (count remaining))
           [:db/cas [:save/key sk] :save/revision rev (inc rev)]]
          (or coin-tx [])
          (season-write loaded estado')
          (:tx stats)
          [{:operation-receipt/id (:operation-id request)
            :operation-receipt/kind "gym-abandon"
            :operation-receipt/channel "gameplay"
            :operation-receipt/payload-hash (:payload-hash request)
            :operation-receipt/player-key pk
            :operation-receipt/save-id save-id
            :operation-receipt/summary
            (pr-str {:gym-id gym-id :moedas moedas :pontos pontos})}])
     :result {:operation-id (:operation-id request)
              :duplicate false
              :gym-id gym-id
              :moedas moedas
              :pontos-permanencia pontos
              :permanencia-bruta (long (:gross plano 0))}}))

(defn build-league-resolve-tx
  [{:keys [db save writer-ctx request colecao apply-pokemon-xp-tx omit-receipt?]}]
  (let [chat-id (:chat-id writer-ctx)
        player-id (:player-id writer-ctx)
        save-id (:save-id writer-ctx)
        modo (gym/modo-desafio (:modo request))
        gym-id (str (:gym-id request))
        membro (when (= modo :elite) (gym/obter-elite gym-id))
        g (or membro gym/campeao-npc)
        pk (id/player-key chat-id player-id)
        sk (id/save-key chat-id player-id save-id)
        agora (long (or (:agora request) (System/currentTimeMillis)))
        venceu? (boolean (:venceu? request))
        progresso (or (try (edn/read-string (:save/elite-progress-edn save))
                           (catch Exception _ nil))
                      [])
        _ (when (and (= modo :elite)
                     (not (gym/oito-insignias? (or (:ginasios request) {}))))
            (throw (err/error :elite_locked {:insignias (count (or (:ginasios request) {}))})))
        plano (gym/plano-recompensa-batalha
               {:venceu? venceu?
                :participacao (or (:participacao request) {})
                :collection-size (count colecao)})
        parts (:participacao plano)
        pe-delta (long (:pe-desafiante plano 0))
        xp-opts {:unidade :atividade :atividade :ginasio
                 :nivel-adversario (long (:nivel g 75))}
        xp-txs (mapcat
                (fn [[idx nocautes]]
                  (let [i (long idx)
                        poke (nth colecao i nil)
                        atividade (gym/atividade-participante venceu? nocautes)]
                    (when (and poke (pos? atividade))
                      (:tx (apply-pokemon-xp-tx poke atividade xp-opts)))))
                parts)
        rev (long (:save/revision save 0))
        pe (long (:save/pe-ginasios save 0))
        progresso' (if (= modo :elite)
                     (gym/registrar-elite progresso gym-id venceu?)
                     progresso)
        camp-e (d/pull db '[*] [:gym-champion/key chat-id])
        camp (when (:gym-champion/key camp-e)
               {:player-key (:gym-champion/player-key camp-e)
                :save-id (:gym-champion/save-id camp-e)
                :nome (:gym-champion/nome camp-e)
                :desde (:gym-champion/desde camp-e)
                :defesas (long (:gym-champion/defesas camp-e 0))
                :protecao-ate (:gym-champion/protecao-ate camp-e)
                :revision (long (:gym-champion/revision camp-e 0))
                :history (or (try (edn/read-string (:gym-champion/history-edn camp-e))
                                  (catch Exception _ nil)) [])
                :equipe (or (try (edn/read-string (:gym-champion/team-edn camp-e))
                                 (catch Exception _ nil)) [])})
        indices (mapv long (or (:indices request) []))
        equipe (when (and (= modo :campeao) venceu? (seq colecao) (seq indices))
                 (mapv #(nth colecao %) indices))
        titulo (when (= modo :campeao)
                 (gym/transferir-titulo
                  {:campeao (when (:player-key camp) camp)
                   :desafiante pk
                   :venceu? venceu?
                   :agora agora
                   :equipe (or equipe [])
                   :nome (or (:nome request) player-id)
                   :save-id save-id}))
        hist (when titulo
               (->> (conj (vec (or (:history camp) []))
                          {:quando agora :desafiante pk
                           :venceu venceu? :transferiu (:transferiu? titulo)})
                    (take-last 40) vec))
        camp' (:campeao titulo)
        camp-tx (when (and (= modo :campeao) camp')
                  (let [entity (cond-> {:gym-champion/key chat-id
                                        :gym-champion/chat-id chat-id
                                        :gym-champion/player-key (:player-key camp')
                                        :gym-champion/save-id (or (:save-id camp') save-id)
                                        :gym-champion/nome (or (:nome camp') player-id)
                                        :gym-champion/desde (long (or (:desde camp') agora))
                                        :gym-champion/team-edn (battle/encode-gym-team-edn
                                                                (or (:equipe camp') []))
                                        :gym-champion/defesas (long (:defesas camp' 0))
                                        :gym-champion/protecao-ate (long (or (:protecao-ate camp') 0))
                                        :gym-champion/history-edn (pr-str (or hist []))}
                                 (not camp) (assoc :gym-champion/revision 1))]
                    (if camp
                      [entity
                       [:db/cas [:gym-champion/key chat-id]
                        :gym-champion/revision (:revision camp) (inc (:revision camp))]]
                      [entity])))
        operation-id (:operation-id request)]
    {:tx (cond-> (into (vec (or xp-txs []))
                       [[:db/cas [:save/key sk] :save/revision rev (inc rev)]])
           (pos? pe-delta)
           (conj [:db/add [:save/key sk] :save/pe-ginasios (+ pe pe-delta)])
           (= modo :elite)
           (conj [:db/add [:save/key sk] :save/elite-progress-edn (pr-str progresso')])
           camp-tx (into camp-tx)
           (not omit-receipt?)
           (conj {:operation-receipt/id operation-id
                  :operation-receipt/kind "league-resolve"
                  :operation-receipt/channel "gameplay"
                  :operation-receipt/payload-hash (:payload-hash request)
                  :operation-receipt/player-key pk
                  :operation-receipt/save-id save-id
                  :operation-receipt/summary
                  (pr-str {:modo (name modo) :gym-id gym-id :venceu? venceu?})}))
     :result {:operation-id operation-id
              :duplicate false
              :venceu? venceu?
              :pe-delta pe-delta
              :pe-batalha (long (:pe-batalha plano 0))
              :pe-nocautes (long (:pe-nocautes plano 0))
              :pe-conquista 0
              :pe-defesa 0
              :pe-defensor 0
              :premio nil
              :occupied? false
              :elite-progresso progresso'
              :elite-completa? (gym/elite-completa? progresso')
              :campeao (when camp' {:nome (:nome camp') :transferiu? (:transferiu? titulo)})}}))

(defn build-resolve-tx
  "Despacha ginásio, Elite ou campeonato sem um segundo motor de combate."
  [m]
  (if (#{:elite :campeao} (gym/modo-desafio (:modo (:request m))))
    (build-league-resolve-tx m)
    (build-resolve-gym-tx m)))

(defn season->map
  [e]
  (when (:gym-season/key e)
    {:key (:gym-season/key e)
     :chat-id (:gym-season/chat-id e)
     :week (:gym-season/week e)
     :closed? (boolean (:gym-season/closed? e))
     :revision (long (:gym-season/revision e 0))
     :estado (try (let [estado (edn/read-string (:gym-season/state-edn e))]
                    (if (:gym-season/closed? e)
                      estado
                      (gym/ajustar-calendario-temporada estado)))
                  (catch Exception _ {}))}))

(defn champion->map
  [e]
  (when (and (:gym-champion/key e) (:gym-champion/player-key e))
    {:chat-id (:gym-champion/chat-id e)
     :player-key (:gym-champion/player-key e)
     :save-id (:gym-champion/save-id e)
     :nome (:gym-champion/nome e)
     :desde (:gym-champion/desde e)
     :defesas (long (:gym-champion/defesas e 0))
     :protecao-ate (:gym-champion/protecao-ate e)
     :revision (long (:gym-champion/revision e 0))
     :equipe (or (try (edn/read-string (:gym-champion/team-edn e)) (catch Exception _ [])) [])
     :history (or (try (edn/read-string (:gym-champion/history-edn e)) (catch Exception _ [])) [])}))

(defn- ids-de-edn [s]
  (keep #(some-> (or (:id-pokemon %) (get % "id-pokemon")) str)
        (try (edn/read-string s) (catch Exception _ []))))

(defn ids-em-defesa
  "Identidades canônicas presas a território ou título deste treinador."
  [db player-key]
  (let [teams (d/q '[:find ?team :in $ ?pk
                     :where
                     [?o :gym-occupation/player-key ?pk]
                     [?o :gym-occupation/team-edn ?team]]
                   db player-key)
        champ (d/q '[:find ?team :in $ ?pk
                     :where
                     [?c :gym-champion/player-key ?pk]
                     [?c :gym-champion/team-edn ?team]]
                   db player-key)]
    (set (mapcat (fn [[edn]] (ids-de-edn edn)) (concat teams champ)))))

(defn assert-nao-defensor!
  "Troca e transferência não levam um defensor embora. A Joy pode curá-lo."
  [db player-key pokemon-id]
  (when (contains? (ids-em-defesa db player-key) (str pokemon-id))
    (throw (err/error :gym_defender_locked {:id-pokemon (str pokemon-id)}))))

(defn ids-na-colecao
  [db save-key]
  (set (map first
            (d/q '[:find ?id :in $ ?sk
                   :where
                   [?p :pokemon/save ?sk]
                   [?p :pokemon/id-pokemon ?id]]
                 db save-key))))

(defn ids-na-enfermaria
  "Pokémon em tratamento continuam do mesmo treinador.
   O leito pode estar em EDN compactado."
  [db save-key]
  (set (keep (fn [[raw]]
               (let [v (try (battle/decode-compact-edn raw) (catch Exception _ nil))]
                 (when (map? v)
                   (some-> (or (:id-pokemon v) (get v "id-pokemon")) str))))
             (d/q '[:find ?edn :in $ ?sk
                    :where
                    [?b :enfermaria-bed/save-key ?sk]
                    [?b :enfermaria-bed/pokemon-edn ?edn]]
                  db save-key))))

(defn assert-defesa-ainda-e-dele!
  "Snapshot só sai de combate se a identidade foi transferida ou sumiu.
   Enfermaria não é transferência: a cura não invalida a defesa."
  [db ocupacao]
  (when (and ocupacao (snapshot? ocupacao))
    (let [prev (id/parse-player-key (:player-key ocupacao))
          sk (id/save-key (:chat-id prev) (:player-id prev) (:save-id ocupacao))
          presentes (into (ids-na-colecao db [:save/key sk])
                          (ids-na-enfermaria db sk))
          usados (set (keep #(some-> (or (:id-pokemon %) (get % "id-pokemon")) str)
                            (:time ocupacao)))]
      (when-let [faltando (seq (remove presentes usados))]
        (throw (err/error :gym_defender_missing
                          {:ids (vec faltando)
                           :gym-id (:gym-id ocupacao)}))))))

(defn snapshot-refresh-tx
  "Atualiza o snapshot dos ginásios que este time ainda pode defender.
   Não mexe em motivação, início da ocupação nem proteção."
  [db chat-id player-key save-id registros]
  (let [rows (d/q '[:find (pull ?o [:gym-occupation/key :gym-occupation/gym-id])
                    :in $ ?chat ?pk ?sid
                    :where
                    [?o :gym-occupation/chat-id ?chat]
                    [?o :gym-occupation/player-key ?pk]
                    [?o :gym-occupation/save-id ?sid]]
                  db chat-id player-key save-id)]
    (vec (keep (fn [[e]]
                 (let [g (gym/obter-ginasio (:gym-occupation/gym-id e))]
                   (when (and g (>= (gym/contar-especialidade g registros) 2))
                     [:db/add [:gym-occupation/key (:gym-occupation/key e)]
                      :gym-occupation/team-edn
                      (battle/encode-gym-team-edn registros)])))
               rows))))

(declare plano-reconciliacao casar-retirada)

(defn ids-retraidos-na-tx
  [db tx]
  (mapv first
        (d/q '[:find ?id :in $ ?tx
               :where [?e :pokemon/id-pokemon ?id ?tx false]]
             (d/history db) tx)))

(defn txs-do-snapshot
  [db occupation-key]
  (mapv first
        (d/q '[:find ?tx :in $ ?k
               :where
               [?o :gym-occupation/key ?k]
               [?o :gym-occupation/team-edn _ ?tx true]]
             (d/history db) occupation-key)))

(defn pull-antes-da-retirada
  [db tx id]
  (let [e (d/pull (d/as-of db (dec (long tx)))
                  '[*] [:pokemon/id-pokemon id])]
    (when (:pokemon/id-pokemon e) (dissoc e :db/id))))

(defn decidir-reconciliacao
  "Restaura só com o histórico da transação que gravou o snapshot.
   Espécies ambíguas ou atributos ausentes bloqueiam, sem gravar."
  [db ocupacao ids-presentes]
  (let [usados (vec (keep #(some-> (or (:id-pokemon %) (get % "id-pokemon")) str)
                          (:time ocupacao)))]
    (cond
      (snapshot? ocupacao)
      (plano-reconciliacao ocupacao ids-presentes)
      (and (seq usados) (every? ids-presentes usados))
      {:status :ok :acao :marcar-snapshot :faltando []}
      (seq usados)
      {:status :blocked :acao :nenhuma :faltando (vec (remove ids-presentes usados))
       :motivo "identidade conhecida ausente; o histórico não foi usado para substituir o id"}
      :else
      (let [txs (txs-do-snapshot db (:key ocupacao))]
        (if (not= 1 (count txs))
          {:status :blocked :acao :nenhuma :faltando []
           :motivo "snapshot sem identidade canônica e sem uma única transação de origem"
           :txs txs}
          (let [tx (first txs)
                ids (ids-retraidos-na-tx db tx)
                ents (mapv #(pull-antes-da-retirada db tx %) ids)
                ja (filter #(ids-presentes (:pokemon/id-pokemon %)) ents)]
            (cond
              (and (seq ents) (= (count ja) (count ents)))
              {:status :ok :acao :marcar-snapshot :faltando []}
              (not (every? #(and (:pokemon/species %) (:pokemon/level %) (:pokemon/hp %)
                                 (some? (:pokemon/hp-atual %)) (:pokemon/id-pokemon %))
                           ents))
              {:status :blocked :acao :nenhuma :faltando ids
               :motivo "histórico sem espécie, nível, HP ou HP atual"}
              (not (casar-retirada (:time ocupacao) ents))
              {:status :blocked :acao :nenhuma :faltando ids
               :motivo "espécies retiradas nessa transação não fecham com o snapshot"}
              :else
              {:status :ok :acao :restaurar :entidades ents :tx tx})))))))

(defn casar-retirada
  "Só casa quando o multiconjunto de espécies fecha. Não escolhe entre homônimos."
  [time-snapshot entidades]
  (let [esp (fn [p] (or (:species p) (get p "species") (:nome p) (:pokemon/species p)))
        snap (frequencies (map esp time-snapshot))
        got (frequencies (map esp entidades))]
    (when (and (seq time-snapshot)
               (= (count time-snapshot) (count entidades))
               (= snap got))
      (vec entidades))))

(defn plano-reconciliacao
  "Não inventa XP nem HP. Se o original sumiu e o snapshot não tem esses campos,
   a ocupação fica bloqueada e nada é gravado."
  [ocupacao ids-presentes]
  (let [usados (vec (keep #(some-> (or (:id-pokemon %) (get % "id-pokemon")) str)
                          (:time ocupacao)))
        faltando (vec (remove ids-presentes usados))
        sem-evidencia (filter (fn [id]
                                (let [reg (some #(when (= id (str (or (:id-pokemon %)
                                                                      (get % "id-pokemon"))))
                                                   %)
                                                (:time ocupacao))]
                                  (not (and (:hp reg) (or (:nivel reg) (:level reg))))))
                              faltando)]
    (cond
      (and (snapshot? ocupacao) (empty? faltando))
      {:status :ok :acao :nenhuma :faltando []}
      (and (snapshot? ocupacao) (seq faltando))
      {:status :blocked :acao :nenhuma :faltando faltando
       :motivo "defensor snapshot ausente da coleção; nada foi apagado nem recriado"}
      (seq sem-evidencia) {:status :blocked :acao :nenhuma :faltando (vec sem-evidencia)
                           :motivo "snapshot sem nível ou HP; reconciliação não inventa atributo"}
      (seq faltando) {:status :blocked :acao :nenhuma :faltando faltando
                      :motivo "Pokémon ausente da coleção; restauração exige o registro original"}
      :else {:status :ok :acao :marcar-snapshot :faltando []})))
