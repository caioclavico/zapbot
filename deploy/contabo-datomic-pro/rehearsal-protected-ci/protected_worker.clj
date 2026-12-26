;; Protected rehearsal candidate (private code, deliberately no entrypoint).
;; Requires independently verified root plan and exact private worker connection.
;; This file neither creates databases nor accepts arbitrary URIs/credentials.
(require '[clojure.string :as str] '[clojure.set :as set] '[clojure.edn :as edn])
(import '[java.io DataInputStream DataOutputStream ByteArrayOutputStream PushbackReader StringReader]
        [java.nio ByteBuffer] [java.nio.charset StandardCharsets CodingErrorAction] [java.util Arrays])
(require '[odisseu.rehearsal.export-plan :as src] '[odisseu.rehearsal.import-frames :as frames]
         '[odisseu.rehearsal.index-commitment :as idx] '[odisseu.rehearsal.streaming-peer :as peer])
(def protected-names #{"odisseu-rehearsal-core" "odisseu-rehearsal-platform"})
(defn req [ok] (peer/need ok))
(defn within? [row lo hi] (<= lo (nth row 3) hi))
(defn read-line! [^DataInputStream in]
  (let [buf (ByteArrayOutputStream.)]
    (loop [] (let [b (.read in)]
               (req (and (<= 0 b 127) (< (.size buf) (* 8 1024 1024))))
               (if (= b 10) (.toString buf "US-ASCII") (do (.write buf b) (recur)))))))
(defn emit! [^DataOutputStream out & fields]
  (let [line (str (str/join "\t" fields) "\n") raw (.getBytes line "US-ASCII")]
    (req (<= 1 (alength raw) (* 8 1024 1024))) (.write out raw) (.flush out)))
(defn number [s] (req (re-matches #"0|[1-9][0-9]{0,18}" s)) (Long/parseLong s))
(defn pairs [s]
  (if (= "-" s) {} (let [rows (mapv #(let [[a b & extra] (str/split % #":" -1)] (req (and (empty? extra) b)) [(number a) (number b)]) (str/split s #"," -1))
                            _ (req (<= 1 (count rows) 100000)) m (into {} rows)]
                        (req (= (count rows) (count m) (count (set (vals m))))) m)))
(defn pair-text [m] (if (empty? m) "-" (str/join "," (map (fn [[k v]] (str k ":" v)) (sort-by key m)))))
(defn ids-text [ids] (if (empty? ids) "-" (str/join "," (sort ids))))
(defn reply [in command fields]
  (let [parts (str/split (read-line! in) #"\t" -1)] (req (and (= (inc fields) (count parts)) (= command (first parts)))) (vec (rest parts))))

(defn validate-contract! [contract]
  (let [{:keys [target sibling witness expected]} contract
        n #{:name :id :basis}]
    (req (and (= #{:target :sibling :witness :expected :authority :opaque-policy} (set (keys contract)))
              (false? (:authority contract)) (= :preserve-literal-no-release (:opaque-policy contract))
              (= (conj n :bootstrap-sha256) (set (keys target))) (= n (set (keys sibling)))
              (= protected-names #{(:name target) (:name sibling)})
              (not= (:id target) (:id sibling)) (peer/hex? (:bootstrap-sha256 target))
              (= #{:bootstrap :current :history} (set (keys witness)))))
    (doseq [x [target sibling]]
      (req (and (string? (:id x)) (str/starts-with? (:id x) (str (:name x) "-"))
                (re-matches #"[A-Za-z0-9][A-Za-z0-9._:-]{0,255}" (:id x)) (peer/positive? (:basis x)))))
    (doseq [x [(:current witness) (:history witness)]]
      (req (and (= #{:format :count :sha256} (set (keys x))) (= "odisseu-index-source-order-v1" (:format x))
                (peer/eid? (:count x)) (peer/hex? (:sha256 x)))))
    (req (<= (:count (:current witness)) (:count (:history witness))))
    (#'frames/valid-schema! (:bootstrap witness))
    (peer/open-stream (:bootstrap witness) expected)
    contract))
(defn sql-uri [name secret ro?]
  (req (and (or (contains? protected-names name) (and (not ro?) (= "*" name))) (string? secret) (re-matches #"[0-9a-f]{64}" secret)))
  (str "datomic:sql://" name (if ro? "?read-only=true#" "?")
       "jdbc:postgresql://rehearsal-postgres:5432/odisseu_rehearsal?user=datomic_rehearsal&password=" secret
       "&sslmode=verify-full&sslrootcert=/run/secrets/rehearsal_pg_ca"))
(defn assert-names! [secret]
  (let [xs (vec ((f "datomic.api" "get-database-names") (sql-uri "*" secret false)))]
    (req (and (= 2 (count xs)) (= protected-names (set xs))))))
(defn exact-db! [conn expected expected-basis]
  (let [db ((f "datomic.api" "db") conn)]
    (req (and (= (:id expected) (.id db)) (= expected-basis (db-basis db))))
    db))
(defn sibling-basis [contract secret]
  (let [s (:sibling contract) conn ((f "datomic.api" "connect") (sql-uri (:name s) secret true))]
    (try (db-basis (exact-db! conn s (:basis s))) (finally ((f "datomic.api" "release") conn)))))
(defn system-map [conn bootstrap]
  (let [db ((f "datomic.api" "db") conn) target-schema (schema-view ((:all (peer-adapter conn)) db))
        by-ident (set/map-invert (:idents target-schema))
        mapping (into {} (for [[id ident] (:idents bootstrap) :let [t (by-ident ident)] :when (some? t)]
                           (do (req (= (get-in bootstrap [:types id]) (get-in target-schema [:types t])))
                               (req (= (get-in bootstrap [:cards id]) (get-in target-schema [:cards t]))) [id t])))]
    (req (and (seq mapping) (= (count mapping) (count (set (vals mapping)))))) mapping))
(defn stream-only! [contract in out]
  (loop [state (peer/open-stream (get-in contract [:witness :bootstrap]) (:expected contract))
         native 0 projected 0 opaque {}]
    (if (= (:count state) (get-in contract [:expected :transaction-count]))
      (do (req (= -1 (.read ^DataInputStream in))) (req (peer/complete-stream! state))
          (req (= projected (get-in contract [:witness :history :count])))
          (emit! out "TYPED_PASS" native projected
                 (get opaque :compressed 0) (get opaque :structured 0)
                 (get opaque :numeric-candidate 0) (get opaque :unclassified-string 0)))
      (let [{next-state :state tx :tx} (peer/inspect-private-rehearsal-frame! state (peer/read-frame in))]
        (recur next-state (+ native (:native-datoms tx)) (+ projected (:projected-history-count tx))
               (merge-with + opaque (:opaque-counts tx)))))))
(defn replay! [contract in out secret]
  (assert-names! secret)
  (let [conn ((f "datomic.api" "connect") (sql-uri (get-in contract [:target :name]) secret false))]
    (try
      (let [sibling (sibling-basis contract secret)
            _ (exact-db! conn (:target contract) (get-in contract [:target :basis]))
            genesis (pristine! conn) _ (req (= (get-in contract [:target :bootstrap-sha256]) (second (:current genesis))))
            system (system-map conn (get-in contract [:witness :bootstrap]))]
        (emit! out "INIT" (:basis genesis) (sha genesis) sibling (pair-text system))
        (req (= ["ready"] (reply in "MAP_READY" 1)))
        (loop [state (peer/open-stream (get-in contract [:witness :bootstrap]) (:expected contract))]
          (if (= (:count state) (get-in contract [:expected :transaction-count]))
            (do (req (= -1 (.read ^DataInputStream in))) (req (peer/complete-stream! state))
                (req (and (= sibling (sibling-basis contract secret)) (do (assert-names! secret) true)))
                (emit! out "REPLAY_DONE" (db-basis ((f "datomic.api" "db") conn))))
            (let [{next-state :state tx :tx} (peer/inspect-private-rehearsal-frame! state (peer/read-frame in))
                  _ (emit! out "LOOKUP" (ids-text (:needed tx)))
                  known (pairs (first (reply in "MAP" 1)))
                  plan (peer/plan tx known (db-basis ((f "datomic.api" "db") conn)))
                  _ (emit! out "PENDING" (:count state) (:t tx) (:source-tx tx) (:frame-sha256 tx) (:report-sha256 plan)
                           (ids-text (:allocation-ids plan)) (:before-target-t plan))
                  pending (first (reply in "GO" 1))
                  _ (exact-db! conn (:target contract) (:before-target-t plan))
                  result (peer/apply-native! conn plan pending)
                  _ (exact-db! conn (:target contract) (:target-t result))
                  _ (emit! out "ACCEPT" (:pending-sha256 result) (:target-t result) (:target-tx result) (:report-sha256 result) (pair-text (:allocations result)))
                  _ (req (peer/hex? (first (reply in "ACK" 1))))]
              (recur next-state)))))
      (finally ((f "datomic.api" "release") conn)))))
(defn verify-index! [db schema tx-lo tx-hi in out expected label]
  (let [datoms (f "datomic.api" "datoms")
        normalize-rows (fn [rows reverse]
                         ;; Reverse target→source mapping only for rows in the
                         ;; replayed transaction range. No plaintext files.
                         (mapv (fn [[e a v t added]]
                                 (let [a0 (reverse a) e0 (reverse e) t0 (reverse t)
                                       v0 (if (= :db.type/ref (get-in schema [:types a0])) (reverse v) v)]
                                   (req (and (some? a0) (some? e0) (some? t0) (some? v0))) [e0 a0 v0 t0 added])) rows))]
    (loop [state (idx/begin)]
      (emit! out "INDEX_NEXT" label)
      (let [[pair] (reply in "ENTITY" 1)]
        (if (= pair "end")
          (let [observed (idx/complete state)
                count-native (reduce (fn [n d] (if (within? (src/row d) tx-lo tx-hi) (inc n) n)) 0 (datoms db :eavt))]
            (req (and (= observed expected) (= count-native (:count observed))))
            (emit! out "INDEX_PASS" label (:count observed) (:sha256 observed)))
          (let [m (pairs pair) _ (req (= 1 (count m))) [e target] (first m)
                [rows _] (reduce (fn [[acc bytes] row]
                                   (let [n (alength (.getBytes (pr-str row) "UTF-8"))]
                                     (req (and (< (count acc) 100000) (<= 1 n (* 16 1024 1024)) (<= (+ bytes n) (* 64 1024 1024))))
                                     [(conj acc row) (+ bytes n)])) [[] 0]
                                 (filter #(within? % tx-lo tx-hi) (map src/row (datoms db :eavt target))))]
            (if (empty? rows) (recur state)
              (let [;; need reverse attr/e/tx plus any potential value-ref; refs
                    ;; are distinguished after attr resolved. Include every
                    ;; nonnegative numeric value as optional lookup, never
                    ;; reinterpret scalar values as refs.
                    ids (set (mapcat (fn [[e a v t _]] (cond-> [e a t] (peer/eid? v) (conj v))) rows))
                    _ (emit! out "REVERSE" (ids-text ids)) reverse (pairs (first (reply in "MAP" 1)))
                    normalized (normalize-rows rows reverse)
                    _ (req (every? #(= e (first %)) normalized))]
                (recur (idx/add-entity state normalized))))))))))
(defn verify! [contract in out secret]
  (req (do (assert-names! secret) true))
  (let [conn ((f "datomic.api" "connect") (sql-uri (get-in contract [:target :name]) secret true))]
    (try
      (let [db ((f "datomic.api" "db") conn) expected (:expected contract)
            _ (req (= (.id db) (get-in contract [:target :id])))
            [genesis-basis genesis-sha target-basis sibling] (reply in "VERIFY_INIT" 4)
            genesis-basis (number genesis-basis) target-basis (number target-basis) sibling (number sibling)
            genesis-db ((f "datomic.api" "as-of") db genesis-basis)
            adapter (peer-adapter conn)
            genesis {:basis genesis-basis :log (log-proof ((:log-page adapter) nil (inc genesis-basis) -1)) :current (raw-snapshot ((:all adapter) genesis-db))}
            _ (req (and (= genesis-basis (get-in contract [:target :basis])) (= (second (:current genesis)) (get-in contract [:target :bootstrap-sha256])) (= genesis-sha (sha genesis)) (= target-basis (db-basis db)) (= sibling (sibling-basis contract secret))))
            result (loop [state (peer/open-stream (get-in contract [:witness :bootstrap]) expected) first-tx nil last-tx nil target-first nil target-last nil]
                     (if (= (:count state) (:transaction-count expected))
                       (do (req (peer/complete-stream! state)) {:schema (:schema state) :first-tx first-tx :last-tx last-tx :target-first target-first :target-last target-last})
                       (let [{next-state :state tx :tx} (peer/inspect-private-rehearsal-frame! state (peer/read-frame in))
                             _ (emit! out "VERIFY_LOOKUP" (:count state) (:t tx) (:source-tx tx) (:frame-sha256 tx) (peer/digest (:data tx)) (ids-text (:needed tx)))
                             [tt txid map-text] (reply in "VERIFY_MAP" 3) tt (number tt) txid (number txid) mapping (pairs map-text)
                             native ((:log-page adapter) tt (inc tt) 2)
                             _ (req (and (= 1 (count native)) (= tt (:t (first native))) (= txid (mapping (:source-tx tx)))
                                         (= txid (nth (first (:data (first native))) 3))
                                         (= (:data tx) (peer/normalize (:schema tx) mapping (:data (first native))))
                                         (or (nil? target-last) (< target-last tt))))]
                         (emit! out "VERIFY_T" tt)
                         (recur next-state (or first-tx txid) txid (or target-first tt) tt))))
            _ (req (= target-basis (:target-last result)))
            ;; Independent native log count confirms no extra txs between target genesis and final basis.
            actual-count (reduce (fn [n _] (inc n)) 0 ((f "datomic.api" "tx-range") ((f "datomic.api" "log") conn) (inc genesis-basis) (inc target-basis)))]
        (req (= actual-count (:transaction-count expected)))
        (verify-index! db (:schema result) (:first-tx result) (:last-tx result) in out (get-in contract [:witness :current]) "current")
        (verify-index! ((f "datomic.api" "history") db) (:schema result) (:first-tx result) (:last-tx result) in out (get-in contract [:witness :history]) "history")
        (req (= -1 (.read ^DataInputStream in)))
        (req (and (= target-basis (db-basis (exact-db! conn (:target contract) target-basis))) (= sibling (sibling-basis contract secret))
                  (do (assert-names! secret) true)))
        (emit! out "VERIFY_DONE" target-basis))
      (finally ((f "datomic.api" "release") conn)))))

(defn prepare-contract! [contract ^bytes raw]
  (req (<= 1 (alength raw) 32768))
  (let [decoder (doto (.newDecoder StandardCharsets/UTF_8) (.onMalformedInput CodingErrorAction/REPORT) (.onUnmappableCharacter CodingErrorAction/REPORT))
        reader (PushbackReader. (StringReader. (str (.decode decoder (ByteBuffer/wrap raw)))))
        options {:eof ::end :default (fn [& _] (req false))}
        schema (edn/read options reader)]
    (req (= ::end (edn/read options reader)))
    (#'frames/valid-schema! schema)
    (req (and (Arrays/equals raw ^bytes (#'src/utf8 (#'src/canonical-schema schema)))
              (= (peer/sha raw) (get-in contract [:expected :bootstrap-sha256]))))
    (validate-contract! (assoc-in contract [:witness :bootstrap] schema))))
(defn run-protected! [mode contract in out secret]
  ;; No command-line or environment switch. Caller/host must independently
  ;; authenticate scope, root approval, kernel and isolation before use.
  (validate-contract! contract)
  (case mode
    :typed (stream-only! contract in out)
    :replay (replay! contract in out secret)
    :verify (verify! contract in out secret)
    (req false)))
