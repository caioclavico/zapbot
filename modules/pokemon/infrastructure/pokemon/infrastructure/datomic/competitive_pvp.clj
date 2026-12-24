(ns pokemon.infrastructure.datomic.competitive-pvp
  "Receipts competitivos somente na transação terminal canônica, sem economia."
  (:require [clojure.edn :as edn]
            [datomic.client.api :as d]
            [pokemon.domain.battle :as battle]
            [pokemon.domain.competitive-pvp :as competitive]
            [pokemon.domain.identities :as id]
            [pokemon.domain.mission-catalog :as catalog]
            [pokemon.domain.mundo :as mundo]))

(def ^:private max-projection-result 4096)

(defn- event-row [db source]
  (d/pull db '[*] [:mission-event/key (pr-str source)]))

(defn- exists? [db source] (some? (:mission-event/key (event-row db source))))

(defn- fence-cas? [tx lookup attr]
  (some #(and (vector? %) (= :db/cas (first %))
              (= lookup (second %)) (= attr (nth % 2 nil))) tx))

(defn- participant [db chat before side]
  (let [pid (get-in before [:jogadores side])
        sid (get-in before [:saves side])
        fence (get-in before [:fences side])]
    (when (and (string? pid) (string? sid) (some? fence))
      (let [pk (id/player-key chat pid)
            sk (id/save-key chat pid sid)
            player (d/pull db '[*] [:player/key pk])
            save (d/pull db '[*] [:save/key sk])]
        ;; Both must still be on the exact original save and generation.
        ;; If a legacy/uncertain snapshot lacks evidence, don't credit either.
        (when (and (:player/key player) (:save/key save)
                   (= sid (:player/active-save-id player))
                   (= fence (:player/fence-generation player)))
          {:pid pid :sid sid :pk pk :sk sk :fence fence :save save})))))

(defn- participant-fences [tx {:keys [pk sk fence sid save]}]
  (let [p [:player/key pk] s [:save/key sk]]
    (cond-> []
      (not (fence-cas? tx p :player/active-save-id))
      (conj [:db/cas p :player/active-save-id sid sid])
      (not (fence-cas? tx p :player/fence-generation))
      (conj [:db/cas p :player/fence-generation fence fence])
      (not (fence-cas? tx s :save/revision))
      (conj [:db/cas s :save/revision (:save/revision save) (inc (long (:save/revision save 0)))]))))

(defn- mission-row [source participant receipt-id data]
  {:mission-event/key (pr-str source)
   :mission-event/save [:save/key (:sk participant)]
   :mission-event/operation receipt-id
   :mission-event/data-edn (pr-str (assoc data :source source))})

(defn attach
  "Enriquece a TX canônica após as missões legadas. Nada retroativo, nem
   mudança em resultado, XP, dinheiro ou catálogo V2."
  [db writer built instant]
  (if-not (competitive/enabled?)
    built
    (let [receipt (some #(when (and (map? %) (= "pvp-turn" (:operation-receipt/kind %))) %) (:tx built))
          after (get-in built [:result :battle])
          bid (:battle-id after)
          before (when (and receipt bid)
                   (battle/decode-compact-edn (:battle/state-edn (d/pull db '[:battle/state-edn] [:battle/id bid]))))
          chat (:chat-id writer)
          winner (:outcome after)]
      (if-not (and receipt bid (= :pvp (:kind before)) (= :pvp (:kind after))
                   (= chat (:chat-id before) (:chat-id after))
                   (:competitive-v1 before) (:competitive-v1 after)
                   (= :active (:phase before)) (:active? before)
                   (= :finished (:phase after)) (not (:active? after))
                   (#{:x :o} winner)
                   (= (:jogadores before) (:jogadores after))
                   (= (:saves before) (:saves after))
                   (= (:fences before) (:fences after)))
        built
        (let [x (participant db chat before :x)
              o (participant db chat before :o)
              actor (some #(when (= (:pid %) (:player-id writer)) %) [x o])]
          (if-not (and x o actor (not= (:pid x) (:pid o))
                       (= (:sid actor) (:save-id writer))
                       (= (:fence actor) (:fence-generation writer)))
            built
            (let [tz (or (not-empty (System/getenv "MISSOES_TIMEZONE")) mundo/default-timezone)
                  {:keys [day week]} (catalog/periods instant tz)
                  completion (competitive/completion-source bid)
                  pair (competitive/pair-source chat day (:pid x) (:pid o))
                  xs (competitive/result-source chat (:pid x) (:sid x) week bid)
                  os (competitive/result-source chat (:pid o) (:sid o) week bid)
                  ;; Canonical turn/idempotence already guards commit; event keys are
                  ;; unique/value, not upsert. Refuse to re-emit either side.
                  existing? (or (exists? db completion) (exists? db xs) (exists? db os))
                  engaged? (competitive/engaged? after)
                  claimed? (exists? db pair)
                  eligible? (and engaged? (not claimed?))
                  reason (cond (not engaged?) :insufficient-engagement claimed? :opponent-day-limit :else :eligible)
                  receipt-id (or (:db/id receipt) (str "competitive-source-" (:operation-receipt/id receipt)))
                  base {:type :pvp-competitive-result :version 1 :chat-id chat :battle-id bid
                        :instant (str instant) :timezone tz :day day :week week
                        :eligible? eligible? :eligibility reason :operation-id (:operation-receipt/id receipt)}
                  result (fn [source me opponent side]
                           (mission-row source me receipt-id
                                        (assoc base :player-id (:pid me) :save-id (:sid me)
                                               :opponent-id (:pid opponent)
                                               :result (if (= winner side) :win :loss))))]
              (if existing?
                built
                (let [tx0 (mapv #(if (= receipt %) (assoc % :db/id receipt-id) %) (:tx built))
                      tx1 (into tx0 (participant-fences tx0 x))
                      tx2 (into tx1 (participant-fences tx1 o))
                      tx3 (into tx2 [(mission-row completion x receipt-id
                                                      (assoc base :type :pvp-competitive-completion
                                                             :player-id (:pid x) :save-id (:sid x)
                                                             :opponent-id (:pid o)))
                                     (result xs x o :x) (result os o x :o)])]
                  (assoc built :tx
                         (cond-> tx3
                           eligible? (conj (mission-row pair x receipt-id
                                                        (assoc base :type :pvp-competitive-pair
                                                               :player-id (:pid x) :save-id (:sid x)
                                                               :opponent-id (:pid o)))))))))))))))

(defn snapshot
  "Read-only progress scoped to active/selected save and current period;
   if bound exceeded, report incomplete rather than pretending zero."
  [db save chat pid slot instant timezone]
  (let [{:keys [day week]} (catalog/periods instant timezone)
        key-prefix (pr-str ["pvp-competitive-result-v1" chat pid slot week])
        prefix (str (subs key-prefix 0 (dec (count key-prefix))) " ")
        rows (d/q {:query '[:find ?key ?data
                            :in $ ?save ?prefix
                            :where [?e :mission-event/save ?save]
                                   [?e :mission-event/key ?key]
                                   [(clojure.string/starts-with? ?key ?prefix)]
                                   [?e :mission-event/data-edn ?data]]
                   :args [db (:db/id save) prefix]
                   :limit (inc max-projection-result)})]
    (if (> (count rows) max-projection-result)
      {:version 1 :rewards-enabled false :available false :reason "projection-limit"}
      (let [events (mapv (comp edn/read-string second) rows)]
        (assoc (competitive/summarize events day week) :available true)))))
