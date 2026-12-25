(ns pokemon.tests.evolution-moves-a54-test
  "A5.4 — regressões persistentes de evolução e ciclo de golpes."
  (:require [clojure.test :refer [deftest is testing]]
            [datomic.client.api :as d]
            [odisseu.persistence.datomic :as persistence]
            [pokemon.application.collection :as collection]
            [pokemon.application.evolution :as evolution]
            [pokemon.application.moves :as moves]
            [pokemon.application.ports :as ports]
            [pokemon.application.reward :as reward]
            [pokemon.application.shop :as shop]
            [pokemon.application.trainer :as trainer]
            [pokemon.domain.errors :as errors]
            [pokemon.domain.moves :as domain-moves]
            [pokemon.domain.mt-learnset :as mt]
            [pokemon.domain.evolution :as domain-evolution]
            [pokemon.domain.species-base :as species-base]
            [pokemon.domain.species-hp :as species-hp]
            [pokemon.domain.trade-evolution :as trade-evolution]
            [pokemon.infrastructure.datomic.store :as store]
            [pokemon.infrastructure.datomic.trade-store :as trades])
  (:import [java.util UUID]))

(def ^:private system "odisseu-a54-evolution-moves")
(def ^:private storage (str ".datomic-local/a54-evolution-moves-" (UUID/randomUUID)))

(defn- fresh-store! [db]
  (let [client (persistence/client {:system system :storage-dir storage})]
    (persistence/delete-db! client db)
    (let [s (store/make-store (persistence/ensure-db! client db))]
      (trainer/bootstrap! s)
      s)))

(defn- reopen-store [db]
  (let [client (persistence/client {:system system :storage-dir storage})
        s (store/make-store (persistence/ensure-db! client db))]
    (trainer/bootstrap! s)
    s))

(defn- boot! [s chat player]
  (trainer/create-trainer! s {:chat-id chat :player-id player})
  (reward/admin-seed-reward!
   s {:operation-id (str "seed-" chat "-" player)
      :chat-id chat :player-id player :save-id "a"
      :item {:item-id "pedra-trovao" :qty 1}}))

(defn- fence [s chat player]
  (long (:fence-generation (ports/get-player s chat player) 0)))

(def ^:private base-pokemon
  {:nome "Eevee" :hp 55 :hp-atual 40 :ataque 55 :defesa 50
   :atq-esp 45 :def-esp 65 :veloc 55 :tipos ["normal"] :nivel 20
   :golpes [{:slug "tackle" :nome-exibicao "Investida" :tipo "normal"
             :poder 40 :classe :fisico}]})

(deftest evolucao-por-nivel-e-amizade-e-deterministica
  (let [reg (assoc base-pokemon :amizade 80)
        dados {:nivel-min 20 :amizade-min 70}]
    (is (true? (domain-evolution/elegivel-nivel? reg dados)))
    (is (false? (domain-evolution/elegivel-nivel?
                 (assoc reg :amizade 10) dados)))
    (is (false? (domain-evolution/elegivel-nivel?
                 (assoc reg :nivel 19) dados)))))

(deftest parceiro-especifico-nao-evolui-com-parceiro-incorreto
  (let [karrablast {:species "karrablast" :nome "Karrablast" :nivel 20}
        shelmet {:species "shelmet" :nome "Shelmet"}
        eevee {:species "eevee" :nome "Eevee"}
        kadabra {:species "kadabra" :nome "Kadabra"}]
    (is (= "alakazam" (:target (trade-evolution/prepare kadabra eevee))))
    (is (= "escavalier" (:target (trade-evolution/prepare karrablast shelmet))))
    (is (nil? (trade-evolution/prepare karrablast eevee)))))

(deftest evolucao-com-item-e-retry-apos-reabertura
  (let [db "a54-evolution" chat "a54-chat" player "ash"]
    (let [s (fresh-store! db)]
      (boot! s chat player)
      (collection/adicionar-pokemon! s chat player base-pokemon 20 nil)
      (let [req {:operation-id "a54-evolve"
                 :chat-id chat :player-id player :save-id "a"
                 :fence-generation (fence s chat player) :idx 0
                 :item-id "pedra-trovao"
                 :dados {:nome-novo "Jolteon" :imagem "jolteon.png"
                         :tipos ["electric"] :habilidade "volt-absorb"
                         :hp 65 :ataque 65 :defesa 60 :atq-esp 110
                         :def-esp 95 :veloc 130}}
            first-result (evolution/evolve! s chat player req)
            retry (evolution/evolve! s chat player req)]
        (is (false? (:duplicate first-result)))
        (is (true? (:duplicate retry)))))
    (let [s (reopen-store db)
          poke (first (ports/list-collection s chat player "a"))
          ;; adicionar-pokemon! grava hp-atual=20; evo pedra → species-hp-v1 proporcional.
          hp-novo (species-hp/hp-max (species-base/base-hp "jolteon") 20)
          esperado (:hp-atual (species-hp/converter-proporcional 20 55 hp-novo))]
      (is (= "Jolteon" (:nome poke)))
      (is (= species-hp/formula-version (:hp-formula-version poke)))
      (is (= hp-novo (:hp poke)))
      (is (= esperado (:hp-atual poke))))))

