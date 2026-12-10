(ns pokemon.tests.gym-liga-jornada-a6-test
  "Jornada com o motor de batalha e Datomic descartável.
   Não grava insígnia, território ou título direto no save."
  (:require [clojure.test :refer [deftest is]]
            [odisseu.persistence.datomic :as persistence]
            [pokemon.application.battle :as battle-app]
            [pokemon.application.bridge-tx :as tx]
            [pokemon.application.bridge-reads :as reads]
            [pokemon.application.collection :as collection]
            [pokemon.application.gym :as gym-app]
            [pokemon.application.hunt :as hunt-app]
            [pokemon.application.joy :as joy-app]
            [pokemon.application.league :as league]
            [pokemon.application.ports :as ports]
            [pokemon.application.trainer :as trainer]
            [pokemon.application.writer :as writer]
            [pokemon.domain.errors :as err]
            [pokemon.domain.gym :as gym]
            [pokemon.domain.joy :as joy]
            [pokemon.infrastructure.datomic.store :as store]))

(def ^:private system "odisseu-jornada-liga")
(def ^:private storage-rel ".datomic-local/jornada-liga")
(def ^:private db-name "jornada")

(defn- fresh! []
  (let [client (persistence/client {:system system :storage-dir storage-rel})]
    (persistence/delete-db! client db-name)
    (let [s (store/make-store (persistence/ensure-db! client db-name))]
      (trainer/bootstrap! s)
      s)))

(defn- reopen! []
  (let [client (persistence/client {:system system :storage-dir storage-rel})
        s (store/make-store (persistence/ensure-db! client db-name))]
    (trainer/bootstrap! s)
    s))

(defn- mon [nome tipos atk]
  {:nome nome :species nome :hp 400 :ataque atk :defesa 200 :atq-esp atk
   :def-esp 200 :veloc 200 :tipos tipos :nivel 50
   :golpes [{:nome-exibicao "Investida" :tipo "normal" :poder 80 :classe :fisico
             :slug "tackle"}]})

(defn- npc [nome]
  {:nome nome :species nome :hp 20 :hp-atual 20 :ataque 5 :defesa 5
   :atq-esp 5 :def-esp 5 :veloc 5 :tipos ["normal"] :nivel 5 :status nil
   :golpes [{:nome-exibicao "Arranhão" :tipo "normal" :poder 10 :classe :fisico
             :slug "scratch"}]})

(def ^:private rng
  {:accuracy 0 :crit 99 :damage-var 0 :flee 99 :impede-para 99
   :cura-sono 0 :cura-gelo 0 :cura-confusao 0 :auto-confusao 99
   :status 99 :contagio 99})

(defn- seed! [s chat player tipos atk]
  (trainer/create-trainer! s {:chat-id chat :player-id player})
  (dotimes [_ 3]
    (collection/adicionar-pokemon! s chat player (mon "Defensor" tipos atk) 400 nil)))

(defn- lutar! [s chat player gym-id modo tag agora]
  (gym-app/set-gym-team! s chat player [0 1 2])
  (let [started (gym-app/start-challenge!
                 s chat player
                 {:operation-id (str tag "-ini")
                  :gym-id gym-id
                  :modo modo
                  :nome player
                  :dia "2026-12-01"
                  :agora agora
                  :candidates [(npc "A") (npc "B") (npc "C")]})]
    (when-not (:battle-id started)
      (throw (ex-info "batalha nao iniciou" {:tag tag :started started})))
    (loop [n 0]
      (let [cur (ports/active-battle s chat player)]
        (cond
          (nil? cur) n
          (not (:active? cur)) n
          (>= n 24) (throw (ex-info "batalha nao terminou" {:tag tag :n n :battle cur}))
          :else
          (let [elite? (= modo "elite")
                req {:chat-id chat :player-id player :save-id "a"
                     :fence-generation (long (:fence-generation (ports/get-player s chat player) 0))
                     :operation-id (str tag "-" n)
                     :battle-id (:battle-id cur)
                     :expected-turn-index (:turn-index cur)
                     :action :attack :move-index 0 :rng rng :dia "2026-12-01" :agora (+ agora n 1)}
                result (if elite? (tx/confirm-battle-turn! s req)
                           (battle-app/confirm-turn! s chat player req))
                resolution (:gym-resolve result)]
            (when (and elite? (:venceu resolution))
              (let [expected (mapv :id (take (inc (.indexOf (mapv :id gym/elite-quatro) gym-id)) gym/elite-quatro))]
                (is (= expected (:elite-progresso resolution)))
                (is (= gym-id (get-in result [:battle :gym-id])))
                (is (= (= gym-id "lance") (:elite-completa? resolution)))))
            (recur (inc n))))))))

