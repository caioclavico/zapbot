(ns a6.rehearsal-aggregate-main
  "Private disposable-copy aggregate runner. No DB URI, source path argument,
   source DB creation, mutate, export or publication capability."
  (:require [clojure.java.io :as io]
            [datomic.client.api :as d]
            [odisseu.persistence.datomic :as persistence]
            [odisseu.rehearsal.aggregate :as aggregate]
            [pokemon.infrastructure.http.json :as json])
  (:import [java.nio.file Files]
           [java.nio.file.attribute FileAttribute PosixFilePermissions]))

(defn- json-value [x]
  (cond (keyword? x) (subs (str x) 1)
        (map? x) (into {} (map (fn [[k v]] [(json-value k) (json-value v)]) x))
        (vector? x) (mapv json-value x)
        (or (string? x) (integer? x) (boolean? x) (nil? x)) x
        :else (throw (ex-info "aggregate wire refused" {}))))

(defn- fresh-reference-storage []
  ;; In the admitted executor /tmp is a bounded private tmpfs. Use the same
  ;; persistent Local storage backend as the source, never a source path or
  ;; a host mount. Fresh atomic mkdir with owner-only permissions.
  (let [tmp (io/file "/tmp")]
    (when-not (and (.isDirectory tmp) (= "/tmp" (.getCanonicalPath tmp)))
      (throw (ex-info "aggregate reference storage refused" {})))
    (let [attrs (into-array FileAttribute [(PosixFilePermissions/asFileAttribute
                                           (PosixFilePermissions/fromString "rwx------"))])
          dir (.toFile (Files/createTempDirectory (.toPath tmp) "a6-rehearsal-reference-" attrs))]
      (when-not (= (.getAbsolutePath dir) (.getCanonicalPath dir))
        (throw (ex-info "aggregate reference storage refused" {})))
      (.getAbsolutePath dir))))

(defn observe-source-client
  "The caller must have opened an authorized disposable source only. The only
   database created here is a synthetic reference in a fresh private temp dir."
  [source]
  (let [databases (vec (d/list-databases source {}))
        _ (when-not (= ["core"] databases) (throw (ex-info "aggregate database refused" {})))
        conn (d/connect source {:db-name "core"})
        db (d/db conn)
        reference (d/client {:server-type :datomic-local
                             :system (str "rehearsal-bootstrap-" (random-uuid))
                             :storage-dir (fresh-reference-storage)})
        _ (when-not (true? (d/create-database reference {:db-name "reference"}))
            (throw (ex-info "aggregate bootstrap refused" {})))
        fresh-conn (d/connect reference {:db-name "reference"})
        fresh-db (d/db fresh-conn)]
    (json/write-str (json-value (aggregate/observe conn db fresh-conn fresh-db (:t db) 64)))))

(defn -main [& args]
  (let [static-refusal (fn [reason]
                         (println (str "{\"status\":\"refused\",\"reason\":\"" reason
                                       "\",\"exportAuthority\":false,\"releaseAuthority\":false}")))]
    (try
      (let [storage (io/file "/audit-storage")]
        (when-not (and (empty? args) (.isDirectory storage)
                       (= "/audit-storage" (.getCanonicalPath storage)))
          (throw (ex-info "aggregate entry refused" {})))
        (let [source (persistence/client {:system "odisseu-m90-core" :storage-dir "/audit-storage"
                                          :maintenance-control? true})]
          (println (observe-source-client source))))
      (catch OutOfMemoryError _ (static-refusal "resource-failure"))
      (catch Throwable _ (static-refusal "connection"))
      (finally (shutdown-agents)))))
