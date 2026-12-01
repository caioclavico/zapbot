(ns pokemon.tests.gym-liga-flow-a6-test
  "Abandono territorial, temporada e simulação da economia v2."
  (:require [clojure.test :refer [deftest is]]
            [odisseu.persistence.datomic :as persistence]
            [pokemon.application.collection :as collection]
            [pokemon.application.gym :as gym-app]
            [pokemon.application.league :as league]
            [pokemon.application.ports :as ports]
            [pokemon.application.trainer :as trainer]
            [pokemon.application.writer :as writer]
            [pokemon.domain.gym :as gym]
            [pokemon.infrastructure.datomic.gym-store :as gym-store]
            [pokemon.infrastructure.datomic.store :as store]))

(def ^:private system "odisseu-liga-flow")
(def ^:private storage-rel ".datomic-local/liga-flow")

(defn- fresh-store! []
  (let [client (persistence/client {:system system :storage-dir storage-rel})]
    (persistence/delete-db! client "liga-flow")
    (store/make-store (persistence/ensure-db! client "liga-flow"))))

(defn- mon [nome tipos]
  {:nome nome :hp 80 :ataque 50 :defesa 50 :atq-esp 50 :def-esp 50 :veloc 50
   :tipos tipos :nivel 40
   :golpes [{:nome-exibicao "Investida" :tipo "normal" :poder 40 :classe :fisico}]})

(deftest abandono-devolve-territorio-sem-apagar-insignia
  (let [s (fresh-store!)
        chat "chat-liga"
        player "ash"]
    (trainer/bootstrap! s)
    (trainer/create-trainer! s {:chat-id chat :player-id player})
    (doseq [n ["A" "B" "C"]]
      (collection/adicionar-pokemon! s chat player (mon n ["rock"]) 80 nil))
    (gym-app/set-gym-team! s chat player [0 1 2])
    (gym-app/resolve-challenge!
     s chat player
     {:operation-id "liga-ocupa"
      :gym-id "pedra"
      :venceu? true
      :dia "2026-12-01"
      :indices [0 1 2]
      :participacao {0 1 1 0 2 1}
      :pedra-roll 99
      :nome "Ash"
      :modo "territorio"})
    (let [antes (count (ports/list-collection s chat player "a"))
          r (league/abandon!
             s (writer/freeze-writer s chat player)
             {:operation-id "liga-abandona" :gym-id "pedra" :nome "Ash"})
          save (ports/get-save s chat player "a")
          ocup (gym-app/get-occupation s chat "pedra")]
      (is (false? (:duplicate r)))
      (is (nil? ocup))
      (is (nil? (get (:ginasios save) "pedra")))
      (is (= antes (count (ports/list-collection s chat player "a"))))
      (is (zero? (:moedas r))))))

(deftest temporada-nao-paga-com-flag-desligada
  (is (false? (:flag-default (gym/simulacao-economia-v2))))
  (is (false? (gym/permanence-rewards-enabled?))))

(deftest snapshot-nao-tira-o-pokemon-da-colecao
  (let [s (fresh-store!)
        chat "chat-snap"
        player "ash"]
    (trainer/bootstrap! s)
    (trainer/create-trainer! s {:chat-id chat :player-id player})
    (doseq [n ["A" "B" "C"]]
      (collection/adicionar-pokemon! s chat player (mon n ["rock"]) 80 nil))
    (gym-app/set-gym-team! s chat player [0 1 2])
    (let [antes (ports/list-collection s chat player "a")
          ids (mapv :id-pokemon antes)
          hp (mapv :hp-atual antes)]
      (gym-app/resolve-challenge!
       s chat player
       {:operation-id "snap-ocupa" :gym-id "pedra" :venceu? true
        :dia "2026-12-01" :indices [0 1 2] :participacao {0 1}
        :pedra-roll 99 :nome "Ash" :modo "territorio"})
      (let [depois (ports/list-collection s chat player "a")
            ocup (gym-app/get-occupation s chat "pedra")
            r1 (league/reconcile! s chat)
            r2 (league/reconcile! s chat)]
        (is (= ids (mapv :id-pokemon depois)))
        (is (= hp (mapv :hp-atual depois)))
        (is (= "snapshot" (:custodia ocup)))
        (is (= [] (:bloqueios r1)))
        (is (= 0 (:marcados r2)))))))

(deftest plano-bloqueia-snapshot-sem-hp
  (is (= :blocked
         (:status (gym-store/plano-reconciliacao
                   {:time [{:id-pokemon "sumiu" :nome "Geodude"}]}
                   #{}))))
  (is (= :ok
         (:status (gym-store/plano-reconciliacao
                   {:custodia "snapshot" :time [{:id-pokemon "a"}]}
                   #{"a"})))))

(deftest conquista-credita-vinte-so-com-a-flag
  (let [s (fresh-store!)
        chat "chat-eco"
        player "ash"]
    (trainer/bootstrap! s)
    (trainer/create-trainer! s {:chat-id chat :player-id player})
    (doseq [n ["A" "B" "C"]]
      (collection/adicionar-pokemon! s chat player (mon n ["rock"]) 80 nil))
    (gym-app/set-gym-team! s chat player [0 1 2])
    (with-redefs [gym/permanence-rewards-enabled? (constantly true)]
      (gym-app/resolve-challenge!
       s chat player
       {:operation-id "eco-1" :gym-id "pedra" :venceu? true
        :dia "2026-12-01" :indices [0 1 2] :participacao {0 1}
        :pedra-roll 99 :nome "Ash" :modo "territorio"})
      (gym-app/resolve-challenge!
       s chat player
       {:operation-id "eco-1" :gym-id "pedra" :venceu? true
        :dia "2026-12-01" :indices [0 1 2] :participacao {0 1}
        :pedra-roll 99 :nome "Ash" :modo "territorio"}))
    (is (= 20 (:coins (ports/get-save s chat player "a"))))))

(deftest virada-de-temporada-nao-duplica-pokemon
  (let [s (fresh-store!)
        chat "chat-semana"
        player "ash"
        agora 1764558000000]
    (trainer/bootstrap! s)
    (trainer/create-trainer! s {:chat-id chat :player-id player})
    (doseq [n ["A" "B" "C"]]
      (collection/adicionar-pokemon! s chat player (mon n ["rock"]) 80 nil))
    (gym-app/set-gym-team! s chat player [0 1 2])
    (gym-app/resolve-challenge!
     s chat player
     {:operation-id "sem-1" :gym-id "pedra" :venceu? true
      :dia "2026-12-01" :indices [0 1 2] :participacao {0 1}
      :pedra-roll 99 :nome "Ash" :modo "territorio" :agora agora})
    (let [fim (:fim-ms (gym/semana-campo-grande agora))
          antes (count (ports/list-collection s chat player "a"))
          t1 (league/tick! s fim)
          t2 (league/tick! s (+ fim 1000))]
      (is (= 1 (count (:processed t1))))
      (is (= [] (:processed t2)))
      (is (= antes (count (ports/list-collection s chat player "a"))))
      (is (nil? (gym-app/get-occupation s chat "pedra")))
      (is (nil? (:player-key (league/champion s chat)))))))
