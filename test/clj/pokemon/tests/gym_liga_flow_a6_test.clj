(ns pokemon.tests.gym-liga-flow-a6-test
  "Abandono territorial, temporada e simulação da economia v2."
  (:require [clojure.test :refer [deftest is]]
            [datomic.client.api :as d]
            [odisseu.persistence.datomic :as persistence]
            [pokemon.application.bridge-tx :as tx]
            [pokemon.application.bridge-reads :as reads]
            [pokemon.application.collection :as collection]
            [pokemon.application.gym :as gym-app]
            [pokemon.application.joy :as joy-app]
            [pokemon.application.league :as league]
            [pokemon.domain.errors :as err]
            [pokemon.domain.joy :as joy]
            [pokemon.application.ports :as ports]
            [pokemon.application.trainer :as trainer]
            [pokemon.application.writer :as writer]
            [pokemon.domain.gym :as gym]
            [pokemon.infrastructure.datomic.gym-store :as gym-store]
            [pokemon.infrastructure.datomic.store :as store]
            [pokemon.infrastructure.http.bridge :as bridge]
            [pokemon.infrastructure.http.json :as json])
  (:import [java.net URI]
           [java.net.http HttpClient HttpRequest HttpResponse$BodyHandlers]))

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

(deftest casamento-exige-o-mesmo-conjunto-de-especies
  (is (some? (gym-store/casar-retirada
              [{:species "Staryu"} {:species "Shellder"}]
              [{:pokemon/species "Shellder"} {:pokemon/species "Staryu"}])))
  (is (nil? (gym-store/casar-retirada
             [{:species "Staryu"}]
             [{:pokemon/species "Staryu"} {:pokemon/species "Staryu"}]))))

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
    (let [fim (:fim-ms (gym/semana-territorial agora))
          antes (count (ports/list-collection s chat player "a"))
          t1 (league/tick! s fim)
          t2 (league/tick! s (+ fim 1000))]
      (is (= 1 (count (:processed t1))))
      (is (= [] (:processed t2)))
      (is (= antes (count (ports/list-collection s chat player "a"))))
      (is (nil? (gym-app/get-occupation s chat "pedra")))
      (is (nil? (:player-key (league/champion s chat)))))))

(defn- ocupar! [s chat player op agora]
  (gym-app/set-gym-team! s chat player [0 1 2])
  (gym-app/resolve-challenge!
   s chat player
   {:operation-id op :gym-id "pedra" :venceu? true
    :dia "2026-12-01" :indices [0 1 2] :participacao {0 1}
    :pedra-roll 99 :nome player :modo "territorio" :agora agora}))

