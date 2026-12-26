(ns odisseu.rehearsal.test-export-plan
  (:require [clojure.test :refer [deftest is testing run-tests]]
            [datomic.client.api :as d])
  (:import [java.security MessageDigest] [java.nio.file Files Paths]))
(load-file "deploy/contabo-datomic-pro/rehearsal-foundation/export_plan.clj")
(require '[odisseu.rehearsal.export-plan :as export])

(defn local-fixture []
  (let [client (d/client {:server-type :datomic-local :system (str "rehearsal-aggregate-" (random-uuid)) :storage-dir :mem})
        _ (d/create-database client {:db-name "fixture"})
        conn (d/connect client {:db-name "fixture"}) before (:t (d/db conn))
        _ (d/transact conn {:tx-data [{:db/ident :fixture/name :db/valueType :db.type/string :db/cardinality :db.cardinality/one}
                                       {:db/ident :fixture/ref :db/valueType :db.type/ref :db/cardinality :db.cardinality/one}]})
        first-t (:t (d/db conn))
        {:keys [tempids]} (d/transact conn {:tx-data [{:db/id "a" :fixture/name "fixture-only"}
                                                       {:db/id "b" :fixture/name "{:entity-id 12345678}" :fixture/ref "a"}]})
        _ (d/transact conn {:tx-data [[:db/add (tempids "a") :fixture/name "odisseu.gz;not-decoded"]]})
        _ (d/transact conn {:tx-data [[:db/retract (tempids "b") :fixture/name "{:entity-id 12345678}"]]})
        _ (d/transact conn {:tx-data [{:db/ident :fixture/count :db/valueType :db.type/long :db/cardinality :db.cardinality/one}]})
        _ (d/transact conn {:tx-data [[:db/add (tempids "a") :fixture/count 12345678]]})
        current (d/db conn)
        basis (:t current)
        page (fn [start end size] (mapv #(select-keys % [:t :data])
                                        (d/tx-range conn {:start start :end end :limit size})))
        schema-at (fn [t] (let [db (d/as-of current t)
                                rows (mapcat (fn [attr] (map export/row (d/datoms db {:index :aevt :components [attr] :limit 16385})))
                                             [:db/ident :db/valueType :db/cardinality])]
                            (export/schema-view (vec rows))))]
    {:conn conn :db current :before before :start first-t :basis basis
     :observations {:page page :schema-at schema-at :latest-basis #(:t (d/db conn))
                    :index-page (fn [idx offset size]
                                  (d/datoms (if (= idx :history) (d/history current) current)
                                            {:index :eavt :offset offset :limit size}))}}))

(deftest actual-local-aggregate
  (let [{:keys [conn db start basis observations]} (local-fixture)
        result (export/dry-run observations start basis 2)
        again (export/dry-run observations start basis 5)
        log (vec (d/tx-range conn {:start start :end (inc basis) :limit -1}))
        ids (set (map #(nth (first (:data %)) 3) log))
        indexed (filter #(ids (nth % 3)) (d/datoms (d/history db) {:index :eavt :limit -1}))]
    (is (= :aggregate-only (:status result)) (str (select-keys result [:reason :status])))
    (is (= [6 6] [(:transactions result) (count log)]))
    (is (= (count (mapcat :data log)) (:native-datoms result)))
    (is (= (count indexed) (:projected-history-count result)))
    (is (= (count indexed) (get-in result [:indexes :history :count])))
    (is (true? (get-in result [:indexes :history-count-matches])))
    (is (= (get-in result [:indexes :current :commitment]) (get-in again [:indexes :current :commitment])))
    (is (= (:commitment result) (:commitment again)))
    (is (= (dissoc result :pages :independent-pages :indexes) (dissoc again :pages :independent-pages :indexes)))
    (is (pos? (get-in result [:opaque :structured])))
    (is (pos? (get-in result [:opaque :compressed])))
    (is (pos? (get-in result [:types :db.type/ref])))
    (is (= basis (:t (d/db conn))))
    (is (= [false false false false false]
           (mapv result [:source-identity-verified :index-equivalence-verified :opaque-semantics-verified
                         :export-authority :release-authority])))
    (is (not (contains? result :first-tx)))
    (is (not (.contains (pr-str result) "fixture-only")))))

(deftest refused-observations
  (let [{:keys [conn start basis observations]} (local-fixture)
        p (:page observations) s (:schema-at observations)]
    (testing "repeated/out-of-window/oversized/nonterminal"
      (doseq [[mutation expected]
              [[(assoc observations :page (fn [a b n] (let [xs (p a b n)] (if (seq xs) [(first xs) (first xs)] [])))) :page-order]
               [(assoc observations :page (fn [a b n] (if (= a start) [] (p a b n)))) :incomplete-terminal-range]
               [(assoc observations :page (fn [a b n] (p a b (inc n)))) :page-overflow]
               [(assoc observations :schema-at (fn [t] (let [v (s t)] (if (>= t start) (update v :idents dissoc (first (keys (:idents v)))) v)))) :unsupported-schema-change]
               [(assoc observations :latest-basis (constantly (inc basis))) :basis-drift]
               [(assoc observations :page (fn [a b n] (throw (ex-info "private string" {:reason :secret-example})))) :provider-observation-error]]]
        (let [r (export/dry-run mutation start basis 2)]
          (is (= :refused (:status r)))
          (is (= expected (:reason r)))
          (is (false? (:export-authority r)))
          (is (not (.contains (pr-str r) "secret-example"))))))
    (testing "two distinct page sizes reject well-shaped omitted middle transaction"
      (let [r (export/dry-run (assoc observations :page (fn [a b n] (if (and (= n 2) (= a start))
                                                                      (subvec (p a b n) 0 1)
                                                                      (p a b n)))) start basis 2)]
        ;; Short page alone is allowed, cursor advances to first+1, so no loss.
        (is (= :aggregate-only (:status r))))
      (let [r (export/dry-run (assoc observations :page (fn [a b n] (if (and (= n 2) (= a start))
                                                                      [(first (p a b n)) (last (p a b (inc n)))]
                                                                      (p a b n)))) start basis 2)]
        (is (= :refused (:status r)))
        (is (= :independent-page-drift (:reason r)))))
    (testing "native index drift refuses without treating counts as full equality"
      (let [index (:index-page observations)
            r (export/dry-run (assoc observations :index-page (fn [idx offset size]
                                                                (if (and (= idx :history) (zero? offset))
                                                                  []
                                                                  (index idx offset size)))) start basis 8)]
        (is (= :refused (:status r)))
        (is (= :history-count-drift (:reason r)))))
    (testing "basis drift inside the final empty independent index callback is refused"
      (let [index (:index-page observations)
            observed (atom basis)
            r (export/dry-run (assoc observations :latest-basis #(deref observed)
                                      :index-page (fn [idx offset size]
                                                    (let [rows (vec (index idx offset size))]
                                                      (when (and (= idx :history) (= size 9) (empty? rows))
                                                        (swap! observed inc)) rows))) start basis 8)]
        (is (= :refused (:status r)))
        (is (= :basis-drift (:reason r)))))
    (testing "a subsequent real synthetic write invalidates basis before scan"
      (d/transact conn {:tx-data [{:db/id "late" :fixture/name "late-fixture"}]})
      (is (= :basis-drift (:reason (export/dry-run observations start basis 2)))))))

(deftest actual-odisseu-synthetic-history
  ;; Reuse exactly the tested #329 app seeder, without its top-level CLI.
  ;; The only connection constructor below is a random :mem database.
  (let [kernel (Paths/get "deploy/contabo-datomic-pro/synthetic-history-proof/history.clj" (make-array String 0))
        raw (Files/readAllBytes kernel)
        sha (format "%064x" (BigInteger. 1 (.digest (MessageDigest/getInstance "SHA-256") raw)))]
    (is (= "f114ae9633b031266d3c895e462b89f40898b4d89f36c2c930d27a54d388fb7b" sha))
    (assert (= "f114ae9633b031266d3c895e462b89f40898b4d89f36c2c930d27a54d388fb7b" sha))
    (let [forms (with-open [r (java.io.PushbackReader. (java.io.StringReader. (String. raw "UTF-8")))]
                  (binding [*read-eval* false]
                    (loop [result []]
                      (let [form (read {:eof ::eof} r)]
                        (if (= form ::eof) result (recur (conj result form)))))))
          selected (filterv #(and (seq? %) (= 'defn (first %))
                                  (contains? #{'need 'f 'app-seed!} (second %))) forms)]
      (assert (= '[need f app-seed!] (mapv second selected)))
      (binding [*ns* (the-ns 'odisseu.rehearsal.test-export-plan)]
        (doseq [form selected] (eval form)))
      (let [client (d/client {:server-type :datomic-local :system (str "rehearsal-real-fixture-" (random-uuid)) :storage-dir :mem})
            _ (d/create-database client {:db-name "fixture"})
            conn (d/connect client {:db-name "fixture"})
            genesis (:t (d/db conn))
            _ ((ns-resolve 'odisseu.rehearsal.test-export-plan 'app-seed!) conn client 5)
            db (d/db conn) basis (:t db)
            log (vec (d/tx-range conn {:start (inc genesis) :end (inc basis) :limit -1}))
            start (:t (first log))
            schema (fn [t] (let [at (d/as-of db t)]
                             (export/schema-view
                              (vec (mapcat (fn [attr] (map export/row (d/datoms at {:index :aevt :components [attr] :limit 16385})))
                                           [:db/ident :db/valueType :db/cardinality])))))
            observations {:page (fn [a b n] (mapv #(select-keys % [:t :data]) (d/tx-range conn {:start a :end b :limit n})))
                          :schema-at schema :latest-basis #(:t (d/db conn))
                          :index-page (fn [idx offset size] (d/datoms (if (= idx :history) (d/history db) db)
                                                                        {:index :eavt :offset offset :limit size}))}
            begin (System/nanoTime)
            result (export/dry-run observations start basis 64)]
        (is (= :aggregate-only (:status result)) (str (select-keys result [:reason :status])))
        (is (= (count log) (:transactions result)))
        (is (= (count (mapcat :data log)) (:native-datoms result)))
        (is (= 1 (:duplicate-controls result)))
        (is (true? (get-in result [:indexes :history-count-matches])))
        (is (false? (:opaque-semantics-verified result)))
        (is (= basis (:t (d/db conn))))
        (println "ODISSEU_REHEARSAL_DRY_RUN_AGGREGATE" (select-keys result [:transactions :native-datoms :projected-history-count :canonical-bytes :duplicate-controls])
                 :elapsed-ms (quot (- (System/nanoTime) begin) 1000000))))))

(let [r (run-tests 'odisseu.rehearsal.test-export-plan)]
  (shutdown-agents)
  (System/exit (if (zero? (+ (:fail r) (:error r))) 0 1)))
