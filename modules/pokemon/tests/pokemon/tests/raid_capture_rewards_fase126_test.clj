(ns pokemon.tests.raid-capture-rewards-fase126-test
  "Fase 12.6 — captura de raide (RNG), Frambo, recompensas e capacidade."
  (:require [clojure.edn :as edn]
            [clojure.test :refer [deftest is testing]]
            [odisseu.persistence.datomic :as persistence]
            [pokemon.application.active :as active-app]
            [pokemon.application.adventure :as adv]
            [pokemon.domain.eggs :as eggs]
            [pokemon.domain.identities :as id]
            [pokemon.infrastructure.datomic.adventure-store :as adventure-store]
            [pokemon.application.bridge-reads :as reads]
            [pokemon.application.bridge-tx :as tx]
            [pokemon.application.collection :as collection]
            [pokemon.application.ports :as ports]
            [pokemon.application.raid :as raid-app]
            [pokemon.application.reward :as reward-app]
            [pokemon.application.trainer :as trainer]
            [pokemon.domain.capture :as capture]
            [pokemon.domain.errors :as err]
            [pokemon.domain.raid :as raid]
            [pokemon.domain.raid-counter-selection :as counter]
            [pokemon.infrastructure.datomic.store :as store]
            [pokemon.infrastructure.datomic.schema :as schema]
            [pokemon.infrastructure.http.bridge :as bridge]
            [pokemon.infrastructure.http.json :as json]
            [datomic.client.api :as d])
  (:import [java.net URI]
           [java.net.http HttpClient HttpRequest HttpRequest$BodyPublishers HttpResponse$BodyHandlers]))

(def ^:private system "odisseu-raid-cap-126")
(def ^:private storage-rel ".datomic-local/raid-cap-126")

(defn- fresh-store!
  [db-name]
  (let [client (persistence/client {:system system :storage-dir storage-rel})]
    (persistence/delete-db! client db-name)
    (let [conn (persistence/ensure-db! client db-name)
          s (store/make-store conn)]
      (trainer/bootstrap! s)
      s)))

(def ^:private mon
  "O chefe real abre com 320 HP por jogador (640 aqui) e o revide é HP/5.
  Body Slam é Normal e Onix é Pedra: o dano cai pela metade e os dois
  Snorlax desmaiam antes. Quebra-Tijolo é Lutador, super efetivo, e
  vence sem mudar a fórmula da raide."
  {:nome "Snorlax" :hp 200 :ataque 80 :defesa 50 :atq-esp 50 :def-esp 50 :veloc 40
   :tipos ["normal"] :nivel 20 :raridade "raro"
   :golpes [{:nome-exibicao "Brick Break" :tipo "fighting" :poder 80 :classe :fisico}
            {:nome-exibicao "Rest" :tipo "psiquico" :poder 0 :classe :status}]})

(def ^:private chefe
  {:nome "Onix" :hp 100 :ataque 50 :defesa 50 :atq-esp 50 :def-esp 50 :veloc 30
   :tipos ["rock"] :nivel 1 :raridade "raro"
   :golpes [{:nome-exibicao "Tackle" :tipo "normal" :poder 40 :classe :fisico}]})

(defn- fence [s chat player]
  (long (:fence-generation (ports/get-player s chat player) 0)))

(defn- boot!
  [s chat player]
  (trainer/create-trainer! s {:chat-id chat :player-id player})
  (collection/adicionar-pokemon! s chat player mon 200 nil)
  (reward-app/admin-seed-reward!
   s {:operation-id (str "seed-ball-" chat "-" player)
      :chat-id chat :player-id player :save-id "a"
      :item {:item-id "ultra-bola" :qty 10}})
  (reward-app/admin-seed-reward!
   s {:operation-id (str "seed-poke-" chat "-" player)
      :chat-id chat :player-id player :save-id "a"
      :item {:item-id "pokebola" :qty 5}})
  (reward-app/admin-seed-reward!
   s {:operation-id (str "seed-grande-" chat "-" player)
      :chat-id chat :player-id player :save-id "a"
      :item {:item-id "grande-bola" :qty 5}})
  (reward-app/admin-seed-reward!
   s {:operation-id (str "seed-frambo-" chat "-" player)
      :chat-id chat :player-id player :save-id "a"
      :item {:item-id "fruta" :qty 3}}))

(defn- open!
  [s chat rid]
  (tx/open-raid!
   s {:chat-id chat :player-id "ash" :save-id "a"
      :fence-generation (fence s chat "ash")
      :operation-id (str "open-" rid)
      :raid-id rid :ginasio "pedra" :liga "bronze" :chefe chefe
      :agora-ms 1000}))

