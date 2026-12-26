(ns a6.native-frames-test
  (:require [clojure.test :refer [deftest is run-tests testing]]
            [clojure.edn :as edn]
            [datomic.client.api :as d])
  (:import [java.nio ByteBuffer] [java.security MessageDigest] [java.nio.charset StandardCharsets]))
(defn- sibling [name] (str (java.io.File. (.getParentFile (.getAbsoluteFile (java.io.File. *file*))) name)))
(load-file (sibling "../rehearsal-aggregate-ci/a6_rehearsal_export_plan.clj"))
(load-file (sibling "../rehearsal-aggregate-ci/a6_rehearsal_aggregate.clj"))
(load-file (sibling "a6_rehearsal_native_frames.clj"))
(require '[a6.rehearsal-native-frames :as frames] '[odisseu.rehearsal.aggregate :as aggregate])

(defn- fresh []
  (let [dir (str (java.nio.file.Files/createTempDirectory "native-frames-synthetic-"
                                                        (make-array java.nio.file.attribute.FileAttribute 0)))
        c (d/client {:server-type :datomic-local :system (str "native-synthetic-" (random-uuid))
                     :storage-dir dir})]
    (assert (d/create-database c {:db-name "fixture"}))
    (d/connect c {:db-name "fixture"})))

(defn- fixture [n]
  (let [source (fresh) reference (fresh) ref-db (d/db reference)
        bootstrap (:t (d/db source))
        _ (d/transact source {:tx-data [{:db/ident :fixture/text :db/valueType :db.type/string
                                         :db/cardinality :db.cardinality/one}
                                        {:db/ident :fixture/ref :db/valueType :db.type/ref
                                         :db/cardinality :db.cardinality/one}]})
        {:keys [tempids]} (d/transact source {:tx-data [{:db/id "a" :fixture/text "synthetic-only" :fixture/ref "b"}
                                                        {:db/id "b" :fixture/text "odisseu.gz;synthetic" :fixture/ref "a"}]})
        _ (doseq [i (range n)]
            (d/transact source {:tx-data [[:db/add (tempids "a") :fixture/text (str "{:synthetic " i "}")]]}))
        _ (d/transact source {:tx-data [{:db/ident :fixture/dynamic :db/valueType :db.type/long
                                         :db/cardinality :db.cardinality/one}]})
        _ (d/transact source {:tx-data [[:db/add (tempids "a") :fixture/dynamic 123]]})
        _ (d/transact source {:tx-data [[:db/retractEntity (tempids "b")]]})
        db (d/db source)]
    {:conn source :db db :ref reference :ref-db ref-db
     :req {:basis (:t db) :startT (inc bootstrap) :resume nil}}))

(defn- hex [^bytes raw] (format "%064x" (BigInteger. 1 raw)))
(defn- sha [^bytes raw] (hex (.digest (MessageDigest/getInstance "SHA-256") raw)))
(defn- stream-sha [records]
  (let [digest (MessageDigest/getInstance "SHA-256")]
    (doseq [[_ ^bytes b] records] (.update digest b))
    (hex (.digest digest))))
(defn- cp [m] {:previousT (:t m) :txId (:txId m) :txInstantMillis (:txInstantMillis m)
               :schemaSha256 (:schemaSha256 m) :frameSha256 (:frameSha256 m)
               :duplicateControlsTotal (:duplicateControlsTotal m)})
(defn- run [f req callback]
  (frames/produce (:conn f) (:db f) (:ref f) (:ref-db f) req 64 callback))
