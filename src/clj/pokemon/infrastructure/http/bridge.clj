(ns pokemon.infrastructure.http.bridge
  "Servidor HTTP da bridge Pokémon (M4.1 leituras + M4.2 escritas explícitas).
  Bind forçado em loopback; Bearer obrigatório nas rotas de domínio;
  sem rotas administrativas nem endpoint genérico de mutação."
  (:require [clojure.string :as str]
            [datomic.client.api :as d]
            [odisseu.platform.infrastructure.http.handlers :as platform-http]
            [odisseu.platform.domain.bloqueio :as bloqueio-platform]
            [odisseu.platform.application.ports :as ports-platform]
            [pokemon.application.bridge-reads :as reads]
            [pokemon.application.mission-queries :as missions]
            [pokemon.application.mission-economy :as mission-economy]
            [pokemon.application.bridge-tx :as tx]
            [pokemon.application.raid-auto :as raid-auto]
            [pokemon.application.thematic-events :as thematic]
            [pokemon.application.recovery-catalog :as recovery-catalog]
            [pokemon.application.ports :as ports]
            [pokemon.infrastructure.http.maintenance-gate :as maintenance-gate]
            [pokemon.infrastructure.datomic.pokemometro :as pokemometro]
            [pokemon.infrastructure.datomic.retrospective :as retrospective]
            [pokemon.infrastructure.datomic.xp-reconciliation :as xp-reconciliation]
            [pokemon.domain.events :as events]
            [pokemon.domain.errors :as err]
            [pokemon.infrastructure.http.json :as json])
  (:import [com.sun.net.httpserver HttpExchange HttpHandler HttpServer]
           [java.net InetSocketAddress URLDecoder]
           [java.nio.charset StandardCharsets]
           [java.security MessageDigest]
           [java.util.concurrent Callable ExecutionException Executors ScheduledExecutorService
            Semaphore TimeUnit TimeoutException]))