(deftest joy-cura-defensor-sem-mexer-na-ocupacao
  (let [s (fresh-store!)
        chat "chat-joy"
        player "ash"
        agora 1764558000000]
    (trainer/bootstrap! s)
    (trainer/create-trainer! s {:chat-id chat :player-id player})
    (doseq [n ["A" "B" "C"]]
      (collection/adicionar-pokemon! s chat player (mon n ["rock"]) 80 nil))
    (ocupar! s chat player "joy-ocupa" agora)
    (collection/atualizar-hp-status! s chat player 0 10 nil)
    (let [antes (gym-app/get-occupation s chat "pedra")
          id0 (:id-pokemon (first (ports/list-collection s chat player "a")))
          enviado (with-redefs [joy/tempo-tratamento-atual-ms (constantly 0)]
                    (joy-app/send! s chat player {:operation-id "joy-envia" :idx 0 :agora agora}))
          meio (gym-app/get-occupation s chat "pedra")
          col-meio (ports/list-collection s chat player "a")]
      (is (some? (:entrada enviado)))
      (is (= (:desde antes) (:desde meio)))
      (is (= (:protecao-ate antes) (:protecao-ate meio)))
      (is (= (:motivacao antes) (:motivacao meio)))
      (is (= 2 (count col-meio)))
      (is (not-any? #(= id0 (:id-pokemon %)) col-meio))
      (with-redefs [joy/tempo-tratamento-atual-ms (constantly 0)]
        (joy-app/collect! s chat player {:operation-id "joy-busca" :agora agora}))
      (let [depois (ports/list-collection s chat player "a")
            ids (mapv :id-pokemon depois)]
        (is (= 3 (count depois)))
        (is (= (count ids) (count (set ids))))
        (is (some #(= id0 (:id-pokemon %)) depois))
        (is (= (:hp (first (filter #(= id0 (:id-pokemon %)) depois)))
               (:hp-atual (first (filter #(= id0 (:id-pokemon %)) depois)))))))))

(deftest joy-nao-invalida-a-defesa
  (let [s (fresh-store!)
        chat "chat-joy-def"
        agora 1764558000000]
    (trainer/bootstrap! s)
    (trainer/create-trainer! s {:chat-id chat :player-id "ash"})
    (trainer/create-trainer! s {:chat-id chat :player-id "misty"})
    (doseq [p ["ash" "misty"]]
      (doseq [n ["A" "B" "C"]]
        (collection/adicionar-pokemon! s chat p (mon n ["rock"]) 80 nil)))
    (ocupar! s chat "ash" "joydef-ocupa" agora)
    (collection/atualizar-hp-status! s chat "ash" 0 10 nil)
    (let [antes (gym-app/get-occupation s chat "pedra")]
      (with-redefs [joy/tempo-tratamento-atual-ms (constantly (* 60 60 1000))]
        (joy-app/send! s chat "ash" {:operation-id "joydef-envia" :idx 0 :agora agora}))
      (gym-app/set-gym-team! s chat "misty" [0 1 2])
      (let [inicio (gym-app/start-challenge!
                    s chat "misty"
                    {:operation-id "joydef-desafio"
                     :gym-id "pedra"
                     :modo "territorio"
                     :nome "Misty"
                     :dia "2026-12-01"
                     :agora (+ agora (* 31 60 1000))
                     :candidates []})]
        (is (some? (:battle-id inicio)))
        (is (= (:desde antes) (:desde (gym-app/get-occupation s chat "pedra"))))
        (is (= (:motivacao antes) (:motivacao (gym-app/get-occupation s chat "pedra"))))
        (tx/leave-battle!
         s {:chat-id chat :player-id "misty" :save-id "a"
            :fence-generation (long (:fence-generation (ports/get-player s chat "misty") 0))
            :operation-id "joydef-sai"
            :battle-id (:battle-id inicio)
            :agora-ms (+ agora (* 31 60 1000))})))))

(deftest defesa-credita-cinco-e-teto-segura-o-dia
  (let [s (fresh-store!)
        chat "chat-def"
        agora 1764558000000]
    (trainer/bootstrap! s)
    (doseq [p ["ash" "misty"]]
      (trainer/create-trainer! s {:chat-id chat :player-id p})
      (doseq [n ["A" "B" "C"]]
        (collection/adicionar-pokemon! s chat p (mon n ["rock"]) 80 nil)))
    (with-redefs [gym/permanence-rewards-enabled? (constantly true)]
      (ocupar! s chat "ash" "def-ocupa" agora)
      (gym-app/set-gym-team! s chat "misty" [0 1 2])
      (gym-app/resolve-challenge!
       s chat "misty"
       {:operation-id "def-perde" :gym-id "pedra" :venceu? false
        :dia "2026-12-01" :indices [0 1 2] :participacao {0 1}
        :nome "Misty" :modo "territorio" :agora (+ agora 1000)}))
    ;; Conquista 20 do Ash + defesa 5 creditada a ele. Misty não ganha moeda na derrota.
    (is (= 25 (:coins (ports/get-save s chat "ash" "a"))))
    (is (zero? (:coins (ports/get-save s chat "misty" "a"))))))

(deftest permanencia-v2-paga-no-abandono-com-flag
  (let [s (fresh-store!)
        chat "chat-perm"
        agora 1764558000000]
    (trainer/bootstrap! s)
    (trainer/create-trainer! s {:chat-id chat :player-id "ash"})
    (doseq [n ["A" "B" "C"]]
      (collection/adicionar-pokemon! s chat "ash" (mon n ["rock"]) 80 nil))
    (with-redefs [gym/permanence-rewards-enabled? (constantly true)]
      (ocupar! s chat "ash" "perm-ocupa" agora)
      (league/abandon!
       s (writer/freeze-writer s chat "ash")
       {:operation-id "perm-sai" :gym-id "pedra" :nome "Ash"
        :agora (+ agora (* 8 60 60 1000))}))
    ;; Conquista 20 + permanência v2 de 8h = 40, abaixo do teto 100.
    (is (= 60 (:coins (ports/get-save s chat "ash" "a"))))))

(deftest premiacao-sazonal-entra-no-extrato-com-a-flag
  (let [s (fresh-store!)
        chat "chat-premio"
        agora 1764558000000]
    (trainer/bootstrap! s)
    (trainer/create-trainer! s {:chat-id chat :player-id "ash"})
    (doseq [n ["A" "B" "C"]]
      (collection/adicionar-pokemon! s chat "ash" (mon n ["rock"]) 80 nil))
    (with-redefs [gym/permanence-rewards-enabled? (constantly true)]
      (ocupar! s chat "ash" "premio-ocupa" agora)
      (let [fim (:fim-ms (gym/semana-territorial agora))]
        (league/tick! s fim)))
    (let [save (ports/get-save s chat "ash" "a")]
      (is (= 50 (:coins save)))
      (is (some #{"Mestre dos Ginásios"} (:gym-titles save))))))

(deftest contencao-nao-duplica-snapshot
  (let [s (fresh-store!)
        chat "chat-roll"
        agora 1764558000000]
    (trainer/bootstrap! s)
    (trainer/create-trainer! s {:chat-id chat :player-id "ash"})
    (doseq [n ["A" "B" "C"]]
      (collection/adicionar-pokemon! s chat "ash" (mon n ["rock"]) 80 nil))
    (ocupar! s chat "ash" "roll-ocupa" agora)
    (let [n (count (ports/list-collection s chat "ash" "a"))
          fence (long (:fence-generation (ports/get-player s chat "ash") 0))]
      (with-redefs [gym/challenges-enabled? (constantly false)]
        (is (= :gym_challenges_disabled
               (try
                 (tx/start-gym-challenge!
                  s {:chat-id chat :player-id "ash" :save-id "a"
                     :fence-generation fence :operation-id "roll-desafio"
                     :gym-id "pedra" :modo "territorio" :candidates []})
                 :ok
                 (catch Exception ex (err/error-code ex))))))
      (is (= n (count (ports/list-collection s chat "ash" "a"))))
      (league/abandon!
       s (writer/freeze-writer s chat "ash")
       {:operation-id "roll-sai" :gym-id "pedra" :nome "Ash" :agora agora})
      (is (= n (count (ports/list-collection s chat "ash" "a")))))))

(deftest raid-com-defensor-nao-altera-ocupacao
  (let [s (fresh-store!)
        chat "chat-raid-def"
        agora 1764558000000]
    (trainer/bootstrap! s)
    (trainer/create-trainer! s {:chat-id chat :player-id "ash"})
    (doseq [n ["A" "B" "C"]]
      (collection/adicionar-pokemon! s chat "ash" (mon n ["rock"]) 80 nil))
    (ocupar! s chat "ash" "raid-ocupa" agora)
    (let [antes (gym-app/get-occupation s chat "pedra")
          ids (mapv :id-pokemon (ports/list-collection s chat "ash" "a"))
          fence (long (:fence-generation (ports/get-player s chat "ash") 0))
          chefe {:nome "Onix" :hp 30 :ataque 5 :defesa 5 :atq-esp 5 :def-esp 5
                 :veloc 5 :tipos ["rock"] :nivel 5
                 :golpes [{:nome-exibicao "Tackle" :tipo "normal" :poder 40 :classe :fisico}]}]
      (tx/open-raid!
       s {:chat-id chat :player-id "ash" :save-id "a" :fence-generation fence
          :operation-id "raid-abre" :raid-id "raid-defensor" :ginasio "agua"
          :chefe chefe :agora-ms agora})
      (tx/join-raid!
       s {:chat-id chat :player-id "ash" :save-id "a" :fence-generation fence
          :operation-id "raid-entra" :raid-id "raid-defensor"
          :collection-index 0 :nome "Ash" :agora-ms agora})
      (let [depois (gym-app/get-occupation s chat "pedra")]
        (is (= ids (mapv :id-pokemon (ports/list-collection s chat "ash" "a"))))
        (is (= (:desde antes) (:desde depois)))
        (is (= (:motivacao antes) (:motivacao depois)))
        (is (= (:team-edn antes) (:team-edn depois)))
        (is (= (:custodia antes) (:custodia depois)))))))

(deftest temporada-legada-encerra-a-meia-noite-em-sao-paulo
  (let [s (fresh-store!)
        chat "chat-fuso"
        epoch (fn [iso] (.toEpochMilli (java.time.Instant/parse iso)))
        week "2026-12-07"
        fim-sp (epoch "2026-12-14T03:00:00Z")
        fim-antigo (epoch "2026-12-14T04:00:00Z")
        legado {:chat-id chat :week week :closed? false :ranking {}
                :inicio-ms (epoch "2026-12-07T04:00:00Z") :fim-ms fim-antigo}]
    (trainer/bootstrap! s)
    (d/transact (:conn s)
                {:tx-data [{:gym-season/key (str chat "|" week)
                            :gym-season/chat-id chat :gym-season/week week
                            :gym-season/state-edn (pr-str legado)
                            :gym-season/revision 1 :gym-season/closed? false}]})
    (is (= (assoc legado :fim-ms fim-sp :inicio-ms (epoch "2026-12-07T03:00:00Z"))
           (:estado (league/get-gym-season s chat (dec fim-sp)))))
    (is (empty? (:processed (league/tick! s (dec fim-sp)))))
    (is (= [{:chat-id chat :week week}]
           (mapv #(select-keys % [:chat-id :week]) (:processed (league/tick! s fim-sp)))))
    (is (= "2026-12-14" (:week (league/get-gym-season s chat fim-sp))))
    (is (empty? (:processed (league/tick! s fim-antigo))))
    (is (= fim-antigo (:fim-ms (gym/ajustar-calendario-temporada (assoc legado :closed? true)))))))

(deftest virada-de-dois-territorios-nao-deixa-contador-fantasma
  (let [s (fresh-store!) chat "grupo-267" player "ash" agora 1764558000000]
    (trainer/bootstrap! s)
    (trainer/create-trainer! s {:chat-id chat :player-id player})
    (doseq [n ["A" "B" "C"]]
      (collection/adicionar-pokemon! s chat player (mon n ["rock" "water"]) 80 nil))
    (gym-app/set-gym-team! s chat player [0 1 2])
    (gym-app/resolve-challenge!
     s chat player {:operation-id "267-insignia" :gym-id "pedra" :venceu? true
                    :dia "2026-12-01" :indices [0 1 2] :participacao {0 1}
                    :pedra-roll 99 :nome "Ash" :modo "insignia" :agora agora})
    (doseq [gid ["pedra" "agua"]]
      (gym-app/resolve-challenge!
       s chat player {:operation-id (str "267-" gid) :gym-id gid :venceu? true
                      :dia "2026-12-01" :indices [0 1 2] :participacao {0 1}
                      :pedra-roll 99 :nome "Ash" :modo "territorio" :agora agora}))
    (is (= 2 (count (ports/list-gym-occupations-for-player s chat player))))
    (is (= 2 (:gym-defense-count (reads/gyms-overview s chat player {}))))
    (let [fim (:fim-ms (gym/semana-territorial agora))]
      (is (= 1 (count (:processed (league/tick! s fim)))))
      (is (empty? (ports/list-gym-occupations-for-player s chat player)))
      (is (every? #(nil? (:ocupacao %)) (:gyms (reads/gyms-overview s chat player {}))))
      (is (= 0 (:gym-defense-count (reads/gyms-overview s chat player {}))))
      (is (= 0 (:player/gym-defense-count (d/pull (d/db (:conn s)) '[*]
                                                    [:player/key (str chat "|" player)]))))
      (is (empty? (:processed (league/tick! s (+ fim 1000))))))))

(deftest contagem-real-isola-grupo-e-save-e-rejeita-underflow
  (let [s (fresh-store!) chat "grupo-267-a" outro-grupo "grupo-267-b"
        player "ash" agora 1764558000000
        count-ui (fn [g p] (:gym-defense-count (reads/gyms-overview s g p {})))
        cache! (fn [g p n]
                 (d/transact (:conn s)
                             {:tx-data [[:db/add [:player/key (str g "|" p)]
                                         :player/gym-defense-count n]]}))
        raw (fn [g p] (:player/gym-defense-count
                       (d/pull (d/db (:conn s)) '[*] [:player/key (str g "|" p)])))
        win! (fn [g gid modo suffix]
               (gym-app/resolve-challenge!
                s g player {:operation-id (str g "-" gid "-" modo "-" suffix)
                            :gym-id gid :venceu? true :dia "2026-12-01"
                            :indices [0 1 2] :participacao {0 1}
                            :pedra-roll 99 :nome "Ash" :modo modo :agora agora}))
        error-code (fn [f] (try (f) :ok (catch Exception ex (err/error-code ex))))]
    (trainer/bootstrap! s)
    (doseq [g [chat outro-grupo]]
      (trainer/create-trainer! s {:chat-id g :player-id player})
      (doseq [[n tipos] [["A" ["rock" "water"]] ["B" ["water" "electric"]] ["C" ["rock" "electric"]]]]
        (collection/adicionar-pokemon! s g player (mon n tipos) 80 nil))
      (gym-app/set-gym-team! s g player [0 1 2]))
    (trainer/create-trainer! s {:chat-id chat :player-id "misty"})
    (win! outro-grupo "pedra" "territorio" "b")
    ;; Contador antigo alto no grupo A e outro grupo ocupado não impedem troca A/B.
    (cache! chat player 1)
    (is (= 0 (count-ui chat player)))
    (is (= 1 (count-ui outro-grupo player)))
    (let [server (bridge/start! {:store s :port 0 :token "test"})
          client (HttpClient/newHttpClient)]
      (try
        (doseq [[g expected] [[chat 0] [outro-grupo 1]]]
          (let [req (-> (HttpRequest/newBuilder (URI/create
                                                  (str (:base-url server) "/v1/gyms?chatId=" g "&playerId=" player)))
                        (.header "Authorization" "Bearer test")
                        (.header "X-Actor-Player-Id" player)
                        .GET .build)
                res (.send client req (HttpResponse$BodyHandlers/ofString))
                body (json/read-str (.body res))]
            (is (= 200 (.statusCode res)))
            (is (= expected (get-in body ["data" "gymDefenseCount"])))))
        (finally (bridge/stop! server))))
    (is (= :ok (error-code #(trainer/switch-save! s chat player "b"))))
    (is (= 0 (raw chat player)))
    (is (= "b" (ports/active-save-id s chat player)))
    (trainer/switch-save! s chat player "a")
    (doseq [gid ["pedra" "agua"]]
      (win! chat gid "insignia" "unlock")
      (win! chat gid "territorio" "a"))
    (is (= 2 (count-ui chat player)))
    (is (= 0 (count-ui chat "misty")))
    ;; Under-count não abre uma brecha para terceiro território nem troca de save.
    (cache! chat player 0)
    (is (= 2 (count-ui chat player)))
    (is (= :gym_defense_pending (error-code #(trainer/switch-save! s chat player "b"))))
    (is (= :gym_territory_limit (error-code #(win! chat "eletrico" "territorio" "third"))))
    (is (nil? (ports/get-gym-occupation s chat "eletrico")))
    (league/abandon! s (writer/freeze-writer s chat player)
                     {:operation-id "267-abandona" :gym-id "pedra" :agora (+ agora 1000)})
    (is (= 1 (raw chat player)))
    (is (= 1 (count-ui chat player)))
    ;; Ocupação histórica em outro save continua uma posse do treinador/grupo.
    ;; Só a fixture descartável simula a recuperação antiga: não muda a regra do dono.
    (d/transact (:conn s)
                {:tx-data [[:db/add [:gym-occupation/key (str chat "|agua")]
                            :gym-occupation/save-id "b"]]})
    (cache! chat player 0)
    (is (= "b" (get-in (reads/gym-detail s chat player "agua" {}) [:gym :ocupacao :save-id])))
    (is (= 1 (count-ui chat player)))
    (is (= :gym_defense_pending (error-code #(trainer/switch-save! s chat player "b"))))
    (is (= :not_gym_leader
           (error-code #(league/abandon! s (writer/freeze-writer s chat player)
                                        {:operation-id "267-alheio" :gym-id "agua" :agora (+ agora 2000)}))))
    (is (= 1 (count-ui outro-grupo player)))
    (is (= 1 (count-ui chat player)))))