(deftest ciclo-de-golpes-preserva-historico-e-idempotencia
  (let [s (fresh-store! "a54-moves") chat "a54-moves-chat" player "misty"]
    (boot! s chat player)
    (collection/adicionar-pokemon!
     s chat player
     (assoc base-pokemon
            :golpes [{:slug "tackle" :nome-exibicao "Investida" :tipo "normal"
                      :poder 40 :classe :fisico}
                     {:slug "quick-attack" :nome-exibicao "Ataque Rápido"
                      :tipo "normal" :poder 40 :classe :fisico}
                     {:slug "growl" :nome-exibicao "Rugido" :tipo "normal"
                      :poder 0 :classe :status}
                     {:slug "tail-whip" :nome-exibicao "Chicote de Cauda"
                      :tipo "normal" :poder 0 :classe :status}])
     20 nil)
    (let [offer (moves/offer-move!
                 s chat player {:operation-id "a54-offer" :idx 0
                                :golpe {:slug "swift" :nome-exibicao "Swift"
                                        :tipo "normal" :poder 60 :classe :especial}})
          learn-req {:operation-id "a54-learn" :idx 0 :slot 3 :oferta? true
                     :golpe {:slug "swift" :nome-exibicao "Swift"
                             :tipo "normal" :poder 60 :classe :especial}}
          learned (moves/learn-move! s chat player learn-req)
          retry (moves/learn-move! s chat player learn-req)]
      (is (= :pendente (:resultado offer)))
      (is (false? (:duplicate learned)))
      (is (true? (:duplicate retry))))))