(def ^:private loopback-hosts #{"127.0.0.1" "localhost" "::1"})
;; 0.0.0.0 só com flag explícita (rede privada Docker). Nunca publicar a porta.

;; operation-id em voo → :operation_pending (sem inventar novo id no cliente).
(def ^:private inflight (atom #{}))

(def ^:private idle-sweep-interval-ms
  (try
    (Long/parseLong (or (System/getenv "POKEMON_BATTLE_IDLE_SWEEP_MS") "30000"))
    (catch Exception _ 30000)))

(defn- sanitize-block-error
  "Log sem tokens/PII completos."
  [ex]
  (let [msg (or (ex-message ex) (str ex))
        clipped (if (> (count msg) 160) (str (subs msg 0 160) "…") msg)]
    (-> clipped
        (str/replace #"(?i)bearer\s+\S+" "bearer [redacted]")
        (str/replace #"(?i)token[=:]\S+" "token=[redacted]"))))

(defn resolve-blocked-chat-ids
  "Resolve bloqueios de forma fail-closed quando a fonte canônica falha
   e o Node não enviou lista. Retorno: {:ok bool :ids [...] :degraded? bool}."
  [platform-store body-ids]
  (let [from-body (cond
                    (sequential? body-ids) (mapv str body-ids)
                    (string? body-ids) [body-ids]
                    :else [])
        plat
        (if-not platform-store
          {:ok true :ids [] :source :no-platform}
          (try
            {:ok true
             :ids (bloqueio-platform/chats-com-pokemon-bloqueado
                   (ports-platform/get-block-state platform-store))
             :source :platform}
            (catch Exception ex
              (binding [*out* *err*]
                (println "[bridge] block-state unavailable:"
                         (sanitize-block-error ex)))
              {:ok false :ids [] :source :platform-error})))]
    (cond
      (:ok plat)
      {:ok true
       :ids (vec (set (concat from-body (:ids plat))))
       :degraded? false
       :source (:source plat)}

      (seq from-body)
      {:ok true
       :ids (vec (set from-body))
       :degraded? true
       :source :node-body}

      :else
      {:ok false
       :ids []
       :degraded? false
       :fail-closed? true
       :source :unavailable})))

(defn- pokemon-blocked-chat-ids
  "Compat: só ids quando ok. Preferir resolve-blocked-chat-ids."
  [platform-store]
  (:ids (resolve-blocked-chat-ids platform-store [])))

(defn- query-map
  [^String raw]
  (if (str/blank? raw)
    {}
    (->> (str/split raw #"&")
         (keep (fn [pair]
                 (let [[k v] (str/split pair #"=" 2)]
                   (when-not (str/blank? k)
                     [(URLDecoder/decode k StandardCharsets/UTF_8)
                      (URLDecoder/decode (or v "") StandardCharsets/UTF_8)]))))
         (into {}))))

(defn- header
  [^HttpExchange ex name]
  (some-> (.getRequestHeaders ex) (.getFirst name)))

(defn- bearer-ok?
  [^HttpExchange ex expected]
  (let [auth (or (header ex "Authorization") "")]
    (and (string? expected)
         (not (str/blank? expected))
         (= auth (str "Bearer " expected)))))

(defn- send-json!
  ([^HttpExchange ex status body]
   (send-json! ex status body nil))
  ([^HttpExchange ex status body max-bytes]
   (let [bytes (.getBytes ^String (json/write-str body) StandardCharsets/UTF_8)]
     (if (and max-bytes (> (alength bytes) (long max-bytes)))
       (send-json! ex 500 {:ok false :error {:code "audit_response_limit"}})
       (do
         (.set (.getResponseHeaders ex) "Content-Type" "application/json; charset=utf-8")
         (.set (.getResponseHeaders ex) "Cache-Control" "no-store")
         (.sendResponseHeaders ex status (alength bytes))
         (with-open [os (.getResponseBody ex)]
           (.write os bytes)))))))

(defn- bounded-gym-audit!
  [gate ^java.util.concurrent.ExecutorService executor ^Semaphore slot audit-fn timeout-ms]
  (cond
    (not (.tryAcquire slot))
    {:status 429 :body {:ok false :error {:code "audit_busy"}}}

    (not (maintenance-gate/acquire-read! gate))
    (do (.release slot)
        {:status 503 :body {:ok false :error {:code "maintenance_active"}}})

    :else
    (let [guard (Object.)
          started? (atom false)
          canceled-before-start? (atom false)
          released? (atom false)
          release! (fn []
                     (when (compare-and-set! released? false true)
                       (maintenance-gate/release-read! gate)
                       (.release slot)))
          task (reify Callable
                 (call [_]
                   (let [run? (locking guard
                                (if @canceled-before-start?
                                  false
                                  (do (reset! started? true) true)))]
                     (when run?
                       (try (let [result (audit-fn)]
                              (when-not (map? result)
                                (throw (ex-info "audit_result_must_be_aggregate_map" {})))
                              (assoc result :runtime
                                     (select-keys (maintenance-gate/status gate)
                                                  [:phase :active-requests])))
                            (finally (release!)))))))]
      (try
        (let [future (.submit executor ^Callable task)]
          (try
            {:status 200 :body {:ok true :data (.get future (long timeout-ms) TimeUnit/MILLISECONDS)}}
            (catch TimeoutException _
              (locking guard
                (if @started?
                  (.cancel future true)
                  (do (reset! canceled-before-start? true)
                      (.cancel future false)
                      (release!))))
              {:status 504 :body {:ok false :error {:code "audit_timeout"}}})
            (catch ExecutionException _
              {:status 503 :body {:ok false :error {:code "audit_unavailable"}}})
            (catch InterruptedException _
              (.interrupt (Thread/currentThread))
              (locking guard
                (if @started?
                  (.cancel future true)
                  (do (reset! canceled-before-start? true)
                      (.cancel future false)
                      (release!))))
              {:status 503 :body {:ok false :error {:code "audit_interrupted"}}})))
        (catch java.util.concurrent.RejectedExecutionException _
          (release!)
          {:status 503 :body {:ok false :error {:code "audit_unavailable"}}})))))

(defn- require-empty-body!
  [^HttpExchange ex]
  (let [length (header ex "Content-Length")
        transfer-encoding (header ex "Transfer-Encoding")]
    (when (or transfer-encoding
              (and length (not= "0" length)))
      (throw (err/error :invalid_query {})))))

(defn- read-body
  [^HttpExchange ex]
  (with-open [in (.getRequestBody ex)]
    (let [raw (slurp in)]
      (if (str/blank? raw)
        {}
        (json/read-str raw)))))

(defn- business-status
  [code]
  (case code
    (:player_not_found :no_active_save :save_not_found :operation_not_found
     :encounter_not_found :battle_not_found :trade_not_found) 404
    (:invalid_query :missing_operation_id :missing_reward_identity
     :missing_writer_context :missing_fence_generation :invalid_coins_delta
     :unknown_shop_item :item_not_for_sale :item_use_unsupported
     :wrong_status_item :no_status_to_cure :missing_item_id
     :invalid_buy_qty :invalid_collection_index
     :invalid_save_slot :invalid_slot_id :invalid_identity :invalid_save_name
     :save_payload_mismatch :save_limit_reached :unknown_ball
     :area_unavailable :area_unknown :invalid_wild_pokemon :hunt_no_candidates
     :unknown_gym :unknown_heal_item :invalid_gym_team
     :invalid_gym_npc_team :invalid_motivation_index
     :invalid_raid_pokemon :raid_auto_no_eligible_pokemon :invalid_raid_move :raid_not_found
     :invalid_starter :invalid_move_slot :invalid_move_index :move_unavailable
     :move_already_known
     :must_keep_stab_move :no_move_offer :move_not_in_history
     :cannot_forget_last_move :pokemon_not_found
     :pvp_level_incompatible :pvp_no_challenge :not_pvp_battle
     :invalid_title :invalid_trainer_character :professor_invalid_token :professor_expired :professor_no_cards
     :professor_busy :pokemon_favorite :pokemon_in_treatment :pokemon_max_level
     :recovery_catalog_unavailable :recovery_request_not_found
     :recovery_request_owner_mismatch :recovery_request_not_confirmed
     :recovery_confirmation_mismatch :recovery_selection_invalid
     :recovery_save_not_found
     :invalid_trade :invalid_trade_transition :trade_expired) 400
    :recovery_import_unauthorized 401
    (:invalid_team :invalid_destination :team_not_found :team_pokemon_missing :invalid_league) 400
    (:stale_writer_fence :writer_fence_conflict :tx_datoms_conflict :activate_conflict
     :receipt_payload_mismatch :reward_conflict :reward_save_mismatch
     :operation_forbidden :battle_pending :battle_already_active
     :battle_busy :battle_save_mismatch :encounter_owner_mismatch
     :encounter_not_ready
     :stale_turn_index :chat_hunt_busy :hunt_cooldown
     :battle_idle_expired
     :pvp_chat_busy :pvp_self_accept :pvp_not_waiting :pvp_challenge_expired
     :pvp_out_of_turn :pvp_not_participant :pvp_cancel_forbidden
     :pvp_switch_limit :pvp_switch_cooldown :pvp_switch_same_pokemon
     :pvp_must_switch :pvp_waiting_replacement :pvp_pokemon_eliminated
     :pvp_participant_limit
     :gym_cas_conflict :not_gym_leader :gym_defense_pending
     :cannot_challenge_own_gym :gym_locked :gym_daily_limit
     :raid_not_open :raid_already_started :already_in_raid :raid_full
     :raid_cannot_leave :raid_not_creator :not_in_raid :raid_start_not_joined
     :raid_need_players :raid_not_in_combat
     :raid_not_your_turn :raid_turn_invalid :raid_no_eligible_turn
     :raid_save_mismatch :raid_liga_mismatch
     :raid_capture_unavailable :raid_chat_busy :raid_gym_unknown
     :raid_boss_template_missing :raid_config_invalid :raid_cannot_cancel
     :frambo_already_prepared :raid_combatant_locked
     :starter_unavailable :mission_period_conflict :mission_event_identity_conflict
     :mission_event_already_processed :gift_target_changed
     :save_name_taken :save_already_exists
     :trade_forbidden :trade_action_forbidden :trade_save_mismatch) 409
    :operation_pending 409
    :datomic_value_too_large 500
    (:durability_compromised :durability_maintenance
     :durability_journal_required) 503
    (:insufficient_item :insufficient_coins :economy_unreliable :bag_full :collection_full
     :pokemon_full_hp :active_pokemon_fainted :invalid_gift_target
     :no_active_pokemon :motivation_full :gym_empty :gym_team_unhealthy) 422
    :unauthorized 401
    :method_not_allowed 405
    422))

(defn- handle-error!
  [^HttpExchange ex th]
  (if-let [code (err/error-code th)]
    (let [data (dissoc (ex-data th) :pokemon/error)]
      (send-json! ex (business-status code)
                  {:ok false
                   :error {:code (name code)
                           :message (ex-message th)
                           :details data}}))
    (do
      (binding [*out* *err*]
        (println "[bridge] erro interno:" (ex-message th)))
      (send-json! ex 500
                  {:ok false
                   :error {:code "internal_error"
                           :message "Erro interno na bridge."}}))))

(defn- method-of [^HttpExchange ex]
  (.getRequestMethod ex))

(defn- path-of
  [^HttpExchange ex]
  (let [uri (str (.getRequestURI ex))
        q (.indexOf uri (int \?))]
    (if (neg? q) uri (.substring uri 0 q))))

(defn- ok!
  [^HttpExchange ex data]
  (send-json! ex 200 {:ok true :data data}))

(defn- require-auth!
  [token ^HttpExchange ex]
  (when-not (bearer-ok? ex token)
    (throw (err/error :unauthorized {}))))

(defn- require-method!
  [^HttpExchange ex allowed]
  (let [m (method-of ex)]
    (when-not (contains? allowed m)
      (throw (err/error :method_not_allowed {:method m :allowed (vec allowed)})))))

(declare long-or-nil)

(defn- maintenance-auth! [^HttpExchange ex expected]
  (let [actual (or (header ex "X-A6-Maintenance-Token") "")
        a (.getBytes ^String actual StandardCharsets/UTF_8)
        b (.getBytes ^String (or expected "") StandardCharsets/UTF_8)]
    (when-not (and (string? expected) (not (str/blank? expected))
                   (MessageDigest/isEqual a b))
      (throw (err/error :unauthorized {})))))

(defn- legacy-xp-reconciliation-enabled? []
  (and (= "true" (some-> (System/getenv "A6_V3_RECONCILIATION_ENABLED") str/lower-case))
       (seq (System/getenv "A6_V3_RECONCILIATION_ALLOWED_ID"))))

(defn- maintenance-control!
  [^HttpExchange ex method path qs gate token gym-audit! gym-audit-run! conn before-resume!]
  (maintenance-auth! ex token)
  (cond
    ;; The guarded Pro instance accepts only admission controls. A6 Local
    ;; reconciliation/audit routes must never bypass the physical lease.
    (and (:admission-guard gate)
         (not (contains? #{"/ops/maintenance/status" "/ops/maintenance/enter"
                           "/ops/maintenance/freeze" "/ops/maintenance/thaw"
                           "/ops/maintenance/resume"} path)))
    (send-json! ex 404 {:ok false :error {:code "not_found" :message "Rota inexistente."}})

    (= path "/ops/maintenance/status")
    (do (require-method! ex #{"GET"}) (ok! ex (maintenance-gate/status gate)))

    (= path "/ops/maintenance/a6-gym-state-audit")
    (if (and (fn? gym-audit!) (fn? gym-audit-run!))
      (do
        (require-method! ex #{"GET"})
        (require-empty-body! ex)
        (let [{:keys [status body]} (gym-audit-run! gate gym-audit!)]
          (send-json! ex status body 16384)))
      (send-json! ex 404 {:ok false :error {:code "not_found" :message "Rota inexistente."}}))

    (contains? #{"/ops/maintenance/a6-v3-xp-preview"
                 "/ops/maintenance/a6-v3-xp-audit"
                 "/ops/maintenance/a6-v3-xp-post-audit"
                 "/ops/maintenance/a6-v3-xp-reconcile"} path)
    (if (and conn (legacy-xp-reconciliation-enabled?))
      (locking (:lock gate)
        (let [status (maintenance-gate/status gate)
              frozen? (and (= :frozen (:phase status))
                           (zero? (long (:active-writes status 0))))]
          (if-not frozen?
            (send-json! ex 409
                        {:ok false :error {:code "reconciliation_requires_frozen_writer"}})
            (try
              (cond
                (= path "/ops/maintenance/a6-v3-xp-preview")
                (do
                  (require-method! ex #{"GET"})
                  (require-empty-body! ex)
                  (ok! ex (xp-reconciliation/preview
                           conn (get qs "pokemonId")
                           (System/getenv "A6_V3_RECONCILIATION_ALLOWED_ID"))))

                (= path "/ops/maintenance/a6-v3-xp-audit")
                (do
                  (require-method! ex #{"GET"})
                  (require-empty-body! ex)
                  (ok! ex (xp-reconciliation/audit
                           conn (get qs "pokemonId")
                           (System/getenv "A6_V3_RECONCILIATION_ALLOWED_ID"))))

                (= path "/ops/maintenance/a6-v3-xp-post-audit")
                (do
                  (require-method! ex #{"GET"})
                  (require-empty-body! ex)
                  (ok! ex (xp-reconciliation/audit-post-v3
                           conn (get qs "pokemonId")
                           (System/getenv "A6_V3_RECONCILIATION_ALLOWED_ID"))))

                (= path "/ops/maintenance/a6-v3-xp-reconcile")
                (do
                  (require-method! ex #{"POST"})
                  (let [req (read-body ex)]
                    (when-not (= #{"pokemonId" "snapshotSha256"} (set (keys req)))
                      (throw (ex-info "Unexpected maintenance request body"
                                      {:code :reconciliation-invalid-body})))
                    (ok! ex
                         (xp-reconciliation/reconcile!
                          conn (get req "pokemonId")
                          (System/getenv "A6_V3_RECONCILIATION_ALLOWED_ID")
                          (get req "snapshotSha256")))))

                :else
                (send-json! ex 404 {:ok false :error {:code "not_found"}}))
              (catch clojure.lang.ExceptionInfo e
                (send-json! ex 409
                            {:ok false :error {:code (name (or (:code (ex-data e))
                                                               :reconciliation-blocked))}}))))))
      (send-json! ex 404
                  {:ok false :error {:code "not_found"}}))

    (= path "/ops/maintenance/enter")
    (do (require-method! ex #{"POST"})
        (let [timeout-ms (or (long-or-nil (get qs "timeoutMs")) 30000)
              result (maintenance-gate/enter! gate (max 0 (min 900000 timeout-ms)))]
          (send-json! ex (if (:quiescent? result) 200 409)
                      (if (:quiescent? result)
                        {:ok true :data result}
                        {:ok false :error {:code "maintenance_drain_timeout"
                                           :message "A ponte ainda está concluindo operações. Manutenção permanece ativa."
                                           :details (select-keys result [:active-requests :active-writes
                                                                         :phase])}}))))

    (= path "/ops/maintenance/freeze")
    (do (require-method! ex #{"POST"})
        (ok! ex (maintenance-gate/freeze! gate)))

    (= path "/ops/maintenance/thaw")
    (do (require-method! ex #{"POST"})
        (ok! ex (maintenance-gate/thaw! gate)))

    (= path "/ops/maintenance/resume")
    (do (require-method! ex #{"POST"})
        (ok! ex (maintenance-gate/resume! gate before-resume!)))

    :else
    (send-json! ex 404 {:ok false :error {:code "not_found" :message "Rota inexistente."}})))

(defn- with-operation!
  [operation-id f]
  (let [id (str operation-id)]
    (loop []
      (let [prev @inflight]
        (cond
          (contains? prev id)
          (throw (err/error :operation_pending {:operation-id id}))

          (compare-and-set! inflight prev (conj prev id))
          (try
            (f)
            (finally
              (swap! inflight disj id)))

          :else (recur))))))

(defn- g [m & ks]
  (some #(get m %) ks))

(defn- test-rng [body allow-test-rng?]
  (let [value (get body "rng")]
    (when (some? value)
      (when-not (and allow-test-rng? (map? value))
        (throw (err/error :invalid_query
                          {:message "rng é permitido apenas como mapa no modo de teste"})))
      value)))

(defn- long-or-nil [v]
  (cond
    (nil? v) nil
    (integer? v) (long v)
    (string? v) (try (Long/parseLong v) (catch Exception _ nil))
    (number? v) (long v)
    :else nil))

(defn- long-list-or-nil
  "Aceita vetor/seq JSON, string \"1,2,3\" ou um único número."
  [v]
  (cond
    (nil? v) nil
    (sequential? v)
    (let [xs (->> v (map long-or-nil) (filter some?) distinct vec)]
      (when (seq xs) xs))
    (string? v)
    (let [xs (->> (str/split v #"[,\s]+")
                  (map long-or-nil)
                  (filter some?)
                  distinct
                  vec)]
      (when (seq xs) xs))
    :else
    (when-let [n (long-or-nil v)] [n])))

(defn- make-handler
  "opts opcionais:
   :credit-coins! (fn [store req]) — M8.5 durable-op; default tx/credit-coins!
   :score-point! (fn [store cid pid nome jogo op]) — M8.6 rank durable-op
   :platform-hooks mapa M8.7 (set-bot-blocked! / block-commands! / …)"
  [store token allow-test-rng? platform-store
   & [{:keys [credit-coins! score-point! platform-hooks recovery-catalog
              raid-auto-tick-enabled? maintenance-gate maintenance-token gym-audit! gym-audit-run! before-resume!
              pokemometro-cache]
       :or {credit-coins! tx/credit-coins!
            platform-hooks {}
            raid-auto-tick-enabled? false}}]]
  (reify HttpHandler
    (handle [_ ex]
      (try
        (let [path (path-of ex)
              method (method-of ex)
              qs (query-map (.getRawQuery (.getRequestURI ex)))]
          (cond
            (= path "/health")
            (do
              (require-method! ex #{"GET"})
              (ok! ex {:status "up"
                       :role "pokemon-jvm-bridge"
                       :readsOnly false
                       :allowTestRng (boolean allow-test-rng?)
                       :raidAutoTickEnabled (boolean raid-auto-tick-enabled?)
                       :platformEnabled (boolean platform-store)
                       :maintenance (when maintenance-gate
                                      (select-keys (maintenance-gate/status maintenance-gate)
                                                   [:phase :active-requests :active-writes
                                                    :active-reads :admitted-writes
                                                    :completed-writes :rejected-writes]))
                       :recoveryCatalogReady (boolean (and recovery-catalog
                                                           (recovery-catalog/available? recovery-catalog)))
                       :capabilities (cond-> ["trainer-read" "collection-read" "active-save-read"
                                              "trainer-ensure" "saves-list" "save-create" "save-rename" "save-activate"
                                              "missions-read" "missions-prepare"
                                              "missions-claim-daily" "missions-claim-weekly"
                                              "missions-claim-event"
                                              "thematic-events-tick" "thematic-events-admin"
                                              "gift-send" "missions-pending-collect"
                                              "reward-coins" "operation-get"
                                              "encounter-read" "encounter-capture"
                                              "battle-start" "battle-turn"
                                              "hunt-plan" "hunt-start"
                                              "gyms-read" "gym-team" "gym-heal"
                                              "gym-challenge" "gym-ranking" "gym-history"
                                              "raid-read" "raid-join" "raid-leave"
                                              "raid-start" "raid-attack" "raid-capture" "raid-release"
                                              "raid-frambo" "encounter-frambo"
                                              "raid-auto-schedule" "events-pending" "events-ack"
                                              "joy-read" "joy-send" "joy-collect"
                                              "adventure-read" "egg-incubate" "egg-hatch"
                                              "shop-read" "shop-buy" "inventory-read"
                                              "item-use"
                                              "pokemon-set-active" "pokemon-evolve"
                                              "pokemon-learn-move" "pokemon-forget-move"
                                              "pokemon-offer-move" "pokemon-refuse-offer"
                                              "pokemon-relearn-move"
                                              "profile-friendship" "profile-titles" "profile-title-select"
                                              "professor-cards" "professor-send" "professor-confirm"
                                              "professor-cancel" "professor-use"
                                              "named-teams-read" "named-teams-write"
                                              "team-csv-export" "league-select"
                                              "pvp-open" "pvp-accept" "pvp-cancel"
                                              "pvp-turn" "pvp-active-read"
                                              "onboarding-read" "onboarding-start"
                                              "onboarding-kit" "onboarding-starter"
                                              "bag-kit" "bag-daily"
                                              "recovery-available" "recovery-request"
                                              "recovery-confirm" "recovery-import"]
                                       (= "true" (some-> (System/getenv "POKEMON_BATTLE_LEAVE_ENABLED")
                                                         str/lower-case str/trim))
                                       (conj "battle-leave")
                                       pokemometro-cache
                                       (conj "pokemometro-snapshot")
                                       platform-store
                                       (into ["platform-blocks" "platform-admins"]))}))

            (or (str/starts-with? path "/admin")
                (str/starts-with? path "/v1/admin")
                (str/includes? path "admin-seed")
                (str/includes? path "migrate"))
            (send-json! ex 404
                        {:ok false
                         :error {:code "not_found" :message "Rota inexistente."}})

            (str/starts-with? path "/ops/maintenance/")
            (if (and maintenance-gate maintenance-token)
              (maintenance-control! ex method path qs maintenance-gate maintenance-token
                                    gym-audit! gym-audit-run! (:conn store) before-resume!)
              (send-json! ex 404 {:ok false :error {:code "not_found" :message "Rota inexistente."}}))

            :else
            (do
              (require-auth! token ex)
              (if (and maintenance-gate
                       (not (maintenance-gate/acquire-for! maintenance-gate method path)))
                (send-json! ex 503
                            {:ok false :error {:code "maintenance_active"
                                               :message "O sistema está em manutenção. Tente novamente quando o serviço for retomado."
                                               :details (select-keys (maintenance-gate/status maintenance-gate)
                                                                     [:phase :active-writes :active-reads])}})
                (try
                  (cond
                (= path pokemometro/path)
                (do (require-method! ex #{"GET"})
                    (if-let [snapshot (when pokemometro-cache ((:read! pokemometro-cache)))]
                      (ok! ex snapshot)
                      (send-json! ex 503 {:ok false :error {:code "snapshot_unavailable"
                                                            :message "Snapshot indisponível."}})))

                (str/starts-with? path "/v1/platform")
                (if-not platform-store
                  (send-json! ex 503
                              {:ok false
                               :error {:code "platform_unavailable"
                                       :message "Bridge sem store de platform (bloqueio/admins)."}})
                  (let [body (when (#{"POST" "PUT" "PATCH"} method) (read-body ex))
                        popts (cond-> (or platform-hooks {})
                                score-point! (assoc :score-point! score-point!))
                        res (platform-http/handle platform-store method path qs body
                                                  popts)]
                    (ok! ex (:data res))))

                (contains? #{"/v1/missions/claim/daily" "/v1/missions/claim/weekly"
                             "/v1/gifts/send" "/v1/missions/pending/collect"} path)
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          kind (case path "/v1/gifts/send" :gift
                                     "/v1/missions/pending/collect" :pending
                                     "/v1/missions/claim/daily" :daily :weekly)
                          allowed (cond-> #{"chatId" "playerId" "saveId" "fenceGeneration" "operationId"}
                                    (= kind :gift) (conj "targetPlayerId")
                                    (#{:daily :weekly} kind) (conj "period"))
                          chat (g body "chatId") player (g body "playerId")
                          slot (g body "saveId") fence (long-or-nil (g body "fenceGeneration"))
                          operation (g body "operationId")]
                      (when (or (not (map? body)) (some #(not (contains? allowed %)) (keys body))
                                (not-every? #(and (string? %) (not (str/blank? %))) [chat player slot operation])
                                (nil? fence))
                        (throw (err/error :invalid_query {:allowed (vec (sort allowed))})))
                      (let [writer {:chat-id chat :player-id player :save-id slot :fence-generation fence}
                            request (cond-> {:operation-id operation}
                                      (= kind :gift) (assoc :target-player-id (g body "targetPlayerId"))
                                      (#{:daily :weekly} kind) (assoc :period (g body "period")))]
                        (ok! ex (mission-economy/dto
                                 (with-operation! operation
                                   #(case kind
                                      :gift (mission-economy/send-gift! store writer request)
                                      :pending (mission-economy/collect-pending! store writer request)
                                      (mission-economy/claim! store writer kind request))))))))

                (= path "/v1/missions/claim/event")
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          allowed #{"chatId" "playerId" "saveId" "fenceGeneration"
                                    "operationId" "occurrenceId"}
                          chat (g body "chatId") player (g body "playerId")
                          slot (g body "saveId") fence (long-or-nil (g body "fenceGeneration"))
                          operation (g body "operationId")
                          occ (g body "occurrenceId")]
                      (when (or (not (map? body)) (some #(not (contains? allowed %)) (keys body))
                                (not-every? #(and (string? %) (not (str/blank? %)))
                                            [chat player slot operation occ])
                                (nil? fence))
                        (throw (err/error :invalid_query {:allowed (vec (sort allowed))})))
                      (let [writer {:chat-id chat :player-id player :save-id slot
                                    :fence-generation fence}
                            request {:operation-id operation :occurrence-id occ}]
                        (ok! ex (mission-economy/dto
                                 (with-operation! operation
                                   #(thematic/claim! store writer request)))))))

                (= path "/v1/thematic-events/tick")
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          agora (when allow-test-rng?
                                  (long-or-nil (g body "agoraMs" "agora")))
                          chat-id (g body "chatId")
                          draw (long-or-nil (g body "draw"))
                          limit (or (long-or-nil (g body "limit")) 32)]
                      (ok! ex (thematic/tick!
                               store {:agora-ms agora
                                      :chat-id (when-not (str/blank? chat-id) chat-id)
                                      :draw (or draw 0)
                                      :limit limit}))))

                (= path "/v1/thematic-events/active")
                (do (require-method! ex #{"GET"})
                    (let [chat-id (g qs "chatId")
                          agora (or (long-or-nil (g qs "agoraMs" "agora"))
                                    (System/currentTimeMillis))]
                      (when (str/blank? chat-id)
                        (throw (err/error :invalid_query {:required ["chatId"]})))
                      (ok! ex {:chat-id chat-id
                               :enabled (events/thematic-events-enabled?)
                               :events (thematic/active store chat-id agora)
                               :schedule (thematic/schedule store chat-id)})))

                (= path "/v1/thematic-events/history")
                (do (require-method! ex #{"GET"})
                    (let [chat-id (g qs "chatId")
                          limit (or (long-or-nil (g qs "limit")) 20)]
                      (when (str/blank? chat-id)
                        (throw (err/error :invalid_query {:required ["chatId"]})))
                      (ok! ex {:chat-id chat-id
                               :history (thematic/history store chat-id limit)})))

                (= path "/v1/thematic-events/schedule")
                (cond
                  (= method "GET")
                  (let [chat-id (g qs "chatId")]
                    (when (str/blank? chat-id)
                      (throw (err/error :invalid_query {:required ["chatId"]})))
                    (ok! ex {:schedule (thematic/schedule store chat-id)
                             :catalog (mapv #(select-keys % [:id :nome :emoji :categoria])
                                            events/catalog)}))

                  (= method "PUT")
                  (let [body (read-body ex)
                        chat-id (g body "chatId")
                        next-at (long-or-nil (g body "nextAt" "next-at"))
                        catalog-id (g body "catalogId" "catalog-id")
                        enabled (g body "enabled")
                        duration-h (long-or-nil (g body "durationHours" "duration-h" "durationH"))
                        agora (or (long-or-nil (g body "agoraMs" "agora"))
                                  (System/currentTimeMillis))]
                    (when (str/blank? chat-id)
                      (throw (err/error :invalid_query {:required ["chatId"]})))
                    (ok! ex (thematic/admin-schedule!
                             store {:chat-id chat-id
                                    :next-at (or next-at agora)
                                    :catalog-id catalog-id
                                    :enabled? (when (some? enabled) (boolean enabled))
                                    :duration-h duration-h
                                    :agora-ms agora})))

                  :else (throw (err/error :method_not_allowed {:method method})))

                (= path "/v1/thematic-events/cancel")
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          occ (g body "occurrenceId" "occurrence-id")]
                      (when (str/blank? occ)
                        (throw (err/error :invalid_query {:required ["occurrenceId"]})))
                      (ok! ex (thematic/cancel! store occ))))

                (contains? #{"/v1/missions" "/v1/missions/rewards"} path)
                (do (require-method! ex #{"GET"})
                    (let [chat (g qs "chatId") player (g qs "playerId")]
                      (when (or (str/blank? chat) (str/blank? player))
                        (throw (err/error :invalid_query {:required ["chatId" "playerId"]})))
                      (ok! ex (missions/read-missions store chat player
                                                      (not-empty (g qs "saveId")) {}))))

                (= path "/v1/missions/prepare")
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          chat (g body "chatId") player (g body "playerId")
                          slot (g body "saveId") fence (long-or-nil (g body "fenceGeneration"))]
                      (when (or (str/blank? chat) (str/blank? player)
                                (str/blank? slot) (nil? fence))
                        (throw (err/error :invalid_query
                                          {:required ["chatId" "playerId" "saveId" "fenceGeneration"]})))
                      (ok! ex (missions/prepare-missions!
                               store {:chat-id chat :player-id player :save-id slot
                                      :fence-generation fence} {}))))

                (= path "/v1/profile/friendship")
                (do (require-method! ex #{"GET"})
                    (let [chat (g qs "chatId") player (g qs "playerId") save (g qs "saveId") idx (long-or-nil (g qs "collectionIndex")) actor (header ex "X-Actor-Player-Id")]
                      (when (or (str/blank? chat) (str/blank? player) (str/blank? save) (nil? idx) (not= actor player))
                        (throw (err/error :invalid_query {})))
                      (ok! ex (ports/get-friendship store chat player save idx))))

                (= path "/v1/profile/titles")
                (do (require-method! ex #{"GET"})
                    (let [chat (g qs "chatId") player (g qs "playerId") save (g qs "saveId") actor (header ex "X-Actor-Player-Id")]
                      (when (or (str/blank? chat) (str/blank? player) (str/blank? save) (not= actor player)) (throw (err/error :invalid_query {})))
                      (ok! ex (ports/list-titles store chat player save))))

                (contains? #{"/v1/profile/title" "/v1/profile/character" "/v1/professor/send" "/v1/professor/cancel"
                             "/v1/professor/confirm" "/v1/professor/use"} path)
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex) chat (g body "chatId") player (g body "playerId") save (g body "saveId")
                          fence (long-or-nil (g body "fenceGeneration")) op (g body "operationId") actor (header ex "X-Actor-Player-Id")
                          indexes (or (long-list-or-nil (g body "collectionIndexes" "indexes"))
                                      (when-let [i (long-or-nil (g body "collectionIndex" "index"))]
                                        [i]))
                          req {:chat-id chat :player-id player :save-id save :fence-generation fence :operation-id op
                               :title-index (long-or-nil (g body "titleIndex"))
                               :trainer-character (g body "trainerCharacter")
                               :collection-index (first indexes)
                               :collection-indexes indexes
                               :token (g body "token") :now (long (or (long-or-nil (g body "now")) (System/currentTimeMillis)))}]
                      (when (or (str/blank? chat) (str/blank? player) (str/blank? save) (str/blank? op)
                                (nil? fence) (not= actor player)) (throw (err/error :invalid_query {})))
                      (ok! ex (with-operation! op #(case path
                        "/v1/profile/title" (ports/select-title! store req)
                        "/v1/profile/character" (ports/select-trainer-character! store req)
                        "/v1/professor/send" (ports/professor-send! store req)
                        "/v1/professor/cancel" (ports/professor-cancel! store req)
                        "/v1/professor/confirm" (ports/professor-confirm! store req)
                        (ports/professor-use! store req))))))

                (= path "/v1/professor/cards")
                (do (require-method! ex #{"GET"})
                    (let [chat (g qs "chatId") player (g qs "playerId") save (g qs "saveId") actor (header ex "X-Actor-Player-Id")]
                      (when (or (str/blank? chat) (str/blank? player) (str/blank? save) (not= actor player)) (throw (err/error :invalid_query {})))
                      (ok! ex (ports/professor-cards store chat player save))))

                (= path "/v1/trainer/retrospective")
                (do (require-method! ex #{"GET"})
                    (let [chat (g qs "chatId") player (g qs "playerId")
                          actor (header ex "X-Actor-Player-Id")]
                      (when (or (str/blank? chat) (str/blank? player) (not= actor player))
                        (throw (err/error :invalid_query {})))
                      (ok! ex (retrospective/summarize (d/db (:conn store)) chat player (g qs "year")))))

                (= path "/v1/trainer")
                (do (require-method! ex #{"GET"})
                    (let [chat-id (g qs "chatId")
                          player-id (g qs "playerId")]
                      (when (or (str/blank? chat-id) (str/blank? player-id))
                        (throw (err/error :invalid_query {:required ["chatId" "playerId"]})))
                      (ok! ex (reads/trainer store chat-id player-id))))

                (contains? #{"/v1/trades" "/v1/trades/accept" "/v1/trades/refuse"
                             "/v1/trades/cancel" "/v1/trades/complete"} path)
                (let [body (when (not= method "GET") (read-body ex))
                      src (if (= method "GET") qs body)
                      chat (g src "chatId") player (g src "playerId")
                      actor (header ex "X-Actor-Player-Id")
                      op (g src "operationId") trade-ref (g src "tradeId")
                      resolved (when (and (not (str/blank? chat)) (not (str/blank? trade-ref)))
                                 (ports/resolve-trade-id store chat trade-ref))
                      trade-id (or resolved trade-ref)
                      request (cond-> {:operation-id op :chat-id chat :player-id player
                                       :trade-id trade-id :save-id (g src "saveId")
                                       :fence-generation (long-or-nil (g src "fenceGeneration"))
                                       :now (long (or (long-or-nil (g src "now")) (System/currentTimeMillis)))}
                                (g src "pokemonA") (assoc :pokemon-a (g src "pokemonA"))
                                (g src "pokemonB") (assoc :pokemon-b (g src "pokemonB"))
                                (g src "pokemonAName") (assoc :pokemon-a-name (g src "pokemonAName"))
                                (g src "pokemonBName") (assoc :pokemon-b-name (g src "pokemonBName")))]
                  (if (and (= path "/v1/trades") (= method "GET"))
                    (do (require-method! ex #{"GET"})
                        (when (or (str/blank? chat) (str/blank? player)
                                  (str/blank? actor) (not= actor player))
                          (throw (err/error :invalid_query {})))
                        (ok! ex {:trades (ports/list-trades store chat player)}))
                    (do (require-method! ex #{"POST"})
                        (when (or (str/blank? chat) (str/blank? player) (str/blank? actor)
                                  (not= actor player) (str/blank? op)
                                  (and (not= path "/v1/trades") (str/blank? trade-ref))
                                  (and (not= path "/v1/trades") (str/blank? (str trade-id)))
                                  (nil? (:fence-generation request)))
                          (throw (err/error (if (and (not= path "/v1/trades")
                                                     (not (str/blank? trade-ref))
                                                     (nil? resolved)
                                                     (nil? (ports/get-trade store trade-ref)))
                                              :trade_not_found
                                              :invalid_query)
                                            {})))
                        (ok! ex
                             (if (= path "/v1/trades")
                               (ports/create-trade! store (assoc request
                                                                  :player-a (g src "playerA")
                                                                  :player-b (g src "playerB")
                                                                  :save-a (g src "saveA")
                                                                  :save-b (g src "saveB")
                                                                  :fence-a (long-or-nil (g src "fenceA"))
                                                                  :fence-b (long-or-nil (g src "fenceB"))))
                               (case path
                               "/v1/trades/accept" (ports/accept-trade! store request)
                               "/v1/trades/refuse" (ports/refuse-trade! store request)
                               "/v1/trades/cancel" (ports/cancel-trade! store request)
                               (ports/complete-trade! store request)))))))

                (= path "/v1/teams")
                (do (require-method! ex #{"GET"})
                    (let [chat (g qs "chatId") player (g qs "playerId") save (g qs "saveId")
                          actor (header ex "X-Actor-Player-Id")]
                      (when (or (str/blank? chat) (str/blank? player) (str/blank? save)
                                (not= actor player))
                        (throw (err/error :invalid_query {})))
                      (ok! ex (tx/list-named-teams store chat player save))))

                (= path "/v1/teams/csv")
                (do (require-method! ex #{"GET"})
                    (let [chat (g qs "chatId") player (g qs "playerId") save (g qs "saveId")
                          actor (header ex "X-Actor-Player-Id")]
                      (when (or (str/blank? chat) (str/blank? player) (str/blank? save)
                                (not= actor player))
                        (throw (err/error :invalid_query {})))
                      (ok! ex (reads/team-csv store chat player save))))

                (contains? #{"/v1/teams/save" "/v1/teams/use" "/v1/teams/delete"} path)
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex) chat (g body "chatId") player (g body "playerId")
                          save (g body "saveId") fence (long-or-nil (g body "fenceGeneration"))
                          op (g body "operationId") name (g body "name") actor (header ex "X-Actor-Player-Id")
                          req {:chat-id chat :player-id player :save-id save :fence-generation fence
                               :operation-id op :name name :indices (or (g body "indices") [])
                               :destination (g body "destination")}]
                      (when (or (str/blank? chat) (str/blank? player) (str/blank? save)
                                (nil? fence) (str/blank? op) (not= actor player)
                                (str/blank? name))
                        (throw (err/error :invalid_query {})))
                      (ok! ex
                           (case path
                             "/v1/teams/save" (tx/save-named-team! store req)
                             "/v1/teams/use" (tx/use-named-team! store req)
                             (tx/delete-named-team! store req)))))

                (= path "/v1/collection")
                (do (require-method! ex #{"GET"})
                    (let [chat-id (g qs "chatId")
                          player-id (g qs "playerId")
                          save-id (not-empty (g qs "saveId"))]
                      (when (or (str/blank? chat-id) (str/blank? player-id))
                        (throw (err/error :invalid_query {:required ["chatId" "playerId"]})))
                      (ok! ex (reads/collection store chat-id player-id save-id))))

                (= path "/v1/pokedex")
                (do (require-method! ex #{"GET"})
                    (let [chat-id (g qs "chatId")
                          player-id (g qs "playerId")
                          save-id (not-empty (g qs "saveId"))]
                      (when (or (str/blank? chat-id) (str/blank? player-id))
                        (throw (err/error :invalid_query {:required ["chatId" "playerId"]})))
                      (ok! ex (reads/pokedex store chat-id player-id save-id))))

                (= path "/v1/pokemon/ficha")
                (do (require-method! ex #{"GET"})
                    (let [chat-id (g qs "chatId")
                          player-id (g qs "playerId")
                          save-id (not-empty (g qs "saveId"))
                          idx (long-or-nil (g qs "collectionIndex" "idx" "index"))]
                      (when (or (str/blank? chat-id) (str/blank? player-id) (nil? idx))
                        (throw (err/error :invalid_query
                                          {:required ["chatId" "playerId" "collectionIndex"]})))
                      (ok! ex (reads/pokemon-ficha store chat-id player-id save-id idx))))

                (= path "/v1/active-save")
                (do (require-method! ex #{"GET"})
                    (let [chat-id (g qs "chatId")
                          player-id (g qs "playerId")
                          view (g qs "view")]
                      (when (or (str/blank? chat-id) (str/blank? player-id))
                        (throw (err/error :invalid_query {:required ["chatId" "playerId"]})))
                      (case view
                        nil (ok! ex (reads/active-save store chat-id player-id))
                        "writer" (ok! ex (reads/active-writer store chat-id player-id))
                        (throw (err/error :invalid_query {:field "view"})))))

                (= path "/v1/saves")
                (do (require-method! ex #{"GET"})
                    (let [chat-id (g qs "chatId")
                          player-id (g qs "playerId")]
                      (when (or (str/blank? chat-id) (str/blank? player-id))
                        (throw (err/error :invalid_query {:required ["chatId" "playerId"]})))
                      (ok! ex (tx/list-saves store chat-id player-id))))

                (= path "/v1/saves/create")
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          chat-id (g body "chatId" "chat-id")
                          player-id (g body "playerId" "player-id")
                          save-id (g body "saveId" "save-id")
                          display-name (g body "displayName" "display-name")
                          operation-id (g body "operationId" "operation-id")]
                      ;; saveId opcional: servidor aloca próximo slot livre.
                      (when (or (str/blank? chat-id) (str/blank? player-id)
                                (str/blank? operation-id))
                        (throw (err/error :invalid_query
                                          {:required ["chatId" "playerId" "operationId"]})))
                      (ok! ex (with-operation! operation-id
                                #(tx/create-save-slot!
                                  store {:chat-id chat-id :player-id player-id
                                         :save-id save-id :display-name display-name
                                         :operation-id operation-id})))))

                (= path "/v1/saves/rename")
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          chat-id (g body "chatId" "chat-id")
                          player-id (g body "playerId" "player-id")
                          save-id (g body "saveId" "save-id")
                          display-name (g body "displayName" "display-name")
                          operation-id (g body "operationId" "operation-id")
                          fence (long-or-nil (g body "expectedFenceGeneration"
                                                   "expected-fence-generation"))]
                      (when (or (str/blank? chat-id) (str/blank? player-id)
                                (str/blank? save-id) (str/blank? display-name)
                                (str/blank? operation-id))
                        (throw (err/error :invalid_query
                                          {:required ["chatId" "playerId" "saveId"
                                                      "displayName" "operationId"]})))
                      (ok! ex (with-operation! operation-id
                                #(tx/rename-save!
                                  store {:chat-id chat-id :player-id player-id
                                         :save-id save-id :display-name display-name
                                         :expected-fence-generation fence
                                         :operation-id operation-id})))))

                (= path "/v1/recovery/available")
                (do (require-method! ex #{"GET"})
                    (let [chat-id (g qs "chatId")
                          player-id (g qs "playerId")
                          catalog (or recovery-catalog
                                      (recovery-catalog/load-catalog {}))]
                      (when (or (str/blank? chat-id) (str/blank? player-id))
                        (throw (err/error :invalid_query {:required ["chatId" "playerId"]})))
                      (ok! ex (recovery-catalog/discover catalog chat-id player-id))))

                (= path "/v1/recovery/request")
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          chat-id (g body "chatId" "chat-id")
                          player-id (g body "playerId" "player-id")
                          choice (g body "choice" "selection")
                          catalog (or recovery-catalog
                                      (throw (err/error :recovery_catalog_unavailable {})))]
                      (when (or (str/blank? chat-id) (str/blank? player-id) (str/blank? choice))
                        (throw (err/error :invalid_query
                                          {:required ["chatId" "playerId" "choice"]})))
                      (try
                        (ok! ex (recovery-catalog/register-request!
                                 catalog {:chat-id chat-id :player-id player-id :choice choice}))
                        (catch clojure.lang.ExceptionInfo e
                          (let [msg (ex-message e)]
                            (cond
                              (re-find #"recovery_selection_invalid" msg)
                              (throw (err/error :recovery_selection_invalid (ex-data e)))
                              (re-find #"recovery_save_not_found" msg)
                              (throw (err/error :recovery_save_not_found (ex-data e)))
                              :else (throw e)))))))

                (= path "/v1/recovery/confirm")
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          chat-id (g body "chatId" "chat-id")
                          player-id (g body "playerId" "player-id")
                          request-id (g body "requestId" "request-id")
                          token (g body "confirmationToken" "confirmation-token")
                          catalog (or recovery-catalog
                                      (throw (err/error :recovery_catalog_unavailable {})))]
                      (when (or (str/blank? chat-id) (str/blank? player-id))
                        (throw (err/error :invalid_query {:required ["chatId" "playerId"]})))
                      (ok! ex (recovery-catalog/player-confirm!
                               catalog {:chat-id chat-id
                                        :player-id player-id
                                        :request-id request-id
                                        :confirmation-token token}))))

                (= path "/v1/recovery/status")
                (do (require-method! ex #{"GET"})
                    (let [chat-id (g qs "chatId")
                          player-id (g qs "playerId")
                          request-id (g qs "requestId")
                          catalog (or recovery-catalog
                                      (recovery-catalog/load-catalog {}))
                          st (recovery-catalog/request-status catalog chat-id player-id request-id)]
                      (when (or (str/blank? chat-id) (str/blank? player-id))
                        (throw (err/error :invalid_query {:required ["chatId" "playerId"]})))
                      (ok! ex (or st {:status "none"}))))

                (= path "/v1/recovery/import")
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          request-id (g body "requestId" "request-id")
                          import-token (or (header ex "X-Recovery-Import-Token")
                                           (g body "importToken" "import-token"))
                          batch (g body "importBatchId" "import-batch-id")
                          catalog (or recovery-catalog
                                      (throw (err/error :recovery_catalog_unavailable {})))]
                      (when (str/blank? request-id)
                        (throw (err/error :invalid_query {:required ["requestId"]})))
                      (ok! ex (recovery-catalog/admin-import!
                               catalog store
                               {:request-id request-id
                                :import-token import-token
                                :import-batch-id batch}))))

                (= path "/v1/trainer/ensure")
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          chat-id (g body "chatId" "chat-id")
                          player-id (g body "playerId" "player-id")]
                      (when (or (str/blank? chat-id) (str/blank? player-id))
                        (throw (err/error :invalid_query {:required ["chatId" "playerId"]})))
                      (ok! ex (tx/ensure-trainer! store {:chat-id chat-id :player-id player-id}))))

                (= path "/v1/onboarding")
                (do (require-method! ex #{"GET"})
                    (let [chat-id (g qs "chatId")
                          player-id (g qs "playerId")]
                      (when (or (str/blank? chat-id) (str/blank? player-id))
                        (throw (err/error :invalid_query {:required ["chatId" "playerId"]})))
                      (ok! ex (tx/onboarding-status store chat-id player-id))))

                (= path "/v1/onboarding/start")
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          chat-id (g body "chatId" "chat-id")
                          player-id (g body "playerId" "player-id")
                          operation-id (g body "operationId" "operation-id")]
                      (when (or (str/blank? chat-id) (str/blank? player-id))
                        (throw (err/error :invalid_query {:required ["chatId" "playerId"]})))
                      (ok! ex (with-operation! (or operation-id
                                                   (str "onboard-start:" chat-id "|" player-id))
                                #(tx/start-journey!
                                  store {:chat-id chat-id
                                         :player-id player-id
                                         :operation-id (or operation-id
                                                           (str "onboard-kit:" chat-id "|" player-id))})))))

                (= path "/v1/onboarding/kit")
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          chat-id (g body "chatId" "chat-id")
                          player-id (g body "playerId" "player-id")
                          operation-id (g body "operationId" "operation-id")]
                      (when (or (str/blank? chat-id) (str/blank? player-id) (str/blank? operation-id))
                        (throw (err/error :invalid_query
                                          {:required ["chatId" "playerId" "operationId"]})))
                      (ok! ex (with-operation! operation-id
                                #(tx/claim-starter-kit!
                                  store {:chat-id chat-id
                                         :player-id player-id
                                         :operation-id operation-id})))))

                (= path "/v1/bag/kit")
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          chat-id (g body "chatId" "chat-id")
                          player-id (g body "playerId" "player-id")
                          operation-id (g body "operationId" "operation-id")]
                      (when (or (str/blank? chat-id) (str/blank? player-id) (str/blank? operation-id))
                        (throw (err/error :invalid_query
                                          {:required ["chatId" "playerId" "operationId"]})))
                      (ok! ex (with-operation! operation-id
                                #(tx/claim-starter-kit!
                                  store {:chat-id chat-id
                                         :player-id player-id
                                         :operation-id operation-id})))))

                (= path "/v1/bag/daily")
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          chat-id (g body "chatId" "chat-id")
                          player-id (g body "playerId" "player-id")
                          operation-id (g body "operationId" "operation-id")
                          dia (g body "dia" "day")
                          timezone (g body "timezone")]
                      (when (or (str/blank? chat-id) (str/blank? player-id) (str/blank? operation-id))
                        (throw (err/error :invalid_query
                                          {:required ["chatId" "playerId" "operationId"]})))
                      (ok! ex (with-operation! operation-id
                                #(tx/claim-bag-daily!
                                  store (cond-> {:chat-id chat-id
                                                 :player-id player-id
                                                 :operation-id operation-id}
                                          (not (str/blank? dia)) (assoc :dia dia)
                                          (not (str/blank? timezone)) (assoc :timezone timezone)))))))

                (= path "/v1/onboarding/starter")
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          chat-id (g body "chatId" "chat-id")
                          player-id (g body "playerId" "player-id")
                          operation-id (g body "operationId" "operation-id")
                          choice (or (g body "choice") (g body "starter")
                                     (g body "species") (g body "index"))]
                      (when (or (str/blank? chat-id) (str/blank? player-id)
                                (str/blank? operation-id) (nil? choice))
                        (throw (err/error :invalid_query
                                          {:required ["chatId" "playerId" "operationId" "choice"]})))
                      (ok! ex (with-operation! operation-id
                                #(tx/choose-starter!
                                  store {:chat-id chat-id
                                         :player-id player-id
                                         :operation-id operation-id
                                         :choice (str choice)})))))

                (= path "/v1/saves/activate")
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          chat-id (g body "chatId" "chat-id")
                          player-id (g body "playerId" "player-id")
                          save-id (g body "saveId" "save-id")
                          expected (long-or-nil (g body "expectedFenceGeneration"
                                                   "expected-fence-generation"))]
                      (when (or (str/blank? chat-id) (str/blank? player-id) (str/blank? save-id))
                        (throw (err/error :invalid_query
                                          {:required ["chatId" "playerId" "saveId"]})))
                      (ok! ex (tx/activate-save!
                               store {:chat-id chat-id
                                      :player-id player-id
                                      :save-id save-id
                                      :expected-fence-generation expected}))))

                (= path "/v1/rewards/coins")
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          chat-id (g body "chatId" "chat-id")
                          player-id (g body "playerId" "player-id")
                          save-id (g body "saveId" "save-id")
                          fence (long-or-nil (g body "fenceGeneration" "fence-generation"))
                          operation-id (g body "operationId" "operation-id")
                          coins-delta (long-or-nil (g body "coinsDelta" "coins-delta"))]
                      (when (or (str/blank? chat-id) (str/blank? player-id)
                                (str/blank? save-id) (str/blank? operation-id)
                                (nil? fence) (nil? coins-delta))
                        (throw (err/error :invalid_query
                                          {:required ["chatId" "playerId" "saveId"
                                                      "fenceGeneration" "operationId"
                                                      "coinsDelta"]})))
                      (ok! ex (with-operation! operation-id
                                #(credit-coins!
                                  store {:chat-id chat-id
                                         :player-id player-id
                                         :save-id save-id
                                         :fence-generation fence
                                         :operation-id operation-id
                                         :coins-delta coins-delta})))))

                (str/starts-with? path "/v1/operations/")
                (do (require-method! ex #{"GET"})
                    (let [op-id (URLDecoder/decode
                                 (.substring path (count "/v1/operations/"))
                                 StandardCharsets/UTF_8)
                          chat-id (g qs "chatId")
                          player-id (g qs "playerId")]
                      (when (or (str/blank? op-id) (str/includes? op-id "/"))
                        (throw (err/error :invalid_query {:required ["operationId"]})))
                      (when (or (str/blank? chat-id) (str/blank? player-id))
                        (throw (err/error :invalid_query
                                          {:required ["chatId" "playerId"]})))
                      (let [receipt (tx/get-operation store op-id chat-id player-id)]
                        (ok! ex (if (map? (get-in receipt [:summary :result]))
                                  (update-in receipt [:summary :result] mission-economy/dto)
                                  receipt)))))

                (= path "/v1/encounter")
                (do (require-method! ex #{"GET"})
                    (let [chat-id (g qs "chatId")
                          player-id (g qs "playerId")]
                      (when (or (str/blank? chat-id) (str/blank? player-id))
                        (throw (err/error :invalid_query {:required ["chatId" "playerId"]})))
                      (ok! ex (reads/active-encounter store chat-id player-id))))

                (= path "/v1/hunt/plan")
                (do (require-method! ex #{"GET"})
                    (let [chat-id (g qs "chatId")
                          player-id (g qs "playerId")
                          area-id (not-empty (g qs "areaId"))
                          agora (long-or-nil (g qs "agoraMs"))
                          roll-tipos (long-or-nil (g qs "rollTipos"))
                          roll-surto (long-or-nil (g qs "rollSurto"))]
                      (when (or (str/blank? chat-id) (str/blank? player-id))
                        (throw (err/error :invalid_query {:required ["chatId" "playerId"]})))
                      (ok! ex (reads/hunt-plan
                               store chat-id player-id
                               (cond-> {:area-id area-id}
                                 (some? agora) (assoc :agora-ms agora)
                                 (and allow-test-rng? (some? roll-tipos))
                                 (assoc :roll-tipos roll-tipos)
                                 (and allow-test-rng? (some? roll-surto))
                                 (assoc :roll-surto roll-surto))))))

                (= path "/v1/hunt/start")
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          chat-id (g body "chatId" "chat-id")
                          player-id (g body "playerId" "player-id")
                          save-id (g body "saveId" "save-id")
                          fence (long-or-nil (g body "fenceGeneration" "fence-generation"))
                          operation-id (g body "operationId" "operation-id")
                          area-id (g body "areaId" "area-id")
                          tipos (or (g body "tiposEncontro" "tipos-encontro") [])
                          surto? (boolean (g body "surto" "surto?"))
                          poder (long-or-nil (g body "poderAlvo" "poder-alvo"))
                          candidates (or (g body "candidates") [])
                          shiny-roll (long-or-nil (g body "shinyRoll" "shiny-roll"))
                          clima-id (g body "climaId" "clima-id")
                          agora (long-or-nil (g body "agoraMs" "agora-ms"))
                          battle-id (g body "battleId" "battle-id")]
                      (when (or (str/blank? chat-id) (str/blank? player-id)
                                (str/blank? save-id) (str/blank? operation-id)
                                (nil? fence))
                        (throw (err/error :invalid_query
                                          {:required ["chatId" "playerId" "saveId"
                                                      "fenceGeneration" "operationId"]})))
                      (ok! ex (with-operation! operation-id
                                #(tx/start-hunt!
                                  store (cond-> {:chat-id chat-id
                                                 :player-id player-id
                                                 :save-id save-id
                                                 :fence-generation fence
                                                 :operation-id operation-id
                                                 :area-id area-id
                                                 :tipos-encontro tipos
                                                 :surto? surto?
                                                 :poder-alvo poder
                                                 :candidates candidates
                                                 :clima-id clima-id
                                                 :allow-test-rng allow-test-rng?}
                                          battle-id (assoc :battle-id battle-id)
                                          (some? agora) (assoc :agora-ms agora)
                                          (and allow-test-rng? (some? shiny-roll))
                                          (assoc :shiny-roll shiny-roll)))))))

                (= path "/v1/encounter/capture")
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          chat-id (g body "chatId" "chat-id")
                          player-id (g body "playerId" "player-id")
                          save-id (g body "saveId" "save-id")
                          fence (long-or-nil (g body "fenceGeneration" "fence-generation"))
                          operation-id (g body "operationId" "operation-id")
                          bola (g body "bola" "ball")
                          battle-id (g body "battleId" "battle-id")
                          roll (long-or-nil (g body "roll"))
                          fuga-roll (long-or-nil (g body "fugaRoll" "fuga-roll"))
                          frambo? (boolean (or (g body "frambo") (g body "useFrambo")
                                               (g body "use-frambo")))]
                      (when (or (str/blank? chat-id) (str/blank? player-id)
                                (str/blank? save-id) (str/blank? operation-id)
                                (nil? fence) (str/blank? bola))
                        (throw (err/error :invalid_query
                                          {:required ["chatId" "playerId" "saveId"
                                                      "fenceGeneration" "operationId"
                                                      "bola"]})))
                      (ok! ex (with-operation! operation-id
                                #(tx/attempt-encounter-capture!
                                  store (cond-> {:chat-id chat-id
                                                 :player-id player-id
                                                 :save-id save-id
                                                 :fence-generation fence
                                                 :operation-id operation-id
                                                 :bola bola}
                                          battle-id (assoc :battle-id battle-id)
                                          frambo? (assoc :frambo true)
                                          (some? roll) (assoc :roll roll)
                                          (some? fuga-roll) (assoc :fuga-roll fuga-roll)))))))

                (= path "/v1/encounter/release")
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          chat-id (g body "chatId" "chat-id")
                          player-id (g body "playerId" "player-id")
                          save-id (g body "saveId" "save-id")
                          fence (long-or-nil (g body "fenceGeneration" "fence-generation"))
                          operation-id (g body "operationId" "operation-id")
                          battle-id (g body "battleId" "battle-id")]
                      (when (or (str/blank? chat-id) (str/blank? player-id)
                                (str/blank? save-id) (str/blank? operation-id)
                                (nil? fence))
                        (throw (err/error :invalid_query
                                          {:required ["chatId" "playerId" "saveId"
                                                      "fenceGeneration" "operationId"]})))
                      (ok! ex (with-operation! operation-id
                                #(tx/encounter-release!
                                  store (cond-> {:chat-id chat-id
                                                 :player-id player-id
                                                 :save-id save-id
                                                 :fence-generation fence
                                                 :operation-id operation-id}
                                          battle-id (assoc :battle-id battle-id)))))))

                (= path "/v1/encounter/frambo")
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          chat-id (g body "chatId" "chat-id")
                          player-id (g body "playerId" "player-id")
                          save-id (g body "saveId" "save-id")
                          fence (long-or-nil (g body "fenceGeneration" "fence-generation"))
                          operation-id (g body "operationId" "operation-id")
                          battle-id (g body "battleId" "battle-id")
                          frambo-item (g body "framboItem" "frambo-item")]
                      (when (or (str/blank? chat-id) (str/blank? player-id)
                                (str/blank? save-id) (str/blank? operation-id)
                                (nil? fence))
                        (throw (err/error :invalid_query
                                          {:required ["chatId" "playerId" "saveId"
                                                      "fenceGeneration" "operationId"]})))
                      (ok! ex (with-operation! operation-id
                                #(tx/encounter-frambo-prepare!
                                  store (cond-> {:chat-id chat-id
                                                 :player-id player-id
                                                 :save-id save-id
                                                 :fence-generation fence
                                                 :operation-id operation-id}
                                          battle-id (assoc :battle-id battle-id)
                                          frambo-item (assoc :frambo-item frambo-item)))))))

                (= path "/v1/battles/start")
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          chat-id (g body "chatId" "chat-id")
                          player-id (g body "playerId" "player-id")
                          save-id (g body "saveId" "save-id")
                          fence (long-or-nil (g body "fenceGeneration" "fence-generation"))
                          operation-id (g body "operationId" "operation-id")
                          battle-id (g body "battleId" "battle-id")
                          pokemon-x (or (g body "pokemonX" "pokemon-x") {})
                          pokemon-o (or (g body "pokemonO" "pokemon-o") {})
                          hp-x (long-or-nil (g body "hpX" "hp-x"))
                          hp-o (long-or-nil (g body "hpO" "hp-o"))
                          collection-index (long-or-nil (g body "collectionIndex"
                                                           "collection-index"))]
                      (when (or (str/blank? chat-id) (str/blank? player-id)
                                (str/blank? save-id) (str/blank? operation-id)
                                (nil? fence))
                        (throw (err/error :invalid_query
                                          {:required ["chatId" "playerId" "saveId"
                                                      "fenceGeneration" "operationId"]})))
                      (ok! ex (with-operation! operation-id
                                #(tx/start-wild-battle!
                                  store (cond-> {:chat-id chat-id
                                                 :player-id player-id
                                                 :save-id save-id
                                                 :fence-generation fence
                                                 :operation-id operation-id
                                                 :pokemon-x pokemon-x
                                                 :pokemon-o pokemon-o}
                                          battle-id (assoc :battle-id battle-id)
                                          (some? hp-x) (assoc :hp-x hp-x)
                                          (some? hp-o) (assoc :hp-o hp-o)
                                          (some? collection-index)
                                          (assoc :collection-index collection-index)))))))

                (= path "/v1/battles/turn")
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          chat-id (g body "chatId" "chat-id")
                          player-id (g body "playerId" "player-id")
                          save-id (g body "saveId" "save-id")
                          fence (long-or-nil (g body "fenceGeneration" "fence-generation"))
                          operation-id (g body "operationId" "operation-id")
                          battle-id (g body "battleId" "battle-id")
                          expected (long-or-nil (g body "expectedTurnIndex"
                                                   "expected-turn-index"))
                          action (g body "action")
                          move-index (long-or-nil (g body "moveIndex" "move-index"))
                          item-id (g body "itemId" "item-id")
                          rng (test-rng body allow-test-rng?)]
                      (when (or (str/blank? chat-id) (str/blank? player-id)
                                (str/blank? save-id) (str/blank? operation-id)
                                (nil? fence) (str/blank? battle-id)
                                (nil? expected) (str/blank? action))
                        (throw (err/error :invalid_query
                                          {:required ["chatId" "playerId" "saveId"
                                                      "fenceGeneration" "operationId"
                                                      "battleId" "expectedTurnIndex"
                                                      "action"]})))
                      (ok! ex (with-operation! operation-id
                                #(tx/confirm-battle-turn!
                                  store (cond-> {:chat-id chat-id
                                                 :player-id player-id
                                                 :save-id save-id
                                                 :fence-generation fence
                                                 :operation-id operation-id
                                                 :battle-id battle-id
                                                 :expected-turn-index expected
                                                 :action (keyword action)}
                                          (map? rng) (assoc :rng rng)
                                          (some? move-index)
                                          (assoc :move-index move-index)
                                          (not (str/blank? item-id))
                                          (assoc :item-id item-id)))))))

                (= path "/v1/gyms")
                (do (require-method! ex #{"GET"})
                    (let [chat-id (g qs "chatId")
                          player-id (g qs "playerId")
                          agora (long-or-nil (g qs "agoraMs" "agora"))]
                      (when (or (str/blank? chat-id) (str/blank? player-id))
                        (throw (err/error :invalid_query {:required ["chatId" "playerId"]})))
                      (ok! ex (reads/gyms-overview store chat-id player-id
                                                   {:agora-ms agora}))))

                (= path "/v1/gyms/team")
                (cond
                  (= method "GET")
                  (let [chat-id (g qs "chatId")
                        player-id (g qs "playerId")]
                    (when (or (str/blank? chat-id) (str/blank? player-id))
                      (throw (err/error :invalid_query {:required ["chatId" "playerId"]})))
                    (ok! ex (reads/gym-team store chat-id player-id)))

                  (= method "POST")
                  (let [body (read-body ex)
                        chat-id (g body "chatId")
                        player-id (g body "playerId")
                        save-id (g body "saveId")
                        fence (long-or-nil (g body "fenceGeneration" "fence-generation"))
                        indices (g body "indices")
                        gym-id (g body "gymId" "gym-id")
                        save-only? (true? (g body "saveOnly" "save-only"))]
                    (when (or (str/blank? chat-id) (str/blank? player-id)
                              (str/blank? save-id) (nil? fence))
                      (throw (err/error :invalid_query
                                        {:required ["chatId" "playerId" "saveId" "fenceGeneration"]})))
                    (ok! ex (tx/set-gym-team!
                             store {:chat-id chat-id
                                    :player-id player-id
                                    :save-id save-id
                                    :fence-generation fence
                                    :indices indices
                                    :gym-id gym-id
                                    :save-only? save-only?})))

                  :else
                  (throw (err/error :method_not_allowed {:method method})))

                (= path "/v1/gyms/ranking")
                (do (require-method! ex #{"GET"})
                    (let [chat-id (g qs "chatId") player-id (g qs "playerId")
                          gym-id (g qs "gymId" "gym-id") actor (header ex "X-Actor-Player-Id")
                          agora (long-or-nil (g qs "agoraMs" "agora"))]
                      (when (or (str/blank? chat-id) (str/blank? player-id)
                                (str/blank? gym-id) (not= actor player-id))
                        (throw (err/error :invalid_query
                                          {:required ["chatId" "playerId" "gymId"]})))
                      (ok! ex (reads/gym-ranking store chat-id player-id gym-id
                                                 {:agora-ms agora}))))

                (= path "/v1/gyms/history")
                (do (require-method! ex #{"GET"})
                    (let [chat-id (g qs "chatId") player-id (g qs "playerId")
                          gym-id (g qs "gymId" "gym-id") actor (header ex "X-Actor-Player-Id")]
                      (when (or (str/blank? chat-id) (str/blank? player-id)
                                (str/blank? gym-id) (not= actor player-id))
                        (throw (err/error :invalid_query
                                          {:required ["chatId" "playerId" "gymId"]})))
                      (ok! ex (reads/gym-history store chat-id player-id gym-id))))

                (= path "/v1/gyms/heal")
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          chat-id (g body "chatId")
                          player-id (g body "playerId")
                          save-id (g body "saveId")
                          fence (long-or-nil (g body "fenceGeneration" "fence-generation"))
                          operation-id (g body "operationId")
                          gym-id (g body "gymId" "gym-id")
                          indice (long-or-nil (g body "indice" "index"))
                          item (g body "item" "itemId")
                          agora (long-or-nil (g body "agoraMs" "agora"))]
                      (when (or (str/blank? chat-id) (str/blank? player-id)
                                (str/blank? save-id) (nil? fence)
                                (str/blank? operation-id) (str/blank? gym-id)
                                (nil? indice) (str/blank? (str item)))
                        (throw (err/error :invalid_query
                                          {:required ["chatId" "playerId" "saveId"
                                                      "fenceGeneration" "operationId"
                                                      "gymId" "indice" "item"]})))
                      (ok! ex (with-operation! operation-id
                                #(tx/heal-gym-motivation!
                                  store (cond-> {:chat-id chat-id
                                                 :player-id player-id
                                                 :save-id save-id
                                                 :fence-generation fence
                                                 :operation-id operation-id
                                                 :gym-id gym-id
                                                 :indice indice
                                                 :item item}
                                          (some? agora) (assoc :agora-ms agora)))))))

                (= path "/v1/gyms/challenge")
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          chat-id (g body "chatId")
                          player-id (g body "playerId")
                          save-id (g body "saveId")
                          fence (long-or-nil (g body "fenceGeneration" "fence-generation"))
                          operation-id (g body "operationId")
                          gym-id (g body "gymId" "gym-id")
                          candidates (or (g body "candidates") [])
                          nome (g body "nome" "name")
                          battle-id (g body "battleId" "battle-id")
                          agora (long-or-nil (g body "agoraMs" "agora"))
                          dia (g body "dia" "day")
                          modo (g body "modo" "mode")]
                      (when (or (str/blank? chat-id) (str/blank? player-id)
                                (str/blank? save-id) (nil? fence)
                                (str/blank? operation-id) (str/blank? gym-id))
                        (throw (err/error :invalid_query
                                          {:required ["chatId" "playerId" "saveId"
                                                      "fenceGeneration" "operationId"
                                                      "gymId"]})))
                      (ok! ex (with-operation! operation-id
                                #(tx/start-gym-challenge!
                                  store (cond-> {:chat-id chat-id
                                                 :player-id player-id
                                                 :save-id save-id
                                                 :fence-generation fence
                                                 :operation-id operation-id
                                                 :gym-id gym-id
                                                 :candidates candidates}
                                          nome (assoc :nome nome)
                                          battle-id (assoc :battle-id battle-id)
                                          (some? agora) (assoc :agora-ms agora)
                                          modo (assoc :modo modo)
                                          dia (assoc :dia dia)))))))

                (= path "/v1/gyms/abandon")
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          chat-id (g body "chatId")
                          player-id (g body "playerId")
                          save-id (g body "saveId")
                          fence (long-or-nil (g body "fenceGeneration" "fence-generation"))
                          operation-id (g body "operationId")
                          gym-id (g body "gymId" "gym-id")
                          nome (g body "nome" "name")]
                      (when (or (str/blank? chat-id) (str/blank? player-id)
                                (str/blank? save-id) (nil? fence)
                                (str/blank? operation-id) (str/blank? gym-id))
                        (throw (err/error :invalid_query
                                          {:required ["chatId" "playerId" "saveId"
                                                      "fenceGeneration" "operationId" "gymId"]})))
                      (ok! ex (with-operation! operation-id
                                #(tx/abandon-gym!
                                  store {:chat-id chat-id :player-id player-id
                                         :save-id save-id :fence-generation fence
                                         :operation-id operation-id :gym-id gym-id
                                         :nome nome})))))

                (= path "/v1/league/status")
                (do (require-method! ex #{"GET"})
                    (let [chat-id (g qs "chatId")
                          player-id (g qs "playerId")
                          agora (long-or-nil (g qs "agoraMs" "agora"))]
                      (when (or (str/blank? chat-id) (str/blank? player-id))
                        (throw (err/error :invalid_query {:required ["chatId" "playerId"]})))
                      (ok! ex (reads/league-status store chat-id player-id {:agora-ms agora}))))

                (= path "/v1/champion/resign")
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          chat-id (g body "chatId")
                          player-id (g body "playerId")
                          save-id (g body "saveId")
                          fence (long-or-nil (g body "fenceGeneration" "fence-generation"))
                          operation-id (g body "operationId")]
                      (when (or (str/blank? chat-id) (str/blank? player-id)
                                (str/blank? save-id) (nil? fence)
                                (str/blank? operation-id))
                        (throw (err/error :invalid_query
                                          {:required ["chatId" "playerId" "saveId"
                                                      "fenceGeneration" "operationId"]})))
                      (ok! ex (with-operation! operation-id
                                #(tx/resign-championship!
                                  store {:chat-id chat-id :player-id player-id
                                         :save-id save-id :fence-generation fence
                                         :operation-id operation-id})))))

                (= path "/v1/gym-seasons/tick")
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          agora (long-or-nil (g body "agoraMs" "agora"))]
                      (ok! ex (tx/tick-gym-seasons! store {:agora-ms agora}))))

                (= path "/v1/gyms/npc-roll")
                (do (require-method! ex #{"GET"})
                    (let [gym-id (g qs "gymId")
                          seed (or (g qs "seed") (g qs "operationId") "")]
                      (when (str/blank? gym-id)
                        (throw (err/error :invalid_query {:required ["gymId"]})))
                      (ok! ex (reads/gym-npc-roll gym-id seed))))

                (str/starts-with? path "/v1/gyms/")
                (do (require-method! ex #{"GET"})
                    (let [gym-id (subs path (count "/v1/gyms/"))
                          chat-id (g qs "chatId")
                          player-id (g qs "playerId")
                          agora (long-or-nil (g qs "agoraMs" "agora"))]
                      (when (or (str/blank? chat-id) (str/blank? player-id)
                                (str/blank? gym-id)
                                (#{"team" "heal" "challenge" "npc-roll"} gym-id))
                        (throw (err/error :invalid_query
                                          {:required ["chatId" "playerId" "gymId"]})))
                      (ok! ex (reads/gym-detail store chat-id player-id gym-id
                                                {:agora-ms agora}))))

                (= path "/v1/events/pending")
                (do (require-method! ex #{"GET"})
                    (let [limit (or (long-or-nil (g qs "limit")) 50)
                          half (max 1 (quot (long limit) 2))
                          ;; Não deixe ovos bloqueados ocuparem todo o lote da fila.
                          ;; O Node ainda revalida os bloqueios antes de entregar.
                          blocks (resolve-blocked-chat-ids platform-store [])
                          auto-events (or (raid-auto/pending-events
                                           store {:limit half
                                                  :blocked-chat-ids (when (:ok blocks) (:ids blocks))}) [])
                          idle-events (or (ports/list-battle-idle-notifications
                                           store {:limit half}) [])
                          ;; Normaliza idle (:text/:texto) e auto (:texto) no mesmo shape.
                          norm-auto
                          (mapv (fn [e]
                                  (cond-> {:id (:id e)
                                           :chatId (:chat-id e)
                                           :texto (:texto e)
                                           :kind (:kind e)
                                           :createdAt (:created-at e)
                                           :source "pokemon-outbox"}
                                    (or (:player-id e) (:playerId e))
                                    (assoc :playerId (or (:player-id e) (:playerId e)))
                                    (or (:egg-id e) (:eggId e))
                                    (assoc :eggId (or (:egg-id e) (:eggId e)))
                                    (or (:hatch-id e) (:hatchId e))
                                    (assoc :hatchId (or (:hatch-id e) (:hatchId e)))
                                    (or (:save-id e) (:saveId e))
                                    (assoc :saveId (or (:save-id e) (:saveId e)))
                                    (map? (:media e))
                                    (assoc :media
                                           (cond-> {:nome (get-in e [:media :nome])
                                                    :species (get-in e [:media :species])
                                                    :imagem (get-in e [:media :imagem])
                                                    :categoria (get-in e [:media :categoria])
                                                    :ginasio (get-in e [:media :ginasio])}
                                             (get-in e [:media :tipo])
                                             (assoc :tipo (get-in e [:media :tipo]))
                                             (seq (get-in e [:media :tipos]))
                                             (assoc :tipos (get-in e [:media :tipos]))))
                                    (map? (:raid e))
                                    (assoc :raid (:raid e))
                                    (seq (:mentions e))
                                    (assoc :mentions (vec (:mentions e)))))
                                auto-events)
                          norm-idle
                          (mapv (fn [e]
                                  (cond-> {:id (:id e)
                                           :chatId (or (:chatId e) (:chat-id e))
                                           :texto (or (:texto e) (:text e))
                                           :text (or (:text e) (:texto e))
                                           :kind (:kind e)
                                           :createdAt (or (:createdAt e) (:created-at e))
                                           :source "battle-notify"}
                                    (:playerId e) (assoc :playerId (:playerId e))
                                    (:battleId e) (assoc :battleId (:battleId e))
                                    (map? (:payload e)) (assoc :payload (:payload e))
                                    (map? (:raid e)) (assoc :raid (:raid e))
                                    (seq (:mentions e)) (assoc :mentions (vec (:mentions e)))))
                                idle-events)
                          events (->> (concat norm-auto norm-idle)
                                      (sort-by #(long (or (:createdAt %) 0)))
                                      (take limit)
                                      vec)]
                      (ok! ex {:ok true :events events})))

                (and (str/starts-with? path "/v1/events/")
                     (str/ends-with? path "/ack"))
                (do (require-method! ex #{"POST"})
                    (let [raw-id (subs path (count "/v1/events/")
                                       (- (count path) (count "/ack")))
                          id (try (URLDecoder/decode raw-id StandardCharsets/UTF_8)
                                  (catch Exception _ raw-id))
                          body (read-body ex)
                          agora (or (long-or-nil (g body "agoraMs" "agora"))
                                    (System/currentTimeMillis))]
                      (when (str/blank? id)
                        (throw (err/error :invalid_query {:required ["eventId"]})))
                      (ok! ex
                           (if (or (str/starts-with? id "battle-idle-notify|")
                                   (str/starts-with? id "raid-turn-skip-notify|")
                                   (str/starts-with? id "battle-leave-notify|"))
                             (assoc (ports/ack-battle-idle-notification! store id) :ok true)
                             (raid-auto/ack-event! store id agora)))))

                (= path "/v1/raids/auto/schedule")
                (do (case method
                      "GET"
                      (let [chat-id (g qs "chatId")
                            agora (or (long-or-nil (g qs "agoraMs" "agora"))
                                      (System/currentTimeMillis))]
                        (when (str/blank? chat-id)
                          (throw (err/error :invalid_query {:required ["chatId"]})))
                        (ok! ex {:schedule
                                 (raid-auto/schedule-view store chat-id agora {})}))
                      "PUT"
                      (let [body (read-body ex)
                            chat-id (g body "chatId")
                            enabled (g body "enabled")
                            interval (long-or-nil (g body "intervalMs" "interval-ms"))
                            next-at (long-or-nil (g body "nextAt" "next-at"))
                            idx (long-or-nil (g body "ginasioIndex" "ginasio-index"))
                            agora (long-or-nil (g body "agoraMs" "agora"))
                            next-cat (g body "nextCategoria" "next-categoria")
                            daily (long-or-nil (g body "dailyLimit" "daily-limit"))
                            reserve (long-or-nil (g body "specialReserve" "special-reserve"))
                            safe? (boolean (or (g body "safeCadence")
                                               (g body "safe-cadence")))
                            intervals (or (g body "categoryIntervals")
                                          (g body "category-intervals"))
                            dist (g body "distribution")
                            win-start (long-or-nil
                                       (g body "windowStart" "window-start"
                                          "windowStartHour" "window-start-hour"))
                            win-end (long-or-nil
                                     (g body "windowEnd" "window-end"
                                        "windowEndHour" "window-end-hour"))
                            tz (g body "timezone")]
                        (when (str/blank? chat-id)
                          (throw (err/error :invalid_query {:required ["chatId"]})))
                        (ok! ex {:schedule
                                 (raid-auto/upsert-schedule!
                                  store (cond-> {:chat-id chat-id}
                                          (some? enabled) (assoc :enabled (boolean enabled))
                                          interval (assoc :interval-ms interval)
                                          next-at (assoc :next-at next-at)
                                          idx (assoc :ginasio-index idx)
                                          agora (assoc :agora-ms agora)
                                          daily (assoc :daily-limit daily)
                                          (some? reserve) (assoc :special-reserve reserve)
                                          safe? (assoc :safe-cadence? true)
                                          (not (str/blank? (str next-cat)))
                                          (assoc :next-categoria (str next-cat))
                                          (map? intervals)
                                          (assoc :category-intervals intervals)
                                          (not (str/blank? (str dist)))
                                          (assoc :distribution (str dist))
                                          (some? win-start)
                                          (assoc :window-start-hour win-start)
                                          (some? win-end)
                                          (assoc :window-end-hour win-end)
                                          (not (str/blank? (str tz)))
                                          (assoc :timezone (str tz))))}))
                      (throw (err/error :method_not_allowed {:method method}))))

                (= path "/v1/raids/auto/tick")
                ;; New ticks are refused by acquire-for! once draining. An already
                ;; admitted tick must finish (no skip) to preserve receipts/idempotency.
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          agora (long-or-nil (g body "agoraMs" "agora"))
                          chat-id (g body "chatId")
                          limit (or (long-or-nil (g body "limit")) 32)
                          blocked (or (g body "blockedChatIds" "blocked-chat-ids") [])
                          resolved (resolve-blocked-chat-ids platform-store blocked)]
                      (ok! ex (raid-auto/tick!
                               store {:agora-ms agora
                                      :chat-id (when-not (str/blank? chat-id) chat-id)
                                      :limit limit
                                      :blocked-chat-ids (:ids resolved)
                                      :blocks-ok? (boolean (:ok resolved))
                                      :global-enabled? (boolean raid-auto-tick-enabled?)}))))

                (= path "/v1/raids/active")
                (do (require-method! ex #{"GET"})
                    (let [chat-id (g qs "chatId")
                          player-id (g qs "playerId")
                          agora (long-or-nil (g qs "agoraMs" "agora"))]
                      (when (or (str/blank? chat-id) (str/blank? player-id))
                        (throw (err/error :invalid_query {:required ["chatId" "playerId"]})))
                      (ok! ex (reads/active-raid store chat-id player-id
                                                 {:agora-ms agora}))))

                (= path "/v1/raids/eligible")
                (do (require-method! ex #{"GET"})
                    (let [chat-id (g qs "chatId")
                          player-id (g qs "playerId")]
                      (when (or (str/blank? chat-id) (str/blank? player-id))
                        (throw (err/error :invalid_query {:required ["chatId" "playerId"]})))
                      (ok! ex (reads/raid-eligible-pokemon store chat-id player-id))))

                (= path "/v1/raids/open")
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          chat-id (g body "chatId")
                          player-id (g body "playerId")
                          save-id (g body "saveId")
                          fence (long-or-nil (g body "fenceGeneration" "fence-generation"))
                          operation-id (g body "operationId")
                          raid-id (g body "raidId" "raid-id")
                          ginasio (g body "ginasio" "gymId")
                          liga (g body "liga")
                          chefe (or (g body "chefe" "boss") {})
                          nivel (long-or-nil (g body "nivelGinasio" "nivel-ginasio"))
                          agora (long-or-nil (g body "agoraMs" "agora"))
                          harness-chefe? (map? chefe)]
                      ;; Gameplay: ginasio obrigatório (chefe derivado).
                      ;; Harness: pode enviar chefe explícito (allowTestRng).
                      (when (and harness-chefe? (seq chefe) (not allow-test-rng?))
                        (throw (err/error :operation_forbidden
                                          {:reason "raid-open-explicit-boss-harness-only"})))
                      (when (or (str/blank? chat-id) (str/blank? player-id)
                                (str/blank? save-id) (nil? fence)
                                (str/blank? operation-id) (str/blank? ginasio))
                        (throw (err/error :invalid_query
                                          {:required ["chatId" "playerId" "saveId"
                                                      "fenceGeneration" "operationId"
                                                      "ginasio"]})))
                      (ok! ex (with-operation! operation-id
                                #(tx/open-raid!
                                  store (cond-> {:chat-id chat-id
                                                 :player-id player-id
                                                 :save-id save-id
                                                 :fence-generation fence
                                                 :operation-id operation-id
                                                 :ginasio ginasio}
                                          (and allow-test-rng? (seq chefe))
                                          (assoc :chefe chefe)
                                          raid-id (assoc :raid-id raid-id)
                                          liga (assoc :liga liga)
                                          nivel (assoc :nivel-ginasio nivel)
                                          (some? agora) (assoc :agora-ms agora)))))))

                (= path "/v1/raids/join")
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          chat-id (g body "chatId")
                          player-id (g body "playerId")
                          save-id (g body "saveId")
                          fence (long-or-nil (g body "fenceGeneration" "fence-generation"))
                          operation-id (g body "operationId")
                          raid-id (g body "raidId" "raid-id")
                          idx (long-or-nil (g body "collectionIndex" "collection-index"))
                          mode (str/lower-case (str (or (g body "mode") "")))
                          auto? (boolean (or (g body "auto") (= "auto" mode)))
                          use-active? (boolean (or (g body "useActive") (g body "use-active")
                                                   (= "ativo" mode) (= "active" mode)))
                          nome (g body "nome" "name")
                          agora (long-or-nil (g body "agoraMs" "agora"))]
                      (when (or (str/blank? chat-id) (str/blank? player-id)
                                (str/blank? save-id) (nil? fence)
                                (str/blank? operation-id)
                                (and (not auto?) (not use-active?) (nil? idx)))
                        (throw (err/error :invalid_query
                                          {:required ["chatId" "playerId" "saveId"
                                                      "fenceGeneration" "operationId"
                                                      "collectionIndex|auto|useActive"]})))
                      (ok! ex (with-operation! operation-id
                                #(tx/join-raid!
                                  store (cond-> {:chat-id chat-id
                                                 :player-id player-id
                                                 :save-id save-id
                                                 :fence-generation fence
                                                 :operation-id operation-id
                                                 :auto? auto?
                                                 :use-active? use-active?}
                                          raid-id (assoc :raid-id raid-id)
                                          (some? idx) (assoc :collection-index idx)
                                          nome (assoc :nome nome)
                                          (some? agora) (assoc :agora-ms agora)))))))

                (= path "/v1/raids/leave")
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          chat-id (g body "chatId")
                          player-id (g body "playerId")
                          save-id (g body "saveId")
                          fence (long-or-nil (g body "fenceGeneration" "fence-generation"))
                          operation-id (g body "operationId")
                          raid-id (g body "raidId" "raid-id")
                          agora (long-or-nil (g body "agoraMs" "agora"))]
                      (when (or (str/blank? chat-id) (str/blank? player-id)
                                (str/blank? save-id) (nil? fence)
                                (str/blank? operation-id))
                        (throw (err/error :invalid_query
                                          {:required ["chatId" "playerId" "saveId"
                                                      "fenceGeneration" "operationId"]})))
                      (ok! ex (with-operation! operation-id
                                #(tx/leave-raid!
                                  store (cond-> {:chat-id chat-id
                                                 :player-id player-id
                                                 :save-id save-id
                                                 :fence-generation fence
                                                 :operation-id operation-id}
                                          raid-id (assoc :raid-id raid-id)
                                          (some? agora) (assoc :agora-ms agora)))))))

                (= path "/v1/raids/cancel")
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          chat-id (g body "chatId")
                          player-id (g body "playerId")
                          save-id (g body "saveId")
                          fence (long-or-nil (g body "fenceGeneration" "fence-generation"))
                          operation-id (g body "operationId")
                          raid-id (g body "raidId" "raid-id")
                          agora (long-or-nil (g body "agoraMs" "agora"))]
                      (when (or (str/blank? chat-id) (str/blank? player-id)
                                (str/blank? save-id) (nil? fence)
                                (str/blank? operation-id))
                        (throw (err/error :invalid_query
                                          {:required ["chatId" "playerId" "saveId"
                                                      "fenceGeneration" "operationId"]})))
                      (ok! ex (with-operation! operation-id
                                #(tx/cancel-raid!
                                  store (cond-> {:chat-id chat-id
                                                 :player-id player-id
                                                 :save-id save-id
                                                 :fence-generation fence
                                                 :operation-id operation-id}
                                          raid-id (assoc :raid-id raid-id)
                                          (some? agora) (assoc :agora-ms agora)))))))

                (= path "/v1/raids/start")
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          chat-id (g body "chatId")
                          player-id (g body "playerId")
                          save-id (g body "saveId")
                          fence (long-or-nil (g body "fenceGeneration" "fence-generation"))
                          operation-id (g body "operationId")
                          raid-id (g body "raidId" "raid-id")
                          agora (long-or-nil (g body "agoraMs" "agora"))]
                      (when (or (str/blank? chat-id) (str/blank? player-id)
                                (str/blank? save-id) (nil? fence)
                                (str/blank? operation-id))
                        (throw (err/error :invalid_query
                                          {:required ["chatId" "playerId" "saveId"
                                                      "fenceGeneration" "operationId"]})))
                      (ok! ex (with-operation! operation-id
                                #(tx/start-raid!
                                  store (cond-> {:chat-id chat-id
                                                 :player-id player-id
                                                 :save-id save-id
                                                 :fence-generation fence
                                                 :operation-id operation-id}
                                          raid-id (assoc :raid-id raid-id)
                                          (some? agora) (assoc :agora-ms agora)))))))

                (= path "/v1/raids/attack")
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          chat-id (g body "chatId")
                          player-id (g body "playerId")
                          save-id (g body "saveId")
                          fence (long-or-nil (g body "fenceGeneration" "fence-generation"))
                          operation-id (g body "operationId")
                          raid-id (g body "raidId" "raid-id")
                          expected (long-or-nil (g body "expectedTurnIndex"
                                                   "expected-turn-index"))
                          move-index (long-or-nil (g body "moveIndex" "move-index"))
                          agora (long-or-nil (g body "agoraMs" "agora"))
                          rng (test-rng body allow-test-rng?)]
                      (when (or (str/blank? chat-id) (str/blank? player-id)
                                (str/blank? save-id) (nil? fence)
                                (str/blank? operation-id) (nil? expected)
                                (nil? move-index))
                        (throw (err/error :invalid_query
                                          {:required ["chatId" "playerId" "saveId"
                                                      "fenceGeneration" "operationId"
                                                      "expectedTurnIndex" "moveIndex"]})))
                      (ok! ex (with-operation! operation-id
                                #(tx/raid-attack!
                                  store (cond-> {:chat-id chat-id
                                                 :player-id player-id
                                                 :save-id save-id
                                                 :fence-generation fence
                                                 :operation-id operation-id
                                                 :expected-turn-index expected
                                                 :move-index move-index}
                                          raid-id (assoc :raid-id raid-id)
                                          (some? agora) (assoc :agora-ms agora)
                                          (map? rng) (assoc :rng rng)))))))

                (= path "/v1/raids/item")
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          chat-id (g body "chatId")
                          player-id (g body "playerId")
                          save-id (g body "saveId")
                          fence (long-or-nil (g body "fenceGeneration" "fence-generation"))
                          operation-id (g body "operationId")
                          raid-id (g body "raidId" "raid-id")
                          item-id (g body "itemId" "item-id")
                          expected (long-or-nil (g body "expectedTurnIndex"
                                                   "expected-turn-index"))
                          agora (long-or-nil (g body "agoraMs" "agora"))]
                      (when (or (str/blank? chat-id) (str/blank? player-id)
                                (str/blank? save-id) (nil? fence)
                                (str/blank? operation-id) (nil? expected)
                                (str/blank? (str item-id)))
                        (throw (err/error :invalid_query
                                          {:required ["chatId" "playerId" "saveId"
                                                      "fenceGeneration" "operationId"
                                                      "expectedTurnIndex" "itemId"]})))
                      (ok! ex (with-operation! operation-id
                                #(tx/raid-use-item!
                                  store (cond-> {:chat-id chat-id
                                                 :player-id player-id
                                                 :save-id save-id
                                                 :fence-generation fence
                                                 :operation-id operation-id
                                                 :expected-turn-index expected
                                                 :item-id item-id}
                                          raid-id (assoc :raid-id raid-id)
                                          (some? agora) (assoc :agora-ms agora)))))))

                (= path "/v1/raids/capture")
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          chat-id (g body "chatId")
                          player-id (g body "playerId")
                          save-id (g body "saveId")
                          fence (long-or-nil (g body "fenceGeneration" "fence-generation"))
                          operation-id (g body "operationId")
                          raid-id (g body "raidId" "raid-id")
                          bola (g body "bola" "ball")
                          roll (long-or-nil (g body "roll"))
                          frambo? (boolean (or (g body "frambo") (g body "useFrambo")
                                               (g body "use-frambo")))
                          agora (long-or-nil (g body "agoraMs" "agora"))]
                      (when (or (str/blank? chat-id) (str/blank? player-id)
                                (str/blank? save-id) (nil? fence)
                                (str/blank? operation-id) (str/blank? (str bola)))
                        (throw (err/error :invalid_query
                                          {:required ["chatId" "playerId" "saveId"
                                                      "fenceGeneration" "operationId"
                                                      "bola"]})))
                      (ok! ex (with-operation! operation-id
                                #(tx/raid-capture!
                                  store (cond-> {:chat-id chat-id
                                                 :player-id player-id
                                                 :save-id save-id
                                                 :fence-generation fence
                                                 :operation-id operation-id
                                                 :bola bola}
                                          raid-id (assoc :raid-id raid-id)
                                          frambo? (assoc :frambo true)
                                          (and allow-test-rng? (some? roll))
                                          (assoc :roll roll)
                                          (some? agora) (assoc :agora-ms agora)))))))

                (= path "/v1/raids/release")
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          chat-id (g body "chatId")
                          player-id (g body "playerId")
                          save-id (g body "saveId")
                          fence (long-or-nil (g body "fenceGeneration" "fence-generation"))
                          operation-id (g body "operationId")
                          raid-id (g body "raidId" "raid-id")
                          agora (long-or-nil (g body "agoraMs" "agora"))]
                      (when (or (str/blank? chat-id) (str/blank? player-id)
                                (str/blank? save-id) (nil? fence)
                                (str/blank? operation-id))
                        (throw (err/error :invalid_query
                                          {:required ["chatId" "playerId" "saveId"
                                                      "fenceGeneration" "operationId"]})))
                      (ok! ex (with-operation! operation-id
                                #(tx/raid-release!
                                  store (cond-> {:chat-id chat-id
                                                 :player-id player-id
                                                 :save-id save-id
                                                 :fence-generation fence
                                                 :operation-id operation-id}
                                          raid-id (assoc :raid-id raid-id)
                                          (some? agora) (assoc :agora-ms agora)))))))

                (= path "/v1/raids/frambo")
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          chat-id (g body "chatId")
                          player-id (g body "playerId")
                          save-id (g body "saveId")
                          fence (long-or-nil (g body "fenceGeneration" "fence-generation"))
                          operation-id (g body "operationId")
                          raid-id (g body "raidId" "raid-id")
                          frambo-item (g body "framboItem" "frambo-item")
                          agora (long-or-nil (g body "agoraMs" "agora"))]
                      (when (or (str/blank? chat-id) (str/blank? player-id)
                                (str/blank? save-id) (nil? fence)
                                (str/blank? operation-id))
                        (throw (err/error :invalid_query
                                          {:required ["chatId" "playerId" "saveId"
                                                      "fenceGeneration" "operationId"]})))
                      (ok! ex (with-operation! operation-id
                                #(tx/raid-frambo-prepare!
                                  store (cond-> {:chat-id chat-id
                                                 :player-id player-id
                                                 :save-id save-id
                                                 :fence-generation fence
                                                 :operation-id operation-id}
                                          raid-id (assoc :raid-id raid-id)
                                          frambo-item (assoc :frambo-item frambo-item)
                                          (some? agora) (assoc :agora-ms agora)))))))

                (= path "/v1/joy")
                (do (require-method! ex #{"GET"})
                    (let [chat-id (g qs "chatId")
                          player-id (g qs "playerId")
                          agora (long-or-nil (g qs "agoraMs" "agora"))]
                      (when (or (str/blank? chat-id) (str/blank? player-id))
                        (throw (err/error :invalid_query {:required ["chatId" "playerId"]})))
                      (ok! ex (reads/joy-status store chat-id player-id
                                                {:agora-ms agora}))))

                (= path "/v1/joy/send")
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          chat-id (g body "chatId")
                          player-id (g body "playerId")
                          save-id (g body "saveId")
                          fence (long-or-nil (g body "fenceGeneration" "fence-generation"))
                          operation-id (g body "operationId")
                          idx (long-or-nil (g body "collectionIndex" "idx" "index"))
                          agora (long-or-nil (g body "agoraMs" "agora"))]
                      (when (or (str/blank? chat-id) (str/blank? player-id)
                                (str/blank? save-id) (nil? fence)
                                (str/blank? operation-id) (nil? idx))
                        (throw (err/error :invalid_query
                                          {:required ["chatId" "playerId" "saveId"
                                                      "fenceGeneration" "operationId"
                                                      "collectionIndex"]})))
                      (ok! ex (with-operation! operation-id
                                #(tx/joy-send!
                                  store (cond-> {:chat-id chat-id
                                                 :player-id player-id
                                                 :save-id save-id
                                                 :fence-generation fence
                                                 :operation-id operation-id
                                                 :idx idx}
                                          (some? agora) (assoc :agora-ms agora)))))))

                (= path "/v1/joy/collect")
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          chat-id (g body "chatId")
                          player-id (g body "playerId")
                          save-id (g body "saveId")
                          fence (long-or-nil (g body "fenceGeneration" "fence-generation"))
                          operation-id (g body "operationId")
                          agora (long-or-nil (g body "agoraMs" "agora"))]
                      (when (or (str/blank? chat-id) (str/blank? player-id)
                                (str/blank? save-id) (nil? fence)
                                (str/blank? operation-id))
                        (throw (err/error :invalid_query
                                          {:required ["chatId" "playerId" "saveId"
                                                      "fenceGeneration" "operationId"]})))
                      (ok! ex (with-operation! operation-id
                                #(tx/joy-collect!
                                  store (cond-> {:chat-id chat-id
                                                 :player-id player-id
                                                 :save-id save-id
                                                 :fence-generation fence
                                                 :operation-id operation-id}
                                          (some? agora) (assoc :agora-ms agora)))))))

                (= path "/v1/adventure")
                (do (require-method! ex #{"GET"})
                    (let [chat-id (g qs "chatId")
                          player-id (g qs "playerId")
                          agora (long-or-nil (g qs "agoraMs" "agora"))]
                      (when (or (str/blank? chat-id) (str/blank? player-id))
                        (throw (err/error :invalid_query {:required ["chatId" "playerId"]})))
                      (ok! ex (reads/adventure-status store chat-id player-id
                                                      {:agora-ms agora}))))

                (= path "/v1/adventure/eggs/grant")
                (do (require-method! ex #{"POST"})
                    (when-not allow-test-rng?
                      (throw (err/error :operation_forbidden
                                        {:reason "egg-grant-harness-only"})))
                    (let [body (read-body ex)
                          chat-id (g body "chatId")
                          player-id (g body "playerId")
                          save-id (g body "saveId")
                          fence (long-or-nil (g body "fenceGeneration" "fence-generation"))
                          operation-id (g body "operationId")
                          egg-id (g body "eggId" "egg-id")
                          category (g body "category" "categoria")
                          species (g body "species" "especie")
                          agora (long-or-nil (g body "agoraMs" "agora"))]
                      (when (or (str/blank? chat-id) (str/blank? player-id)
                                (str/blank? save-id) (nil? fence)
                                (str/blank? operation-id))
                        (throw (err/error :invalid_query
                                          {:required ["chatId" "playerId" "saveId"
                                                      "fenceGeneration" "operationId"]})))
                      (ok! ex (with-operation! operation-id
                                #(tx/grant-egg!
                                  store (cond-> {:chat-id chat-id
                                                 :player-id player-id
                                                 :save-id save-id
                                                 :fence-generation fence
                                                 :operation-id operation-id}
                                          egg-id (assoc :egg-id egg-id)
                                          category (assoc :category category)
                                          species (assoc :species species)
                                          (some? agora) (assoc :agora-ms agora)))))))

                (= path "/v1/adventure/eggs/incubate")
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          chat-id (g body "chatId")
                          player-id (g body "playerId")
                          save-id (g body "saveId")
                          fence (long-or-nil (g body "fenceGeneration" "fence-generation"))
                          operation-id (g body "operationId")
                          egg-id (g body "eggId" "egg-id")
                          incubator-id (g body "incubatorId" "incubator-id")
                          agora (long-or-nil (g body "agoraMs" "agora"))]
                      (when (or (str/blank? chat-id) (str/blank? player-id)
                                (str/blank? save-id) (nil? fence)
                                (str/blank? operation-id) (str/blank? (str egg-id)))
                        (throw (err/error :invalid_query
                                          {:required ["chatId" "playerId" "saveId"
                                                      "fenceGeneration" "operationId"
                                                      "eggId"]})))
                      (ok! ex (with-operation! operation-id
                                #(tx/incubate-egg!
                                  store (cond-> {:chat-id chat-id
                                                 :player-id player-id
                                                 :save-id save-id
                                                 :fence-generation fence
                                                 :operation-id operation-id
                                                 :egg-id egg-id}
                                          incubator-id (assoc :incubator-id incubator-id)
                                          (some? agora) (assoc :agora-ms agora)))))))

                (= path "/v1/adventure/eggs/hatch")
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          chat-id (g body "chatId")
                          player-id (g body "playerId")
                          save-id (g body "saveId")
                          fence (long-or-nil (g body "fenceGeneration" "fence-generation"))
                          operation-id (g body "operationId")
                          egg-id (g body "eggId" "egg-id")
                          hatch-id (g body "hatchId" "hatch-id")
                          agora (long-or-nil (g body "agoraMs" "agora"))]
                      (when (or (str/blank? chat-id) (str/blank? player-id)
                                (str/blank? save-id) (nil? fence)
                                (str/blank? operation-id) (str/blank? (str egg-id)))
                        (throw (err/error :invalid_query
                                          {:required ["chatId" "playerId" "saveId"
                                                      "fenceGeneration" "operationId"
                                                      "eggId"]})))
                      (ok! ex (with-operation! operation-id
                                #(tx/hatch-egg!
                                  store (cond-> {:chat-id chat-id
                                                 :player-id player-id
                                                 :save-id save-id
                                                 :fence-generation fence
                                                 :operation-id operation-id
                                                 :egg-id egg-id}
                                          hatch-id (assoc :hatch-id hatch-id)
                                          (some? agora) (assoc :agora-ms agora)))))))

                (= path "/v1/shop/item")
                (do (require-method! ex #{"GET"})
                    (let [item-name (g qs "item")]
                      (when (or (str/blank? item-name) (> (count item-name) 100))
                        (throw (err/error :invalid_query {:required ["item"]})))
                      (ok! ex (reads/shop-item item-name))))

                (= path "/v1/shop")
                (do (require-method! ex #{"GET"})
                    (let [chat-id (g qs "chatId")
                          player-id (g qs "playerId")]
                      (when (or (str/blank? chat-id) (str/blank? player-id))
                        (throw (err/error :invalid_query {:required ["chatId" "playerId"]})))
                      (ok! ex (reads/shop-catalog store chat-id player-id))))

                (= path "/v1/inventory")
                (do (require-method! ex #{"GET"})
                    (let [chat-id (g qs "chatId")
                          player-id (g qs "playerId")]
                      (when (or (str/blank? chat-id) (str/blank? player-id))
                        (throw (err/error :invalid_query {:required ["chatId" "playerId"]})))
                      (ok! ex (reads/inventory-bag store chat-id player-id))))

                (= path "/v1/shop/buy")
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          chat-id (g body "chatId")
                          player-id (g body "playerId")
                          save-id (g body "saveId")
                          fence (long-or-nil (g body "fenceGeneration" "fence-generation"))
                          operation-id (g body "operationId")
                          item-id (g body "itemId" "item-id" "item")
                          qty (long-or-nil (g body "qty" "quantity"))]
                      (when (or (str/blank? chat-id) (str/blank? player-id)
                                (str/blank? save-id) (nil? fence)
                                (str/blank? operation-id) (str/blank? (str item-id)))
                        (throw (err/error :invalid_query
                                          {:required ["chatId" "playerId" "saveId"
                                                      "fenceGeneration" "operationId"
                                                      "itemId"]})))
                      (ok! ex (with-operation! operation-id
                                #(tx/buy-item!
                                  store (cond-> {:chat-id chat-id
                                                 :player-id player-id
                                                 :save-id save-id
                                                 :fence-generation fence
                                                 :operation-id operation-id
                                                 :item-id item-id}
                                          (some? qty) (assoc :qty qty)))))))

                (= path "/v1/items/use")
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          chat-id (g body "chatId")
                          player-id (g body "playerId")
                          save-id (g body "saveId")
                          fence (long-or-nil (g body "fenceGeneration" "fence-generation"))
                          operation-id (g body "operationId")
                          item-id (g body "itemId" "item-id" "item")
                          kind (g body "kind" "mode")
                          idx (long-or-nil (g body "collectionIndex" "idx" "index"))]
                      (when (or (str/blank? chat-id) (str/blank? player-id)
                                (str/blank? save-id) (nil? fence)
                                (str/blank? operation-id))
                        (throw (err/error :invalid_query
                                          {:required ["chatId" "playerId" "saveId"
                                                      "fenceGeneration" "operationId"]})))
                      (ok! ex (with-operation! operation-id
                                #(tx/use-item!
                                  store (cond-> {:chat-id chat-id
                                                 :player-id player-id
                                                 :save-id save-id
                                                 :fence-generation fence
                                                 :operation-id operation-id}
                                          item-id (assoc :item-id item-id)
                                          kind (assoc :kind kind)
                                          (some? idx) (assoc :idx idx)))))))

                (= path "/v1/pokemon/active")
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          chat-id (g body "chatId")
                          player-id (g body "playerId")
                          save-id (g body "saveId")
                          fence (long-or-nil (g body "fenceGeneration" "fence-generation"))
                          operation-id (g body "operationId")
                          idx (long-or-nil (g body "collectionIndex" "idx" "index"))]
                      (when (or (str/blank? chat-id) (str/blank? player-id)
                                (str/blank? save-id) (nil? fence)
                                (str/blank? operation-id) (nil? idx))
                        (throw (err/error :invalid_query
                                          {:required ["chatId" "playerId" "saveId"
                                                      "fenceGeneration" "operationId"
                                                      "collectionIndex"]})))
                      (ok! ex (with-operation! operation-id
                                #(tx/set-active-pokemon!
                                  store {:chat-id chat-id
                                         :player-id player-id
                                         :save-id save-id
                                         :fence-generation fence
                                         :operation-id operation-id
                                         :idx idx})))))

                (= path "/v1/pokemon/favorite")
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          chat-id (g body "chatId")
                          player-id (g body "playerId")
                          save-id (g body "saveId")
                          fence (long-or-nil (g body "fenceGeneration" "fence-generation"))
                          operation-id (g body "operationId")
                          clear? (boolean (or (g body "clear") (g body "clear?")))
                          idx (long-or-nil (g body "collectionIndex" "idx" "index"))]
                      (when (or (str/blank? chat-id) (str/blank? player-id)
                                (str/blank? save-id) (nil? fence)
                                (str/blank? operation-id)
                                (and (not clear?) (nil? idx)))
                        (throw (err/error :invalid_query
                                          {:required ["chatId" "playerId" "saveId"
                                                      "fenceGeneration" "operationId"
                                                      "collectionIndex|clear"]})))
                      (ok! ex (with-operation! operation-id
                                #(tx/set-favorite-pokemon!
                                  store (cond-> {:chat-id chat-id
                                                 :player-id player-id
                                                 :save-id save-id
                                                 :fence-generation fence
                                                 :operation-id operation-id
                                                 :clear? clear?}
                                          (some? idx) (assoc :idx idx)))))))

                (= path "/v1/pokemon/evolve")
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          chat-id (g body "chatId")
                          player-id (g body "playerId")
                          save-id (g body "saveId")
                          fence (long-or-nil (g body "fenceGeneration" "fence-generation"))
                          operation-id (g body "operationId")
                          idx (long-or-nil (g body "collectionIndex" "idx" "index"))
                          item-id (g body "itemId" "item-id" "item")
                          dados (or (g body "dados") (g body "species") {})]
                      (when (or (str/blank? chat-id) (str/blank? player-id)
                                (str/blank? save-id) (nil? fence)
                                (str/blank? operation-id) (nil? idx)
                                (empty? dados))
                        (throw (err/error :invalid_query
                                          {:required ["chatId" "playerId" "saveId"
                                                      "fenceGeneration" "operationId"
                                                      "collectionIndex" "dados"]})))
                      (ok! ex (with-operation! operation-id
                                #(tx/evolve-pokemon!
                                  store (cond-> {:chat-id chat-id
                                                 :player-id player-id
                                                 :save-id save-id
                                                 :fence-generation fence
                                                 :operation-id operation-id
                                                 :idx idx
                                                 :dados dados}
                                          item-id (assoc :item-id item-id)))))))

                (= path "/v1/pokemon/learn-move")
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          chat-id (g body "chatId")
                          player-id (g body "playerId")
                          save-id (g body "saveId")
                          fence (long-or-nil (g body "fenceGeneration" "fence-generation"))
                          operation-id (g body "operationId")
                          idx (long-or-nil (g body "collectionIndex" "idx" "index"))
                          id-pokemon (g body "idPokemon" "id-pokemon" "pokemonId")
                          golpe (or (g body "golpe") (g body "move") {})
                          slot (long-or-nil (g body "slot" "moveIndex"))
                          oferta? (boolean (g body "oferta" "oferta?" "fromOffer"))
                          consume-item-id (g body "consumeItemId" "consume-item-id"
                                             "consumeItem")
                          expected-slot-slug (g body "expectedSlotSlug"
                                                "expected-slot-slug")
                          catalog-version (g body "catalogVersion" "catalog-version")]
                      (when (or (str/blank? chat-id) (str/blank? player-id)
                                (str/blank? save-id) (nil? fence)
                                (str/blank? operation-id)
                                (and (nil? idx) (str/blank? (str id-pokemon)))
                                (empty? golpe))
                        (throw (err/error :invalid_query
                                          {:required ["chatId" "playerId" "saveId"
                                                      "fenceGeneration" "operationId"
                                                      "collectionIndex|idPokemon" "golpe"]})))
                      (ok! ex (with-operation! operation-id
                                #(tx/learn-move!
                                  store (cond-> {:chat-id chat-id
                                                 :player-id player-id
                                                 :save-id save-id
                                                 :fence-generation fence
                                                 :operation-id operation-id
                                                 :golpe golpe
                                                 :oferta? oferta?}
                                          (some? idx) (assoc :idx idx)
                                          (some? slot) (assoc :slot slot)
                                          (not (str/blank? (str id-pokemon)))
                                          (assoc :id-pokemon (str id-pokemon))
                                          (not (str/blank? (str consume-item-id)))
                                          (assoc :consume-item-id (str consume-item-id))
                                          (not (str/blank? (str expected-slot-slug)))
                                          (assoc :expected-slot-slug (str expected-slot-slug))
                                          (not (str/blank? (str catalog-version)))
                                          (assoc :catalog-version (str catalog-version))))))))

                (= path "/v1/pokemon/forget-move")
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          chat-id (g body "chatId")
                          player-id (g body "playerId")
                          save-id (g body "saveId")
                          fence (long-or-nil (g body "fenceGeneration" "fence-generation"))
                          operation-id (g body "operationId")
                          idx (long-or-nil (g body "collectionIndex" "idx" "index"))
                          slot (long-or-nil (g body "slot" "moveIndex"))]
                      (when (or (str/blank? chat-id) (str/blank? player-id)
                                (str/blank? save-id) (nil? fence)
                                (str/blank? operation-id) (nil? idx) (nil? slot))
                        (throw (err/error :invalid_query
                                          {:required ["chatId" "playerId" "saveId"
                                                      "fenceGeneration" "operationId"
                                                      "collectionIndex" "slot"]})))
                      (ok! ex (with-operation! operation-id
                                #(tx/forget-move!
                                  store {:chat-id chat-id
                                         :player-id player-id
                                         :save-id save-id
                                         :fence-generation fence
                                         :operation-id operation-id
                                         :idx idx
                                         :slot slot})))))

                (= path "/v1/pokemon/offer-move")
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          chat-id (g body "chatId")
                          player-id (g body "playerId")
                          save-id (g body "saveId")
                          fence (long-or-nil (g body "fenceGeneration" "fence-generation"))
                          operation-id (g body "operationId")
                          idx (long-or-nil (g body "collectionIndex" "idx" "index"))
                          golpe (or (g body "golpe") (g body "move") {})]
                      (when (or (str/blank? chat-id) (str/blank? player-id)
                                (str/blank? save-id) (nil? fence)
                                (str/blank? operation-id) (nil? idx)
                                (empty? golpe))
                        (throw (err/error :invalid_query
                                          {:required ["chatId" "playerId" "saveId"
                                                      "fenceGeneration" "operationId"
                                                      "collectionIndex" "golpe"]})))
                      (ok! ex (with-operation! operation-id
                                #(tx/offer-move!
                                  store {:chat-id chat-id
                                         :player-id player-id
                                         :save-id save-id
                                         :fence-generation fence
                                         :operation-id operation-id
                                         :idx idx
                                         :golpe golpe})))))

                (= path "/v1/pokemon/refuse-offer")
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          chat-id (g body "chatId")
                          player-id (g body "playerId")
                          save-id (g body "saveId")
                          fence (long-or-nil (g body "fenceGeneration" "fence-generation"))
                          operation-id (g body "operationId")
                          idx (long-or-nil (g body "collectionIndex" "idx" "index"))]
                      (when (or (str/blank? chat-id) (str/blank? player-id)
                                (str/blank? save-id) (nil? fence)
                                (str/blank? operation-id) (nil? idx))
                        (throw (err/error :invalid_query
                                          {:required ["chatId" "playerId" "saveId"
                                                      "fenceGeneration" "operationId"
                                                      "collectionIndex"]})))
                      (ok! ex (with-operation! operation-id
                                #(tx/refuse-offer!
                                  store {:chat-id chat-id
                                         :player-id player-id
                                         :save-id save-id
                                         :fence-generation fence
                                         :operation-id operation-id
                                         :idx idx})))))

                (= path "/v1/pokemon/relearn-move")
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          chat-id (g body "chatId")
                          player-id (g body "playerId")
                          save-id (g body "saveId")
                          fence (long-or-nil (g body "fenceGeneration" "fence-generation"))
                          operation-id (g body "operationId")
                          idx (long-or-nil (g body "collectionIndex" "idx" "index"))
                          slug (g body "slug" "moveId" "id")
                          slot (long-or-nil (g body "slot" "moveIndex"))]
                      (when (or (str/blank? chat-id) (str/blank? player-id)
                                (str/blank? save-id) (nil? fence)
                                (str/blank? operation-id) (nil? idx)
                                (str/blank? (str slug)))
                        (throw (err/error :invalid_query
                                          {:required ["chatId" "playerId" "saveId"
                                                      "fenceGeneration" "operationId"
                                                      "collectionIndex" "slug"]})))
                      (ok! ex (with-operation! operation-id
                                #(tx/relearn-move!
                                  store (cond-> {:chat-id chat-id
                                                 :player-id player-id
                                                 :save-id save-id
                                                 :fence-generation fence
                                                 :operation-id operation-id
                                                 :idx idx
                                                 :slug slug}
                                          (some? slot) (assoc :slot slot)))))))

                (= path "/v1/pvp/active")
                (do (require-method! ex #{"GET"})
                    (let [chat-id (g qs "chatId")]
                      (when (str/blank? chat-id)
                        (throw (err/error :invalid_query {:required ["chatId"]})))
                      (ok! ex (or (tx/active-pvp store chat-id)
                                  {:chat-id chat-id :battle nil}))))

                (= path "/v1/pvp/open")
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          chat-id (g body "chatId")
                          player-id (g body "playerId")
                          save-id (g body "saveId")
                          fence (long-or-nil (g body "fenceGeneration" "fence-generation"))
                          operation-id (g body "operationId")
                          player-name (g body "playerName" "player-name")
                          agora (long-or-nil (g body "agoraMs" "agora"))]
                      (when (or (str/blank? chat-id) (str/blank? player-id)
                                (str/blank? save-id) (nil? fence)
                                (str/blank? operation-id))
                        (throw (err/error :invalid_query
                                          {:required ["chatId" "playerId" "saveId"
                                                      "fenceGeneration" "operationId"]})))
                      (ok! ex (with-operation! operation-id
                                #(tx/open-pvp!
                                  store (cond-> {:chat-id chat-id
                                                 :player-id player-id
                                                 :save-id save-id
                                                 :fence-generation fence
                                                 :operation-id operation-id
                                                 :player-name player-name}
                                          (some? agora) (assoc :agora agora)))))))

                (= path "/v1/pvp/accept")
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          chat-id (g body "chatId")
                          player-id (g body "playerId")
                          save-id (g body "saveId")
                          fence (long-or-nil (g body "fenceGeneration" "fence-generation"))
                          operation-id (g body "operationId")
                          player-name (g body "playerName" "player-name")
                          battle-id (g body "battleId" "battle-id")
                          agora (long-or-nil (g body "agoraMs" "agora"))
                          tie (g body "firstTurnTie" "first-turn-tie")]
                      (when (or (str/blank? chat-id) (str/blank? player-id)
                                (str/blank? save-id) (nil? fence)
                                (str/blank? operation-id))
                        (throw (err/error :invalid_query
                                          {:required ["chatId" "playerId" "saveId"
                                                      "fenceGeneration" "operationId"]})))
                      (ok! ex (with-operation! operation-id
                                #(tx/accept-pvp!
                                  store (cond-> {:chat-id chat-id
                                                 :player-id player-id
                                                 :save-id save-id
                                                 :fence-generation fence
                                                 :operation-id operation-id
                                                 :player-name player-name}
                                          battle-id (assoc :battle-id battle-id)
                                          (some? agora) (assoc :agora agora)
                                          tie (assoc :first-turn-tie tie)))))))

                (= path "/v1/pvp/cancel")
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          chat-id (g body "chatId")
                          player-id (g body "playerId")
                          save-id (g body "saveId")
                          fence (long-or-nil (g body "fenceGeneration" "fence-generation"))
                          operation-id (g body "operationId")
                          battle-id (g body "battleId" "battle-id")]
                      (when (or (str/blank? chat-id) (str/blank? player-id)
                                (str/blank? save-id) (nil? fence)
                                (str/blank? operation-id))
                        (throw (err/error :invalid_query
                                          {:required ["chatId" "playerId" "saveId"
                                                      "fenceGeneration" "operationId"]})))
                      (ok! ex (with-operation! operation-id
                                #(tx/cancel-pvp!
                                  store (cond-> {:chat-id chat-id
                                                 :player-id player-id
                                                 :save-id save-id
                                                 :fence-generation fence
                                                 :operation-id operation-id}
                                          battle-id (assoc :battle-id battle-id)))))))

                (= path "/v1/pvp/turn")
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          chat-id (g body "chatId")
                          player-id (g body "playerId")
                          save-id (g body "saveId")
                          fence (long-or-nil (g body "fenceGeneration" "fence-generation"))
                          operation-id (g body "operationId")
                          battle-id (g body "battleId" "battle-id")
                          expected (long-or-nil (g body "expectedTurnIndex"
                                                   "expected-turn-index"))
                          action (g body "action")
                          move-index (long-or-nil (g body "moveIndex" "move-index"))
                          item-id (g body "itemId" "item-id")
                          collection-index (long-or-nil (g body "collectionIndex" "collection-index"))
                          rng (test-rng body allow-test-rng?)]
                      (when (or (str/blank? chat-id) (str/blank? player-id)
                                (str/blank? save-id) (nil? fence)
                                (str/blank? operation-id) (str/blank? action))
                        (throw (err/error :invalid_query
                                          {:required ["chatId" "playerId" "saveId"
                                                      "fenceGeneration" "operationId"
                                                      "action"]})))
                      (ok! ex (with-operation! operation-id
                                #(tx/confirm-pvp-turn!
                                  store (cond-> {:chat-id chat-id
                                                 :player-id player-id
                                                 :save-id save-id
                                                 :fence-generation fence
                                                 :operation-id operation-id
                                                 :battle-id battle-id
                                                 :action action}
                                          (some? expected)
                                          (assoc :expected-turn-index expected)
                                          (some? move-index)
                                          (assoc :move-index move-index)
                                          item-id (assoc :item-id item-id)
                                          (some? collection-index)
                                          (assoc :collection-index collection-index)
                                          (map? rng) (assoc :rng rng)))))))

                (= path "/v1/battles/leave")
                ;; !pk sair: gated por POKEMON_BATTLE_LEAVE_ENABLED (default off).
                ;; Feature off ≠ rota ausente ≠ ausência de batalha (no_battle 200).
                (if-not (= "true" (some-> (System/getenv "POKEMON_BATTLE_LEAVE_ENABLED")
                                          str/lower-case str/trim))
                  (send-json! ex 503
                              {:ok false
                               :error {:code "feature_disabled"
                                       :message "Saída de batalha temporariamente desabilitada."}})
                  (do (require-method! ex #{"POST"})
                      (let [body (read-body ex)
                            chat-id (g body "chatId")
                            player-id (g body "playerId")
                            save-id (g body "saveId")
                            fence (long-or-nil (g body "fenceGeneration" "fence-generation"))
                            operation-id (g body "operationId")
                            battle-id (g body "battleId" "battle-id")
                            raid-id (g body "raidId" "raid-id")
                            agora (long-or-nil (g body "agoraMs" "agora"))]
                        (when (or (str/blank? chat-id) (str/blank? player-id)
                                  (str/blank? save-id) (nil? fence)
                                  (str/blank? operation-id))
                          (throw (err/error :invalid_query
                                            {:required ["chatId" "playerId" "saveId"
                                                        "fenceGeneration" "operationId"]})))
                        (ok! ex (with-operation! operation-id
                                  #(tx/leave-battle!
                                    store (cond-> {:chat-id chat-id
                                                   :player-id player-id
                                                   :save-id save-id
                                                   :fence-generation fence
                                                   :operation-id operation-id}
                                            battle-id (assoc :battle-id battle-id)
                                            raid-id (assoc :raid-id raid-id)
                                            (some? agora) (assoc :agora-ms agora))))))))

                (= path "/v1/battles/suspend-chat")
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          chat-id (g body "chatId" "chat-id")
                          agora (long-or-nil (g body "agoraMs" "agora"))]
                      (when (str/blank? chat-id)
                        (throw (err/error :missing_chat_id {})))
                      (ok! ex (assoc (ports/suspend-chat-gameplay!
                                      store chat-id (or agora (System/currentTimeMillis)))
                                     :ok true))))

                (= path "/v1/battles/resume-chat")
                (do (require-method! ex #{"POST"})
                    (let [body (read-body ex)
                          chat-id (g body "chatId" "chat-id")
                          agora (long-or-nil (g body "agoraMs" "agora"))]
                      (when (str/blank? chat-id)
                        (throw (err/error :missing_chat_id {})))
                      (ok! ex (assoc (ports/resume-chat-gameplay!
                                      store chat-id (or agora (System/currentTimeMillis)))
                                     :ok true))))

                (= path "/v1/raids/auto/reconcile-starters")
                (do (require-method! ex #{"POST"})
                    (ok! ex (assoc (raid-auto/reconcile-schedules-for-starters! store)
                                   :ok true)))

                (= path "/v1/battles/expire-idle")
                (do (require-method! ex #{"POST"})
                    ;; Sweeper/harness: só encerra vencidos. force=true NÃO é exposto
                    ;; via HTTP (ops admin de alto impacto — usar porta interna/testes).
                    (let [body (read-body ex)
                          agora (long-or-nil (g body "agoraMs" "agora"))
                          limit (or (long-or-nil (g body "limit")) 32)
                          blocked-body (or (g body "blockedChatIds" "blocked-chat-ids") [])
                          resolved (resolve-blocked-chat-ids platform-store blocked-body)]
                      (ok! ex (assoc (ports/expire-idle-battles!
                                      store (cond-> {:limit limit :force false
                                                     :blocked-chat-ids (:ids resolved)
                                                     :blocks-ok? (boolean (:ok resolved))}
                                              agora (assoc :agora agora)))
                                     :ok true
                                     :blocksOk (boolean (:ok resolved))
                                     :blocksDegraded (boolean (:degraded? resolved))))))

                    :else
                    (send-json! ex 404
                                {:ok false
                                 :error {:code "not_found" :message "Rota inexistente."}}))
                  (finally
                    (when maintenance-gate
                      (maintenance-gate/release-for! maintenance-gate method path))))))))
        (catch Throwable t
          (handle-error! ex t))))))


