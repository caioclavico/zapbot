(ns pokemon.tests.attack-slot-a6-test
  "O número do menu é o golpe executado. Slot vazio ou indisponível não vira o golpe 1."
  (:require [clojure.test :refer [deftest is]]
            [pokemon.domain.battle :as battle]
            [pokemon.domain.errors :as err]
            [pokemon.domain.raid :as raid]))

(def ^:private rng
  {:flee 99 :wild-move 0 :accuracy 0 :status-accuracy 0 :status-golpe 0
   :crit 99 :damage-var 0 :contagio 99 :impede-para 99 :cura-sono 99
   :cura-gelo 99 :cura-confusao 99 :auto-confusao 99 :protecao 0 :flinch 0
   :chance-alt 0 :multi-hit 0 :residual-turns 0 :dodge 99 :raid-damage-var 0})

(defn- golpe
  [slug nome tipo poder classe]
  {:slug slug :nome-exibicao nome :tipo tipo :poder poder :classe classe
   :precisao 100})

(def ^:private golpes-jogador
  [(golpe "tackle" "Investida" "normal" 40 :fisico)
   (golpe "water-gun" "Jato de Água" "water" 40 :especial)
   (golpe "growl" "Rosnar" "normal" 0 :status)
   (golpe "ember" "Brasa" "fire" 40 :especial)])

(defn- mon
  [nome golpes & {:keys [ataque atq-esp hp] :or {ataque 220 atq-esp 20 hp 180}}]
  {:nome nome :hp hp :ataque ataque :defesa 40 :atq-esp atq-esp :def-esp 40
   :veloc 40 :tipos ["normal"] :nivel 20 :raridade "comum" :hp-atual hp
   :golpes golpes})

(defn- reserva
  [nome idx]
  (assoc (mon nome [(golpe "tackle" "Investida" "normal" 40 :fisico)]
              :ataque 10 :hp 80)
         :collection-index idx))

(defn- ginasio []
  (battle/create-gym-battle
   {:battle-id "slot-gym" :chat-id "c" :player-id "p" :save-id "s"
    :fence-generation 1 :gym-id "fogo" :gym-nome "Fogo" :lider-nome "Blaine"
    :team-x [(assoc (mon "Charmeleon" golpes-jogador) :collection-index 0)
             (reserva "Reserva A" 1)
             (reserva "Reserva B" 2)]
    :team-o [(mon "Onix" [(golpe "ember" "Brasa" "fire" 40 :especial)]
                  :ataque 10 :hp 200)
             (mon "R1" [(golpe "ember" "Brasa" "fire" 40 :especial)] :ataque 10 :hp 80)
             (mon "R2" [(golpe "ember" "Brasa" "fire" 40 :especial)] :ataque 10 :hp 80)]}))

(defn- selvagem []
  (battle/create-wild-battle
   {:battle-id "slot-wild" :chat-id "c" :player-id "p" :save-id "s"
    :fence-generation 1 :collection-index 0
    :pokemon-x (mon "Charmeleon" golpes-jogador)
    :pokemon-o (mon "Rattata" [(golpe "ember" "Brasa" "fire" 40 :especial)]
                     :ataque 10 :hp 200)}))

(defn- duelo []
  (let [desafio (battle/create-pvp-challenge
                 {:battle-id "slot-pvp" :chat-id "c" :player-id "a"
                  :player-name "A" :save-id "sa" :fence-generation 1
                  :pokemon-x (mon "Charmeleon" golpes-jogador)
                  :collection-index 0 :agora 0})]
    (battle/accept-pvp-challenge
     desafio
     {:player-id "b" :player-name "B" :save-id "sb" :fence-generation 1
      :pokemon-o (mon "Onix" [(golpe "ember" "Brasa" "fire" 40 :especial)]
                      :ataque 40 :hp 200)
      :collection-index 0 :agora 0 :first-turn-tie :x})))

(defn- raid-de [golpes]
  {:fase "combate" :expira 100000 :vez "p" :ordem ["p"]
   :hp-chefe 640 :hp-max 640 :turn-index 0
   :defesa 80.0 :def-esp 40.0
   :chefe {:tipos ["normal"] :nome "Onix"}
   :participantes {"p" {:pokemon (mon "Charmeleon" golpes :ataque 200 :atq-esp 40 :hp 180)
                        :hp 180
                        :party []
                        :active-party-idx 0 :dano 0
                        :save-id "s" :fence-generation 1 :nome "A"}}})

