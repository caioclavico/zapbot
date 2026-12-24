(ns a6.repair-inspect
  "Read-only private copy inspection. No create, transact or repair entrypoint."
  (:require [clojure.java.io :as io]
            [datomic.client.api :as d]
            [odisseu.persistence.datomic :as persistence]
            [pokemon.infrastructure.datomic.professor-xp-history :as history]
            [pokemon.infrastructure.http.json :as json]))

(defn -main [& args]
  (try
    (let [storage (io/file "/audit-storage")
          system "odisseu-m90-core"
          database "core"
          historical-id "abb8955f-7ebe-4084-a634-fd74cfa9bf62"]
      (when-not (and (empty? args) (.isDirectory storage)
                     (= "/audit-storage" (.getCanonicalPath storage)))
        (throw (ex-info "inspection arguments refused" {})))
      (let [client (persistence/client {:system system :storage-dir "/audit-storage"
                                        :maintenance-control? true})]
        (when-not (contains? (set (d/list-databases client {})) database)
          (throw (ex-info "inspection database missing" {})))
        (println (json/write-str
                   (history/inspect-db (d/db (d/connect client {:db-name database}))
                                       historical-id historical-id)))))
    (catch Throwable _ (println "{\"status\":\"UNPROVEN\"}"))))
