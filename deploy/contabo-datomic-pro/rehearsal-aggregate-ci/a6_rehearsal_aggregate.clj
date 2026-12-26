(ns odisseu.rehearsal.aggregate
  "Administrative read-only aggregate adapter; both connections and DB values
   must be supplied by a trusted caller. No client creation, file DB open,
   CLI, export, identity or release authority. Load the exact export-plan
   kernel before this file."
  (:require [datomic.client.api :as d]
            [odisseu.rehearsal.export-plan :as export])
  (:import [java.nio.charset StandardCharsets]
           [java.security MessageDigest]))

(def ^:private max-schema-per-attr 16384)
(def ^:private max-bootstrap-transactions 64)
(def ^:private max-bootstrap-datoms 4096)
(def ^:private max-bootstrap-bytes (* 4 1024 1024))
(def ^:private max-bootstrap-string 65536)

(defn- need [ok reason]
  (when-not ok (throw (ex-info "aggregate adapter refused" {:reason reason}))))

(defn- bounded [rows n reason]
  (let [xs (vec (take (inc n) rows))]
    (need (<= (count xs) n) reason)
    xs))

(defn- schema-rows [db]
  (vec (mapcat (fn [attr]
                 (map export/row (bounded
                                  (d/datoms db {:index :aevt :components [attr] :limit (inc max-schema-per-attr)})
                                  max-schema-per-attr :schema-limit)))
               [:db/ident :db/valueType :db/cardinality])))

(defn- exact-page [conn start end size]
  (mapv #(select-keys % [:t :data])
        (bounded (d/tx-range conn {:start start :end end :limit size})
                 size :page-overflow)))

(defn- latest! [conn db basis]
  (let [latest (d/db conn)]
    (need (and (= basis (:t db)) (= basis (:t latest)) (= db latest))
          :immutable-db-drift)
    basis))

(defn- bootstrap-strings [rows bytes datoms]
  (vec (sort (map (fn [native]
                    (let [[_ _ value _ _ :as row] (export/row native)]
                      (need (and (<= (swap! datoms inc) max-bootstrap-datoms)
                                 (or (keyword? value)
                                     (integer? value)
                                     (instance? Boolean value)
                                     (instance? java.util.Date value)
                                     (instance? java.util.UUID value)
                                     (and (string? value) (<= (count value) max-bootstrap-string))))
                            :bootstrap-limit)
                      (let [s (pr-str row)]
                        (need (<= (swap! bytes + (alength (.getBytes s StandardCharsets/UTF_8)))
                                  max-bootstrap-bytes) :bootstrap-limit)
                        s)))
                  rows))))

(defn- native-bootstrap [conn db basis]
  ;; Whole bootstrap witness must fit a small, separately bounded region.
  ;; Compare all native log rows (with multiplicity) and schema datoms using
  ;; type-preserving EDN; no exemption for timestamps or system attributes.
  (let [rows (exact-page conn 0 (inc basis) max-bootstrap-transactions)
        _ (need (= (mapv :t rows) (vec (range (inc basis)))) :bootstrap-range)
        bytes (atom 0)
        datoms (atom 0)
        txs (mapv (fn [tx]
                    [(:t tx) (bootstrap-strings
                              (bounded (:data tx) max-bootstrap-datoms :bootstrap-limit)
                              bytes datoms)])
                  rows)
        schema (bootstrap-strings (schema-rows (d/as-of db basis)) bytes datoms)
        raw (.getBytes (pr-str [basis txs schema]) StandardCharsets/UTF_8)]
    (need (<= (alength raw) max-bootstrap-bytes) :bootstrap-limit)
    {:raw raw
     :sha (format "%064x" (BigInteger. 1 (.digest (MessageDigest/getInstance "SHA-256") raw)))}))

(defn- prove-bootstrap! [conn db fresh-conn fresh-db expected-basis]
  ;; The caller must establish that fresh-conn really is a new pinned-engine
  ;; database using the same storage backend, and that conn's source copy is physically authorized.
  ;; Equality here is only an independent logical bootstrap witness.
  (let [b (:t fresh-db)]
    (need (and (integer? b) (<= 0 b (dec max-bootstrap-transactions))
               (< b expected-basis) (not= conn fresh-conn) (not= db fresh-db))
          :bootstrap-shape)
    (latest! fresh-conn fresh-db b)
    (let [fresh (native-bootstrap fresh-conn fresh-db b)
          source (native-bootstrap conn db b)]
      (need (java.util.Arrays/equals ^bytes (:raw fresh) ^bytes (:raw source))
            :bootstrap-mismatch)
      (latest! fresh-conn fresh-db b)
      (latest! conn db expected-basis)
      (let [txs (exact-page conn (inc b) (inc expected-basis) 1)
            first-t (:t (first txs))]
        (need (and (= 1 (count txs)) (integer? first-t)
                   (< b first-t (inc expected-basis))) :application-range)
        {:basis b :first-t first-t :commitment (:sha source)}))))

(def ^:private adapter-reasons
  #{:arguments :schema-limit :page-overflow :immutable-db-drift
    :bootstrap-range :bootstrap-limit :bootstrap-shape :bootstrap-mismatch
    :application-range})

(defn observe
  "Read-only aggregate over a caller-supplied immutable source DB and separate
   fresh bootstrap reference of the same pinned Local engine and storage backend. The caller
   pins expected-basis from its own observation. No source or fresh connection
   is opened here. No payloads or entity IDs escape the aggregate/refusal."
  [conn db fresh-conn fresh-db expected-basis page-size]
  (try
    (need (and (integer? expected-basis) (<= 1 expected-basis) (< expected-basis Long/MAX_VALUE)
               (integer? page-size) (<= 2 page-size 256))
          :arguments)
    (latest! conn db expected-basis)
    (let [{bootstrap :basis start :first-t commitment :commitment}
          (prove-bootstrap! conn db fresh-conn fresh-db expected-basis)
          history (d/history db)
          observations {:page (fn [a b n] (exact-page conn a b n))
                        :schema-at (fn [t] (export/schema-view (schema-rows (d/as-of db t))))
                        :latest-basis #(latest! conn db expected-basis)
                        :schema-history (fn [] (schema-rows history))
                        :index-seq (fn [idx size]
                                      (need (contains? #{:current :history} idx) :arguments)
                                      (d/datoms (if (= idx :history) history db)
                                                {:index :eavt :limit -1 :chunk size}))
                        :index-page (fn [idx offset size]
                                      (need (contains? #{:current :history} idx) :arguments)
                                      (d/datoms (if (= idx :history) history db)
                                                {:index :eavt :offset offset :limit size}))}
          result (export/dry-run observations start expected-basis page-size)]
      (latest! conn db expected-basis)
      (if (= :aggregate-only (:status result))
        (assoc result :bootstrap-basis bootstrap :bootstrap-commitment commitment
               :bootstrap-matches true)
        result))
    (catch clojure.lang.ExceptionInfo x
      {:status :refused
       :reason (let [reason (:reason (ex-data x))]
                 (if (adapter-reasons reason) reason :provider-observation-error))
       :export-authority false :release-authority false})
    (catch Exception _
      {:status :refused :reason :provider-observation-error
       :export-authority false :release-authority false})))
