;; Pure synthetic-only planning model. No Datomic, storage, CLI, side effects,
;; connection/transact adapter, credentials, or publication capability.
(ns rehearsal.replay-plan
  (:require [clojure.set :as set] [clojure.string :as str])
  (:import [java.util Date UUID] [java.security MessageDigest]))

(defn- require! [ok code]
  (when-not ok (throw (ex-info (name code) {:code code}))))
(defn- logical-id? [x]
  (and (or (instance? Long x) (instance? Integer x)) (<= 0 x Long/MAX_VALUE)))
(def types #{:db.type/ref :db.type/long :db.type/double :db.type/string
             :db.type/keyword :db.type/boolean :db.type/instant :db.type/uuid})
(def cards #{:db.cardinality/one :db.cardinality/many})
(defn- scalar [type v]
  ;; Exact typed commitment, not physical EID or Java integer-width parity.
  (case type
    :db.type/ref (when (logical-id? v) [:ref (long v)])
    :db.type/long (when (and (or (instance? Long v) (instance? Integer v)) (<= Long/MIN_VALUE v Long/MAX_VALUE)) [:long (long v)])
    :db.type/double (when (and (instance? Double v) (Double/isFinite v)) [:double-bits (Double/doubleToRawLongBits v)])
    :db.type/string (when (and (string? v) (<= (count v) 65536)) [:string v])
    :db.type/keyword (when (keyword? v) [:keyword v])
    :db.type/boolean (when (instance? Boolean v) [:boolean v])
    :db.type/instant (when (instance? Date v) [:instant-ms (.getTime ^Date v)])
    :db.type/uuid (when (instance? UUID v) [:uuid (str v)])
    nil))
(defn- raw-value [v]
  (or (some #(scalar % v) [:db.type/long :db.type/double :db.type/string :db.type/keyword
                            :db.type/boolean :db.type/instant :db.type/uuid])
      (throw (ex-info "unsupported-value" {:code :unsupported-value}))))
(defn- datom-shape! [d]
  (require! (and (vector? d) (= 5 (count d))
                 (every? logical-id? [(d 0) (d 1) (d 3)])
                 (instance? Boolean (d 4))) :datom-shape)
  (raw-value (d 2))
  d)