(deftest jornada-real-ate-a-virada
  (let [s (fresh!)
        chat "chat-jornada"
        agora 1764558000000]
    (seed! s chat "ash" ["rock"] 9000)
    (is (= "pedra" (get-in (reads/league-status s chat "ash" {:agora-ms agora}) [:proximo-ginasio :id])))
    (doseq [[i gid] (map-indexed vector (map :id gym/ginasios))]
      (lutar! s chat "ash" gid "insignia" (str "ins-" gid) (+ agora i)))
    (is (= 8 (count (:ginasios (ports/get-save s chat "ash" "a")))))
    (let [perfil (reads/trainer s chat "ash" {:agora-ms agora})
          album (reads/league-status s chat "ash" {:agora-ms agora})]
      (is (= 8 (:badges album)))
      (is (= 8 (count (:insignias album))))
      (is (nil? (:proximo-ginasio album)))
      (is (seq (:conquistas perfil)))
      (is (not (contains? perfil :insignias)))
      (is (not (contains? perfil :ginasios-nomes)))
      (is (not (contains? perfil :gym-defense-count))))
    (is (some #(= "pedra-rei" (:item-id %)) (ports/list-inventory s chat "ash" "a")))
    (let [antes (count (ports/list-collection s chat "ash" "a"))]
      (lutar! s chat "ash" "pedra" "territorio" "terra" (+ agora 100))
      (is (= antes (count (ports/list-collection s chat "ash" "a"))))
      (is (= "ash" (:pid (gym-app/get-occupation s chat "pedra")))))
    (let [occ (gym-app/get-occupation s chat "pedra")
          caçou (hunt-app/start-hunt!
                 s chat "ash"
                 {:operation-id "jornada-caca"
                  :area-id "floresta"
                  :tipos-encontro ["normal"]
                  :surto? false
                  :poder-alvo 100
                  :candidates [(npc "Rato")]
                  :agora-ms (+ agora 200)})]
      (is (true? (:active? (:battle caçou))))
      (is (= (:desde occ) (:desde (gym-app/get-occupation s chat "pedra"))))
      (tx/leave-battle!
       s {:chat-id chat :player-id "ash" :save-id "a"
          :fence-generation (long (:fence-generation (ports/get-player s chat "ash") 0))
          :operation-id "jornada-caca-sai"
          :battle-id (:battle-id (:battle caçou))
          :agora-ms (+ agora 201)}))
    (collection/atualizar-hp-status! s chat "ash" 0 20 nil)
    (let [occ (gym-app/get-occupation s chat "pedra")
          id (:id-pokemon (first (ports/list-collection s chat "ash" "a")))]
      (with-redefs [joy/tempo-tratamento-atual-ms (constantly 0)]
        (joy-app/send! s chat "ash" {:operation-id "jornada-joy" :idx 0 :agora (+ agora 300)})
        (joy-app/collect! s chat "ash" {:operation-id "jornada-joy-fim" :agora (+ agora 300)}))
      (is (= (:desde occ) (:desde (gym-app/get-occupation s chat "pedra"))))
      (is (= (:protecao-ate occ) (:protecao-ate (gym-app/get-occupation s chat "pedra"))))
      (is (some #(= id (:id-pokemon %)) (ports/list-collection s chat "ash" "a"))))
    (seed! s chat "misty" ["rock"] 10)
    (is (= :gym_protected
           (try
             (gym-app/start-challenge!
              s chat "misty"
              {:operation-id "misty-cedo" :gym-id "pedra" :modo "territorio"
               :nome "Misty" :dia "2026-12-01" :agora (+ agora 400)
               :candidates [(npc "A") (npc "B") (npc "C")]})
             :ok
             (catch Exception ex (err/error-code ex)))))
    (lutar! s chat "misty" "pedra" "territorio" "misty-perde"
            (+ agora (* 31 60 1000)))
    (is (= "ash" (:pid (gym-app/get-occupation s chat "pedra"))))
    (seed! s chat "brock" ["rock"] 20000)
    (lutar! s chat "brock" "pedra" "territorio" "brock-toma"
            (+ agora (* 62 60 1000)))
    (is (= "brock" (:pid (gym-app/get-occupation s chat "pedra"))))
    (is (= 3 (count (ports/list-collection s chat "ash" "a"))))
    (league/abandon!
     s (writer/freeze-writer s chat "brock")
     {:operation-id "brock-sai" :gym-id "pedra" :nome "Brock"
      :agora (+ agora (* 63 60 1000))})
    (is (nil? (gym-app/get-occupation s chat "pedra")))
    (is (= 3 (count (ports/list-collection s chat "brock" "a"))))
    (doseq [gid (map :id gym/elite-quatro)]
      (lutar! s chat "ash" gid "elite" (str "elite-" gid) (+ agora (* 70 60 1000))))
    (is (gym/elite-completa? (:elite-progress (ports/get-save s chat "ash" "a"))))
    (lutar! s chat "ash" "campeao" "campeao" "ash-titulo" (+ agora (* 71 60 1000)))
    (is (= (str chat "|ash") (:player-key (league/champion s chat))))
    (seed! s chat "surge" ["electric"] 80)
    (doseq [[i gid] (map-indexed vector (map :id gym/ginasios))]
      (lutar! s chat "surge" gid "insignia" (str "surge-" gid) (+ agora (* 80 60 1000) i)))
    (doseq [gid (map :id gym/elite-quatro)]
      (lutar! s chat "surge" gid "elite" (str "surge-e-" gid) (+ agora (* 90 60 1000))))
    (lutar! s chat "surge" "campeao" "campeao" "surge-tenta" (+ agora (* 120 60 1000)))
    (is (= (str chat "|ash") (:player-key (league/champion s chat))))
    (dotimes [i 3]
      (collection/atualizar-hp-status! s chat "brock" i 400 nil))
    (doseq [[i gid] (map-indexed vector (map :id gym/ginasios))]
      (lutar! s chat "brock" gid "insignia" (str "brock-" gid) (+ agora (* 130 60 1000) i)))
    (doseq [gid (map :id gym/elite-quatro)]
      (lutar! s chat "brock" gid "elite" (str "brock-e-" gid) (+ agora (* 140 60 1000))))
    (lutar! s chat "brock" "campeao" "campeao" "brock-toma-titulo"
            (+ agora (* 180 60 1000)))
    (is (= (str chat "|brock") (:player-key (league/champion s chat))))
    (is (= 3 (count (ports/list-collection s chat "ash" "a"))))
    (let [fim (:fim-ms (gym/semana-campo-grande agora))
          t1 (league/tick! s fim)
          t2 (league/tick! s (+ fim 1000))
          s2 (reopen!)]
      (is (= 1 (count (:processed t1))))
      (is (= [] (:processed t2)))
      (is (= 8 (count (:ginasios (ports/get-save s2 chat "ash" "a")))))
      (is (= 3 (count (ports/list-collection s2 chat "ash" "a"))))
      (is (nil? (gym-app/get-occupation s2 chat "pedra"))))))