(defn- win-raid!
  "Dois jogadores → combate → vitória."
  [s chat rid]
  (open! s chat rid)
  (tx/join-raid!
   s {:chat-id chat :player-id "ash" :save-id "a"
      :fence-generation (fence s chat "ash")
      :operation-id (str "j-a-" rid) :collection-index 0 :nome "Ash" :agora-ms 2})
  (tx/join-raid!
   s {:chat-id chat :player-id "misty" :save-id "a"
      :fence-generation (fence s chat "misty")
      :operation-id (str "j-m-" rid) :collection-index 0 :nome "Misty" :agora-ms 3})
  (tx/start-raid!
   s {:chat-id chat :player-id "ash" :save-id "a"
      :fence-generation (fence s chat "ash")
      :operation-id (str "st-" rid) :agora-ms 4})
  (loop [n 0]
    (let [r (raid-app/get-raid s rid)]
      (when (and (< n 40) (= "combate" (:fase r)))
        (let [pid (:vez r)]
          (tx/raid-attack!
           s {:chat-id chat :player-id pid :save-id "a"
              :fence-generation (fence s chat pid)
              :operation-id (str "atk-" rid "-" n)
              :expected-turn-index (:turn-index r)
              :move-index 0 :agora-ms (+ 10 n)})
          (recur (inc n))))))
  (raid-app/get-raid s rid))

(deftest raid-nao-aplica-estagio-de-batalha
  "O dano da raide não lê estágios. O catálogo de golpes não muda esta conta."
  (let [golpe {:poder 80 :classe :fisico :tipo "normal"}
        poke {:ataque 80}
        arena {:hp-chefe 640 :defesa 50.0 :chefe {:tipos ["rock"]}}
        rng {:raid-damage-var 15}
        sem (raid/calcular-dano golpe poke arena rng)
        com (raid/calcular-dano
             (assoc golpe :alteracoes [{:atributo :ataque :estagios 6}])
             poke arena rng)]
    (is (= 0.5 (:multiplicador sem)))
    (is (= (:dano sem) (:dano com)))))

(deftest chance-frambo-balanceamento
  (testing "regras documentadas: base raide × bola (± frambo 1.5, cap da bola)"
    (is (= 35 (raid/chance-captura "raro")))
    (is (= 8 (raid/chance-captura "lendario")))
    (is (= 70 (capture/chance-com-bola 35 "ultra-bola" capture/chance-captura-maxima-raid)))
    (is (= 95 (capture/chance-com-bola-frambo
               35 "ultra-bola" true capture/chance-captura-maxima-raid))
        "35×2=70 ×1.5 → 105 cap raid 95")
    (is (= 16 (capture/chance-com-bola 8 "ultra-bola" capture/chance-captura-maxima-raid)))
    (is (= 24 (capture/chance-com-bola-frambo 8 "ultra-bola" true capture/chance-captura-maxima-raid)))
    (is (= 70 (capture/chance-com-bola-frambo 35 "ultra-bola" false capture/chance-captura-maxima-raid)))))

(deftest ultra-bola-sucesso-e-falha-deterministica
  (let [s (fresh-store! "r126-ultra")
        chat "c-u"
        rid "raid-u"]
    (boot! s chat "ash")
    (boot! s chat "misty")
    (let [r (win-raid! s chat rid)
          ash (ports/get-save s chat "ash" "a")]
      (is (= "vitoria" (:fase r)))
      (is (= 50 (:coins ash)))
      (is (= 6 (:pe-raids ash))))
    (testing "roll 0 → captura (regressão: default 100 quebrava tudo)"
      (let [cap (tx/raid-capture!
                 s {:chat-id chat :player-id "ash" :save-id "a"
                    :fence-generation (fence s chat "ash")
                    :operation-id "cap-ok" :bola "ultra-bola" :roll 0
                    :agora-ms 100})]
        (is (true? (:capturou cap)))
        (is (= 70 (:chance cap)))
        (is (false? (:frambo cap)))))
    (testing "idempotência"
      (let [dup (tx/raid-capture!
                 s {:chat-id chat :player-id "ash" :save-id "a"
                    :fence-generation (fence s chat "ash")
                    :operation-id "cap-ok" :bola "ultra-bola" :roll 0
                    :agora-ms 100})]
        (is (true? (:duplicate dup)))))))