(defn- start-gameplay-sweeper!
  [store maintenance-gate platform-store]
  (let [sched (Executors/newSingleThreadScheduledExecutor
               (reify java.util.concurrent.ThreadFactory
                 (newThread [_ r]
                   (doto (Thread. r "gameplay-sweeper")
                     (.setDaemon true)))))
        interval (max 5000 (long idle-sweep-interval-ms))]
    (.scheduleWithFixedDelay
     sched
     ^Runnable
     (fn []
       (when (or (nil? maintenance-gate) (maintenance-gate/acquire! maintenance-gate))
         (try
           (let [resolved (resolve-blocked-chat-ids platform-store [])]
             (doseq [[label sweep! opts]
                     [["idle" ports/expire-idle-battles!
                       {:limit 32
                        :blocked-chat-ids (:ids resolved)
                        :blocks-ok? (boolean (:ok resolved))}]
                      ["joy" ports/joy-return-due! {:limit 32}]
                      ["egg-auto-hatch" ports/reconcile-egg-auto-hatch!
                       {:limit 32
                        :blocked-chat-ids (:ids resolved)
                        :blocks-ok? (boolean (:ok resolved))}]]]
               (try
                 (sweep! store opts)
                 (catch Exception t
                   (binding [*out* *err*]
                     (println "[bridge] gameplay-sweeper" label ":"
                              (sanitize-block-error t)))))))
           (finally
             (when maintenance-gate
               (maintenance-gate/release! maintenance-gate))))))
     interval interval TimeUnit/MILLISECONDS)
    sched))

