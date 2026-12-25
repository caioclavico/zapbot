(ns pokemon.tests.raid-pending-capture-test
  (:require [clojure.test :refer [deftest is testing]]
            [datomic.client.api :as d]
            [odisseu.persistence.datomic :as persistence]
            [pokemon.application.bridge-reads :as reads]
            [pokemon.application.bridge-tx :as tx]
            [pokemon.application.collection :as collection]
            [pokemon.application.ports :as ports]
            [pokemon.application.raid :as raid-app]
            [pokemon.application.raid-auto :as raid-auto]
            [pokemon.application.reward :as reward]
            [pokemon.application.trainer :as trainer]
            [pokemon.domain.errors :as err]
            [pokemon.domain.raid :as raid]
            [pokemon.infrastructure.datomic.store :as store]
            [pokemon.infrastructure.datomic.schema :as schema]
            [pokemon.infrastructure.datomic.raid-capture-reference :as raid-ref]
            [pokemon.infrastructure.http.bridge :as bridge]
            [pokemon.tests.missions-a431-test :as fixture]))

(defn- fresh!
  []
  (let [client (persistence/client {:system "raid-pending-capture-test"
                                    :storage-dir ".datomic-local/raid-pending-capture-test"})
        name (str (java.util.UUID/randomUUID))
        conn (persistence/ensure-db! client name)
        s (store/make-store conn)]
    (trainer/bootstrap! s)
    [s conn]))

(defn- boot! [s chat player]
  (trainer/create-trainer! s {:chat-id chat :player-id player})
  (collection/adicionar-pokemon!
   s chat player {:nome "Machamp" :species "machamp" :hp 220 :ataque 150
                   :defesa 80 :atq-esp 80 :def-esp 80 :veloc 50
                   :tipos ["fighting"] :nivel 20 :raridade "raro"
                   :golpes [{:nome-exibicao "Brick Break" :tipo "fighting"
                             :poder 80 :classe :fisico}]} 220 nil)
  (doseq [[item qty] [["ultra-bola" 8] ["fruta" 3]]]
    (reward/admin-seed-reward! s {:operation-id (str "seed-" chat "-" player "-" item)
                                 :chat-id chat :player-id player :save-id "a"
                                 :item {:item-id item :qty qty}})))

(defn- writer [s chat player op agora]
  {:chat-id chat :player-id player :save-id (ports/active-save-id s chat player)
   :fence-generation (:fence-generation (ports/get-player s chat player) 0)
   :operation-id op :agora-ms agora})

(defn- open! [s chat rid now]
  (tx/open-raid! s (merge (writer s chat "ash" rid now)
                        {:raid-id rid :ginasio "pedra" :liga "iniciante"})))

(defn- win! [s conn chat rid now]
  (tx/join-raid! s (merge (writer s chat "ash" (str rid "-join") (+ now 1))
                         {:raid-id rid :collection-index 0}))
  (tx/start-raid! s (merge (writer s chat "ash" (str rid "-start") (+ now 2)) {:raid-id rid}))
  ;; Fixture sintética: simular último HP do chefe, mantendo o turno real
  ;; de vitória, recompensas/outbox, captura e prazo sem flutuação aleatória.
  (d/transact conn {:tx-data [[:db/add [:raid/id rid] :raid/hp-chefe 1]]})
  (let [res (tx/raid-attack! s (merge (writer s chat "ash" (str rid "-win") (+ now 3))
                                     {:raid-id rid :expected-turn-index 0 :move-index 0
                                      :rng {:accuracy 0 :raid-damage-var 15}}))]
    (is (:venceu res))
    (raid-app/get-raid s rid)))

