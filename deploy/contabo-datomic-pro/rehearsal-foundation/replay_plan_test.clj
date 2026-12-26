(load-file "deploy/contabo-datomic-pro/rehearsal-foundation/replay_plan.clj")
(require '[clojure.test :refer [deftest is testing run-tests]]
         '[rehearsal.replay-plan :as p])
(import '[java.util Date])
(def boot
  {:idents {1 :db/ident 2 :db/valueType 3 :db/cardinality 4 :db/txInstant
            5 :db.type/string 6 :db.type/ref 7 :db.type/long 8 :db.type/instant
            9 :db.type/keyword 10 :db.cardinality/one 11 :db.cardinality/many
            12 :db/unique 13 :db.unique/identity 14 :db.unique/value 15 :db.type/double}
   :value-types {1 :db.type/keyword 2 :db.type/ref 3 :db.type/ref 4 :db.type/instant 12 :db.type/ref}
   :cardinalities {1 :db.cardinality/one 2 :db.cardinality/one 3 :db.cardinality/one
                   4 :db.cardinality/one 12 :db.cardinality/one}})
(def sysmap (into {} (map (fn [id] [id (+ id 500)]) (keys (:idents boot)))))
(defn d [e a v tx add] [e a v tx add])
(defn date [n] (Date. (+ 1577836800000 n)))
(defn schema-tx [t tx eids]
  {:t t :datoms (vec (concat [(d tx 4 (date 0) tx true)]
                             (mapcat (fn [[eid ident type card]] [(d eid 1 ident tx true)
                                                                 (d eid 2 type tx true)
                                                                 (d eid 3 card tx true)]) eids)))})
(def source
  [(schema-tx 10 1000 [[1001 :fixture/id 5 10] [1002 :fixture/link 6 11] [1003 :fixture/count 7 10]
                       [1004 :fixture/weight 15 10]])
   {:t 15 :datoms [(d 1005 4 (date 0) 1005 true) (d 2001 1001 "alpha" 1005 true)
                   (d 2002 1001 "beta" 1005 true) (d 2001 1002 2002 1005 true)
                   (d 2002 1002 2001 1005 true) (d 2001 1002 1005 1005 true)
                   (d 2001 1003 7 1005 true) (d 2001 1004 -0.0 1005 true)]}
   {:t 18 :datoms [(d 1006 4 (date 1) 1006 true) (d 2001 1003 7 1006 false)
                   (d 2001 1003 8 1006 true) (d 2001 1002 2002 1006 false)
                   (d 2002 1002 2001 1006 false) (d 2002 1001 "beta" 1006 false)]}])
(defn manifest [txs]
  {:first-t (:t (first txs)) :end-exclusive (inc (:t (last txs)))
   :transaction-count (count txs) :digest (p/digest-transactions txs) :page-limit 2})
(defn pages [txs]
  (loop [cursor (:t (first txs)) batches (seq (partition-all 2 txs)) result []]
    (if-let [batch (first batches)]
      (recur (inc (:t (last batch))) (next batches) (conj result {:start cursor :rows (vec batch)}))
      (conj result {:start cursor :rows []}))))
(defn start [txs] (p/begin (manifest txs) (pages txs) boot sysmap))
(defn code [f] (try (f) nil (catch clojure.lang.ExceptionInfo e (:code (ex-data e)))))
(defn alloc [state] (into {} (map #(vector % (+ % 10000)) (:allocations (p/next-plan state)))))
(defn observed [state allocations target-t]
  (let [plan (p/next-plan state) mapping (merge (:mapping state) allocations)
        types (get-in plan [:schema :value-types])
        tx (first (:pending state))]
    {:t target-t
     :datoms (vec (reverse (map (fn [[e a v tx added]]
                                  [(mapping e) (mapping a) (if (= :db.type/ref (types a)) (mapping v) v)
                                   (mapping tx) added]) (:datoms tx))))}))
(defn advance [state t] (let [a (alloc state)] (p/accept-observation state a (observed state a t))))

(deftest ordered-pages-and-exact-multiset
  (let [s (start source) q (p/next-plan s) s1 (advance s 100)
        q1 (p/next-plan s1) s2 (advance s1 101) s3 (advance s2 110)]
    (is (= source (p/verify-pages (manifest source) (pages source))))
    (is (= #{1000 1001 1002 1003 1004} (:allocations q)))
    (is (= :db.type/ref (get-in s1 [:schema :value-types 1002])))
    (is (= #{1005 2001 2002} (:allocations q1)))
    (is (some #(= [:new-transaction 1005] (nth % 2)) (:expected q1)))
    (is (= 2 (:accepted s2)))
    (is (p/complete? s3))
    (is (= 12002 (get (:mapping s3) 2002)) "extinct entity identity persists")
    (is (= :no-pending-transaction (code #(p/next-plan s3))))
    (is (= :pending-transaction-drift
           (code #(p/next-plan (assoc-in s [:pending 0 :datoms 0 2] (date 999))))))))
(deftest pages-fail-closed
  (let [m (manifest source) ps (pages source)]
    (is (= :page-cursor (code #(p/verify-pages m (assoc-in ps [1 :start] 999)))))
    (is (= :page-order (code #(p/verify-pages m (assoc-in ps [0 :rows] (vec (reverse (get-in ps [0 :rows]))))))))
    (is (= :page-terminal (code #(p/verify-pages m (assoc-in ps [1 :rows] [])))))
    (is (= :source-digest (code #(p/verify-pages (assoc m :digest (apply str (repeat 64 "a"))) ps))))
    (is (= :source-digest (code #(p/verify-pages (assoc m :transaction-count 4) ps))))))
(deftest mapping-observation-fail-closed
  (let [s (start source) a (alloc s) obs (observed s a 100)]
    (is (= :allocation-coverage (code #(p/accept-observation s (dissoc a 1000) obs))))
    (is (= :identity-collision (code #(p/accept-observation s (assoc a 1000 501) obs))))
    (is (= :identity-collision (code #(p/accept-observation s (assoc a 1000 (a 1001)) obs))))
    (is (= :target-datom-count (code #(p/accept-observation s a (update obs :datoms pop)))))
    (is (= :unknown-target-id (code #(p/accept-observation s a (assoc-in obs [:datoms 0 0] 999999)))))
    (is (= :target-multiset-drift (code #(p/accept-observation s a (update-in obs [:datoms 0 4] not)))))
    (let [s1 (advance s 100) a1 (alloc s1) obs1 (observed s1 a1 100)]
      (is (= :target-t-order (code #(p/accept-observation s1 a1 obs1))))
      (let [valid (observed s1 a1 101)
            weight-index (first (keep-indexed #(when (= (get (:mapping s1) 1004) (nth %2 1)) %1) (:datoms valid)))]
        (is (= :target-multiset-drift
               (code #(p/accept-observation s1 a1 (assoc-in valid [:datoms weight-index 2] 0.0)))))))))
(deftest dynamic-schema-reference-and-opaque-refusal
  (let [bad-type (assoc-in source [0 :datoms 2 2] 999999)]
    (is (= :schema-transformation (code #(p/next-plan (start bad-type))))))
  (let [s (advance (start source) 100)
        bad-ref (assoc-in source [1 :datoms 3 2] 999999)
        opaque (assoc-in source [1 :datoms 1 2] "{:eid 2001}")
        future-eid (assoc-in source [1 :datoms 1 2] "opaque 1006")
        unknown-a (assoc-in source [1 :datoms 1 1] 999999)
        backwards (assoc-in source [1 :datoms 0 2] (date -1))]
    (is (= :unknown-reference (code #(p/next-plan (advance (start bad-ref) 100)))))
    (is (= :opaque-value (code #(p/next-plan (advance (start opaque) 100)))))
    (is (= :opaque-value (code #(p/next-plan (advance (start future-eid) 100)))))
    (is (= :unknown-type (code #(p/next-plan (advance (start unknown-a) 100)))))
    (is (= :tx-instant-order (code #(p/next-plan (advance (start backwards) 100)))))
    (is (= :unknown-native-duplicate (code #(p/next-plan (advance (start (update-in source [1 :datoms] conj (get-in source [1 :datoms 1]))) 100)))))))
(deftest exact-known-native-duplicate
  (let [s0 [(schema-tx 10 1000 [[1001 :operation-receipt/id 5 10]
                              [1002 :odisseu.schema/migration-id 5 10]])
            {:t 11 :datoms [(d 1003 4 (date 0) 1003 true) (d 1001 12 13 1003 true)]}
            {:t 12 :datoms [(d 1004 4 (date 1) 1004 true)
                             (d 1001 12 13 1004 false) (d 1001 12 13 1004 false)
                             (d 1001 12 14 1004 true)
                             (d 3000 1002 "pokemon/019-operation-receipt-unique-value" 1004 true)]}]
        s (-> (start s0) (advance 100) (advance 101))
        a (alloc s) obs (observed s a 102)]
    (is (:duplicate-native? (p/next-plan s)))
    (is (p/complete? (p/accept-observation s a obs)))
    (is (= :target-datom-count (code #(p/accept-observation s a (update obs :datoms pop)))))
    (let [bad (assoc-in s0 [2 :datoms 4 2] "wrong-marker")]
      (is (= :unknown-native-duplicate (code #(p/next-plan (-> (start bad) (advance 100) (advance 101)))))))))
(let [r (run-tests)]
  (shutdown-agents)
  (System/exit (if (zero? (+ (:fail r) (:error r))) 0 2)))
