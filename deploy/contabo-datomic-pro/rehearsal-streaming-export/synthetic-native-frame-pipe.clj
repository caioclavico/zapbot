;; Synthetic cross-language test only. No host, real source, URI or export.
(require '[datomic.client.api :as d] '[clojure.data.json :as json])
(import '[java.nio.file Files] '[java.nio.file.attribute FileAttribute PosixFilePermissions]
        '[java.io File DataOutputStream OutputStream PrintStream PrintWriter Writer]
        '[java.nio.charset StandardCharsets] '[java.util Arrays])
(defn sibling [name] (str (File. (.getParentFile (.getAbsoluteFile (File. *file*))) name)))
(load-file (sibling "../rehearsal-aggregate-ci/a6_rehearsal_export_plan.clj"))
(load-file (sibling "../rehearsal-aggregate-ci/a6_rehearsal_aggregate.clj"))
(load-file (sibling "a6_rehearsal_native_frames.clj"))
(require '[a6.rehearsal-native-frames :as frames])
(defn need [x] (when-not x (throw (ex-info "synthetic native pipe refused" {}))))
(defn private-dir! [^File f]
  (need (and (.isDirectory f) (= (.getAbsolutePath f) (.getCanonicalPath f))
             (= "rwx------" (PosixFilePermissions/toString
                               (Files/getPosixFilePermissions (.toPath f) (make-array java.nio.file.LinkOption 0))))))
  f)
(defn synthetic-root [path]
  (let [f (File. path)]
    (need (and (.isAbsolute f) (= "/tmp" (.getParent f))
               (re-matches #"a6-native-pipe-synthetic-[A-Za-z0-9_-]+" (.getName f))))
    (private-dir! f)))
(defn storage-child [^File root name create?]
  (need (#{"source" "reference"} name))
  (let [f (File. root name)]
    (when create?
      (Files/createDirectory (.toPath f)
                             (into-array FileAttribute [(PosixFilePermissions/asFileAttribute
                                                          (PosixFilePermissions/fromString "rwx------"))])))
    (private-dir! f)))
(defn conn [^File root name create?]
  (let [f (storage-child root name create?)
        client (d/client {:server-type :datomic-local :system (str "native-pipe-synthetic-" name)
                          :storage-dir (.getAbsolutePath f)})]
    (when create?
      (need (empty? (d/list-databases client {})))
      (need (true? (d/create-database client {:db-name "fixture"}))))
    (need (= ["fixture"] (vec (d/list-databases client {}))))
    (d/connect client {:db-name "fixture"})))
(defn json-bytes [value]
  ;; data.json preserves already-canonical string keys in types/opaque.
  (.getBytes (json/write-str value) StandardCharsets/UTF_8))
(defn write-meta! [^DataOutputStream out value]
  (let [^bytes raw (json-bytes value)]
    (need (<= 1 (alength raw) 65536))
    (.writeInt out (alength raw))
    (.write out raw)))
(defn seed! [root ^DataOutputStream out]
  (need (empty? (.listFiles ^File root)))
  (let [source (conn root "source" true)
        reference (conn root "reference" true)
        bootstrap (:t (d/db source))
        _ (d/transact source {:tx-data [{:db/ident :fixture/text :db/valueType :db.type/string
                                         :db/cardinality :db.cardinality/one}
                                        {:db/ident :fixture/ref :db/valueType :db.type/ref
                                         :db/cardinality :db.cardinality/one}]})
        {:keys [tempids]} (d/transact source {:tx-data [{:db/id "a" :fixture/text "NATIVE_PIPE_PRIVATE_SENTINEL" :fixture/ref "b"}
                                                        {:db/id "b" :fixture/text "odisseu.gz;synthetic" :fixture/ref "a"}]})
        _ (doseq [i (range 1000)]
            (d/transact source {:tx-data [[:db/add (tempids "a") :fixture/text (str "{:synthetic " i "}")]]}))
        _ (d/transact source {:tx-data [{:db/ident :fixture/dynamic :db/valueType :db.type/long
                                         :db/cardinality :db.cardinality/one}]})
        _ (d/transact source {:tx-data [[:db/add (tempids "a") :fixture/dynamic 123]]})
        _ (d/transact source {:tx-data [[:db/retractEntity (tempids "b")]]})
        db (d/db source) ref-db (d/db reference)
        native-bootstrap (ns-resolve 'odisseu.rehearsal.aggregate 'native-bootstrap)
        a (native-bootstrap source db bootstrap)
        b (native-bootstrap reference ref-db (:t ref-db))]
    (need (= bootstrap (:t ref-db)))
    (need (Arrays/equals ^bytes (:raw a) ^bytes (:raw b)))
    (write-meta! out {"seed" {"basis" (:t db) "startT" (inc bootstrap)
                               "bootstrapSha256" (:sha a)}})
    (.flush out)))
(defn resume-value [raw]
  (need (and (string? raw) (<= (count raw) 4096)))
  (let [v (json/read-str raw :key-fn keyword)]
    (if (nil? v)
      (do (need (= "null" raw)) nil)
      (do
        (need (and (map? v)
                   (= #{:previousT :txId :txInstantMillis :schemaSha256 :frameSha256 :duplicateControlsTotal}
                      (set (keys v)))
                   (= raw (json/write-str (into (sorted-map) v)))))
        v))))
(defn produce! [root witness ^DataOutputStream out]
  (let [source (conn root "source" false)
        reference (conn root "reference" false)
        db (d/db source) ref-db (d/db reference)
        _ (need (= 1011 (:t db)))
        request {:basis (:t db) :startT (inc (:t ref-db)) :resume (resume-value witness)}
        result (frames/produce source db reference ref-db request 64
                   (fn [meta ^bytes framed]
                     (write-meta! out meta)
                     (.write out framed)
                     (.flush out)))]
    (need (= db (d/db source)))
    (need (= ref-db (d/db reference)))
    (write-meta! out {"terminal" (:terminal result)})
    (.flush out)))
(let [out (DataOutputStream. System/out) err System/err
      sink (PrintStream. (OutputStream/nullOutputStream))
      null-writer (PrintWriter. (Writer/nullWriter))]
  ;; Only the explicitly captured binary output can emit protocol bytes.
  (System/setOut sink)
  (System/setErr sink)
  (try
    (binding [*out* null-writer *err* null-writer]
      (let [[mode root witness :as args] *command-line-args*]
        (cond
          (and (= "seed" mode) (= 2 (count args))) (seed! (synthetic-root root) out)
          (and (= "produce" mode) (= 3 (count args))) (produce! (synthetic-root root) witness out)
          :else (need false))))
    (catch Throwable _
      (.println err "SYNTHETIC_NATIVE_PIPE_REFUSED")
      (shutdown-agents)
      (System/exit 2))))
(shutdown-agents)
(System/exit 0)
