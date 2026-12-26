(ns a6.rehearsal-dual-aggregate
  "Private disposable-copy aggregate for the exact core+platform catalog.
   Fixed source; no source DB create, transaction, export, or authority."
  (:require [clojure.java.io :as io]
            [datomic.client.api :as d]
            [odisseu.persistence.datomic :as persistence]
            [odisseu.rehearsal.aggregate :as aggregate]
            [pokemon.infrastructure.http.json :as json])
  (:import [java.nio.file Files]
           [java.nio.file.attribute FileAttribute PosixFilePermissions]))

(defn- require! [ok]
  (when-not ok (throw (ex-info "dual aggregate refused" {}))))

(defn- json-value [x]
  (cond (keyword? x) (subs (str x) 1)
        (map? x) (into {} (map (fn [[k v]] [(json-value k) (json-value v)]) x))
        (vector? x) (mapv json-value x)
        (or (string? x) (integer? x) (boolean? x) (nil? x)) x
        :else (throw (ex-info "aggregate wire refused" {}))))

(defn- fresh-reference-storage []
  ;; Exact persistent backend; the admitted executor mounts private /tmp.
  (let [tmp (io/file "/tmp")]
    (require! (and (.isDirectory tmp) (= "/tmp" (.getCanonicalPath tmp))))
    (let [attrs (into-array FileAttribute [(PosixFilePermissions/asFileAttribute
                                           (PosixFilePermissions/fromString "rwx------"))])
          dir (.toFile (Files/createTempDirectory (.toPath tmp) "a6-rehearsal-reference-" attrs))]
      (require! (= (.getAbsolutePath dir) (.getCanonicalPath dir)))
      (.getAbsolutePath dir))))

(defn- refused-db [reason]
  {:status :refused :reason reason :export-authority false :release-authority false})

(defn- observe-db [source name]
  ;; Internal call sites are fixed literal names. Never derive a connection
  ;; target from the inventory or from potential external arguments.
  (try
    (require! (#{"core" "platform"} name))
    (let [conn (d/connect source {:db-name name})
          db (d/db conn)
          reference (d/client {:server-type :datomic-local
                               :system (str "rehearsal-bootstrap-" (random-uuid))
                               :storage-dir (fresh-reference-storage)})
          _ (require! (true? (d/create-database reference {:db-name "reference"})))
          fresh-conn (d/connect reference {:db-name "reference"})
          fresh-db (d/db fresh-conn)
          result (aggregate/observe conn db fresh-conn fresh-db (:t db) 64)]
      {:result result :conn conn :db db})
    (catch OutOfMemoryError _ {:result (refused-db :resource-failure)})
    (catch Throwable _ {:result (refused-db :connection)})))

(defn- final-observation [{:keys [result conn db]}]
  (if (and conn db (= :aggregate-only (:status result)))
    (try
      (if (= db (d/db conn))
        result
        (refused-db :immutable-db-drift))
      (catch OutOfMemoryError _ (refused-db :resource-failure))
      (catch Throwable _ (refused-db :connection)))
    result))

(defn- inventory [source]
  (let [raw (d/list-databases source {})
        _ (require! (sequential? raw))
        names (vec (take 4097 raw))
        _ (require! (and (<= (count names) 4096) (every? string? names)))
        n (count names)
        observed (set names)]
    {:catalog-exact (and (= 2 n) (= #{"core" "platform"} observed))
     :database-count n
     :core-present (contains? observed "core")
     :platform-present (contains? observed "platform")}))

(defn- result [status catalog databases reason]
  (merge {:status status :catalog-exact false :database-count nil
          :core-present nil :platform-present nil :databases databases :reason reason
          :export-authority false :release-authority false}
         catalog))

(defn- safe-inventory [source]
  (try (inventory source)
       (catch OutOfMemoryError _ :resource-failure)
       (catch Throwable _ :connection)))

(defn- catalog-refusal [expected actual]
  (cond
    (keyword? actual) (result :refused nil nil actual)
    (not (:catalog-exact actual)) (result :refused actual nil :catalog)
    (and expected (not= expected actual)) (result :refused actual nil :catalog)
    :else nil))

(defn- stage-record [name observed]
  ;; Only called with fixed literal bank names and already validated
  ;; catalog+bank observation. This is NOT a final dual receipt.
  (require! (#{"core" "platform"} name))
  {:kind :bank-preliminary :bank name :catalog-exact true
   :database-count 2 :core-present true :platform-present true
   :aggregate observed :preliminary true
   :export-authority false :release-authority false})

(defn observe-source-client-staged
  "Code-only callback seam. After each independent bank observation and exact
   catalog check, emit a finite preliminary record. The callback must not
   mutate source state, and a thrown/failed callback aborts immediately; no
   second bank or final receipt is implied by an already emitted stage.
   Both banks and catalog are independently rechecked for the final result."
  [source emit!]
  (require! (ifn? emit!))
  (let [catalog (safe-inventory source)]
    (if-let [refusal (catalog-refusal nil catalog)]
      refusal
      (let [core (observe-db source "core")
            after-core (safe-inventory source)]
        (if-let [refusal (catalog-refusal catalog after-core)]
          refusal
          (let [core-stage (final-observation core)
                _ (emit! (stage-record "core" core-stage))
                before-platform (safe-inventory source)]
            (if-let [refusal (catalog-refusal catalog before-platform)]
              refusal
              (let [platform (observe-db source "platform")
                    after-platform (safe-inventory source)]
                (if-let [refusal (catalog-refusal catalog after-platform)]
                  refusal
                  (let [platform-stage (final-observation platform)
                        _ (emit! (stage-record "platform" platform-stage))
                        ;; Revalidate both again, never promote preliminary
                        ;; observations over later immutable basis evidence.
                        core-result (final-observation core)
                        platform-result (final-observation platform)
                        final-catalog (safe-inventory source)]
                    (if-let [refusal (catalog-refusal catalog final-catalog)]
                      refusal
                      (result (if (every? #(= :aggregate-only (:status %)) [core-result platform-result])
                                :aggregate-only :partial-refused)
                              catalog {"core" core-result "platform" platform-result} nil))))))))))))

(defn observe-source-client
  "Existing code-only dual result; no stage consumer or host capability."
  [source]
  (observe-source-client-staged source (constantly nil)))

(defn staged-wire-source
  "Code-only test entry: finite marker-prefixed preliminary JSON lines are
   flushed independently, then the existing final dual JSON is printed.
   No source opening or host authority; the actual CLI stays disabled."
  [source]
  (let [final (observe-source-client-staged
                source
                (fn [record]
                  (println (str "A6_DUAL_STAGE_V2 " (json/write-str (json-value record))))
                  (flush)))]
    (println (json/write-str (json-value final)))
    (flush)
    final))

(defn -main [& _]
  (throw (ex-info "code-only synthetic prototype; no host authority" {})))
