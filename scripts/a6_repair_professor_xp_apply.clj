(ns a6.repair-professor-xp-apply
  "Incident-specific administrative module. No client creation, no HTTP route,
   no arbitrary target or inverse transaction. The separate root coordinator
   must establish isolated proof and exclusive stopped writer before apply.
   Commitments are data guards, not authorization. Return only typed hashes."
  (:refer-clojure :exclude [derive])
  (:require [clojure.java.io :as io]
            [datomic.client.api :as d]
            [odisseu.persistence.datomic :as persistence]
            [pokemon.infrastructure.http.json :as json]
            [pokemon.domain.reward :as reward]
            [pokemon.infrastructure.datomic.professor-xp-history :as history]
            [pokemon.infrastructure.datomic.xp-reconciliation :as recon])
  (:import [java.util Date UUID]
           [java.net URI]
           [java.nio ByteBuffer CharBuffer]
           [java.nio.charset StandardCharsets]
           [java.security MessageDigest]))

(def ^:private historical-id "abb8955f-7ebe-4084-a634-fd74cfa9bf62")
(def ^:private hash-re #"[0-9a-f]{64}")
(def ^:private safe-max 9007199254740991)
(def ^:private pre-keys #{:originSha256 :planSha256 :currentDatomsSha256 :historyDatomsSha256 :preBasisTx})
(def ^:private authority-mode "APPLY_EXACT_PROFESSOR_MIRROR_V1")

;; Only the typed derive CLI binds this observer; normal derive, apply and
;; verify-after retain their existing data and failure contract.
(def ^:dynamic ^:private *derive-stage* nil)
(defn- stage! [stage]
  (when *derive-stage* (vreset! *derive-stage* stage))
  nil)

(defn- need! [ok] (when-not ok (throw (ex-info "repair evidence refused" {:code :repair-evidence-refused}))))
(defn- hash? [v] (and (string? v) (re-matches hash-re v)))
(defn- tx? [v] (and (integer? v) (<= 1 v safe-max)))

(defn- scalar [v]
  ;; Preserve type tags and exact scalar encoding. Unsupported values refuse.
  (cond
    (string? v) [:string v]
    (keyword? v) [:keyword (str v)]
    (instance? Boolean v) [:boolean v]
    (integer? v) [:integer (str v)]
    (instance? java.math.BigDecimal v) [:decimal (.toString ^java.math.BigDecimal v)]
    (instance? Double v) (do (need! (Double/isFinite v)) [:double (Double/toHexString v)])
    (instance? Float v) (do (need! (Float/isFinite v)) [:float (Float/toHexString v)])
    (instance? Date v) [:instant (.getTime ^Date v)]
    (instance? UUID v) [:uuid (str v)]
    (instance? URI v) [:uri (str v)]
    (bytes? v) [:bytes (apply str (map #(format "%02x" (bit-and 0xff (int %))) v))]
    :else (need! false)))

(defn- row4 [[e a v tx :as row]]
  (need! (and (= 4 (count row)) (every? integer? [e a tx])))
  [e a (scalar v) tx])
(defn- row5 [[e a v tx added :as row]]
  (need! (and (= 5 (count row)) (instance? Boolean added)))
  (conj (row4 [e a v tx]) added))

(defn- stream-digest [kind]
  ;; Separate from the old sorted-vector commitment. The original historical
  ;; inspector plan and origin algorithms are not changed. No successful old
  ;; full-row commitment exists for this incident.
  (let [md (MessageDigest/getInstance "SHA-256")]
    (.update md (.getBytes (str "a6-eavt-datoms-v2\n" (name kind) "\n") StandardCharsets/UTF_8))
    md))

(defn- row-bytes [row]
  (binding [*print-length* nil *print-level* nil]
    ;; REPORT (encoder default) rejects malformed UTF-16 rather than
    ;; replacing distinct invalid input with an identical UTF-8 byte.
    (let [buffer (.encode (.newEncoder StandardCharsets/UTF_8) (CharBuffer/wrap (pr-str row)))
          _ (need! (<= 1 (.remaining buffer) (* 4 1024 1024)))
          encoded (byte-array (.remaining buffer))]
      (.get buffer encoded)
      encoded)))

(defn- add-frame! [^MessageDigest md ^bytes encoded]
  (.update md (.array (.putInt (ByteBuffer/allocate 4) (alength encoded))))
  (.update md encoded))

(defn- finish-stream [^MessageDigest md count]
  ;; Zero-length terminator and exact row count; no ambiguous concatenations.
  (.update md (.array (.putLong (.putInt (ByteBuffer/allocate 12) 0) (long count))))
  (apply str (map #(format "%02x" %) (.digest md))))

(defn- scan-datoms [db kind instant-attr remove? removed-limit]
  (let [historical? (= kind :history)
        _ (need! (#{:current :history} kind))
        it (.iterator ^Iterable (d/datoms (if historical? (d/history db) db) {:index :eavt :limit -1}))
        full (stream-digest kind)
        protected (when remove? (stream-digest kind))]
    (loop [n 0 remaining 0 previous nil seen-added #{} basis nil max-tx nil removed []]
      (if (.hasNext it)
        (let [d (.next it)
              _ (need! (and (= 5 (count d)) (instance? Boolean (nth d 4))
                            (or historical? (true? (nth d 4)))))
              row (if historical? (row5 (mapv #(nth d %) (range 5)))
                                  (row4 (mapv #(nth d %) (range 4))))
              [_ a _ tx] row
              ;; EAVT groups identical keys adjacently, including history
              ;; transaction. Exact row duplicate must fail, as the old set
              ;; cardinality check did. Entity/attribute ordering is checked
              ;; independently; typed value order comes from the actual index.
              _ (need! (and (or (nil? previous)
                                (and (not= previous row)
                                     (not (pos? (compare (subvec previous 0 2) (subvec row 0 2))))))
                            (< n safe-max)))
              same-key? (and historical? previous (= (subvec previous 0 4) (subvec row 0 4)))
              seen-added (if historical?
                           (let [added (nth row 4)
                                 seen (if same-key? seen-added #{})]
                             (need! (not (contains? seen added)))
                             (conj seen added))
                           #{})
              skip? (and remove? (remove? row))
              removed (if skip? (conj removed row) removed)
              _ (need! (<= (count removed) removed-limit))
              encoded (row-bytes row)
              _ (add-frame! full encoded)
              _ (when (and protected (not skip?)) (add-frame! protected encoded))
              basis (if (= a instant-attr) (if basis (max basis tx) tx) basis)
              max-tx (if max-tx (max max-tx tx) tx)]
          (recur (inc n) (if skip? remaining (inc remaining)) row seen-added basis max-tx removed))
        (let [_ (stage! (if historical? "history-hash" "current-hash"))
              sha (finish-stream full n)]
          {:sha sha :count n :basis basis :max-tx max-tx
           :protectedSha (if protected (finish-stream protected remaining) sha)
           :protectedCount remaining :removed removed})))))

(defn- metadata [db]
  (stage! "row-metadata")
  (let [instant-attr (:db/id (d/pull db '[:db/id] :db/txInstant))
        mirror-attr (:db/id (d/pull db '[:db/id] :pokemon/xp))]
    (need! (and (integer? instant-attr) (integer? mirror-attr)))
    {:instant-attr instant-attr :mirror-attr mirror-attr}))

(defn- checked-streams [metadata current history]
  (let [basis (:basis current)]
    (stage! "row-metadata")
    (need! (and (tx? basis) (= basis (:basis history))
                (integer? (:max-tx current)) (integer? (:max-tx history))
                (<= (:max-tx current) basis) (<= (:max-tx history) basis)))
    (assoc metadata :current current :history history :basis basis)))

(defn- rows-before [db eid old]
  (let [{:keys [instant-attr mirror-attr] :as meta} (metadata db)
        _ (stage! "current-scan")
        current (scan-datoms db :current instant-attr
                             #(and (= eid (first %)) (= mirror-attr (second %)) (= old (nth % 2))) 1)
        _ (need! (= 1 (count (:removed current))))
        _ (stage! "history-scan")
        history (scan-datoms db :history instant-attr nil 0)]
    (checked-streams meta current history)))

(defn- latest-basis [db instant-attr]
  ;; Same maximum current :db/txInstant transaction, from its exact AEVT
  ;; prefix, without materializing transaction rows.
  (let [it (.iterator ^Iterable (d/datoms db {:index :aevt :components [instant-attr] :limit -1}))]
    (loop [basis nil]
      (if (.hasNext it)
        (let [d (.next it)
              _ (need! (and (= 5 (count d)) (= instant-attr (nth d 1))
                            (true? (nth d 4)) (tx? (nth d 3))))]
          (recur (if basis (max basis (nth d 3)) (nth d 3))))
        (do (need! (tx? basis)) basis)))))

(defn- rows-after [db eid new]
  (let [{:keys [instant-attr mirror-attr] :as meta} (metadata db)
        _ (stage! "current-scan")
        basis (latest-basis db instant-attr)
        current (scan-datoms db :current instant-attr
                             #(or (= [eid mirror-attr new basis] %)
                                  (and (= basis (first %)) (= instant-attr (second %)) (= basis (nth % 3)))) 2)
        _ (stage! "history-scan")
        history (scan-datoms db :history instant-attr #(= basis (nth % 3)) 3)
        result (checked-streams meta current history)]
    (need! (= basis (:basis result)))
    result))

(defn- rows-sha [rows]
  ;; Only the three exact transaction datoms (never database-sized).
  (reward/payload-hash (vec (sort (map pr-str rows)))))

(defn- origin [db plan]
  (let [[_ eid _ old new] (last plan)
        p (d/pull db '[:pokemon/id-pokemon :pokemon/xp :pokemon/xp-desde-nivel
                       :pokemon/xp-total :pokemon/level :pokemon/xp-progress-version
                       :pokemon/save] eid)
        txs (d/q '[:find ?tx :in $ ?e ?v
                   :where [?e :pokemon/xp-desde-nivel ?v ?tx true]] (d/history db) eid new)
        tx (when (seq txs) (apply max (map first txs)))
        receipts (d/q '[:find ?e :in $ ?tx
                        :where [?e :operation-receipt/id _ ?tx true]] (d/history db) tx)
        rid (ffirst receipts)
        rrows (d/q '[:find ?a ?v ?tx ?added :in $ ?e
                     :where [?e ?a ?v ?tx ?added]] (d/history db) rid)
        prior (d/pull (d/as-of db (dec (long tx))) '[:pokemon/xp :pokemon/xp-desde-nivel
                                                     :pokemon/level :pokemon/xp-total
                                                     :pokemon/xp-progress-version
                                                     :pokemon/id-pokemon :pokemon/save :pokemon/collection-index] eid)]
    ;; inspect-private has already verified exact writer, current progression
    ;; unchanged, receipt immutable and historical index/ownership. Bind those
    ;; facts independently of unrelated current gameplay/fence/revision.
    (need! (and (integer? eid) (tx? tx) (= 1 (count receipts)) (seq rrows)
                (= old (:pokemon/xp p) (:pokemon/xp prior) (:pokemon/xp-desde-nivel prior))
                (= new (:pokemon/xp-desde-nivel p))))
    (reward/payload-hash {:kind "professor-mirror-origin-v1"
                          :target eid :writerTx tx :receiptEid rid
                          :current p :prior prior
                          :receiptHistory (vec (sort (map #(pr-str (row5 (into [rid] %))) rrows)))})))

(defn- derive-private [db]
  ;; Same exact inspector algorithm and original plan hash, never independently
  ;; infer a candidate from its visible mirror fields.
  (let [_ (stage! "historical-plan")
        {:keys [audit plan planSha256]} (#'history/inspect-private db historical-id historical-id)
        _ (stage! "plan-shape")
        [op eid attr old new] (last plan)
        _ (need! (and (= op :db/cas) (= attr :pokemon/xp) (not= old new)
                      (every? #(and (= 5 (count %)) (= :db/cas (first %))) plan)
                      (= 1 (count (filter #(not= (nth % 3) (nth % 4)) plan)))))
        original (rows-before db eid (scalar old))
        _ (stage! "origin")
        origin-sha (origin db plan)
        current-sha (get-in original [:current :sha])
        history-sha (get-in original [:history :sha])
        commitments {:originSha256 origin-sha
                     :planSha256 planSha256
                     :currentDatomsSha256 current-sha
                     :historyDatomsSha256 history-sha
                     :preBasisTx (:basis original)}]
    {:commitments commitments :audit audit :plan plan :rows original :target eid :old old :new new}))

(defn derive
  "Read-only immutable db inspection. Only commitments leave this boundary."
  [db]
  (try (assoc (:commitments (derive-private db)) :status "MIRROR_ONLY_CANDIDATE")
       (catch Exception _ {:status "UNPROVEN"})))

(defn- expected! [expected pre]
  (need! (and (map? expected) (= pre-keys (set (keys expected)))
              (tx? (:preBasisTx expected))
              (every? hash? (vals (dissoc expected :preBasisTx)))
              (= expected (:commitments pre)))))

(defn- verify-delta [pre after-db report-datoms]
  (let [before (:rows pre)
        eid (:target pre) attr (:mirror-attr before)
        old (scalar (:old pre)) new (scalar (:new pre))
        instant-attr (:instant-attr before)
        after (rows-after after-db eid new)
        basis (:basis after)
        old-rows (get-in before [:current :removed])
        current-new (get-in after [:current :removed])
        instant-rows (filter #(and (= basis (first %)) (= instant-attr (second %))
                                   (= basis (nth % 3))) current-new)
        _ (need! (and (> basis (:basis before)) (= 1 (count old-rows)) (= 1 (count instant-rows))
                      (= instant-attr (:instant-attr after)) (= attr (:mirror-attr after))))
        fresh [eid attr new basis]
        instant (first instant-rows)
        expected-tx #{[eid attr old basis false] [eid attr new basis true] (conj instant true)}
        pre-current (:current before) post-current (:current after)
        pre-history (:history before) post-history (:history after)
        _ (need! (and (= #{fresh instant} (set current-new)) (= 2 (count current-new))
                      (= (inc (:count pre-current)) (:count post-current))
                      (= (:protectedCount pre-current) (:protectedCount post-current))
                      (= (:protectedSha pre-current) (:protectedSha post-current))
                      (= (+ 3 (:count pre-history)) (:count post-history))
                      (= (:count pre-history) (:protectedCount post-history))
                      (= (:sha pre-history) (:protectedSha post-history))
                      (= 3 (count (:removed post-history)))
                      (= expected-tx (set (:removed post-history)))
                      (or (nil? report-datoms) (= expected-tx report-datoms))))
        audit (recon/audit-post-v3-db after-db historical-id historical-id)
        _ (need! (and (= "PASS" (:status audit)) (zero? (:blocked audit))
                      (every? #(true? (get audit %))
                         [:requiredSchemaVerified :pokemonIdentityVerified :historicalReceiptVerified :historicalProvenanceVerified])
                      (hash? (:fullSha256 audit))))
        c (:commitments pre)]
    {:status "APPLIED_VERIFIED"
     :originSha256 (:originSha256 c) :planSha256 (:planSha256 c)
     :preBasisTx (:preBasisTx c)
     :beforeCurrentDatomsSha256 (:currentDatomsSha256 c)
     :beforeHistoryDatomsSha256 (:historyDatomsSha256 c)
     :afterCurrentDatomsSha256 (get-in after [:current :sha])
     :afterHistoryDatomsSha256 (get-in after [:history :sha])
     :auditSha256 (:fullSha256 audit)
     :txProofSha256 (rows-sha expected-tx)}))

(defn apply-exact!
  "Only the root-exclusive writer coordinator may call this typed single CAS.
   No retries, no arbitrary target, no inverse. Unknown outcome must use
   separate read-only verify-after on a proven post-write isolated copy."
  [conn mode expected]
  (need! (= authority-mode mode))
  (let [db (d/db conn) pre (derive-private db)]
    (expected! expected pre)
    ;; A final read detects drift before CAS. Whole-db exclusion remains
    ;; an independent root operational requirement, never assumed from hashes.
    (need! (= (:commitments pre) (:commitments (derive-private (d/db conn)))))
    (let [report (d/transact conn {:tx-data (:plan pre)})
          txs (map #(row5 (mapv (fn [i] (nth % i)) (range 5))) (:tx-data report))
          before-db (:db-before report) after-db (:db-after report)]
      (need! (and before-db after-db (seq txs)
                  (= (:commitments pre) (:commitments (derive-private before-db)))
                  (= (count txs) (count (set txs)))))
      (let [result (verify-delta pre after-db (set txs))]
        (need! (= result (verify-delta pre (d/db conn) nil)))
        result))))

(defn verify-after
  "Read-only reconstruction of the exact one transaction from immutable history.
   Never calls transact; no proof if prehash or any intervening write differs."
  [db expected]
  (try
    (need! (tx? (:preBasisTx expected)))
    (let [before-db (d/as-of db (:preBasisTx expected))
          pre (derive-private before-db)]
      (expected! expected pre)
      (if (= expected (try (:commitments (derive-private db)) (catch Exception _ nil)))
        (assoc expected :status "NO_WRITE_VERIFIED")
        (verify-delta pre db nil)))
    (catch Exception _ {:status "UNPROVEN"})))


(defn- cli-args [args]
  (let [[mode & values] args]
    (cond
      (and (= mode "derive") (empty? values)) {:mode :derive}
      (and (#{"apply" "verify-after"} mode) (= 5 (count values)))
      (let [[origin plan current historical basis] values
            _ (need! (and (every? hash? [origin plan current historical])
                          (string? basis) (re-matches #"[1-9][0-9]{0,15}" basis)))
            tx (Long/parseLong basis)
            _ (need! (tx? tx))]
        {:mode (keyword mode)
         :expected {:originSha256 origin :planSha256 plan
                    :currentDatomsSha256 current :historyDatomsSha256 historical
                    :preBasisTx tx}})
      :else (need! false))))

(defn- open-fixed-connection []
  ;; The host binds either the isolated private copy (derive/verify-after)
  ;; or the exact exclusive stopped writer volume (typed apply) at this fixed
  ;; path. No caller-supplied storage/root/system/database; no schema creation.
  (let [storage (io/file "/data/datomic-local")
        _ (need! (and (.isDirectory storage)
                      (= "/data/datomic-local" (.getCanonicalPath storage))))
        client (persistence/client {:system "odisseu-m90-core"
                                    :storage-dir "/data/datomic-local"
                                    :maintenance-control? true})
        _ (need! (contains? (set (d/list-databases client {})) "core"))]
    (d/connect client {:db-name "core"})))

(defn- derive-cli [args]
  (let [stage (volatile! "cli")]
    (binding [*derive-stage* stage]
      (try
        (need! (= :derive (:mode (cli-args args))))
        (stage! "connection")
        (let [conn (open-fixed-connection)]
          (stage! "db-value")
          (assoc (:commitments (derive-private (d/db conn))) :status "MIRROR_ONLY_CANDIDATE"))
        (catch OutOfMemoryError _ {:status "UNPROVEN" :stage "resource-failure"})
        (catch Throwable _ {:status "UNPROVEN" :stage @stage})))))

(defn -main [& args]
  (let [result (if (= "derive" (first args))
                 (derive-cli args)
                 (try
                   (let [{:keys [mode expected]} (cli-args args)
                         conn (open-fixed-connection)]
                     (case mode
                       :apply (apply-exact! conn authority-mode expected)
                       :verify-after (verify-after (d/db conn) expected)))
                   (catch Throwable _ {:status "UNPROVEN"})))]
    (println (json/write-str result))))
