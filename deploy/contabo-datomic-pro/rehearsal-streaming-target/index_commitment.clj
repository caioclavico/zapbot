(ns odisseu.rehearsal.index-commitment
  "Independent index commitment by numeric source EID + per-entity canonical
   row order. Bounded per entity; no plaintext external sort or persistence.
   Caller supplies immutable native EAVT rows in exact source scope."
  (:import [java.security MessageDigest] [java.nio ByteBuffer] [java.nio.charset StandardCharsets]))
(def ^:private domain (.getBytes "odisseu-index-source-order-v1\u0000" StandardCharsets/UTF_8))
(def ^:private max-entity-rows 100000)
(def ^:private max-entity-bytes (* 64 1024 1024))
(defn need [ok] (when-not ok (throw (ex-info "index-commitment-refused" {}))))
(defn begin []
  (let [md (MessageDigest/getInstance "SHA-256")] (.update md domain) {:digest md :last nil :count 0}))
(defn add-entity [{:keys [^MessageDigest digest last count] :as state} rows]
  (need (and (vector? rows) (<= 1 (clojure.core/count rows) max-entity-rows)
             (every? #(and (vector? %) (= 5 (clojure.core/count %)) (integer? (first %)) (<= 0 (first %) Long/MAX_VALUE)) rows)))
  (let [e (ffirst rows)]
    (need (and (or (nil? last) (< last e)) (every? #(= e (first %)) rows)))
    (let [[strings _] (reduce (fn [[out total] row]
                                  (let [s (pr-str row) n (alength (.getBytes ^String s StandardCharsets/UTF_8))]
                                    (need (<= (+ total n) max-entity-bytes)) [(conj out s) (+ total n)])) [[] 0] rows)]
      (doseq [s (sort strings)]
        (let [raw (.getBytes ^String s StandardCharsets/UTF_8)]
        (need (<= 1 (alength raw) (* 16 1024 1024)))
        (.update digest (.array (doto (ByteBuffer/allocate 8) (.putLong (alength raw)))))
          (.update digest raw))))
    (assoc state :last e :count (+ count (clojure.core/count rows)))))
(defn complete [{:keys [^MessageDigest digest count]}]
  {:format "odisseu-index-source-order-v1" :count count
   :sha256 (format "%064x" (BigInteger. 1 (.digest digest)))})
(defn observe
  "Single streaming pass of rows already ordered by native source entity.
   No group-by over complete index; refuse per-entity overflow and order drift."
  [rows]
  (loop [remaining (seq rows) state (begin) group [] e nil bytes 0]
    (if-let [row (first remaining)]
      (let [id (first row) n (alength (.getBytes (pr-str row) StandardCharsets/UTF_8))]
        (need (and (integer? id) (<= 0 id Long/MAX_VALUE) (<= 1 n (* 16 1024 1024))))
        (if (= e id)
          (do (need (and (< (count group) max-entity-rows) (<= (+ bytes n) max-entity-bytes)))
              (recur (next remaining) state (conj group row) e (+ bytes n)))
          (do (need (or (nil? e) (< e id)))
              (recur (next remaining) (if (seq group) (add-entity state group) state) [row] id n))))
      (complete (if (seq group) (add-entity state group) state)))))