(deftest ultra-bola-falha-no-limite
  (let [s (fresh-store! "r126-fail")
        chat "c-f"
        rid "raid-f"]
    (boot! s chat "ash")
    (boot! s chat "misty")
    (win-raid! s chat rid)
    (let [antes (->> (ports/list-inventory s chat "ash" "a")
                     (filter #(= "ultra-bola" (:item-id %)))
                     (map :qty) (reduce + 0))
          cap (tx/raid-capture!
               s {:chat-id chat :player-id "ash" :save-id "a"
                  :fence-generation (fence s chat "ash")
                  :operation-id "cap-fail" :bola "ultra-bola" :roll 70
                  :agora-ms 100})
          depois (->> (ports/list-inventory s chat "ash" "a")
                      (filter #(= "ultra-bola" (:item-id %)))
                      (map :qty) (reduce + 0))]
      (is (false? (:capturou cap)))
      (is (= 70 (:chance cap)))
      (is (= (dec antes) depois))
      (is (= 1 (:tentativas cap))))))

(deftest captura-sem-roll-nao-fixa-cem
  "Produção não envia roll; default antigo 100 ⇒ sempre falha."
  (let [s (fresh-store! "r126-rng")
        chat "c-r"
        rid "raid-r"]
    (boot! s chat "ash")
    (boot! s chat "misty")
    (win-raid! s chat rid)
    (let [cap (tx/raid-capture!
               s {:chat-id chat :player-id "ash" :save-id "a"
                  :fence-generation (fence s chat "ash")
                  :operation-id "cap-rng" :bola "ultra-bola"
                  :agora-ms 100})]
      (is (number? (:roll cap)))
      (is (<= 0 (:roll cap) 99))
      (is (not= 100 (:roll cap))))))

(deftest frambo-prepare-consome-na-captura
  (let [s (fresh-store! "r126-frambo")
        chat "c-fb"
        rid "raid-fb"]
    (boot! s chat "ash")
    (boot! s chat "misty")
    (win-raid! s chat rid)
    (let [prep (tx/raid-frambo-prepare!
                s {:chat-id chat :player-id "ash" :save-id "a"
                   :fence-generation (fence s chat "ash")
                   :operation-id "fb-1" :agora-ms 50})
          fruta-antes (->> (ports/list-inventory s chat "ash" "a")
                           (filter #(= "fruta" (:item-id %)))
                           (map :qty) (reduce + 0))]
      (is (true? (:frambo-preparada prep)))
      (is (= 3 fruta-antes) "prepare não consome")
      (let [code (try
                   (tx/raid-frambo-prepare!
                    s {:chat-id chat :player-id "ash" :save-id "a"
                       :fence-generation (fence s chat "ash")
                       :operation-id "fb-2" :agora-ms 51})
                   (catch Exception ex (err/error-code ex)))]
        (is (= :frambo_already_prepared code)))
      (let [cap (tx/raid-capture!
                 s {:chat-id chat :player-id "ash" :save-id "a"
                    :fence-generation (fence s chat "ash")
                    :operation-id "cap-fb" :bola "ultra-bola" :roll 0
                    :agora-ms 100})
            fruta-depois (->> (ports/list-inventory s chat "ash" "a")
                              (filter #(= "fruta" (:item-id %)))
                              (map :qty) (reduce + 0))]
        (is (true? (:capturou cap)))
        (is (true? (:frambo cap)))
        (is (= 95 (:chance cap)))
        (is (= 2 fruta-depois))))))

(deftest frambo-ausente-rejeita-prepare
  (let [s (fresh-store! "r126-nofb")
        chat "c-nf"
        rid "raid-nf"]
    (trainer/create-trainer! s {:chat-id chat :player-id "ash"})
    (trainer/create-trainer! s {:chat-id chat :player-id "misty"})
    (collection/adicionar-pokemon! s chat "ash" mon 200 nil)
    (collection/adicionar-pokemon! s chat "misty" mon 200 nil)
    (reward-app/admin-seed-reward!
     s {:operation-id "seed-u-ash" :chat-id chat :player-id "ash" :save-id "a"
        :item {:item-id "ultra-bola" :qty 3}})
    (reward-app/admin-seed-reward!
     s {:operation-id "seed-u-misty" :chat-id chat :player-id "misty" :save-id "a"
        :item {:item-id "ultra-bola" :qty 3}})
    (win-raid! s chat rid)
    (let [code (try
                 (tx/raid-frambo-prepare!
                  s {:chat-id chat :player-id "ash" :save-id "a"
                     :fence-generation (fence s chat "ash")
                     :operation-id "fb-x" :agora-ms 50})
                 (catch Exception ex (err/error-code ex)))]
      (is (= :insufficient_item code)))))

(deftest frambo-combinada-no-capture
  (let [s (fresh-store! "r126-comb")
        chat "c-c"
        rid "raid-c"]
    (boot! s chat "ash")
    (boot! s chat "misty")
    (win-raid! s chat rid)
    (let [cap (tx/raid-capture!
               s {:chat-id chat :player-id "ash" :save-id "a"
                  :fence-generation (fence s chat "ash")
                  :operation-id "cap-c" :bola "grande-bola" :roll 0
                  :frambo true :agora-ms 100})]
      (is (true? (:capturou cap)))
      (is (true? (:frambo cap)))
      (is (= (capture/chance-com-bola-frambo 35 "grande-bola" true capture/chance-captura-maxima-raid) (:chance cap))))))

(deftest recompensas-detalhadas-no-golpe-fatal
  (let [s (fresh-store! "r126-rw")
        chat "c-rw"
        rid "raid-rw"]
    (boot! s chat "ash")
    (boot! s chat "misty")
    (open! s chat rid)
    (tx/join-raid!
     s {:chat-id chat :player-id "ash" :save-id "a"
        :fence-generation (fence s chat "ash")
        :operation-id "ja" :collection-index 0 :agora-ms 2})
    (tx/join-raid!
     s {:chat-id chat :player-id "misty" :save-id "a"
        :fence-generation (fence s chat "misty")
        :operation-id "jm" :collection-index 0 :agora-ms 3})
    (tx/start-raid!
     s {:chat-id chat :player-id "ash" :save-id "a"
        :fence-generation (fence s chat "ash")
        :operation-id "st" :agora-ms 4})
    (let [last-atk
          (loop [n 0 last nil]
            (let [r (raid-app/get-raid s rid)]
              (if (or (>= n 40) (not= "combate" (:fase r)))
                last
                (let [pid (:vez r)
                      atk (tx/raid-attack!
                           s {:chat-id chat :player-id pid :save-id "a"
                              :fence-generation (fence s chat pid)
                              :operation-id (str "a-" n)
                              :expected-turn-index (:turn-index r)
                              :move-index 0 :agora-ms (+ 10 n)})]
                  (recur (inc n) atk)))))]
      (is (true? (:venceu last-atk)))
      (is (seq (:rewards last-atk)))
      (is (every? #(and (= 50 (:moedas %)) (= 6 (:pe %)) (= 6 (:xp-pokemon %)))
                  (:rewards last-atk)))
      (let [ash (ports/get-save s chat "ash" "a")
            misty (ports/get-save s chat "misty" "a")]
        (is (= 50 (:coins ash)))
        (is (= 50 (:coins misty)))
        (is (= 6 (:pe-raids ash)))
        (is (= 6 (:pe-raids misty)))))))

(deftest captura-ui-exposicao
  (let [s (fresh-store! "r126-ui")
        chat "c-ui"
        rid "raid-ui"]
    (boot! s chat "ash")
    (boot! s chat "misty")
    (win-raid! s chat rid)
    (let [dto (reads/active-raid s chat "ash" {:agora-ms 100})]
      (is (true? (get-in dto [:raid :captura-pendente])))
      (is (map? (:captura-ui dto)))
      (is (pos? (get-in dto [:captura-ui :bolas "ultra-bola"] 0)))
      (is (= 3 (get-in dto [:captura-ui :frambo])))
      (is (= 70 (get-in dto [:captura-ui :chances "ultra-bola"]))))))

(def ^:private mon-b
  {:nome "Onix" :hp 180 :ataque 40 :defesa 90 :atq-esp 30 :def-esp 40 :veloc 50
   :tipos ["rock"] :nivel 18 :raridade "raro"
   :golpes [{:nome-exibicao "Rock Throw" :tipo "rock" :poder 50 :classe :fisico}]})

(deftest join-usa-pokemon-ativo
  (let [s (fresh-store! "r126-ativo")
        chat "c-at"
        rid "raid-at"]
    (boot! s chat "ash")
    (boot! s chat "misty")
    (collection/adicionar-pokemon! s chat "ash" mon-b 180 nil)
    ;; ativo = índice 1 (Onix)
    (active-app/set-active! s chat "ash" {:operation-id "set-at" :idx 1})
    (open! s chat rid)
    (let [j (tx/join-raid!
             s {:chat-id chat :player-id "ash" :save-id "a"
                :fence-generation (fence s chat "ash")
                :operation-id "j-ativo" :use-active? true :nome "Ash"
                :agora-ms 2})]
      (is (= 1 (:collection-index j)))
      (is (= "ativo" (:mode j)))
      (is (= "Onix" (get-in (raid-app/get-raid s rid)
                            [:participantes "ash" :pokemon :nome]))))))

(deftest lobby-refresh-combatente
  (let [s (fresh-store! "r126-ref")
        chat "c-rf"
        rid "raid-rf"]
    (boot! s chat "ash")
    (boot! s chat "misty")
    (collection/adicionar-pokemon! s chat "ash" mon-b 180 nil)
    (open! s chat rid)
    (tx/join-raid!
     s {:chat-id chat :player-id "ash" :save-id "a"
        :fence-generation (fence s chat "ash")
        :operation-id "j0" :collection-index 0 :agora-ms 2})
    (is (= 0 (get-in (raid-app/get-raid s rid)
                     [:participantes "ash" :collection-index])))
    (let [j2 (tx/join-raid!
              s {:chat-id chat :player-id "ash" :save-id "a"
                 :fence-generation (fence s chat "ash")
                 :operation-id "j1" :collection-index 1 :agora-ms 3})]
      (is (true? (:refreshed j2)))
      (is (false? (:duplicate j2)))
      (is (= 1 (:collection-index j2)))
      (is (= "Onix" (get-in (raid-app/get-raid s rid)
                            [:participantes "ash" :pokemon :nome]))))))

(deftest combate-trava-troca-de-combatente
  (let [s (fresh-store! "r126-lock")
        chat "c-lk"
        rid "raid-lk"]
    (boot! s chat "ash")
    (boot! s chat "misty")
    (collection/adicionar-pokemon! s chat "ash" mon-b 180 nil)
    (open! s chat rid)
    (tx/join-raid!
     s {:chat-id chat :player-id "ash" :save-id "a"
        :fence-generation (fence s chat "ash")
        :operation-id "ja" :collection-index 0 :agora-ms 2})
    (tx/join-raid!
     s {:chat-id chat :player-id "misty" :save-id "a"
        :fence-generation (fence s chat "misty")
        :operation-id "jm" :collection-index 0 :agora-ms 3})
    (tx/start-raid!
     s {:chat-id chat :player-id "ash" :save-id "a"
        :fence-generation (fence s chat "ash")
        :operation-id "st" :agora-ms 4})
    (let [code (try
                 (tx/join-raid!
                  s {:chat-id chat :player-id "ash" :save-id "a"
                     :fence-generation (fence s chat "ash")
                     :operation-id "j-swap" :collection-index 1 :agora-ms 5})
                 (catch Exception ex (err/error-code ex)))]
      (is (= :raid_combatant_locked code))
      (is (= 0 (get-in (raid-app/get-raid s rid)
                       [:participantes "ash" :collection-index]))))))

;; --- Hotfix 12.6.2: seleção isolada por jogador + captura sem fuga definitiva ---

(def ^:private mon-fraco
  "Inapto por HP (desmaiado). Catálogo pode enriquecer golpes — nível não bloqueia mais."
  {:nome "Magikarp" :hp 40 :ataque 10 :defesa 55 :atq-esp 10 :def-esp 20 :veloc 80
   :tipos ["water"] :nivel 5 :raridade "comum"
   :golpes [{:nome-exibicao "Splash" :tipo "normal" :poder 0 :classe :status}]})

(def ^:private mon-forte
  {:nome "Dragonite" :hp 220 :ataque 120 :defesa 90 :atq-esp 100 :def-esp 90 :veloc 80
   :tipos ["dragon" "flying"] :nivel 22 :raridade "raro"
   :golpes [{:nome-exibicao "Outrage" :tipo "dragon" :poder 110 :classe :fisico}]})

(deftest multi-jogador-entrar-auto-nao-altera-outro
  "A entra com auto (melhor), B com ativo — seleções independentes."
  (let [s (fresh-store! "r1262-iso")
        chat "c-iso"
        rid "raid-iso"]
    (boot! s chat "ash")
    (boot! s chat "misty")
    (collection/adicionar-pokemon! s chat "ash" mon-b 180 nil)
    (collection/adicionar-pokemon! s chat "ash" mon-forte 220 nil)
    (collection/adicionar-pokemon! s chat "misty" mon-b 180 nil)
    ;; Misty ativo = Onix (idx 1); Ash ativo permanece Snorlax (0).
    (active-app/set-active! s chat "misty" {:operation-id "set-m" :idx 1})
    (open! s chat rid)
    (let [chosen (counter/pick-best-collection-index (raid-app/get-raid s rid)
                                                      (ports/list-collection s chat "ash" "a"))
          ja (tx/join-raid!
              s {:chat-id chat :player-id "ash" :save-id "a"
                 :fence-generation (fence s chat "ash")
                 :operation-id "ja-auto" :auto? true :nome "Ash" :agora-ms 2})
          jm (tx/join-raid!
              s {:chat-id chat :player-id "misty" :save-id "a"
                 :fence-generation (fence s chat "misty")
                 :operation-id "jm-ativo" :use-active? true :nome "Misty"
                 :agora-ms 3})
          raid (raid-app/get-raid s rid)]
      (is (= "auto" (:mode ja)))
      (is (= "ativo" (:mode jm)))
      ;; A escolha depende do counter contra o chefe, não dos stats brutos.
      ;; Esta fixture testa isolamento; o score tem suíte dedicada.
      (is (= chosen (get-in raid [:participantes "ash" :collection-index])))
      (is (= chosen (:collection-index ja)))
      (is (= "Onix" (get-in raid [:participantes "misty" :pokemon :nome])))
      (is (= 1 (:collection-index jm)))
      ;; Reentrar no mesmo índice é idempotente; outro índice troca só Ash.
      (let [same (tx/join-raid! s {:chat-id chat :player-id "ash" :save-id "a"
                                  :fence-generation (fence s chat "ash")
                                  :operation-id "ja-same" :collection-index chosen
                                  :nome "Ash" :agora-ms 4})
            idx (if (= 0 (get-in raid [:participantes "ash" :collection-index])) 2 0)
            expected (if (= idx 0) "Snorlax" "Dragonite")
            ja2 (tx/join-raid!
                 s {:chat-id chat :player-id "ash" :save-id "a"
                    :fence-generation (fence s chat "ash")
                    :operation-id "ja-swap" :collection-index idx :nome "Ash"
                    :agora-ms 5})
            raid2 (raid-app/get-raid s rid)]
        (is (false? (:refreshed same)))
        (is (= chosen (get-in same [:participant :collection-index])))
        (is (true? (:refreshed ja2)))
        (is (= expected (get-in raid2 [:participantes "ash" :pokemon :nome])))
        (is (= "Onix" (get-in raid2 [:participantes "misty" :pokemon :nome])))))))

(deftest use-active-inapto-nao-faz-fallback-silencioso
  (let [s (fresh-store! "r1262-inapto")
        chat "c-in"
        rid "raid-in"]
    (boot! s chat "ash")
    (boot! s chat "misty")
    (collection/adicionar-pokemon! s chat "ash" mon-fraco 40 nil)
    (active-app/set-active! s chat "ash" {:operation-id "set-karp" :idx 1})
    ;; Desmaia o ativo — HP 0 continua bloqueando (nível não).
    (collection/atualizar-hp-status! s chat "ash" 1 0 "desmaiado")
    (open! s chat rid)
    (let [code (try
                 (tx/join-raid!
                  s {:chat-id chat :player-id "ash" :save-id "a"
                     :fence-generation (fence s chat "ash")
                     :operation-id "j-bad" :use-active? true :nome "Ash"
                     :agora-ms 2})
                 (catch Exception ex (err/error-code ex)))]
      (is (= :invalid_raid_pokemon code))
      (is (nil? (get-in (raid-app/get-raid s rid) [:participantes "ash"]))))))

(deftest captura-falha-preserva-janela-sem-fuga-definitiva
  "Falha de bola ≠ fuga. Após falha ainda há captura-pendente; expiração é distinta."
  (let [s (fresh-store! "r1262-flee")
        chat "c-fl"
        rid "raid-fl"]
    (boot! s chat "ash")
    (boot! s chat "misty")
    (win-raid! s chat rid)
    (let [cap (tx/raid-capture!
               s {:chat-id chat :player-id "ash" :save-id "a"
                  :fence-generation (fence s chat "ash")
                  :operation-id "cap-miss" :bola "ultra-bola" :roll 99
                  :frambo true :agora-ms 100})
          raid (raid-app/get-raid s rid)
          dto (reads/active-raid s chat "ash" {:agora-ms 100})]
      (is (false? (:capturou cap)))
      (is (= 95 (:chance cap)) "ultra+frambo cap 95")
      (is (true? (:frambo cap)))
      (is (= 1 (:tentativas cap)))
      (is (true? (raid/captura-pendente? raid "ash" 100)))
      (is (true? (get-in dto [:raid :captura-pendente])))
      ;; Sem campo/flag de fuga definitiva no DTO de captura de raide.
      (is (nil? (:fugiu cap)))
      (is (false? (boolean (:fugiu cap)))))
    (testing "janela expirada ≠ fuga aleatória"
      (let [expira (long (:captura-expira (raid-app/get-raid s rid)))
            code (try
                   (tx/raid-capture!
                    s {:chat-id chat :player-id "ash" :save-id "a"
                       :fence-generation (fence s chat "ash")
                       :operation-id "cap-exp" :bola "ultra-bola" :roll 0
                       :agora-ms (+ expira 1)})
                   (catch Exception ex (err/error-code ex)))]
        (is (= :raid_capture_unavailable code))
        ;; Recompensas de vitória permanecem.
        (is (= 50 (:coins (ports/get-save s chat "ash" "a"))))
        (is (= 6 (:pe-raids (ports/get-save s chat "ash" "a"))))))))

(deftest dourada-raid-cap-consome-uma-vez-e-nao-acumula
  (let [s (fresh-store! "r126-dourada")
        chat "c-gold"
        rid "raid-gold"
        player "ash"]
    (boot! s chat player)
    (boot! s chat "misty")
    (win-raid! s chat rid)
    (let [req {:chat-id chat :player-id player :save-id "a"
               :fence-generation (fence s chat player) :raid-id rid
               :operation-id "gold-prep" :frambo-item "fruta-dourada" :agora-ms 50}
          qty (fn [item] (reduce + 0 (map :qty (filter #(= item (:item-id %))
                                                        (ports/list-inventory s chat player "a")))))
          fail (fn [f] (try (f) :ok (catch Exception ex (err/error-code ex))))
          _ (reward-app/admin-seed-reward! s {:operation-id "seed-gold-raid"
                                               :chat-id chat :player-id player :save-id "a"
                                               :item {:item-id "fruta-dourada" :qty 1}})
          golden0 (qty "fruta-dourada")
          common0 (qty "fruta")
          balls0 (qty "pokebola")
          srv (bridge/start! {:store s :port 0 :token "test-raid-golden"})
          prep (try
                 (let [http-req (-> (HttpRequest/newBuilder (URI/create (str (:base-url srv) "/v1/raids/frambo")))
                                    (.header "Authorization" "Bearer test-raid-golden")
                                    (.header "Content-Type" "application/json")
                                    (.POST (HttpRequest$BodyPublishers/ofString (json/write-str req)))
                                    (.build))
                       response (.send (HttpClient/newHttpClient) http-req (HttpResponse$BodyHandlers/ofString))]
                   (is (= 200 (.statusCode response)) (.body response))
                   (let [data (get (json/read-str (.body response)) "data")]
                     (is (= "fruta-dourada" (get data "framboItem")))
                     (is (false? (get data "duplicate")))
                     {:frambo-item (get data "framboItem")}))
                 (finally (bridge/stop! srv)))
          ;; New instance reads persisted type, not a Node cache.
          s2 (store/make-store (:conn s))
          dto (reads/active-raid s2 chat player {:agora-ms 52})
          capture-req (-> req (dissoc :frambo-item)
                          (assoc :operation-id "gold-capture" :bola "pokebola" :roll 99 :agora-ms 100))]
      (is (= "fruta-dourada" (:frambo-item prep)))
      (is (= golden0 (qty "fruta-dourada")))
      (is (true? (:duplicate (tx/raid-frambo-prepare! s2 req))))
      (is (= :frambo_already_prepared
             (fail #(tx/raid-frambo-prepare! s2 (assoc req :operation-id "gold-stack" :frambo-item "fruta")))))
      (is (= :receipt_payload_mismatch
             (fail #(tx/raid-frambo-prepare! s2 (assoc req :frambo-item "fruta")))))
      (is (= "fruta-dourada" (get-in dto [:captura-ui :frambo-item])))
      (is (= 88 (get-in dto [:captura-ui :chances "pokebola"])))
      (is (= :frambo_already_prepared
             (fail #(tx/raid-capture! s2 (assoc capture-req :frambo true :operation-id "gold-inline-stack")))))
      (is (= golden0 (qty "fruta-dourada")))
      (is (= balls0 (qty "pokebola")))
      (let [cap (tx/raid-capture! s2 capture-req)]
        (is (false? (:capturou cap)))
        (is (= 88 (:chance cap)))
        (is (= "fruta-dourada" (:frambo-item cap)))
        (is (= (dec golden0) (qty "fruta-dourada")))
        (is (= common0 (qty "fruta")))
        (is (= (dec balls0) (qty "pokebola")))
        (is (true? (:duplicate (tx/raid-capture! s2 capture-req))))
        (is (= (dec golden0) (qty "fruta-dourada")))
        (is (= (dec balls0) (qty "pokebola"))))
      (is (nil? (get-in (reads/active-raid s2 chat player {:agora-ms 101})
                         [:captura-ui :frambo-item])))
      (is (= 35 (:chance (tx/raid-capture! s2 (assoc capture-req :operation-id "no-gold-next"
                                                                  :agora-ms 102)))))
      (is (= (dec golden0) (qty "fruta-dourada"))))))

(deftest dourada-migration-aditiva-no-resume
  (let [client (persistence/client {:system system :storage-dir storage-rel})
        db-name "r126-golden-schema"
        _ (persistence/delete-db! client db-name)
        conn (persistence/ensure-db! client db-name)
        id "pokemon/044-raid-capture-frambo-item"]
    (with-redefs [schema/migration-files (remove #(re-find #"044-raid-capture-frambo-item" %) schema/migration-files)]
      (schema/install! conn))
    (is (nil? (:db/ident (d/pull (d/db conn) '[:db/ident] :raid-capture/frambo-item))))
    (schema/ensure-raid-capture-frambo-item! conn)
    (schema/ensure-raid-capture-frambo-item! conn)
    (is (= :raid-capture/frambo-item (:db/ident (d/pull (d/db conn) '[:db/ident] :raid-capture/frambo-item))))
    (is (= :raid-capture/frambo-tentativa (:db/ident (d/pull (d/db conn) '[:db/ident] :raid-capture/frambo-tentativa))))
    (is (= id (:odisseu.schema/migration-id (d/pull (d/db conn) '[:odisseu.schema/migration-id]
                                                    [:odisseu.schema/migration-id id]))))))


(deftest raid-terminal-cinco-jogadores-com-incubadoras-nao-estoura-recibo
  (let [s (fresh-store! "r126-terminal-five-receipts")
        chat "fixture-terminal-five"
        rid "fixture-terminal-five-raid-1234567890"
        pids ["ash" "misty" "brock" "jessie" "james"]
        agora (System/currentTimeMillis)]
    (is (= raid/max-participantes (count pids)))
    (doseq [pid pids]
      (boot! s chat pid)
      (adv/ensure-account! s chat pid)
      ;; Fixture descartável: duas incubadoras extras permitidas, nenhuma
      ;; concessão extra durante o combate. IDs longos como os UUID reais.
      (let [shell (-> (adv/get-account s chat pid)
                      (eggs/adicionar-incubadora "extra-1" :extra)
                      (eggs/adicionar-incubadora "extra-2" :especial))]
        (d/transact (:conn s) {:tx-data [[:db/add [:adventure-account/key (id/adventure-account-key chat pid)]
                                         :adventure-account/state-edn (adventure-store/shell-edn shell)]]}))
      (doseq [i (range 3)]
        (let [eid (str "egg-" pid "-" i "-" (java.util.UUID/randomUUID))]
          (adv/grant-egg! s chat pid {:operation-id (str "grant-" eid) :egg-id eid
                                     :category :comum :species "pidgey" :agora agora})
          (adv/incubate! s chat pid {:operation-id (str "inc-" eid) :egg-id eid
                                    :incubator-id (if (zero? i) "permanente" (str "extra-" i))
                                    :agora agora}))))
    (open! s chat rid)
    (doseq [pid pids]
      (tx/join-raid! s {:chat-id chat :player-id pid :save-id "a"
                    :fence-generation (fence s chat pid) :operation-id (str "join-" pid)
                    :collection-index 0 :nome pid :agora-ms 2}))
    (tx/start-raid! s {:chat-id chat :player-id "ash" :save-id "a"
                       :fence-generation (fence s chat "ash") :operation-id "start-five" :agora-ms 4})
    ;; Representa quatro turnos de dano já persistido e o último HP do chefe;
    ;; o ataque terminal, todos receipts, XP, moedas, PI e ovos são reais.
    (d/transact (:conn s) {:tx-data (into [[:db/add [:raid/id rid] :raid/hp-chefe 1]]
                                         (map (fn [pid] [:db/add [:raid-participant/key (id/raid-participant-key rid pid)]
                                                        :raid-participant/dano 20]) pids))})
    (let [r (raid-app/get-raid s rid) pid (:vez r)
          req {:chat-id chat :player-id pid :save-id "a" :fence-generation (fence s chat pid)
               :operation-id "terminal-five-hit" :expected-turn-index (:turn-index r)
               :move-index 0 :agora-ms 10 :rng {:raid-damage-var 15}}
          result (tx/raid-attack! s req)
          summary (:summary (ports/get-receipt s "terminal-five-hit"))
          raw (:operation-receipt/summary (d/pull (d/db (:conn s)) '[*] [:operation-receipt/id "terminal-five-hit"]))
          bytes #(alength (.getBytes (str %) "UTF-8"))]
      (is (:venceu result))
      (is (= "vitoria" (:fase (raid-app/get-raid s rid))))
      (is (= 5 (count (:rewards result)) (count (:adventure-activity result))))
      (is (> (bytes (pr-str summary)) 4096) "formato anterior não caberia em um único valor")
      (is (< (bytes raw) 4096))
      (is (= (:adventure-activity result) (:adventure-activity summary)))
      (is (= 5 (count (get-in (edn/read-string raw) [:adventure-activity-refs-v1 :receipts]))))
      (doseq [p pids]
        (let [saved (ports/get-save s chat p "a")
              individual (:summary (ports/get-receipt s (str "raid-reward|" rid "|" p)))]
          (is (= 50 (:coins saved)))
          (is (= 6 (:pe-raids saved)))
          (is (= 1 (count (:adventure-activity individual))))
          (is (= p (get-in individual [:adventure-activity 0 :player-id])))
          (is (= 3 (count (get-in individual [:adventure-activity 0 :egg-progress]))))))
      (is (:duplicate (tx/raid-attack! s req)))
      (doseq [p pids]
        (is (= 50 (:coins (ports/get-save s chat p "a"))))
        (is (= 6 (:pe-raids (ports/get-save s chat p "a")))))
      (is (= summary (:summary (ports/get-receipt s "terminal-five-hit")))))))
