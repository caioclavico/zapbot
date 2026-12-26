(ns odisseu.rehearsal.export-plan
  "Read-only, connection-free planning kernel. No production host adapter,
   file export, recipient key, URI, or CLI. Operates only on provided paginated
   observations; the synthetic test supplies an actual Datomic Local :mem DB."
  (:require [clojure.set :as set] [clojure.string :as str])
  (:import [java.util Date UUID] [java.security MessageDigest]
           [java.nio ByteBuffer] [java.nio.charset StandardCharsets]))

(defn- require! [ok code]
  (when-not ok (throw (ex-info "rehearsal observation refused" {:reason code}))))

(defn- digest [] (MessageDigest/getInstance "SHA-256"))
(defn- hex [^bytes b] (format "%064x" (BigInteger. 1 b)))
(defn- put-record! [^MessageDigest md ^bytes raw]
  ;; Length framing avoids ambiguous concatenation, independent of page size.
  (.update md (.array (doto (ByteBuffer/allocate 8) (.putLong (alength raw)))))
  (.update md raw))
(defn- utf8 [x] (.getBytes (pr-str x) StandardCharsets/UTF_8))
(def ^:private max-datoms 100000)
(def ^:private max-record-bytes (* 16 1024 1024))
(def ^:private max-schema-entries 16384)