(defn start!
  "Sobe HttpServer. Default: loopback.
  `:allow-private-bind true` permite host 0.0.0.0 (rede privada de containers);
  a porta NÃO deve ser publicada publicamente no Compose.
  `:allow-test-rng true` só para smoke/dev — nunca no caminho WhatsApp."
  [{:keys [host port token store platform-store allow-test-rng allow-private-bind
           credit-coins! score-point! platform-hooks recovery-catalog
           raid-auto-tick-enabled? maintenance-dir maintenance-token gym-audit! before-resume!
           gym-audit-timeout-ms pokemometro-sample! pokemometro-cache-opts admission-guard resume-admission-guard require-frozen-start?]
    :or {host "127.0.0.1" port 18090 allow-test-rng false allow-private-bind false
         raid-auto-tick-enabled? false}}]
  (let [allowed (cond-> loopback-hosts
                  allow-private-bind (conj "0.0.0.0"))]
    (when-not (contains? allowed host)
      (throw (ex-info "bridge_host_forbidden"
                      {:host host
                       :allowed allowed
                       :message "Bridge só binda em loopback (ou 0.0.0.0 com allow-private-bind)."})))
    (when (or (nil? token) (str/blank? token))
      (throw (ex-info "bridge_token_required" {})))
    (when (nil? store)
      (throw (ex-info "bridge_store_required" {})))
    (when (and (or maintenance-dir maintenance-token)
               (not (and maintenance-dir maintenance-token
                         (not (str/blank? maintenance-token)))))
      (throw (ex-info "maintenance_gate_configuration_incomplete"
                      {:hint "Configure maintenance-dir e maintenance-token juntos."})))
    (when (and (or admission-guard resume-admission-guard require-frozen-start?) (not maintenance-dir))
      (throw (ex-info "physical_admission_requires_maintenance" {})))
    (when (and resume-admission-guard
               (not (and admission-guard (fn? before-resume!))))
      (throw (ex-info "physical_resume_requires_preflight" {})))
    (let [maintenance-gate (when maintenance-dir
                             (if admission-guard
                               (maintenance-gate/create maintenance-dir admission-guard resume-admission-guard)
                               (maintenance-gate/create maintenance-dir)))
          _ (when (and require-frozen-start? (not= :frozen (:phase (maintenance-gate/status maintenance-gate))))
              (throw (ex-info "physical_admission_requires_frozen_start" {})))
          audit-timeout (max 100 (min 15000 (long (or gym-audit-timeout-ms 5000))))
          addr (InetSocketAddress. ^String host (int port))
          server (HttpServer/create addr 0)
          executor (Executors/newFixedThreadPool 8)
          audit-executor (Executors/newSingleThreadExecutor)
          audit-slot (Semaphore. 1)
          gym-audit-run! (when gym-audit!
                           (fn [gate audit-fn]
                             (bounded-gym-audit! gate audit-executor audit-slot
                                                 audit-fn audit-timeout)))
          pokemometro-cache
          (when pokemometro-sample!
            (pokemometro/make-cache
             (fn []
               (when (or (nil? maintenance-gate) (maintenance-gate/acquire-read! maintenance-gate))
                 (try (pokemometro-sample!)
                      (finally
                        (when maintenance-gate
                          (maintenance-gate/release-read! maintenance-gate))))))
             pokemometro-cache-opts))
          handler (make-handler store token (boolean allow-test-rng) platform-store
                                (cond-> {:raid-auto-tick-enabled?
                                         (boolean raid-auto-tick-enabled?)}
                                  pokemometro-cache (assoc :pokemometro-cache pokemometro-cache)
                                  maintenance-gate (assoc :maintenance-gate maintenance-gate)
                                  maintenance-token (assoc :maintenance-token maintenance-token)
                                  before-resume! (assoc :before-resume! before-resume!)
                                  gym-audit! (assoc :gym-audit! gym-audit!)
                                  gym-audit-run! (assoc :gym-audit-run! gym-audit-run!)
                                  credit-coins! (assoc :credit-coins! credit-coins!)
                                  score-point! (assoc :score-point! score-point!)
                                  (seq platform-hooks) (assoc :platform-hooks platform-hooks)
                                  recovery-catalog (assoc :recovery-catalog recovery-catalog)))
          sweeper (start-gameplay-sweeper! store maintenance-gate platform-store)]
      (.createContext server "/" handler)
      (.setExecutor server executor)
      (.start server)
      (let [bound (.getPort (.getAddress server))
            ;; URL interna: em 0.0.0.0 use 127.0.0.1 para health local
            url-host (if (= "0.0.0.0" host) "127.0.0.1" host)]
        {:server server
         :host host
         :port bound
         :base-url (str "http://" url-host ":" bound)
         :allow-test-rng (boolean allow-test-rng)
         :raid-auto-tick-enabled? (boolean raid-auto-tick-enabled?)
         :allow-private-bind (boolean allow-private-bind)
         :platform-enabled (boolean platform-store)
         :durable-coins? (boolean credit-coins!)
         :durable-rank? (boolean score-point!)
         :durable-blocks-admins? (boolean (seq platform-hooks))
         :idle-sweeper sweeper
         :maintenance-gate maintenance-gate
         :stop! (fn []
                  (when pokemometro-cache ((:close! pokemometro-cache)))
                  (try (.shutdownNow sweeper) (catch Exception _))
                  (try (.awaitTermination sweeper 2 TimeUnit/SECONDS) (catch Exception _))
                  (.stop server 1)
                  (try (.shutdownNow executor) (catch Exception _))
                  (try (.awaitTermination executor 2 TimeUnit/SECONDS) (catch Exception _))
                  (try (.shutdownNow audit-executor) (catch Exception _))
                  (try (.awaitTermination audit-executor 2 TimeUnit/SECONDS) (catch Exception _)))}))))

(defn stop!
  [{:keys [stop!]}]
  (when stop! (stop!)))