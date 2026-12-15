;; Synthetic fixture only. Never use this assertion to audit production.
(require '[datomic.client.api :as d])
(let [conn (d/connect (d/client {:server-type :datomic-local
                                 :system "odisseu-m90-core"
                                 :storage-dir "/audit-storage"})
                      {:db-name "core"})
      db (d/db conn)
      rows (d/q '[:find ?p ?species ?level ?key
                  :where [?p :pokemon/species ?species]
                         [?p :pokemon/level ?level]
                         [?p :pokemon/save ?s]
                         [?s :save/key ?key]] db)
      saves (d/q '[:find ?e ?key :where [?e :save/key ?key]] db)
      expected #{"chat-m61-staging|player-m61|a" "chat-m61-staging|player-m61|b"}]
  (assert (and (= 2 (count saves)) (= expected (set (map second saves))))
          "fixture_save_slots_mismatch")
  (assert (and (= 1 (count rows))
               (= ["Bulbasaur" 12 "chat-m61-staging|player-m61|a"] (vec (rest (first rows)))))
          "fixture_pokemon_mismatch")
  (println "DATOMIC_RESTORED_FIXTURE_OK")
  (System/exit 0))
