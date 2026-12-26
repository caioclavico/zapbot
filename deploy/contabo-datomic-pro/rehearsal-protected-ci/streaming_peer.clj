;; Code-only synthetic target transaction kernel. No connection constructor,
;; URI, CLI, real import or authority. Actual fixture calls native Peer.
(ns odisseu.rehearsal.streaming-peer
  (:require [clojure.set :as set] [odisseu.rehearsal.export-plan :as source]
            [odisseu.rehearsal.import-frames :as frames])
  (:import [java.nio ByteBuffer] [java.security MessageDigest] [java.util Arrays]))
(defn need [ok] (when-not ok (throw (ex-info "streaming-peer-refused" {}))))
(defn sha [^bytes b] (format "%064x" (BigInteger. 1 (.digest (MessageDigest/getInstance "SHA-256") b))))
(defn digest [x] (sha (.getBytes (pr-str x) "UTF-8")))
(defn hex? [s] (and (string? s) (re-matches #"[0-9a-f]{64}" s)))
(defn eid? [v] (and (integer? v) (<= 0 v Long/MAX_VALUE)))
(defn positive? [v] (and (eid? v) (pos? v)))
(defn open-stream [bootstrap expected]
  (need (and (= #{:first-t :end-exclusive :transaction-count :framed-bytes :log-sha256 :bootstrap-sha256} (set (keys expected)))
             (every? positive? (map expected [:first-t :end-exclusive :transaction-count :framed-bytes]))
             (< (:first-t expected) (:end-exclusive expected))
             (<= (:transaction-count expected) (min 10000000 (- (:end-exclusive expected) (:first-t expected))))
             (<= (:framed-bytes expected) (* 16 1024 1024 1024))
             (hex? (:log-sha256 expected)) (= (:bootstrap-sha256 expected) (frames/bootstrap-sha256 bootstrap))))
  {:schema bootstrap :expected expected :count 0 :bytes 0 :previous-t nil :previous-tx nil :previous-time nil :duplicates 0
   :stream (MessageDigest/getInstance "SHA-256")})
(defn read-frame [^java.io.DataInputStream in]
  (let [n (.readLong in)]
    (need (<= 1 n (* 16 1024 1024)))
    (let [raw (byte-array (int n))] (.readFully in raw)
      (.array (doto (ByteBuffer/allocate (+ 8 (int n))) (.putLong n) (.put raw))))))
(defn- inspect-frame-policy! [{:keys [schema expected count bytes previous-t previous-tx previous-time duplicates ^MessageDigest stream] :as state} ^bytes framed policy]
  (need (#{:synthetic-fixture :preserve-literal-no-release} policy))
  (need (and (<= 9 (alength framed) (+ 8 (* 16 1024 1024))) (< count (:transaction-count expected))
             (<= (+ bytes (alength framed)) (:framed-bytes expected))))
  (let [buf (ByteBuffer/wrap framed) n (.getLong buf) _ (need (= n (- (alength framed) 8)))
        raw (byte-array (int n)) _ (.get buf raw)
        [t next-schema rows] (#'frames/parse-one! raw)
        _ (need (and (positive? t) (<= (:first-t expected) t) (< t (:end-exclusive expected))
                     (if previous-t (< previous-t t) (= t (:first-t expected))) (vector? rows)))
        post (#'source/schema-step! schema (#'frames/valid-schema! next-schema))
        observed (#'source/bounded-tx! {:t t :data rows} post previous-tx)
        _ (need (and (Arrays/equals raw ^bytes (:raw observed))
                     (or (nil? previous-time) (<= previous-time (:time observed)))
                     (<= (+ duplicates (:duplicate observed)) 1)))
        ids (set (mapcat (fn [[e a v tx _]] (cond-> [e a tx] (= :db.type/ref ((:types post) a)) (conj v))) rows))
        _ (need (and (<= 1 (clojure.core/count ids) 100000) (every? eid? ids)))]
    ;; Only exact fixture-specific ordinary scalar strings. Actual Odisseu
    ;; encoded attributes require a separate source-domain policy, no guesses.
    (when (= policy :synthetic-fixture)
      (doseq [[_ a v _ _] rows]
        (need (contains? #{:db/ident :db/valueType :db/cardinality :db/txInstant :db.install/attribute :db/index
                           :scale-fixture/name :scale-fixture/ref :scale-fixture/counter} ((:idents post) a)))
        (when (= :db.type/string ((:types post) a))
          (need (and (string? v) (re-matches #"scale-fixture-[a-z]{1,12}-[0-9]{1,8}" v))))))
    ;; Protected rehearsal only: canonical raw scalar values remain literal,
    ;; only schema-typed refs map. Structured/encoded/numeric ambiguous strings
    ;; are not interpreted/replaced; opaque counts remain unresolved for release.
    (.update stream framed)
    {:state (assoc state :schema post :count (inc count) :bytes (+ bytes (alength framed))
                         :previous-t t :previous-tx (:tx observed) :previous-time (:time observed)
                         :duplicates (+ duplicates (:duplicate observed)))
     :tx {:t t :schema post :data (vec (sort-by pr-str (if (= policy :preserve-literal-no-release) (distinct rows) rows))) :source-tx (:tx observed)
          :frame-sha256 (sha framed) :needed ids :opaque-counts (:opaque observed) :native-datoms (:count observed) :projected-history-count (:history-count observed)}}))
(defn inspect-frame! [state framed] (inspect-frame-policy! state framed :synthetic-fixture))
(defn inspect-private-rehearsal-frame! [state framed]
  (inspect-frame-policy! state framed :preserve-literal-no-release))
(defn complete-stream! [{:keys [expected count bytes previous-t ^MessageDigest stream]}]
  (need (and (= count (:transaction-count expected)) (= bytes (:framed-bytes expected))
             (= previous-t (dec (:end-exclusive expected)))
             (= (:log-sha256 expected) (format "%064x" (BigInteger. 1 (.digest stream))))))
  true)
(defn plan [tx known target-basis]
  (let [{:keys [schema data source-tx needed]} tx {:keys [idents types cards]} schema
        _ (need (and (map? known) (set/subset? (set (keys known)) needed) (every? eid? (keys known)) (every? eid? (vals known))
                     (= (count known) (count (set (vals known)))) (not (contains? known source-tx)) (positive? target-basis)))
        added (set (for [[e _ _ _ plus?] data :when plus?] e))
        new-ids (set/difference needed (set (keys known)))
        _ (need (and (contains? new-ids source-tx) (set/subset? new-ids added)))
        _ (doseq [[e a v _ plus?] data]
            (need (and (contains? known a) (or plus? (contains? known e))
                       (or (not= :db.type/ref (types a)) plus? (contains? known v)))))
        translate (fn [id] (cond (= id source-tx) "datomic.tx" (contains? known id) (known id)
                                 (contains? new-ids id) (str "fixture-eid-" id) :else (need false)))
        ;; Same exact cardinality-one replacement rule as proven #333/#345.
        replacements (set (for [[[e a] changes] (group-by #(subvec % 0 2) data)
                                :when (and (= :db.cardinality/one (cards a)) (= 2 (count changes))
                                           (= #{true false} (set (map last changes)))
                                           (not= (nth (first changes) 2) (nth (second changes) 2)))] [e a]))
        inputs (remove (fn [[e a _ _ plus?]] (and (not plus?) (replacements [e a]))) (distinct data))
        forms (mapv (fn [[e a v _ plus?]] [(if plus? :db/add :db/retract) (translate e) (idents a)
                                         (if (= :db.type/ref (types a)) (translate v) v)]) inputs)]
    {:tx tx :known known :allocation-ids (vec (sort new-ids)) :forms forms :before-target-t target-basis
     :report-sha256 (digest data)}))
(defn normalize [schema mapping rows]
  (let [inverse (set/map-invert mapping) _ (need (= (count inverse) (count mapping)))
        inv (fn [id] (let [v (inverse id)] (need (some? v)) v))]
    (vec (sort-by pr-str (map (fn [[e a v tx added]]
                               (let [a0 (inv a)] [(inv e) a0 (if (= :db.type/ref ((:types schema) a0)) (inv v) v) (inv tx) added])) rows)))))
(defn apply-native!
  "Actual one Peer transaction through supplied isolated synthetic connection.
   Gateway must durably record the exact pending before sending its hash.
   This function cannot mint that authority; unknown outcomes are never retried."
  [conn {:keys [tx known allocation-ids forms before-target-t report-sha256]} pending-sha]
  (need (hex? pending-sha))
  (let [db (requiring-resolve 'datomic.api/db) basis (requiring-resolve 'datomic.api/basis-t)
        transact (requiring-resolve 'datomic.api/transact) tx->t (requiring-resolve 'datomic.api/tx->t)
        log (requiring-resolve 'datomic.api/log) range! (requiring-resolve 'datomic.api/tx-range)
        _ (need (= before-target-t (basis (db conn))))
        report @(transact conn forms)
        report-data (mapv source/row (:tx-data report))
        target-tx (nth (first report-data) 3) target-t (tx->t target-tx)
        source-tx (:source-tx tx)
        allocations (into {source-tx target-tx} (for [id allocation-ids :when (not= id source-tx)]
                                               (let [v (get (:tempids report) (str "fixture-eid-" id))] (need (positive? v)) [id v])))
        mapping (merge known allocations)
        _ (need (and (= (set allocation-ids) (set (keys allocations))) (= (+ (count known) (count allocations)) (count mapping))
                     (= (count mapping) (count (set (vals mapping)))) (< before-target-t target-t) (= target-t (basis (db conn)))))
        normalized (normalize (:schema tx) mapping report-data)
        native (vec (take 2 (range! (log conn) target-t (inc target-t))))]
    (need (and (= (:data tx) normalized) (= report-sha256 (digest normalized)) (= 1 (count native)) (= target-t (:t (first native)))
               (= normalized (normalize (:schema tx) mapping (mapv source/row (:data (first native)))))))
    {:target-t target-t :target-tx target-tx :allocations allocations :report-sha256 report-sha256 :pending-sha256 pending-sha}))