(defn row [d]
  (let [_ (require! (or (not (sequential? d)) (= 5 (count d))) :invalid-row)
        [e a v tx added] (mapv #(nth d %) (range 5))]
    (require! (and (every? #(and (integer? %) (<= 0 % Long/MAX_VALUE)) [e a tx])
                   (instance? Boolean added)) :invalid-row)
    [(long e) (long a) v (long tx) added]))

(defn schema-view
  "From bounded schema metadata rows only (ident, valueType, cardinality).
   Mirrors the already validated #329 schema-view relation."
  [rows]
  (require! (<= (count rows) (* 3 max-schema-entries)) :schema-limit)
  (let [ident-id (some (fn [[e _ v _ _]] (when (= v :db/ident) e)) rows)
        ids (into {} (for [[e a v _ _] rows :when (= a ident-id)] [e v]))
        by-id (set/map-invert ids)
        types (into {} (for [[e a v _ _] rows :when (= a (by-id :db/valueType))] [e (ids v)]))
        cards (into {} (for [[e a v _ _] rows :when (= a (by-id :db/cardinality))] [e (ids v)]))]
    (require! (and ident-id (= :db/ident (ids ident-id)) (= (count ids) (count by-id))
                   (every? keyword? (vals ids)) (every? keyword? (vals types))
                   (every? keyword? (vals cards))) :schema-shape)
    {:idents ids :types types :cards cards}))

(defn- schema-step! [previous actual]
  (require! (and (= #{:idents :types :cards} (set (keys actual)))
                 (every? #(and (map? %) (<= (count %) max-schema-entries)) (vals actual))) :schema-shape)
  (doseq [k [:idents :types :cards] [id value] (get previous k)]
    (require! (= value (get-in actual [k id])) :unsupported-schema-change))
  actual)

(defn- scalar? [typ v]
  (case typ
    :db.type/ref (and (integer? v) (<= 0 v Long/MAX_VALUE))
    :db.type/long (and (or (instance? Long v) (instance? Integer v)) (<= Long/MIN_VALUE v Long/MAX_VALUE))
    :db.type/double (and (instance? Double v) (Double/isFinite v))
    :db.type/string (and (string? v) (<= (count v) max-record-bytes))
    :db.type/keyword (keyword? v)
    :db.type/boolean (instance? Boolean v)
    :db.type/instant (instance? Date v)
    :db.type/uuid (instance? UUID v)
    false))
(defn- row-schema! [schema [_ a v _ _]]
  (let [ident (get-in schema [:idents a]) typ (get-in schema [:types a])]
    (require! (not (contains? #{:db/tupleAttrs :db/tupleType :db/tupleTypes :db/fn} ident))
              :unsupported-schema-feature)
    (require! (not (and (= :db/noHistory ident) (true? v))) :unsupported-no-history)
    (require! (scalar? typ v) :unsupported-datom)
    typ))

(defn- known-duplicate! [schema rows]
  ;; Same narrowly reviewed #329 migration019 native duplicate exception.
  ;; Verify multiset, never silently dedup native log.
  (let [ids (:idents schema) repeated (filter #(> (val %) 1) (frequencies rows))]
    (when (seq repeated)
      (require! (= 1 (count repeated)) :unsupported-native-duplicate)
      (let [[[e a v tx added] n] (first repeated)]
        (require! (and (= n 2) (false? added) (= :operation-receipt/id (ids e))
                       (= :db/unique (ids a)) (= :db.unique/identity (ids v))
                       (= 1 (count (filter (fn [[_ a2 v2 tx2 add2]]
                                            (and (= tx tx2) add2 (= :odisseu.schema/migration-id (ids a2))
                                                 (= "pokemon/019-operation-receipt-unique-value" v2))) rows)))
                       (= 1 (count (filter (fn [[e2 a2 v2 tx2 add2]]
                                            (and (= e e2) (= a a2) (= tx tx2) add2
                                                 (= :db.unique/value (ids v2)))) rows))))
                  :unsupported-native-duplicate)))
    (count repeated)))

(defn- opaque-category [v]
  ;; Conservative observation, NOT a semantic classification or rewrite.
  ;; Structured and numeric-looking data require an actual domain scanner.
  (let [s (str/trim v)]
    (cond
      (str/starts-with? s "odisseu.gz;") :compressed
      (or (str/starts-with? s "{") (str/starts-with? s "[") (str/starts-with? s "(")
          (str/starts-with? s "#")) :structured
      (re-find #"(?<![0-9])[0-9]{7,19}(?![0-9])" s) :numeric-candidate
      :else :unclassified-string)))

(defn- canonical-schema [schema]
  (into (sorted-map) (for [[k m] schema] [k (into (sorted-map) m)])))
(defn- bounded-tx! [observation schema previous-tx schema-edn]
  (require! (and (= #{:t :data} (set (keys observation))) (integer? (:t observation))
                 (sequential? (:data observation))) :transaction-shape)
  (let [datas (:data observation)
        rows (mapv row (take (inc max-datoms) datas))
        tx (nth (first rows) 3 nil)]
    (require! (and (seq rows) (<= (count rows) max-datoms)
                   (every? #(= tx (nth % 3)) rows)
                   (or (nil? previous-tx) (< previous-tx tx))) :transaction-identity)
    (doseq [r rows] (row-schema! schema r))
    (require! (<= (reduce (fn [n r]
                           (let [size (+ n (alength (utf8 r)))]
                             (require! (<= size max-record-bytes) :transaction-size) size)) 0 rows)
                  max-record-bytes) :transaction-size)
    (let [times (filter (fn [[_ a _ _ _]] (= :db/txInstant (get-in schema [:idents a]))) rows)]
      (require! (and (= 1 (count times)) (= tx (ffirst times))
                     (instance? Date (nth (first times) 2)) (true? (last (first times)))) :transaction-instant)
      (let [dup (known-duplicate! schema rows)
            types (map #(get-in schema [:types (nth % 1)]) rows)
            opaques (frequencies (for [[_ a v _ _] rows :when (= :db.type/string (get-in schema [:types a]))]
                                  (opaque-category v)))
            sorted (vec (sort-by pr-str rows))
            raw (.getBytes (str "[" (pr-str (:t observation)) " " schema-edn " " (pr-str sorted) "]") StandardCharsets/UTF_8)]
        (require! (<= (alength raw) max-record-bytes) :transaction-size)
        {:tx tx :time (.getTime ^Date (nth (first times) 2)) :raw raw
         :count (count rows) :duplicate dup :history-count (count (distinct rows))
         :types (frequencies types) :opaque opaques}))))

(defn- pass!
  [{:keys [page schema-at latest-basis schema-history]} start basis page-size]
  (let [md (digest) end (inc basis)
        initial (schema-step! {} (schema-at (dec start)))
        checked-history (when schema-history
                          (let [ids (set/map-invert (:idents initial))
                                attr-ids (mapv ids [:db/ident :db/valueType :db/cardinality])
                                _ (require! (and (every? integer? attr-ids) (= 3 (count (set attr-ids)))) :schema-shape)
                                rows (mapv row (take (inc (* 3 max-schema-entries)) (schema-history)))]
                            (require! (and (<= (count rows) (* 3 max-schema-entries))
                                           (every? #(contains? (set attr-ids) (nth % 1)) rows)
                                           (= (count rows) (count (distinct rows)))) :schema-history-shape)
                            {:ids (set attr-ids) :by-tx (group-by #(nth % 3) rows)}))
        schema-initial-edn (pr-str (canonical-schema initial))]
    (loop [cursor start schema initial schema-edn schema-initial-edn
           witnessed #{} last-tx nil last-time nil
           first-t nil last-t nil first-tx nil tx-count 0 datom-count 0 history-count 0 duplicate-count 0
           bytes 0 types {} opaque {} pages 0]
      (require! (= basis (latest-basis)) :basis-drift)
      (require! (< pages 1000000) :page-limit)
      (let [xs (vec (take (inc page-size) (page cursor end page-size)))]
        (require! (<= (count xs) page-size) :page-overflow)
        (if (empty? xs)
          (do (require! (= basis (latest-basis)) :basis-drift)
              (require! (and (pos? tx-count) (= first-t start) (= last-t basis)) :incomplete-terminal-range)
              (when checked-history
                (require! (= witnessed (set (filter #(<= first-tx % last-tx) (keys (:by-tx checked-history)))))
                          :schema-history-mismatch)
                (require! (= schema (schema-step! schema (schema-at basis))) :schema-history-mismatch))
              {:start-t first-t :end-t last-t :transactions tx-count
               :native-datoms datom-count :projected-history-count history-count
               :duplicate-controls duplicate-count :canonical-bytes bytes
               :types types :opaque opaque :first-tx first-tx :last-tx last-tx :commitment (hex (.digest md)) :pages pages})
          (let [times (mapv :t xs)]
            (require! (and (every? integer? times) (<= cursor (first times))
                           (< (last times) end) (or (= 1 (count times)) (apply < times))) :page-order)
            (let [[schema schema-edn witnessed last-tx last-time tx-count datom-count history-count duplicate-count bytes types opaque]
                  (reduce (fn [[s se seen pt ptime n d h duplicates b ty op] tx]
                            (let [native-rows (when checked-history (mapv row (take (inc max-datoms) (:data tx))))
                                  _ (when checked-history (require! (and (seq native-rows) (<= (count native-rows) max-datoms)) :transaction-identity))
                                  native-tx (when checked-history (nth (first native-rows) 3))
                                  observed-schema (when checked-history (filter #(contains? (:ids checked-history) (nth % 1)) native-rows))
                                  expected-schema (when checked-history (get (:by-tx checked-history) native-tx []))
                                  _ (when checked-history (require! (= (frequencies observed-schema) (frequencies expected-schema)) :schema-history-mismatch))
                                  changing? (or (nil? checked-history) (seq expected-schema))
                                  next-schema (if changing? (schema-step! s (schema-at (:t tx))) s)
                                  next-edn (if (= next-schema s) se (pr-str (canonical-schema next-schema)))
                                  next-seen (if (and checked-history changing?) (conj seen native-tx) seen)
                                  {:keys [time raw count duplicate history-count] :as observed}
                                  (bounded-tx! tx next-schema pt next-edn)]
                              (require! (or (nil? ptime) (<= ptime time)) :transaction-instant-order)
                              (require! (<= (+ duplicates duplicate) 1) :unsupported-native-duplicate)
                              (put-record! md raw)
                              [next-schema next-edn next-seen (:tx observed) time (inc n) (+ d count)
                               (+ h history-count) (+ duplicates duplicate) (+ b (alength ^bytes raw))
                               (merge-with + ty (:types observed)) (merge-with + op (:opaque observed))]))
                          [schema schema-edn witnessed last-tx last-time tx-count datom-count history-count duplicate-count bytes types opaque] xs)]
              (recur (inc (last times)) schema schema-edn witnessed last-tx last-time (or first-t (first times)) (last times)
                     (or first-tx (nth (first (:data (first xs))) 3)) tx-count datom-count history-count duplicate-count bytes types opaque (inc pages)))))))))

(defn- index-pass! [{:keys [index-page latest-basis schema-at]} basis first-tx last-tx index page-size]
  ;; Offset pagination is bounded but may be expensive on very large indexes.
  ;; Count and ordered digest are observations, not proof of log/index equality.
  (let [md (digest) schema (schema-at basis)]
    (loop [offset 0 prior nil selected 0 pages 0]
      (require! (= basis (latest-basis)) :basis-drift)
      (require! (< pages 1000000) :index-page-limit)
      (let [rows (mapv row (take (inc page-size) (index-page index offset page-size)))]
        (require! (<= (count rows) page-size) :index-page-overflow)
        (if (empty? rows)
          (do (require! (= basis (latest-basis)) :basis-drift)
              {:count selected :commitment (hex (.digest md)) :pages pages})
          (do (require! (and (or (nil? prior) (not= prior (first rows)))
                             (= (count rows) (count (distinct rows)))) :index-duplicate)
              (let [scope (filter #(<= first-tx (nth % 3) last-tx) rows)]
                (doseq [r scope]
                  (row-schema! schema r)
                  (let [raw (utf8 r)]
                    (require! (<= (alength raw) max-record-bytes) :transaction-size)
                    (put-record! md raw)))
                (recur (+ offset (count rows)) (last rows)
                       (+ selected (count scope)) (inc pages)))))))))

(defn- index-stream! [{:keys [index-seq latest-basis schema-at]} basis first-tx last-tx index page-size]
  ;; Separate native iterator per pass, no growing offset. The iterator must
  ;; expose complete native EAVT order; each page is independently bounded.
  (let [md (digest) schema (schema-at basis)]
    (loop [remaining (seq (index-seq index page-size)) prior nil selected 0 pages 0]
      (require! (= basis (latest-basis)) :basis-drift)
      (require! (< pages 1000000) :index-page-limit)
      (if-not remaining
        {:count selected :commitment (hex (.digest md)) :pages pages}
        (let [rows (mapv row (take page-size remaining))
              _ (require! (and (seq rows) (or (nil? prior) (not= prior (first rows)))
                               (= (count rows) (count (distinct rows)))) :index-duplicate)
              scope (filter #(<= first-tx (nth % 3) last-tx) rows)]
          (doseq [r scope]
            (row-schema! schema r)
            (let [raw (utf8 r)]
              (require! (<= (alength raw) max-record-bytes) :transaction-size)
              (put-record! md raw)))
          (recur (seq (drop page-size remaining)) (last rows)
                 (+ selected (count scope)) (inc pages)))))))

(defn- index-summary! [observations basis a page-size]
  (when-let [p (or (:index-seq observations) (:index-page observations))]
    (require! (ifn? p) :arguments)
    (let [scan (if (:index-seq observations) index-stream! index-pass!)
          check (fn [idx]
                  (let [x (scan observations basis (:first-tx a) (:last-tx a) idx page-size)
                        y (scan observations basis (:first-tx a) (:last-tx a) idx (inc page-size))]
                    (require! (= (dissoc x :pages) (dissoc y :pages)) :independent-index-drift)
                    (assoc x :independent-pages (:pages y))))
          cur (check :current) hist (check :history)]
      (require! (= (:count hist) (:projected-history-count a)) :history-count-drift)
      {:current cur :history hist :history-count-matches true})))

(defn dry-run
  "Read-only aggregate, two bounded independent page scans. start is explicitly
   the first application range after the separately verified engine bootstrap;
   no arbitrary skipped history is authorized here. No payload or identifiers
   returned. Callback contract is not an authorization or host attestation.
   This is not export permission; opaque values remain unresolved."
  [observations start basis page-size]
  (require! (and (integer? start) (integer? basis) (<= 1 start basis) (< basis Long/MAX_VALUE)
                 (integer? page-size) (<= 2 page-size 256)
                 (every? ifn? (map observations [:page :schema-at :latest-basis]))) :arguments)
  (try
    (let [a (pass! observations start basis page-size)
          ;; Retain a full original per-transaction native as-of schema
          ;; verification pass. Even a correlated omission in log and schema
          ;; history cannot silently replace this independent observation.
          b (pass! (dissoc observations :schema-history) start basis (if (= page-size 2) 3 (dec page-size)))]
      (require! (= (dissoc a :pages) (dissoc b :pages)) :independent-page-drift)
      (let [indexes (index-summary! observations basis a page-size)]
        (require! (= basis ((:latest-basis observations))) :basis-drift)
        (-> a (dissoc :first-tx :last-tx) (assoc :status :aggregate-only :basis basis :independent-pages (:pages b)
                     :indexes indexes
                     :source-identity-verified false :index-equivalence-verified false
                     :opaque-semantics-verified false :export-authority false :release-authority false))))
    (catch clojure.lang.ExceptionInfo x
      {:status :refused
       :reason (let [code (:reason (ex-data x))]
                 (if (contains? #{:invalid-row :schema-limit :schema-shape :unsupported-schema-change
                                  :schema-history-shape :schema-history-mismatch :unsupported-schema-feature :unsupported-no-history :unsupported-datom
                                  :unsupported-native-duplicate :transaction-shape :transaction-identity
                                  :transaction-instant :transaction-size :basis-drift :page-overflow
                                  :incomplete-terminal-range :page-limit :page-order :transaction-instant-order
                                  :independent-page-drift :arguments :index-page-limit :index-page-overflow
                                  :index-duplicate :independent-index-drift :history-count-drift} code) code :provider-observation-error))
       :export-authority false :release-authority false})
    (catch Exception _
      {:status :refused :reason :provider-observation-error :export-authority false :release-authority false})))