(defn- collect [f req]
  (let [a (atom []) result (run f req #(swap! a conj [%1 %2]))]
    [result @a]))

(deftest full-native-frames-and-resume
  (let [f (fixture 1000)
        [result all] (collect f (:req f))
        reference (aggregate/observe (:conn f) (:db f) (:ref f) (:ref-db f) (:basis (:req f)) 64)
        partial (atom [])
        interrupted (try (run f (:req f)
                             (fn [m b] (swap! partial conj [m b])
                               (when (= 17 (count @partial)) (throw (ex-info "synthetic-stop" {})))))
                         (catch clojure.lang.ExceptionInfo _ :stopped))
        checkpoint (cp (ffirst (take-last 1 @partial)))
        calls (atom [])
        native-tx-range d/tx-range
        native-datoms d/datoms
        resumed (with-redefs [d/tx-range (fn [c opts]
                                           (when (= c (:conn f)) (swap! calls conj opts))
                                           (native-tx-range c opts))
                              d/datoms (fn [db opts]
                                         ;; Source producer may read schema metadata only.
                                         (is (= :aevt (:index opts)))
                                         (native-datoms db opts))]
                  (collect f (assoc (:req f) :resume checkpoint)))
        combined (concat @partial (second resumed))]
    (is (= :synthetic-frames-observed (:status result)))
    (is (= 1005 (:emitted result)))
    (is (= (count all) (:transactions reference)))
    (is (= (stream-sha all) (:commitment reference)))
    (is (= (reduce + (map #(-> % second alength (- 8)) all)) (:canonical-bytes reference)))
    (is (= :stopped interrupted))
    (is (= 17 (count @partial)))
    (is (= (mapv first all) (mapv first combined)))
    (is (= (stream-sha all) (stream-sha combined)))
    (is (= (:checkpoint result) (:checkpoint (first resumed))))
    (is (= (:terminal result) (:terminal (first resumed))))
    ;; One previous exact t query; all other application ranges begin at or
    ;; beyond the resume cursor. Bootstrap reads are separately bounded.
    (let [app (filter #(>= (:start %) (:startT (:req f))) @calls)]
      (is (= 1 (count (filter #(= (:previousT checkpoint) (:start %)) app))))
      (is (= {:start (:previousT checkpoint) :end (inc (:previousT checkpoint)) :limit 2} (first app)))
      (is (every? #(>= (:start %) (inc (:previousT checkpoint))) (rest app))))
    (doseq [[metadata ^bytes bytes] [(first all) (last all)]]
      (let [b (ByteBuffer/wrap bytes) length (.getLong b) raw (byte-array (int length))
            _ (.get b raw) body (edn/read-string (String. raw StandardCharsets/UTF_8))]
        (is (= (+ 8 length) (alength bytes)))
        (is (= (:t metadata) (first body)))
        (is (= (:frameSha256 metadata) (sha bytes)))
        (is (= (:schemaSha256 metadata)
               (sha (.getBytes (pr-str (into (sorted-map) (for [[k v] (second body)]
                                                           [k (into (sorted-map) v)]))) StandardCharsets/UTF_8))))
        (is (every? string? (keys (:types metadata))))))
    (is (some #(pos? (get-in (first %) [:types "db.type/ref"] 0)) all))
    (is (some #(pos? (get-in (first %) [:opaque "compressed"] 0)) all))
    (is (some #(pos? (get-in (first %) [:opaque "structured"] 0)) all))
    (is (= (:db f) (d/db (:conn f))))
    (is (= (:ref-db f) (d/db (:ref f))))
    (let [[terminal empty-frames] (collect f (assoc (:req f) :resume (:checkpoint result)))]
      (is (empty? empty-frames))
      (is (zero? (:emitted terminal)))
      (is (= (:terminal result) (:terminal terminal))))))

(deftest invalid-checkpoints-and-range
  (let [f (fixture 4) [result all] (collect f (:req f))
        checkpoint (cp (first (nth all 2)))]
    (doseq [req [(update (:req f) :startT inc)
                 (update (:req f) :basis inc)
                 (assoc (:req f) :resume false)
                 (assoc (:req f) :resume (update checkpoint :txId inc))
                 (assoc (:req f) :resume (update checkpoint :txInstantMillis inc))
                 (assoc (:req f) :resume (assoc checkpoint :schemaSha256 (apply str (repeat 64 "0"))))
                 (assoc (:req f) :resume (assoc checkpoint :frameSha256 (apply str (repeat 64 "0"))))
                 (assoc (:req f) :resume (assoc checkpoint :duplicateControlsTotal 2))]]
      (let [calls (atom 0)]
        (is (thrown? clojure.lang.ExceptionInfo (run f req (fn [& _] (swap! calls inc)))))
        (is (zero? @calls))))
    (let [calls (atom 0) db! d/db]
      (is (thrown? clojure.lang.ExceptionInfo
                   (with-redefs [d/db (fn [c]
                                        (if (and (= c (:conn f)) (pos? @calls))
                                          {:t (inc (:basis (:req f)))}
                                          (db! c)))]
                     (run f (:req f) (fn [& _] (swap! calls inc))))))
      (is (= 1 @calls)))
    (is (= :synthetic-frames-observed (:status result)))))

(let [r (run-tests 'a6.native-frames-test)]
  (shutdown-agents)
  (System/exit (if (zero? (+ (:fail r) (:error r))) 0 1)))