(deftest move-invalido-nao-consome-estado
  (let [s (fresh-store! "a54-invalid") chat "a54-invalid-chat" player "brock"]
    (boot! s chat player)
    (collection/adicionar-pokemon! s chat player base-pokemon 20 nil)
    (let [code (try
                 (moves/forget-move!
                  s chat player {:operation-id "a54-forget"
                                 :idx 0 :slot 0})
                 :ok
                 (catch Exception ex (errors/error-code ex)))]
      (is (= :cannot_forget_last_move code))
      (is (= ["tackle"]
             (mapv #(get % "slug") (:golpes (first (ports/list-collection s chat player "a")))))))))

(deftest troca-aplica-evolucao-na-mesma-transacao
  (let [db "a54-trade-evolution" chat "a54-trade-chat"
        s (fresh-store! db)]
    (doseq [p ["ash" "misty"]]
      (trainer/create-trainer! s {:chat-id chat :player-id p}))
    (let [conn (:conn s)
          save-a (d/pull (d/db conn) '[*] [:save/key (str chat "|ash|a")])
          save-b (d/pull (d/db conn) '[*] [:save/key (str chat "|misty|a")])
          fa (fence s chat "ash") fb (fence s chat "misty")]
      (d/transact conn {:tx-data [{:pokemon/id-pokemon "a54-onix"
                                   :pokemon/key "a54-onix" :pokemon/save (:db/id save-a)
                                   :pokemon/species "onix" :pokemon/nickname "Onix"
                                   :pokemon/shiny false :pokemon/level 20 :pokemon/hp 35
                                   :pokemon/hp-atual 35 :pokemon/ataque 45 :pokemon/defesa 160
                                   :pokemon/atq-esp 30 :pokemon/def-esp 45 :pokemon/veloc 70
                                   :pokemon/tipos ["rock" "ground"] :pokemon/item "revestimento-metalico"
                                   :pokemon/golpes-edn "[]" :pokemon/collection-index 0}
                                  {:pokemon/id-pokemon "a54-shelmet"
                                   :pokemon/key "a54-shelmet" :pokemon/save (:db/id save-b)
                                   :pokemon/species "shelmet" :pokemon/nickname "Shelmet"
                                   :pokemon/shiny false :pokemon/level 20 :pokemon/hp 50
                                   :pokemon/hp-atual 50 :pokemon/ataque 40 :pokemon/defesa 85
                                   :pokemon/atq-esp 40 :pokemon/def-esp 65 :pokemon/veloc 25
                                   :pokemon/tipos ["bug"] :pokemon/golpes-edn "[]" :pokemon/collection-index 0}]})
      (trades/create! conn {:operation-id "a54-trade-create" :chat-id chat
                            :player-a "ash" :player-b "misty" :save-a "a" :save-b "a"
                            :fence-a fa :fence-b fb :pokemon-a "a54-onix"
                            :pokemon-b "a54-shelmet" :now 1000})
      (trades/accept! conn {:operation-id "a54-trade-accept" :trade-id "a54-trade-create"
                            :chat-id chat :player-id "misty" :save-id "a"
                            :fence-generation fb :now 1001})
      (let [result (trades/complete! conn {:operation-id "a54-trade-complete"
                                           :trade-id "a54-trade-create" :chat-id chat
                                           :player-id "ash" :save-id "a"
                                           :fence-generation fa :pokemon-a "a54-onix"
                                           :pokemon-b "a54-shelmet" :now 1002})
            onix (d/pull (d/db conn) '[*] [:pokemon/id-pokemon "a54-onix"])
            retry (trades/complete! conn {:operation-id "a54-trade-complete"
                                          :trade-id "a54-trade-create" :chat-id chat
                                          :player-id "ash" :save-id "a"
                                          :fence-generation fa :pokemon-a "a54-onix"
                                          :pokemon-b "a54-shelmet" :now 1002})]
        (is (= :completed (:state result)))
        (is (= ["steelix"] (:evolutions result)))
        (is (= "steelix" (:pokemon/species onix)))
        (is (nil? (:pokemon/item onix)))
        (is (true? (:duplicate retry)))
        ;; As duas evoluções específicas por parceiro são preparadas e
        ;; persistidas na mesma transação da segunda troca.
        (d/transact conn {:tx-data [{:pokemon/id-pokemon "a54-karrablast"
                                     :pokemon/key "a54-karrablast" :pokemon/save (:db/id save-a)
                                     :pokemon/species "karrablast" :pokemon/nickname "Karrablast"
                                     :pokemon/shiny false :pokemon/level 20 :pokemon/hp 50
                                     :pokemon/hp-atual 50 :pokemon/ataque 75 :pokemon/defesa 45
                                     :pokemon/atq-esp 40 :pokemon/def-esp 45 :pokemon/veloc 60
                                     :pokemon/tipos ["bug"] :pokemon/golpes-edn "[]" :pokemon/collection-index 0}
                                    {:pokemon/id-pokemon "a54-shelmet-2"
                                     :pokemon/key "a54-shelmet-2" :pokemon/save (:db/id save-b)
                                     :pokemon/species "shelmet" :pokemon/nickname "Shelmet"
                                     :pokemon/shiny false :pokemon/level 20 :pokemon/hp 50
                                     :pokemon/hp-atual 50 :pokemon/ataque 40 :pokemon/defesa 85
                                     :pokemon/atq-esp 40 :pokemon/def-esp 65 :pokemon/veloc 25
                                     :pokemon/tipos ["bug"] :pokemon/golpes-edn "[]" :pokemon/collection-index 0}]})
        (trades/create! conn {:operation-id "a54-trade-create-2" :chat-id chat
                              :player-a "ash" :player-b "misty" :save-a "a" :save-b "a"
                              :fence-a fa :fence-b fb :pokemon-a "a54-karrablast"
                              :pokemon-b "a54-shelmet-2" :now 1010})
        (trades/accept! conn {:operation-id "a54-trade-accept-2" :trade-id "a54-trade-create-2"
                              :chat-id chat :player-id "misty" :save-id "a"
                              :fence-generation fb :now 1011})
        (let [both (trades/complete! conn {:operation-id "a54-trade-complete-2"
                                           :trade-id "a54-trade-create-2" :chat-id chat
                                           :player-id "ash" :save-id "a"
                                           :fence-generation fa :pokemon-a "a54-karrablast"
                                           :pokemon-b "a54-shelmet-2" :now 1012})
              ka (d/pull (d/db conn) '[*] [:pokemon/id-pokemon "a54-karrablast"])
              sh (d/pull (d/db conn) '[*] [:pokemon/id-pokemon "a54-shelmet-2"])]
          (is (= #{"escavalier" "accelgor"} (set (:evolutions both))))
          (is (= "escavalier" (:pokemon/species ka)))
          (is (= "accelgor" (:pokemon/species sh))))))))

(deftest itens-de-missao-equipam-e-evoluem-na-troca
  (doseq [[origem item destino tipos]
          [["magmar" "magmarizador" "magmortar" ["fire"]]
           ["swirlix" "chicote-doce" "slurpuff" ["fairy"]]
           ["feebas" "escama-prisma" "milotic" ["water"]]]]
    (testing item
      (let [s (fresh-store! (str "a54-item-" origem))
            conn (:conn s)
            chat (str "a54-chat-" origem)
            a "ash" b "misty"]
        (doseq [p [a b]]
          (trainer/create-trainer! s {:chat-id chat :player-id p}))
        (let [save (fn [p] (:db/id (d/pull (d/db conn) '[*] [:save/key (str chat "|" p "|a")])))
              poke (fn [id] (d/pull (d/db conn) '[*] [:pokemon/id-pokemon id]))
              fixture (fn [id owner species types]
                        {:pokemon/id-pokemon id :pokemon/key id :pokemon/save (save owner)
                         :pokemon/species species :pokemon/nickname species
                         :pokemon/shiny false :pokemon/level 20 :pokemon/hp 50 :pokemon/hp-atual 50
                         :pokemon/ataque 40 :pokemon/defesa 40 :pokemon/atq-esp 40
                         :pokemon/def-esp 40 :pokemon/veloc 40 :pokemon/tipos types
                         :pokemon/golpes-edn "[]" :pokemon/collection-index 0})
              fa (fence s chat a) fb (fence s chat b)]
          (d/transact conn {:tx-data [(fixture "sender-mon" a origem tipos)
                                      (fixture "receiver-mon" b "eevee" ["normal"])]})
          (reward/admin-seed-reward! s {:operation-id "seed"
                                        :chat-id chat :player-id a :save-id "a"
                                        :item {:item-id item :qty 1}})
          (is (nil? (trade-evolution/prepare {:species origem} {:species "eevee"})))
          (is (= "equip" (:kind (shop/use-item! s chat a {:operation-id "equip-item"
                                                         :item-id item :collection-index 0}))))
          (is (= item (:pokemon/item (poke "sender-mon"))))
          (trades/create! conn {:operation-id "trade-open" :chat-id chat :player-a a :player-b b
                                :save-a "a" :save-b "a" :fence-a fa :fence-b fb
                                :pokemon-a "sender-mon" :pokemon-b "receiver-mon" :now 1000})
          (trades/accept! conn {:operation-id "trade-accept" :trade-id "trade-open"
                               :chat-id chat :player-id b :save-id "a" :fence-generation fb :now 1001})
          (let [req {:operation-id "trade-complete" :trade-id "trade-open" :chat-id chat
                     :player-id a :save-id "a" :fence-generation fa
                     :pokemon-a "sender-mon" :pokemon-b "receiver-mon" :now 1002}
                result (trades/complete! conn req)
                evolved (poke "sender-mon")]
            (is (= [destino] (:evolutions result)))
            (is (= destino (:pokemon/species evolved)))
            (is (= (save b) (get-in evolved [:pokemon/save :db/id])))
            (is (nil? (:pokemon/item evolved)))
            (is (true? (:duplicate (trades/complete! conn req))))))))))

(deftest golpes-legados-nao-duplicam-identidade-no-aprendizado
  (let [agua {:slug "water-gun" :nome-exibicao "Jato de Água" :tipo "water" :poder 40 :classe :especial}
        legado (assoc agua :slug "jato-de-agua" :poder 55)
        alias-antigo {"nome" "Revólver d'água" "tipo" "water" "poder" 62 "classe" "especial"}
        pulse (assoc agua :slug "water-pulse" :poder 60)
        mon {:species "wartortle" :nivel 30 :tipos ["water"] :golpes [legado]}
        code (fn [f] (try (f) nil (catch Exception e (errors/error-code e))))]
    (is (= [[{:slot 1 :chave "water-gun" :identidade "water-gun" :poder 40}
             {:slot 2 :chave "jato-de-agua" :identidade "water-gun" :poder 55}
             {:slot 3 :chave "revolver-dagua" :identidade "water-gun" :poder 62}]]
           (domain-moves/auditar-identidades [agua legado alias-antigo pulse])))
    ;; Even with identical displayed labels, two known IDs are different moves.
    (is (= [legado pulse] (domain-moves/unicos [legado agua alias-antigo pulse])))
    (is (= :move_already_known (code #(domain-moves/preparar-aprendizado mon agua nil))))
    (is (= :move_already_known (code #(domain-moves/oferecer-golpe mon alias-antigo))))
    (is (= pulse (domain-moves/candidato-nivel (assoc mon :golpes-candidatos [agua pulse]))))
    (is (nil? (domain-moves/candidato-nivel (assoc mon :golpes [] :golpes-removidos ["jato-de-agua"]))))
    (is (not-any? #(= "water-gun" (domain-moves/chave %)) (mt/candidates mon nil)))
    (is (empty? (domain-moves/opcoes-reaprender
                 (assoc mon :historico-golpes {"water-gun" agua} :golpes-removidos ["jato-de-agua"]))))
    (is (= 55 (:poder legado)) "Diagnostics and refusal do not rebalance persisted stats.")))
