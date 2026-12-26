(ns a6.rehearsal-native-frames
  "Code-only synthetic Local native frame producer. Caller supplies already
   admitted immutable source and fresh same-engine persistent reference.
   No source opening, storage, persistence, export CLI, key or authority.
   The caller must establish and authenticate resume checkpoint provenance."
  (:require [datomic.client.api :as d]
            [odisseu.rehearsal.aggregate]
            [odisseu.rehearsal.export-plan])
  (:import [java.nio ByteBuffer]
           [java.nio.charset StandardCharsets]
           [java.security MessageDigest]
           [java.util Arrays]))

(defn- need [ok reason]
  (when-not ok (throw (ex-info "native frame observation refused" {:reason reason}))))

(defn- kernel [symbol]
  (or (ns-resolve 'odisseu.rehearsal.export-plan symbol)
      (throw (ex-info "native frame kernel unavailable" {}))))
(defn- adapter [symbol]
  (or (ns-resolve 'odisseu.rehearsal.aggregate symbol)
      (throw (ex-info "native frame adapter unavailable" {}))))

(def ^:private latest! (adapter 'latest!))
(def ^:private exact-page (adapter 'exact-page))
(def ^:private native-bootstrap (adapter 'native-bootstrap))
(def ^:private schema-rows (adapter 'schema-rows))
(def ^:private schema-view (kernel 'schema-view))
(def ^:private schema-step! (kernel 'schema-step!))
(def ^:private canonical-schema (kernel 'canonical-schema))
(def ^:private bounded-tx! (kernel 'bounded-tx!))

(defn- sha [^bytes raw]
  (format "%064x" (BigInteger. 1 (.digest (MessageDigest/getInstance "SHA-256") raw))))
(defn- sha-text [s]
  (sha (.getBytes ^String s StandardCharsets/UTF_8)))
(defn- hash? [s] (and (string? s) (boolean (re-matches #"[0-9a-f]{64}" s))))
(defn- unsigned-long? [v] (and (integer? v) (<= 0 v Long/MAX_VALUE)))

(defn- frame [^bytes canonical]
  ;; Identical framing to the aggregate commitment: an 8-byte signed-positive
  ;; big-endian length followed by the exact canonical transaction EDN.
  (let [n (alength canonical)
        out (ByteBuffer/allocate (+ 8 n))]
    (need (<= 1 n (* 16 1024 1024)) :transaction-size)
    (.putLong out n)
    (.put out canonical)
    (.array out)))

(defn- schema-at [db t]
  (schema-step! {} (schema-view (schema-rows (d/as-of db t)))))
(defn- schema-edn [schema] (pr-str (canonical-schema schema)))

(defn- bootstrap! [conn db fresh-conn fresh-db basis]
  ;; Do not invoke prove-bootstrap! here: it additionally rereads the first
  ;; application transaction. On resume only bounded bootstrap + previous
  ;; checkpoint transaction may be read before continuation.
  (let [b (:t fresh-db)]
    (need (and (unsigned-long? b) (< b 64) (< b basis)
               (not= conn fresh-conn) (not= db fresh-db)) :bootstrap-shape)
    (latest! fresh-conn fresh-db b)
    (let [reference (native-bootstrap fresh-conn fresh-db b)
          source (native-bootstrap conn db b)]
      (need (Arrays/equals ^bytes (:raw reference) ^bytes (:raw source)) :bootstrap-mismatch)
      (latest! fresh-conn fresh-db b)
      (latest! conn db basis)
      {:basis b :sha256 (:sha source)})))

(defn- canonical-count-keys [counts]
  (into (sorted-map) (map (fn [[k v]] [(subs (str k) 1) v]) counts)))

(defn- checked-frame [tx schema previous-tx previous-time schema-text duplicate-total]
  (let [{:keys [time raw count duplicate history-count types opaque] :as observed}
        (bounded-tx! tx schema previous-tx schema-text)
        framed (frame raw)
        total (+ duplicate-total duplicate)]
    (need (and (or (nil? previous-time) (<= previous-time time)) (<= total 1))
          (if (> total 1) :unsupported-native-duplicate :transaction-instant-order))
    {:metadata {:t (:t tx) :txId (:tx observed) :txInstantMillis time
                :nativeDatoms count :projectedHistoryCount history-count
                :duplicateControls duplicate :duplicateControlsTotal total
                :schemaSha256 (sha-text schema-text) :frameSha256 (sha framed)
                :types (canonical-count-keys types) :opaque (canonical-count-keys opaque)}
     :frame framed}))

(defn- restore-checkpoint! [conn db bootstrap-basis basis start checkpoint]
  (need (and (map? checkpoint)
             (= #{:previousT :txId :txInstantMillis :schemaSha256 :frameSha256 :duplicateControlsTotal}
                (set (keys checkpoint)))
             (every? unsigned-long? ((juxt :previousT :txId :duplicateControlsTotal) checkpoint))
             (integer? (:txInstantMillis checkpoint))
             (<= Long/MIN_VALUE (:txInstantMillis checkpoint) Long/MAX_VALUE)
             (hash? (:schemaSha256 checkpoint)) (hash? (:frameSha256 checkpoint))
             (<= (:duplicateControlsTotal checkpoint) 1)
             (< bootstrap-basis start)
             (<= start (:previousT checkpoint) basis)) :checkpoint-shape)
  (let [t (:previousT checkpoint)
        txs (exact-page conn t (inc t) 2)
        _ (need (and (= 1 (count txs)) (= t (:t (first txs)))) :checkpoint-transaction)
        schema (schema-at db t)
        text (schema-edn schema)
        {:keys [metadata]} (checked-frame (first txs) schema nil nil text 0)
        _ (need (and (= (:txId checkpoint) (:txId metadata))
                     (= (:txInstantMillis checkpoint) (:txInstantMillis metadata))
                     (= (:schemaSha256 checkpoint) (:schemaSha256 metadata))
                     (= (:frameSha256 checkpoint) (:frameSha256 metadata))
                     (<= (:duplicateControls metadata) (:duplicateControlsTotal checkpoint)))
                 :checkpoint-mismatch)]
    (latest! conn db basis)
    {:schema schema :schema-text text :previous-tx (:txId checkpoint)
     :previous-time (:txInstantMillis checkpoint) :duplicate-total (:duplicateControlsTotal checkpoint)
     :cursor (inc t) :last-t t}))

(defn- checkpoint-for [metadata]
  {:previousT (:t metadata) :txId (:txId metadata) :txInstantMillis (:txInstantMillis metadata)
   :schemaSha256 (:schemaSha256 metadata) :frameSha256 (:frameSha256 metadata)
   :duplicateControlsTotal (:duplicateControlsTotal metadata)})

(defn produce
  "Emit one complete native Local frame at a time, no raw persistence and no
   aggregate/index prescan. Request is {:basis t :startT first-app-t :resume
   nil|authenticated-checkpoint}. For resumed requests caller must authenticate
   that checkpoint's whole-prefix commitment and initial range separately;
   this function independently verifies only exact previous native tx/frame,
   previous as-of schema and current immutable basis. emit! receives metadata
   and framed bytes, and must finish or throw before any next frame.
   This is synthetic code-only; never an authorization to read real data."
  [conn db fresh-conn fresh-db request page-size emit!]
  (need (and (map? request) (= #{:basis :startT :resume} (set (keys request)))
             (unsigned-long? (:basis request)) (< (:basis request) Long/MAX_VALUE)
             (unsigned-long? (:startT request)) (<= 1 (:startT request) (:basis request))
             (or (nil? (:resume request)) (map? (:resume request)))
             (integer? page-size) (<= 1 page-size 256) (ifn? emit!)) :arguments)
  (let [{:keys [basis startT resume]} request
        _ (latest! conn db basis)
        boot (bootstrap! conn db fresh-conn fresh-db basis)
        initial (if resume
                  (restore-checkpoint! conn db (:basis boot) basis startT resume)
                  (let [s (schema-at db (:basis boot))]
                    (need (< (:basis boot) startT) :application-range)
                    {:schema s :schema-text (schema-edn s) :previous-tx nil
                     :previous-time nil :duplicate-total 0 :cursor (inc (:basis boot)) :last-t nil}))]
    (loop [{:keys [cursor schema schema-text previous-tx previous-time duplicate-total last-t] :as state} initial
           emitted 0 last-checkpoint resume]
      (latest! conn db basis)
      (if (> cursor basis)
        (do (need (= last-t basis) :incomplete-terminal-range)
            (need (empty? (exact-page conn (inc basis) (inc basis) 1)) :incomplete-terminal-range)
            (latest! conn db basis)
            {:status :synthetic-frames-observed :emitted emitted
             :checkpoint last-checkpoint
             :terminal {:basis basis :startT startT :lastT last-t :terminalEmpty true
                        :basisStable true :bootstrapSha256 (:sha256 boot)}
             :exportAuthority false :releaseAuthority false})
        (let [txs (exact-page conn cursor (inc basis) page-size)
              ts (mapv :t txs)]
          (need (and (seq txs) (every? unsigned-long? ts)
                     (<= cursor (first ts)) (<= (last ts) basis)
                     (or (= 1 (count ts)) (apply < ts))) :page-order)
          (when (and (nil? resume) (zero? emitted))
            (need (= startT (first ts)) :application-range))
          (let [[next-state count checkpoint]
                (reduce
                  (fn [[s n cp] tx]
                    (let [next-schema (schema-step! (:schema s) (schema-at db (:t tx)))
                          next-text (if (= (:schema s) next-schema) (:schema-text s) (schema-edn next-schema))
                          {:keys [metadata frame]} (checked-frame tx next-schema (:previous-tx s)
                                                                    (:previous-time s) next-text (:duplicate-total s))]
                      (latest! conn db basis)
                      (emit! metadata frame)
                      (latest! conn db basis)
                      [{:schema next-schema :schema-text next-text :previous-tx (:txId metadata)
                        :previous-time (:txInstantMillis metadata) :duplicate-total (:duplicateControlsTotal metadata)
                        :cursor (inc (:t tx)) :last-t (:t tx)}
                       (inc n) (checkpoint-for metadata)]))
                  [state emitted last-checkpoint] txs)]
            (recur next-state count checkpoint)))))))
