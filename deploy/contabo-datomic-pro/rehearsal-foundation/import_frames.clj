(ns odisseu.rehearsal.import-frames
  "Synthetic-only canonical EDN frame validator. No Datomic client, importer,
   transaction forms, persistent plaintext, file paths, CLI or authorization."
  (:require [clojure.edn :as edn] [clojure.set :as set]
            [odisseu.rehearsal.export-plan :as source])
  (:import [java.io DataInputStream InputStream PushbackReader StringReader]
           [java.nio ByteBuffer] [java.nio.charset StandardCharsets CodingErrorAction]
           [java.security MessageDigest] [java.util Arrays]))

(def ^:private max-total (* 16 1024 1024))
(def ^:private max-count 1024)
(defn- need [ok] (when-not ok (throw (ex-info "synthetic-import-frame-refused" {}))))
(defn- sha [^bytes b] (format "%064x" (BigInteger. 1 (.digest (MessageDigest/getInstance "SHA-256") b))))
(defn- hex? [s] (and (string? s) (re-matches #"[0-9a-f]{64}" s)))
(defn- uint? [x] (and (integer? x) (<= 0 x Long/MAX_VALUE)))
(defn- valid-schema! [{:keys [idents types cards] :as schema}]
  (need (and (= #{:idents :types :cards} (set (keys schema)))
             (every? #(and (map? %) (<= (count %) 16384) (every? uint? (keys %))
                            (every? keyword? (vals %))) [idents types cards])
             (= (count idents) (count (set (vals idents))))
             (= (set (keys types)) (set (keys cards)))
             (set/subset? (set (keys types)) (set (keys idents)))
             (every? #{:db.cardinality/one :db.cardinality/many} (vals cards))))
  (let [by-id (set/map-invert idents)]
    (doseq [[ident type] [[:db/ident :db.type/keyword] [:db/valueType :db.type/ref]
                          [:db/cardinality :db.type/ref] [:db/txInstant :db.type/instant]]]
      (let [id (by-id ident)]
        (need (and id (= type (types id)) (= :db.cardinality/one (cards id)))))))
  schema)
(defn bootstrap-sha256 [schema]
  ;; Match the export kernel canonical sorted schema representation, not a JVM
  ;; hash-map iteration order. An independent upstream bootstrap proof is still
  ;; required; this digest commits its supplied schema bytes only.
  (sha (#'source/utf8 (#'source/canonical-schema (valid-schema! schema)))))

(defn- parse-one! [^bytes raw]
  (let [decode (doto (.newDecoder StandardCharsets/UTF_8)
                 (.onMalformedInput CodingErrorAction/REPORT)
                 (.onUnmappableCharacter CodingErrorAction/REPORT))
        text (str (.decode decode (ByteBuffer/wrap raw)))
        r (PushbackReader. (StringReader. text))
        options {:eof ::end :default (fn [& _] (need false))}
        v (edn/read options r)]
    (need (and (vector? v) (= 3 (count v)) (= ::end (edn/read options r))))
    v))

(defn- validate-expected! [expected bootstrap]
  (need (and (= #{:mode :first-t :end-exclusive :transaction-count :canonical-bytes
                  :native-datoms :projected-history-count :log-sha256 :bootstrap-sha256}
                (set (keys expected)))
             (= :synthetic-only (:mode expected))
             (every? #(and (uint? %) (pos? %))
                     (map expected [:first-t :end-exclusive :transaction-count :canonical-bytes
                                    :native-datoms :projected-history-count]))
             (< (:first-t expected) (:end-exclusive expected))
             (<= (:transaction-count expected) (min max-count (- (:end-exclusive expected) (:first-t expected))))
             (<= (+ (:canonical-bytes expected) (* 8 (:transaction-count expected))) max-total)
             (<= (:projected-history-count expected) (:native-datoms expected) 65536)
             (<= (- (:native-datoms expected) (:projected-history-count expected)) 1)
             (every? hex? (map expected [:log-sha256 :bootstrap-sha256]))
             (= (:bootstrap-sha256 expected) (bootstrap-sha256 bootstrap))))
  expected)

(defn verify-stream!
  "Read exact expected count of 8-byte signed big-endian positive lengths,
   validate each typed [t schema sorted-native-rows] against the #337 kernel,
   preserve multiplicities, and recompute framed digest/counts. No replay or
   exposure of decoded rows. Caller must have authenticated the stream and
   independently supplied the expected synthetic contract. This is not source,
   bootstrap identity, index, opaque, replay or release proof."
  [^InputStream in expected bootstrap]
  (try
    (validate-expected! expected bootstrap)
    (let [stream (DataInputStream. in) log (MessageDigest/getInstance "SHA-256")]
      (loop [tx-count 0 schema bootstrap last-t nil last-tx nil last-ms nil
             bytes 0 datoms 0 projected 0 duplicates 0]
        (if (= tx-count (:transaction-count expected))
          (do
            (need (and (= -1 (.read stream))
                       (= last-t (dec (:end-exclusive expected)))
                       (= bytes (:canonical-bytes expected))
                       (= datoms (:native-datoms expected))
                       (= projected (:projected-history-count expected))
                       (= duplicates (- datoms projected))
                       (= (:log-sha256 expected) (format "%064x" (BigInteger. 1 (.digest log))))))
            {:status :synthetic-typed-frames-verified-no-authority :transactions tx-count
             :canonical-bytes bytes :native-datoms datoms :projected-history-count projected
             :duplicate-controls duplicates :source-identity-verified false
             :index-equivalence-verified false :opaque-semantics-verified false
             :replay-authority false :release-authority false})
          (let [length (.readLong stream)
                _ (need (and (<= 1 length max-total) (<= (+ bytes length) (:canonical-bytes expected))))
                raw (byte-array (int length))
                _ (.readFully stream raw)
                [t actual-schema rows] (parse-one! raw)
                _ (need (and (uint? t) (<= (:first-t expected) t) (< t (:end-exclusive expected))
                             (if last-t (< last-t t) (= t (:first-t expected)))
                             (vector? rows) (<= (count rows) 65536)))
                next-schema (#'source/schema-step! schema (valid-schema! actual-schema))
                observed (#'source/bounded-tx! {:t t :data rows} next-schema last-tx)
                _ (need (and (Arrays/equals raw ^bytes (:raw observed))
                             (or (nil? last-ms) (<= last-ms (:time observed)))
                             (<= (+ duplicates (:duplicate observed)) 1)
                             (<= (+ datoms (:count observed)) (:native-datoms expected))
                             (<= (+ projected (:history-count observed)) (:projected-history-count expected))))
                _ (#'source/put-record! log raw)]
            (recur (inc tx-count) next-schema t (:tx observed) (:time observed)
                   (+ bytes length) (+ datoms (:count observed))
                   (+ projected (:history-count observed)) (+ duplicates (:duplicate observed)))))))
    (catch Exception _ (throw (ex-info "synthetic-import-frame-refused" {})))
    (catch StackOverflowError _ (throw (ex-info "synthetic-import-frame-refused" {})))))