(defn- tx-shape! [tx]
  (require! (and (= #{:t :datoms} (set (keys tx))) (logical-id? (:t tx))
                 (vector? (:datoms tx)) (seq (:datoms tx)) (<= (count (:datoms tx)) 4096))
            :transaction-shape)
  (doseq [d (:datoms tx)] (datom-shape! d))
  (require! (= 1 (count (set (map #(nth % 3) (:datoms tx))))) :transaction-identity)
  tx)
(defn- raw-commit-row [[e a v tx add]]
  [(long e) (long a) (raw-value v) (long tx) add])
(defn- hash-value [value]
  (format "%064x" (BigInteger. 1 (.digest (MessageDigest/getInstance "SHA-256")
                                         (.getBytes (pr-str value) "UTF-8")))))
(defn digest-transactions [txs]
  ;; Datom order within t is irrelevant; duplicate multiplicities are kept.
  (require! (and (vector? txs) (<= 1 (count txs) 1024)
                 (<= (reduce + (map #(count (:datoms %)) txs)) 65536)) :synthetic-size-bound)
  (doseq [tx txs] (tx-shape! tx))
  (hash-value (mapv (fn [{:keys [t datoms]}]
                     [(long t) (vec (sort-by pr-str (map raw-commit-row datoms)))]) txs)))
(defn verify-pages [{:keys [first-t end-exclusive transaction-count digest page-limit] :as manifest} pages]
  ;; An independently observed synthetic expected commitment detects omission
  ;; even when t has legitimate non-contiguous gaps. Caller is not trusted by
  ;; any operational service; this API gives no signed authority.
  (require! (and (= #{:first-t :end-exclusive :transaction-count :digest :page-limit} (set (keys manifest)))
                 (logical-id? first-t) (logical-id? end-exclusive) (< first-t end-exclusive)
                 (integer? page-limit) (<= 1 page-limit 128)
                 (integer? transaction-count) (<= 1 transaction-count 1024)
                 (string? digest) (re-matches #"[0-9a-f]{64}" digest)
                 (vector? pages) (<= 2 (count pages) 1025)) :manifest-shape)
  (let [txs (loop [cursor first-t remaining pages result []]
              (let [{:keys [start rows] :as page} (first remaining)]
                (require! (and (= #{:start :rows} (set (keys page))) (= start cursor)
                               (vector? rows) (<= (count rows) page-limit)) :page-cursor)
                (if (empty? rows)
                  (do (require! (and (= cursor end-exclusive) (nil? (next remaining))) :page-terminal) result)
                  (let [times (mapv :t rows)]
                    (doseq [tx rows] (tx-shape! tx))
                    (require! (and (<= cursor (first times)) (< (last times) end-exclusive)
                                   (or (= 1 (count times)) (apply < times)) (next remaining)
                                   (<= (+ (count result) (count rows)) transaction-count)) :page-order)
                    (recur (inc (last times)) (next remaining) (into result rows))))))]
    (require! (and (= transaction-count (count txs)) (= first-t (:t (first txs)))
                   (= end-exclusive (inc (:t (last txs))))
                   (= digest (digest-transactions txs))) :source-digest)
    txs))
(defn- schema-valid! [{:keys [idents value-types cardinalities] :as schema}]
  (require! (and (= #{:idents :value-types :cardinalities} (set (keys schema)))
                 (map? idents) (map? value-types) (map? cardinalities)
                 (every? logical-id? (keys idents)) (every? keyword? (vals idents))
                 (= (count idents) (count (set (vals idents))))
                 (= (set (keys value-types)) (set (keys cardinalities)))
                 (set/subset? (set (keys value-types)) (set (keys idents)))
                 (every? types (vals value-types)) (every? cards (vals cardinalities))) :schema-shape)
  (let [by-ident (set/map-invert idents)]
    (doseq [[ident type] [[:db/ident :db.type/keyword] [:db/valueType :db.type/ref]
                          [:db/cardinality :db.type/ref] [:db/txInstant :db.type/instant]]]
      (let [id (by-ident ident)]
        (require! (and (some? id) (= type (value-types id))
                       (= :db.cardinality/one (cardinalities id))) :bootstrap-schema))))
  schema)
(defn- injective! [mapping]
  (require! (and (map? mapping) (every? logical-id? (keys mapping))
                 (every? logical-id? (vals mapping))
                 (= (count mapping) (count (set (vals mapping))))) :identity-collision)
  mapping)
(defn- dynamic-schema [schema datoms]
  (let [i (set/map-invert (:idents schema))
        kinds {(i :db/ident) :idents (i :db/valueType) :value-types (i :db/cardinality) :cardinalities}
        changes (filter #(contains? kinds (nth % 1)) datoms)
        post (reduce (fn [s [e a v _ added]]
                       (let [k (kinds a) value (if (= k :idents) v (get-in schema [:idents v]))
                             old (get-in s [k e])]
                         ;; Existing schema identity/type/cardinality is immutable
                         ;; in this foundation. New attributes are admitted only
                         ;; when the complete typed schema is present in this t.
                         (require! (and added (some? value) (or (nil? old) (= old value))) :schema-transformation)
                         (assoc-in s [k e] value)))
                     schema changes)]
    (schema-valid! post)
    (doseq [[e k] (map (fn [[e a _ _ _]] [e (kinds a)]) changes)
            :when (#{:value-types :cardinalities} k)]
      (require! (and (contains? (:value-types post) e) (contains? (:cardinalities post) e)) :incomplete-attribute))
    post))
(defn- typed-row [schema [e a v tx added]]
  (let [type (get-in schema [:value-types a])
        value (scalar type v)]
    (require! (and type value) :unknown-type)
    [(long e) (long a) value (long tx) added]))
(defn- native-duplicate? [schema datoms]
  ;; Only the exact known migration019 retract2/add1 + marker shape from
  ;; #329; do not deduplicate native output. Any other repeat fails closed.
  (let [duplicates (filter #(> (second %) 1) (frequencies (mapv #(typed-row schema %) datoms)))
        idents (:idents schema)]
    (when (seq duplicates)
      (require! (= 1 (count duplicates)) :unknown-native-duplicate)
      (let [[[e a [tag ref-id] tx added] n] (first duplicates)]
        (require! (and (= n 2) (false? added) (= tag :ref)
                       (= :operation-receipt/id (idents e))
                       (= :db/unique (idents a)) (= :db.unique/identity (idents ref-id))
                       (= 1 (count (filter (fn [[e2 a2 v2 tx2 add2]]
                                             (and (= [e a tx] [e2 a2 tx2]) add2 (= :db.unique/value (idents v2)))) datoms)))
                       (= 1 (count (filter (fn [[_ a2 v2 tx2 add2]]
                                             (and (= tx tx2) add2 (= :odisseu.schema/migration-id (idents a2))
                                                  (= "pokemon/019-operation-receipt-unique-value" v2))) datoms))))
                  :unknown-native-duplicate))
      true)))
(defn- opaque-refused? [value app-ids]
  ;; Deliberately refuse all serialized structures/encoded payloads rather
  ;; than guess a business-specific format or rewrite untyped strings.
  (let [s (str/trim value)]
    (or (some #(str/starts-with? s %) ["{" "[" "(" "#" "odisseu.gz;"])
        (re-find #"(?i)(?:db/id|\beid\b|entity[-_]id|tx[-_]id|datomic[-_]id)" s)
        (some (fn [digits]
                (try (contains? app-ids (Long/parseLong digits))
                     (catch NumberFormatException _ true)))
              (re-seq #"[0-9]{1,20}" s)))))
(defn- tx-eid [tx] (nth (first (:datoms tx)) 3))
(defn begin [manifest pages bootstrap system-map]
  (schema-valid! bootstrap)
  (injective! system-map)
  (require! (= (set (keys (:idents bootstrap))) (set (keys system-map))) :system-map-coverage)
  (let [txs (verify-pages manifest pages)
        used (set (mapcat (fn [{:keys [datoms]}] (mapcat #(vector (nth % 0) (nth % 1) (nth % 3)) datoms)) txs))]
    {:pending txs :pending-commits (mapv #(digest-transactions [%]) txs)
     :manifest manifest :schema bootstrap :mapping system-map
     :app-ids (set/difference used (set (keys system-map)))
     :accepted 0 :last-t nil :last-target-t nil :last-instant-ms nil :native-duplicate-seen? false}))
(defn next-plan [{:keys [pending pending-commits schema mapping app-ids last-t last-instant-ms native-duplicate-seen?]}]
  (require! (seq pending) :no-pending-transaction)
  (let [{:keys [t datoms] :as tx} (first pending)
        _ (require! (= (digest-transactions [tx]) (first pending-commits)) :pending-transaction-drift)
        id (tx-eid tx)
        _ (require! (and (or (nil? last-t) (< last-t t)) (not (contains? mapping id))) :transaction-reuse)
        post (dynamic-schema schema datoms)
        duplicate (native-duplicate? post datoms)
        instant-rows (filter #(= :db/txInstant (get-in post [:idents (nth % 1)])) datoms)
        _ (require! (and (= 1 (count instant-rows)) (= id (ffirst instant-rows))
                         (instance? Date (nth (first instant-rows) 2)) (last (first instant-rows))) :tx-instant)
        instant-ms (.getTime ^Date (nth (first instant-rows) 2))
        _ (require! (or (nil? last-instant-ms) (<= last-instant-ms instant-ms)) :tx-instant-order)
        _ (require! (not (and native-duplicate-seen? duplicate)) :native-duplicate-reused)
        new-entities (set (for [[e _ _ _ added] datoms :when (and added (not (contains? mapping e)))] e))
        additions (conj new-entities id)
        known? #(or (contains? mapping %) (contains? additions %))
        name-for (fn [eid]
                   (cond (= eid id) [:new-transaction eid]
                         (contains? mapping eid) [:mapped (mapping eid)]
                         (contains? additions eid) [:new-entity eid]
                         :else (throw (ex-info "unknown-reference" {:code :unknown-reference}))))]
    (doseq [[e a v tx-id added :as d] datoms]
      (typed-row post d)
      (require! (= tx-id id) :transaction-identity)
      ;; Same-t schema introduction may establish future attrs, but this
      ;; pure foundation does not assert that data using a new attr can be
      ;; transacted in the schema transaction; unsupported, refuse.
      (require! (and (contains? (:value-types schema) a) (contains? mapping a)) :uninstalled-attribute)
      (require! (known? e) :unknown-entity)
      (when-not added (require! (contains? mapping e) :retraction-before-add))
      (let [type (get-in post [:value-types a]) attr (get-in post [:idents a])]
        (require! (not (contains? #{:db/tupleAttrs :db/tupleType :db/tupleTypes :db/fn} attr)) :unsupported-schema-feature)
        (require! (not (and (= attr :db/noHistory) (true? v))) :unsupported-no-history)
        (when (= type :db.type/ref)
          (require! (known? v) :unknown-reference)
          (when-not added (require! (contains? mapping v) :reference-retraction-before-add)))
        (when (= type :db.type/string)
          (require! (not (opaque-refused? v app-ids)) :opaque-value))))
    ;; Abstract expected observations only: these are NOT Datomic tx forms.
    {:source-t t :source-transaction id :instant-ms instant-ms :schema post :allocations additions
     :duplicate-native? (boolean duplicate)
     :expected
     (mapv (fn [[e a v tx added]]
             [(name-for e) (name-for a)
              (if (= :db.type/ref (get-in post [:value-types a])) (name-for v)
                  (scalar (get-in post [:value-types a]) v))
              (name-for tx) added]) datoms)}))
(defn accept-observation [state allocations observation]
  (tx-shape! observation)
  (let [observed (:datoms observation) target-t (:t observation)
        _ (require! (or (nil? (:last-target-t state)) (< (:last-target-t state) target-t)) :target-t-order)
        plan (next-plan state)
        tx (first (:pending state))
        prior (:mapping state)
        _ (injective! allocations)
        _ (require! (and (= (:allocations plan) (set (keys allocations)))
                         (empty? (set/intersection (set (keys prior)) (set (keys allocations))))) :allocation-coverage)
        mapping (injective! (merge prior allocations))
        inverse (set/map-invert mapping)
        inv! (fn [x] (let [source (inverse x)] (require! (some? source) :unknown-target-id) source))
        schema (:schema plan)
        _ (require! (and (vector? observed) (= (count observed) (count (:datoms tx)))) :target-datom-count)
        actual (mapv (fn [d]
                       (datom-shape! d)
                       (let [[e a v t added] d source-a (inv! a)
                             source-v (if (= :db.type/ref (get-in schema [:value-types source-a])) (inv! v) v)]
                         (typed-row schema [(inv! e) source-a source-v (inv! t) added]))) observed)
        expected (mapv #(typed-row schema %) (:datoms tx))]
    (require! (= (frequencies expected) (frequencies actual)) :target-multiset-drift)
    (-> state (assoc :schema schema :mapping mapping :pending (subvec (:pending state) 1)
                     :pending-commits (subvec (:pending-commits state) 1)
                     :last-t (:t tx) :last-target-t target-t :last-instant-ms (:instant-ms plan) :native-duplicate-seen?
                     (or (:native-duplicate-seen? state) (:duplicate-native? plan)))
        (update :accepted inc))))
(defn complete? [state]
  (and (empty? (:pending state)) (empty? (:pending-commits state)) (= (:accepted state) (get-in state [:manifest :transaction-count]))))