(defn- ids [data]
  (mapv #(get-in % [:raid :raid-id]) (:capturas-pendentes data)))

(defn- qty [s chat player item]
  (->> (ports/list-inventory s chat player "a")
       (filter #(= item (:item-id %))) (map :qty) (reduce + 0)))

(defn- error-code [f]
  (try (f) nil (catch Exception e (err/error-code e))))

(deftest novas-raids-nao-roubam-capturas-nem-ponteiro
  (let [[s conn] (fresh!)
        chat "grupo-a" another "grupo-b"
        t0 1000]
    (boot! s chat "ash")
    (boot! s chat "misty")
    (boot! s another "ash")
    (open! s chat "manual-1" t0)
    (let [old (win! s conn chat "manual-1" t0)
          first-exp (:captura-expira old)
          t1 (+ t0 10)]
      (is (= ["manual-1"] (ids (reads/active-raid s chat "ash" {:agora-ms t1}))))
      (is (empty? (ids (reads/active-raid s chat "misty" {:agora-ms t1}))))
      (is (empty? (ids (reads/active-raid s another "ash" {:agora-ms t1}))))
      (raid-auto/upsert-schedule! s {:chat-id chat :enabled true
                                    :distribution "interval" :interval-ms (* 60 60 1000)
                                    :next-at t1 :ginasio-index 0 :agora-ms t1})
      (let [spawn (raid-auto/tick! s {:chat-id chat :global-enabled? true :agora-ms t1})
            auto-id (:raid-id (raid-app/active-raid s chat))
            data (reads/active-raid s chat "ash" {:agora-ms (+ t1 1)})]
        (is (= :spawn (:acao (first (:spawned spawn)))))
        (is (not= "manual-1" auto-id))
        (is (= auto-id (get-in data [:raid :raid-id])))
        (is (= ["manual-1"] (ids data)))
        (is (= :raid_chat_busy (error-code #(open! s chat "deve-falhar" (+ t1 1)))))
        ;; Ganhar também a auto e abrir outra manual no mesmo período.
        (win! s conn chat auto-id (+ t1 2))
        (open! s chat "manual-2" (+ t1 12))
        (let [agora (+ t1 13)
              data2 (reads/active-raid s chat "ash" {:agora-ms agora})
              balls (qty s chat "ash" "ultra-bola")
              before-save (ports/get-save s chat "ash" "a")
              before-count (count (ports/list-collection s chat "ash" "a"))
              cap (merge (writer s chat "ash" "cap-antiga" agora)
                         {:raid-id "manual-1" :bola "ultra-bola" :roll 0})]
          (is (= "manual-2" (get-in data2 [:raid :raid-id])))
          (is (= ["manual-1" auto-id] (ids data2)))
          (is (= first-exp (:captura-expira (raid-app/get-raid s "manual-1"))))
          (is (= :raid_capture_unavailable
                 (error-code #(tx/raid-capture! s (merge (writer s another "ash" "foreign" agora)
                                                         {:raid-id "manual-1" :bola "ultra-bola" :roll 0})))))
          (is (= :not_in_raid
                 (error-code #(tx/raid-capture! s (merge (writer s chat "misty" "other-player" agora)
                                                         {:raid-id "manual-1" :bola "ultra-bola" :roll 0})))))
          (is (:capturou (tx/raid-capture! s cap)))
          (is (:duplicate (tx/raid-capture! s cap)))
          (is (some? (error-code #(tx/raid-capture! s (assoc cap :raid-id auto-id)))))
          (is (= (dec balls) (qty s chat "ash" "ultra-bola")))
          (is (= (inc before-count) (count (ports/list-collection s chat "ash" "a"))))
          (is (= (select-keys before-save [:coins :pe-raids])
                 (select-keys (ports/get-save s chat "ash" "a") [:coins :pe-raids])))
          (is (= "manual-2" (:raid-id (raid-app/active-raid s chat))))
          (is (= [auto-id] (ids (reads/active-raid s chat "ash" {:agora-ms agora}))))
          (is (empty? (ids (reads/active-raid s chat "ash"
                                             {:agora-ms (:captura-expira (raid-app/get-raid s auto-id))}))))
          (is (= :raid_capture_unavailable
                 (error-code #(tx/raid-capture! s (merge (writer s chat "ash" "expired"
                                                   (:captura-expira (raid-app/get-raid s auto-id)))
                                                     {:raid-id auto-id :bola "ultra-bola" :roll 0})))))
          (is (= (dec balls) (qty s chat "ash" "ultra-bola")))
          (trainer/switch-save! s chat "ash" "b")
          (is (empty? (ids (reads/active-raid s chat "ash" {:agora-ms agora}))))
          (is (= :raid_save_mismatch
                 (error-code #(tx/raid-capture! s (merge (writer s chat "ash" "save-errado" agora)
                                                         {:raid-id auto-id :bola "ultra-bola" :roll 0}))))))))))


(deftest frambo-e-liberacao-na-captura-anterior
  (let [[s conn] (fresh!)
        chat "grupo-fruta"
        _ (boot! s chat "ash")
        _ (open! s chat "antiga" 1000)
        _ (win! s conn chat "antiga" 1000)
        _ (open! s chat "nova" 1020)
        now 1021
        fruta (qty s chat "ash" "fruta")
        bola (qty s chat "ash" "ultra-bola")
        prep (merge (writer s chat "ash" "prep-antiga" now) {:raid-id "antiga"})
        cap (merge (writer s chat "ash" "falha-antiga" now)
                   {:raid-id "antiga" :bola "ultra-bola" :roll 99})
        release (merge (writer s chat "ash" "release-antiga" now) {:raid-id "antiga"})
        events-before (raid-auto/pending-events s {:limit 100})]
    (tx/raid-frambo-prepare! s prep)
    (is (:duplicate (tx/raid-frambo-prepare! s prep)))
    (is (= fruta (qty s chat "ash" "fruta")))
    (is (get-in (first (:capturas-pendentes
                        (reads/active-raid s chat "ash" {:agora-ms now})))
                [:captura-ui :frambo-preparada]))
    (is (false? (:capturou (tx/raid-capture! s cap))))
    (is (:duplicate (tx/raid-capture! s cap)))
    (is (= (dec fruta) (qty s chat "ash" "fruta")))
    (is (= (dec bola) (qty s chat "ash" "ultra-bola")))
    (is (:liberou (tx/raid-release! s release)))
    (is (:duplicate (tx/raid-release! s release)))
    (is (empty? (ids (reads/active-raid s chat "ash" {:agora-ms now}))))
    (is (= "nova" (:raid-id (raid-app/active-raid s chat))))
    (is (= events-before (raid-auto/pending-events s {:limit 100})))
    (is (= (dec bola) (qty s chat "ash" "ultra-bola")))))

(deftest frambo-dourada-em-captura-anterior-preserva-estoque-e-ponteiro
  (let [[s conn] (fresh!)
        chat "grupo-fruta-dourada"
        _ (boot! s chat "ash")
        _ (reward/admin-seed-reward! s {:operation-id "seed-gold"
                                       :chat-id chat :player-id "ash" :save-id "a"
                                       :item {:item-id "fruta-dourada" :qty 2}})
        _ (open! s chat "antiga-gold" 1000)
        _ (win! s conn chat "antiga-gold" 1000)
        _ (open! s chat "nova-gold" 1020)
        now 1021
        gold (qty s chat "ash" "fruta-dourada")
        fruta (qty s chat "ash" "fruta")
        prep (merge (writer s chat "ash" "prep-gold" now)
                    {:raid-id "antiga-gold" :frambo-item "fruta-dourada"})
        cap (merge (writer s chat "ash" "falha-gold" now)
                   {:raid-id "antiga-gold" :bola "ultra-bola" :roll 99})]
    (is (= 2 gold))
    (tx/raid-frambo-prepare! s prep)
    (is (:duplicate (tx/raid-frambo-prepare! s prep)))
    (let [ui (get-in (reads/active-raid s chat "ash" {:agora-ms now})
                     [:capturas-pendentes 0 :captura-ui])]
      (is (= "fruta-dourada" (:frambo-item ui)))
      (is (= gold (:frambo-dourada ui)))
      (is (:frambo-preparada ui)))
    (is (false? (:capturou (tx/raid-capture! s cap))))
    (is (:duplicate (tx/raid-capture! s cap)))
    (is (= (dec gold) (qty s chat "ash" "fruta-dourada")))
    (is (= fruta (qty s chat "ash" "fruta")))
    (is (= "nova-gold" (:raid-id (raid-app/active-raid s chat))))))

(deftest ordinais-permanecem-na-coorte-ate-ultima-captura
  (let [[s conn] (fresh!) chat "ordinal-chat" t0 1000
        read-pending #(mapv (juxt (comp :raid-id :raid) :capture-ordinal)
                            (:capturas-pendentes (reads/active-raid s chat "ash" {:agora-ms %})))
        win (fn [rid now] (open! s chat rid now) (win! s conn chat rid now))
        release (fn [rid now] (tx/raid-release! s (merge (writer s chat "ash" (str rid "-release") now)
                                                  {:raid-id rid})))]
    (boot! s chat "ash")
    (win "first" t0)
    (win "second" (+ t0 10))
    (win "third" (+ t0 20))
    (is (= [["first" 1] ["second" 2] ["third" 3]] (read-pending (+ t0 24))))
    (let [server (bridge/start! {:store s :port 0 :token "test-ordinal"})]
      (try
        (let [[status body] (fixture/http (:base-url server)
                                           "/v1/raids/active?chatId=ordinal-chat&playerId=ash&agoraMs=1024"
                                           "GET" nil "test-ordinal")]
          (is (= 200 status))
          (is (= [1 2 3] (mapv #(get % "captureOrdinal")
                                (get-in body ["data" "capturasPendentes"]))))
          (is (every? #(nil? (get % "cohort")) (get-in body ["data" "capturasPendentes"]))))
        (finally (bridge/stop! server))))
    (release "first" (+ t0 25))
    (is (= [["second" 2] ["third" 3]] (read-pending (+ t0 26))))
    (release "third" (+ t0 27))
    (win "fourth" (+ t0 30))
    (is (= [["second" 2] ["fourth" 4]] (read-pending (+ t0 34))))
    (release "fourth" (+ t0 35))
    (release "second" (+ t0 36))
    (win "new-cohort" (+ t0 40))
    (is (= [["new-cohort" 1]] (read-pending (+ t0 44))))
    (is (= 5 (ffirst (d/q '[:find (count ?e) :where [?e :raid-capture-ref/key _]] (d/db conn)))))))

(deftest atualizacao-com-capturas-legadas-nao-inventa-numeros
  (let [[s conn] (with-redefs [schema/migration-files
                               (remove #(re-find #"045-raid-capture-reference" %) schema/migration-files)]
                   (fresh!))
        chat "legacy-ordinal" t0 1000
        pending #(mapv (juxt (comp :raid-id :raid) :capture-ordinal)
                       (:capturas-pendentes (reads/active-raid s chat "ash" {:agora-ms %})))
        win (fn [rid now] (open! s chat rid now) (win! s conn chat rid now))
        release (fn [rid now] (tx/raid-release! s (merge (writer s chat "ash" (str rid "-release") now)
                                                  {:raid-id rid})))]
    (boot! s chat "ash")
    (is (false? (raid-ref/installed? (d/db conn))))
    (win "pre-migration" t0)
    (is (= [["pre-migration" nil]] (pending (+ t0 4))))
    (schema/ensure-raid-capture-reference! conn)
    (let [db-t (:t (d/db conn))]
      (schema/ensure-raid-capture-reference! conn)
      (is (= db-t (:t (d/db conn)))))
    (is (= [["pre-migration" nil]] (pending (+ t0 4))))
    (win "during-legacy" (+ t0 10))
    (is (= [["pre-migration" nil] ["during-legacy" nil]] (pending (+ t0 14))))
    (release "pre-migration" (+ t0 15))
    (release "during-legacy" (+ t0 16))
    (win "first-modern" (+ t0 20))
    (is (= [["first-modern" 1]] (pending (+ t0 24))))))

(deftest fechamento-concorrente-com-vitoria-nao-reutiliza-coorte
  (let [[s conn] (fresh!) chat "race-ordinal" t0 1000]
    (boot! s chat "ash")
    (open! s chat "first-race" t0)
    (win! s conn chat "first-race" t0)
    (let [t1 (+ t0 10) rid "second-race" now (+ t1 3)]
      (open! s chat rid t1)
      (tx/join-raid! s (merge (writer s chat "ash" "race-join" (+ t1 1))
                              {:raid-id rid :collection-index 0}))
      (tx/start-raid! s (merge (writer s chat "ash" "race-start" (+ t1 2)) {:raid-id rid}))
      (d/transact conn {:tx-data [[:db/add [:raid/id rid] :raid/hp-chefe 1]]})
      (let [gate (promise)
            attack-request (merge (writer s chat "ash" "race-win" now)
                                  {:raid-id rid :expected-turn-index 0 :move-index 0
                                   :rng {:accuracy 0 :raid-damage-var 15}})
            release-request (merge (writer s chat "ash" "race-release" now)
                                   {:raid-id "first-race"})
            a (future @gate (tx/raid-attack! s attack-request))
            b (future @gate (tx/raid-release! s release-request))]
        (deliver gate true)
        (is (:venceu (deref a 15000 {})))
        (is (:liberou (deref b 15000 {})))
        (is (:duplicate (tx/raid-attack! s attack-request)))
        (is (:duplicate (tx/raid-release! s release-request)))
        (let [pending (:capturas-pendentes (reads/active-raid s chat "ash" {:agora-ms (inc now)}))]
          (is (= [rid] (mapv (comp :raid-id :raid) pending)))
          ;; Exactly one serialized order is legitimate: close-before-win
          ;; starts a new cohort, win-before-close preserves ordinal #2.
          (is (contains? #{1 2} (:capture-ordinal (first pending)))))
        (is (= 2 (ffirst (d/q '[:find (count ?e) :where [?e :raid-capture-ref/key _]] (d/db conn)))))))))