(defn- recusa
  [f]
  (try (f) nil (catch clojure.lang.ExceptionInfo e e)))

(defn- golpe-3-rosnar [antes depois]
  (let [la (:last-action depois)]
    (is (= "growl" (:golpe-slug la)))
    (is (= 2 (:move-index la)))
    (is (re-find #"Rosnar" (:mensagem la)))
    (is (not (re-find #"Investida" (:mensagem la))))
    (is (zero? (:dano la)))
    (is (= (get-in antes [:hp :o]) (get-in depois [:hp :o])))
    (is (= -1 (get-in depois [:estagios :o :ataque])))))

(deftest ginasio-escolhe-3-executa-rosnar-e-nao-investida
  (let [antes (ginasio)
        slot-1 (battle/apply-player-turn antes {:action :attack :move-index 0} rng)
        slot-3 (battle/apply-player-turn antes {:action :attack :move-index 2} rng)]
    (is (= "tackle" (:golpe-slug (:last-action slot-1))))
    (is (re-find #"Investida" (:mensagem (:last-action slot-1))))
    (is (< (get-in slot-1 [:hp :o]) (get-in antes [:hp :o])))
    (golpe-3-rosnar antes slot-3)))

(deftest elite-e-campeao-usam-o-mesmo-indice
  (doseq [modo ["elite" "campeao"]]
    (let [antes (battle/create-gym-battle
                 {:battle-id (str "slot-" modo) :chat-id "c" :player-id "p"
                  :save-id "s" :fence-generation 1 :gym-id modo
                  :gym-nome modo :lider-nome "Lorelei" :modo modo
                  :team-x [(assoc (mon "Charmeleon" golpes-jogador) :collection-index 0)
                           (reserva "Reserva A" 1)
                           (reserva "Reserva B" 2)]
                  :team-o [(mon "Onix" [(golpe "ember" "Brasa" "fire" 40 :especial)]
                               :ataque 10 :hp 200)
                           (mon "R1" [(golpe "ember" "Brasa" "fire" 40 :especial)] :ataque 10 :hp 80)
                           (mon "R2" [(golpe "ember" "Brasa" "fire" 40 :especial)] :ataque 10 :hp 80)]})
          slot-3 (battle/apply-player-turn antes {:action :attack :move-index 2} rng)
          recusa-ex (recusa #(battle/apply-player-turn antes {:action :attack :move-index nil} rng))]
      (golpe-3-rosnar antes slot-3)
      (is (re-find (re-pattern (str modo " atk")) (:texto (ex-data recusa-ex))))
      (is (not (re-find #"gym atk" (:texto (ex-data recusa-ex))))))))

(deftest caca-e-pvp-usam-o-mesmo-indice
  (let [cac (selvagem)
        pvp (duelo)]
    (golpe-3-rosnar cac (battle/apply-player-turn cac {:action :attack :move-index 2} rng))
    (golpe-3-rosnar pvp (battle/apply-pvp-turn pvp :x {:action :attack :move-index 2} rng))))

(deftest slot-vazio-invalido-ou-indisponivel-preserva-a-vez
  (let [base (ginasio)
        vazio (assoc-in base [:pokemons :x :golpes] (assoc golpes-jogador 2 nil))
        desabilitado (assoc-in base [:volatil :x :desabilitado] {:slug "growl" :restante 3})
        sem-numero (recusa #(battle/apply-player-turn base {:action :attack} rng))
        vazio-ex (recusa #(battle/apply-player-turn vazio {:action :attack :move-index 2} rng))
        off-ex (recusa #(battle/apply-player-turn base {:action :attack :move-index 7} rng))
        des-ex (recusa #(battle/apply-player-turn desabilitado {:action :attack :move-index 2} rng))]
    (is (= :invalid_move_index (err/error-code sem-numero)))
    (is (= :missing (:reason (ex-data sem-numero))))
    (is (= :empty (:reason (ex-data vazio-ex))))
    (is (= :invalid (:reason (ex-data off-ex))))
    (is (= :move_unavailable (err/error-code des-ex)))
    (is (= :disabled (:reason (ex-data des-ex))))
    (doseq [ex [sem-numero vazio-ex off-ex des-ex]]
      (is (re-find #"preservada" (:texto (ex-data ex))))
      (is (re-find #"gym atk" (:texto (ex-data ex)))))
    (is (= 0 (:turn-index base)))
    (is (= 0 (:turn-index vazio)))
    (is (= 0 (:turn-index desabilitado)))
    (is (= (get-in base [:hp :o]) (get-in vazio [:hp :o])))
    (is (not (re-find #"Investida" (or (:texto (ex-data des-ex)) ""))))))

(deftest raid-slot-3-nao-cai-no-golpe-1
  (let [ofensivos [(golpe "tackle" "Investida" "normal" 80 :fisico)
                   (golpe "water-gun" "Jato de Água" "water" 40 :especial)
                   (golpe "ember" "Brasa" "fire" 40 :especial)
                   (golpe "flamethrower" "Lança-Chamas" "fire" 90 :especial)]
        r (raid-de ofensivos)
        um (raid/atacar r "p" 0 1 rng)
        tres (raid/atacar r "p" 2 1 rng)
        status (raid-de (assoc ofensivos 2 (golpe "growl" "Rosnar" "normal" 0 :status)))
        recusado (recusa #(raid/atacar status "p" 2 1 rng))
        sem-numero (recusa #(raid/atacar r "p" nil 1 rng))]
    (is (= "tackle" (:slug (:golpe um))))
    (is (= "Investida" (:nome-exibicao (:golpe um))))
    (is (= "ember" (:slug (:golpe tres))))
    (is (= "Brasa" (:nome-exibicao (:golpe tres))))
    (is (not= (:dano um) (:dano tres)))
    (is (= :invalid_raid_move (err/error-code recusado)))
    (is (= :unavailable (:reason (ex-data recusado))))
    (is (= 0 (:turn-index status)))
    (is (= 640 (:hp-chefe status)))
    (is (= :missing (:reason (ex-data sem-numero))))
    (is (re-find #"raid atacar 2" (:texto (ex-data recusado))))
    (is (re-find #"raid atacar 4" (:texto (ex-data recusado))))
    (is (not (re-find #"raid atacar 3" (:texto (ex-data recusado)))))))

(deftest ginasio-atualiza-bloqueio-quando-efeito-expira
  (let [base (assoc-in (ginasio) [:volatil :x :desabilitado] {:slug "growl" :restante 1})
        golpes #(battle/apresentar-golpes-ginasio % :x (get-in % [:pokemons :x :golpes]))
        erro (recusa #(battle/apply-player-turn base {:action :attack :move-index 2} rng))
        avancou (battle/apply-player-turn base {:action :attack :move-index 1} rng)
        usou (battle/apply-player-turn avancou {:action :attack :move-index 2} rng)]
    (is (= :disabled (get-in (golpes base) [2 :motivo-indisponivel])))
    (is (= :move_unavailable (err/error-code erro)))
    (is (not-any? :indisponivel (golpes avancou)))
    (is (= "growl" (get-in usou [:last-action :golpe-slug])))))

(deftest ginasio-nocaute-troca-menu-e-limpa-bloqueio-do-titular
  (let [base (-> (ginasio)
                 (assoc-in [:hp :x] 1)
                 (assoc-in [:volatil :x :desabilitado] {:slug "tackle" :restante 4})
                 (assoc-in [:reservas :x 0 :pokemon :golpes]
                           [(golpe "tackle" "Investida" "normal" 40 :fisico)
                            (golpe "ember" "Brasa" "fire" 40 :especial)]))
        trocou (battle/apply-player-turn base {:action :attack :move-index 2} rng)
        golpes (battle/apresentar-golpes-ginasio trocou :x (get-in trocou [:pokemons :x :golpes]))
        proximo (battle/apply-player-turn trocou {:action :attack :move-index 1} rng)]
    (is (= "Reserva A" (get-in trocou [:pokemons :x :nome])))
    (is (= :x (get-in trocou [:last-switch :side])))
    (is (= ["tackle" "ember"] (mapv :slug golpes)))
    (is (not-any? :indisponivel golpes))
    (is (= "ember" (get-in proximo [:last-action :golpe-slug])))
    (is (nil? (:last-switch proximo)))))
