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
      (is (= (+ antes 3) (count (ports/list-collection s chat player "a"))))
      (is (zero? (:moedas r))))))

(deftest temporada-nao-paga-com-flag-desligada
  (is (false? (:flag-default (gym/simulacao-economia-v2))))
  (is (false? (gym/permanence-rewards-enabled?))))
