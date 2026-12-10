(ns odisseu.platform.domain.release-announcements
  "Contrato puro de anúncios; entrega permanece no pipeline com lease/fence."
  (:require [clojure.string :as str]))

(def eligible-states #{:eligible :pending :claimed :uncertain :completed :failed})
(def delivery-states #{:pending :claimed :uncertain :completed :failed})

(defn idempotency-key [{:keys [version content-hash chat-id]}]
  (when (every? #(and (string? %) (not-empty %)) [version content-hash chat-id])
    (str version ":" content-hash ":" chat-id)))

(defn allowed-target?
  "Sem escopo operacional, mantém o piloto. Um escopo configurado substitui
   o piloto somente pelo conjunto explícito daquela versão e conteúdo. O
   Node ainda verifica a participação ativa de cada destino antes do envio."
  [pilot scope {:keys [version content-hash chat-id] :as target} key]
  (boolean
   (and (some? (idempotency-key target))
        (= (idempotency-key target) key)
        (if (nil? scope)
          (and (string? pilot) (not (str/blank? pilot)) (= pilot chat-id))
          (when (and (string? scope) (<= 1 (count scope) 20000))
            (let [[v hash ids :as fields] (str/split scope #"\|" -1)
                  ordered (when ids (str/split ids #"," -1))
                  allowed (set ordered)]
              (and (= 3 (count fields))
                   (re-matches #"v?[0-9]+\.[0-9]+\.[0-9]+(?:-[a-zA-Z0-9.-]+)?" v)
                   (re-matches #"[a-zA-Z0-9._-]{1,128}" hash)
                   (= version v) (= content-hash hash)
                   (<= 1 (count ordered) 300)
                   (= (count ordered) (count allowed))
                   (every? #(re-matches #"[0-9]{5,24}(?:-[0-9]{5,24})?@g\.us" %) ordered)
                   (contains? allowed chat-id))))))))

(defn eligible?
  [{:keys [enabled? jvm-healthy? node-healthy? datomic-accessible?
           whatsapp-ready? version-confirmed? rollback-complete?
           authorized?]}]
  (boolean (and enabled? jvm-healthy? node-healthy? datomic-accessible?
               whatsapp-ready? version-confirmed? rollback-complete? authorized?)))

(defn event
  [{:keys [version content-hash chat-id] :as input}]
  (let [key (idempotency-key input)]
    (when key
      {:type :release
       :release-version version
       :content-hash content-hash
       :chat-id chat-id
       :idempotency-key key
       :eligibility :eligible})))

(defn normalize [m]
  (let [m (or m {})]
    {:type (keyword (or (:type m) :release))
     :release-version (str (or (:release-version m) ""))
     :content-hash (str (or (:content-hash m) ""))
     :chat-id (str (or (:chat-id m) ""))
     :idempotency-key (str (or (:idempotency-key m) ""))
     :eligibility (keyword (or (:eligibility m) :pending))
     :status (keyword (or (:status m) :pending))
     :claimant (:claimant m) :lease-until (:lease-until m)
     :fence (long (or (:fence m) 0)) :fail-count (long (or (:fail-count m) 0))
     :last-error (:last-error m) :delivery-id (:delivery-id m) :message-id (:message-id m)
     :message-claimant (:message-claimant m) :message-fence (:message-fence m)
     :send-started-at (:send-started-at m)
     :sent-at (:sent-at m) :confirmed-at (:confirmed-at m)
     :em (long (or (:em m) 0))}))
