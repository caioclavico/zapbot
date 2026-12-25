(ns pokemon.tests.gym-m48-test
  "M4.8 — combate 3×3 de ginásio + resolve interno (sem venceu? do cliente)."
  (:require [clojure.string :as str]
            [clojure.test :refer [deftest is testing]]
            [odisseu.persistence.datomic :as persistence]
            [pokemon.application.battle :as battle-app]
            [pokemon.application.bridge-reads :as reads]
            [pokemon.application.bridge-tx :as tx]
            [pokemon.application.collection :as collection]
            [pokemon.application.gym :as gym-app]
            [pokemon.application.ports :as ports]
            [pokemon.application.reward :as reward]
            [pokemon.application.trainer :as trainer]
            [pokemon.domain.battle :as battle]
            [pokemon.domain.errors :as err]
            [pokemon.infrastructure.datomic.store :as store]
            [pokemon.infrastructure.http.bridge :as bridge]
            [pokemon.infrastructure.http.json :as json])
  (:import [java.net URI]
           [java.net.http HttpClient HttpRequest HttpRequest$BodyPublishers
            HttpResponse$BodyHandlers]))

(def ^:private system "odisseu-m48-tests")
(def ^:private storage-rel ".datomic-local/m48-tests")

(defn- fresh-store!
  [db-name]
  (let [client (persistence/client {:system system :storage-dir storage-rel})]
    (persistence/delete-db! client db-name)
    (let [conn (persistence/ensure-db! client db-name)
          s (store/make-store conn)]
      (trainer/bootstrap! s)
      s)))

(defn- mon
  ([nome] (mon nome 80 50))
  ([nome hp atk]
   {:nome nome :hp hp :ataque atk :defesa 40 :atq-esp atk :def-esp 40 :veloc 50
    :tipos ["normal"] :nivel 10
    :golpes [{:nome-exibicao "Investida" :tipo "normal" :poder 40 :classe :fisico
              :slug "tackle"}]}))

(defn- npc
  [nome hp & {:keys [atk] :or {atk 10}}]
  (assoc (mon nome hp atk) :hp-atual hp :status nil))

(defn- boot!
  [s chat player & {:keys [hp atk] :or {hp 200 atk 200}}]
  (trainer/create-trainer! s {:chat-id chat :player-id player})
  (doseq [n ["A" "B" "C"]]
    (collection/adicionar-pokemon! s chat player (mon n hp atk) hp nil)))

(defn- fence
  [s chat player]
  (long (:fence-generation (ports/get-player s chat player) 0)))

(defn- set-team!
  [s chat player]
  (tx/set-gym-team!
   s {:chat-id chat :player-id player :save-id "a"
      :fence-generation (fence s chat player) :indices [0 1 2]}))

(def ^:private hit-rng
  {:accuracy 0 :crit 99 :damage-var 0 :flee 99
   :impede-para 99 :cura-sono 0 :cura-gelo 0 :cura-confusao 0
   :auto-confusao 99 :status 99 :contagio 99})

(defn- start-npc!
  [s chat player op-id npcs]
  (set-team! s chat player)
  (gym-app/start-challenge!
   s chat player
   {:operation-id op-id
    :gym-id "pedra"
    :nome "Ash"
    :dia "2026-10-17"
    ;; Relógio real: idle 300s a partir de agora (evita battle_idle_expired nos turnos).
    :agora (System/currentTimeMillis)
    :candidates npcs}))

(defn- grind-until-done!
  [s chat player tag & {:keys [max-turns] :or {max-turns 60}}]
  (loop [n 0]
    (let [cur (ports/active-battle s chat player)]
      (if (and cur (:active? cur) (< n max-turns))
        (do
          (battle-app/confirm-turn!
           s chat player
           {:operation-id (str tag "-" n)
            :battle-id (:battle-id cur)
            :expected-turn-index (:turn-index cur)
            :action :attack
            :move-index 0
            :rng hit-rng
            :dia "2026-10-17"
            :agora (+ (System/currentTimeMillis) n)
            :pedra-roll 0})
          (recur (inc n)))
        n))))

(deftest dominio-troca-apos-nocaute
  (let [b (battle/create-gym-battle
           {:battle-id "d1" :chat-id "c" :player-id "p" :save-id "a"
            :fence-generation 0 :gym-id "pedra" :gym-nome "Pedra"
            :lider-nome "Brock"
            :team-x [(assoc (mon "A" 50 80) :collection-index 0)
                     (assoc (mon "B" 50 80) :collection-index 1)
                     (assoc (mon "C" 50 80) :collection-index 2)]
            :team-o [(npc "G" 5) (npc "S" 40) (npc "O" 40)]})
        b2 (battle/apply-player-turn b {:action :attack :move-index 0} hit-rng)]
    (is (true? (:active? b2)))
    (is (= "S" (get-in b2 [:pokemons :o :nome])))
    (is (= 1 (count (get-in b2 [:reservas :o]))))
    (is (pos? (get-in b2 [:participacao :x 0] 0)))))

(deftest combate-completo-vitoria-e-insignia-unica
  (let [s (fresh-store! "g48-win")
        chat "chat-win"
        player "ash"]
    (boot! s chat player)
    (start-npc! s chat player "start-win"
                [(npc "Geodude" 5) (npc "Sandshrew" 5) (npc "Onix" 5)])
    (is (= :gym (:kind (ports/active-battle s chat player))))
    (grind-until-done! s chat player "turn-w")
    (is (nil? (ports/active-battle s chat player)))
    (let [save (ports/get-save s chat player "a")
          ocup (ports/get-gym-occupation s chat "pedra")]
      (is (= "2026-10-17" (get (:ginasios save) "pedra")))
      (is (some? ocup))
      (is (= player (:pid ocup)))
      (is (= 0 (:coins save 0))))
    ;; Start idempotente: não reabre batalha nem dobra recompensa.
    (let [coins-antes (:coins (ports/get-save s chat player "a"))
          dup (gym-app/start-challenge!
               s chat player
               {:operation-id "start-win"
                :gym-id "pedra"
                :nome "Ash"
                :dia "2026-10-17"
                :agora 1000
                :candidates [(npc "Geodude" 5) (npc "Sandshrew" 5) (npc "Onix" 5)]})]
      (is (true? (:duplicate dup)))
      (is (= coins-antes (:coins (ports/get-save s chat player "a"))))
      (is (nil? (ports/active-battle s chat player))))))

(deftest golpe-final-com-recuo-e-subida-de-nivel-grava-hp-uma-vez
  (let [s (fresh-store! "g48-final-recoil")
        chat "chat-final-recoil"
        player "ash"]
    (trainer/create-trainer! s {:chat-id chat :player-id player})
    (collection/adicionar-pokemon!
     s chat player
     (-> (mon "A" 200 200)
         (assoc :xp-desde-nivel 8)
         (update :golpes #(mapv (fn [g] (assoc g :slug "head-charge" :nome-exibicao "Investida de Cabeça" :recuo 25 :poder 160)) %)))
     200 nil)
    (doseq [n ["B" "C"]]
      (collection/adicionar-pokemon! s chat player (mon n 200 200) 200 nil))
    (set-team! s chat player)
    (gym-app/start-challenge!
     s chat player {:operation-id "g48-final-recoil-start" :gym-id "pedra"
                    :modo "insignia" :nome "Ash" :agora (System/currentTimeMillis)
                    :dia "2026-10-17"
                    :candidates [(npc "Geodude" 8) (npc "Sandshrew" 8) (npc "Onix" 8)]})
    (let [attack! (fn [i]
                    (let [b (ports/active-battle s chat player)]
                      (battle-app/confirm-turn!
                       s chat player
                       {:operation-id (str "g48-final-recoil-turn-" i)
                        :battle-id (:battle-id b) :expected-turn-index (:turn-index b)
                        :action :attack :move-index 0 :rng hit-rng
                        :agora (System/currentTimeMillis) :pedra-roll 0 :dia "2026-10-17"})))
          _ (attack! 0)
          _ (attack! 1)
          antes (ports/list-collection s chat player "a")
          resultado (attack! 2)
          depois (ports/list-collection s chat player "a")
          a (first antes)
          b (first depois)]
      (is (= :win (get-in resultado [:battle :outcome])))
      (is (< (get-in resultado [:battle :hp :x]) (:hp-atual a)) "recuo alterou HP na jogada final")
      (is (< (:nivel a) (:nivel b)) "XP do ginásio aplicado")
      (is (= (+ (get-in resultado [:battle :hp :x]) (- (:hp b) (:hp a)))
             (:hp-atual b))
          "HP salvo inclui recuo e crescimento correto, sem gravar duas vezes")
      (is (= (rest antes) (rest depois)) "reservas não recebem XP ou HP")
      (is (= "2026-10-17" (get (:ginasios (ports/get-save s chat player "a")) "pedra"))))))

(deftest derrota-sem-ocupacao
  (let [s (fresh-store! "g48-lose")
        chat "chat-lose"
        player "ash"]
    (boot! s chat player :hp 5 :atk 5)
    (start-npc! s chat player "start-lose"
                [(npc "Geodude" 200 :atk 200)
                 (npc "Sandshrew" 200 :atk 200)
                 (npc "Onix" 200 :atk 200)])
    (grind-until-done! s chat player "turn-l")
    (is (nil? (ports/active-battle s chat player)))
    (is (nil? (ports/get-gym-occupation s chat "pedra")))
    (is (nil? (get (:ginasios (ports/get-save s chat player "a")) "pedra")))
    ;; Derrota imediata: base +4 PE (+2 por nocaute causado, se houver).
    (is (>= (:pe-ginasios (ports/get-save s chat player "a") 0) 4))))

(deftest cliente-nao-forja-vitoria-via-resolve-whatsapp
  "resolve-challenge! existe para harness; bridge WhatsApp não o expõe.
  Vitória só via outcome do motor após turnos."
  (let [s (fresh-store! "g48-forge")
        chat "chat-forge"
        player "ash"]
    (boot! s chat player)
    (set-team! s chat player)
    ;; Harness ainda pode chamar resolve (M3.5) — mas o caminho Node não manda venceu?.
    (let [r (gym-app/resolve-challenge!
             s chat player
             {:operation-id "forge-win" :gym-id "pedra" :venceu? true
              :dia "2026-10-17" :indices [0 1 2] :pedra-roll 0 :nome "Ash"
              :participacao {0 1} :agora 1000})]
      (is (true? (:venceu? r)))
      (is (= :primeira (:premio r))))
    (is (true? (:desafio-habilitado (reads/gyms-overview s chat player {}))))))

(deftest retry-turno-idempotente
  (let [s (fresh-store! "g48-retry")
        chat "chat-retry"
        player "ash"]
    (boot! s chat player)
    (start-npc! s chat player "start-r"
                [(npc "Geodude" 80) (npc "Sandshrew" 80) (npc "Onix" 80)])
    (let [cur (ports/active-battle s chat player)
          req {:operation-id "same-turn"
               :battle-id (:battle-id cur)
               :expected-turn-index 0
               :action :attack
               :move-index 0
               :rng hit-rng}
          a (battle-app/confirm-turn! s chat player req)
          b (battle-app/confirm-turn! s chat player req)]
      (is (false? (:duplicate a)))
      (is (true? (:duplicate b)))
      (is (= 1 (:turn-index (ports/active-battle s chat player)))))))

(deftest concorrencia-stale-turn
  (let [s (fresh-store! "g48-stale")
        chat "chat-stale"
        player "ash"]
    (boot! s chat player)
    (start-npc! s chat player "start-s"
                [(npc "Geodude" 80) (npc "Sandshrew" 80) (npc "Onix" 80)])
    (let [cur (ports/active-battle s chat player)
          _ (battle-app/confirm-turn!
             s chat player
             {:operation-id "t0" :battle-id (:battle-id cur)
              :expected-turn-index 0 :action :attack :move-index 0 :rng hit-rng})
          code (try
                 (battle-app/confirm-turn!
                  s chat player
                  {:operation-id "t-stale" :battle-id (:battle-id cur)
                   :expected-turn-index 0 :action :attack :move-index 0 :rng hit-rng})
                 (catch Exception ex (err/error-code ex)))]
      (is (= :stale_turn_index code)))))

(deftest bloqueia-ativar-save-durante-batalha
  (let [s (fresh-store! "g48-fence")
        chat "chat-fence"
        player "ash"]
    (boot! s chat player)
    (start-npc! s chat player "start-f"
                [(npc "Geodude" 80) (npc "Sandshrew" 80) (npc "Onix" 80)])
    (let [code (try
                 (trainer/switch-save! s chat player "b")
                 (catch Exception ex (err/error-code ex)))]
      (is (= :battle_pending code)))))

(deftest reinicio-preserva-batalha
  (let [db "g48-persist"
        s (fresh-store! db)
        chat "chat-p"
        player "ash"]
    (boot! s chat player)
    (start-npc! s chat player "start-p"
                [(npc "Geodude" 80) (npc "Sandshrew" 80) (npc "Onix" 80)])
    (let [bid (:battle-id (ports/active-battle s chat player))
          client (persistence/client {:system system :storage-dir storage-rel})
          conn (persistence/ensure-db! client db)
          s2 (doto (store/make-store conn) trainer/bootstrap!)
          b2 (ports/active-battle s2 chat player)]
      (is (= bid (:battle-id b2)))
      (is (= :gym (:kind b2)))
      (is (true? (:active? b2))))))

(deftest ab-a-apos-derrota
  "Após derrota (sem ocupação) A↔B↔A funciona; vitória com ocupação bloqueia A↔B."
  (let [s (fresh-store! "g48-ab")
        chat "chat-ab"
        player "ash"]
    (boot! s chat player :hp 5 :atk 5)
    (start-npc! s chat player "start-ab-lose"
                [(npc "Geodude" 200 :atk 200)
                 (npc "Sandshrew" 200 :atk 200)
                 (npc "Onix" 200 :atk 200)])
    (grind-until-done! s chat player "tab-l")
    (is (nil? (ports/active-battle s chat player)))
    (let [r (trainer/switch-save! s chat player "b")]
      (is (= "b" (get-in r [:player :active-save-id]))))
    (let [r2 (trainer/switch-save! s chat player "a")]
      (is (= "a" (get-in r2 [:player :active-save-id]))))
    ;; Vitória ocupa e bloqueia alternância (defesa pendente).
    (boot! s "chat-ab2" "misty")
    (start-npc! s "chat-ab2" "misty" "start-ab-win"
                [(npc "Geodude" 5) (npc "Sandshrew" 5) (npc "Onix" 5)])
    (grind-until-done! s "chat-ab2" "misty" "tab-w")
    (is (some? (ports/get-gym-occupation s "chat-ab2" "pedra")))
    (let [code (try
                 (trainer/switch-save! s "chat-ab2" "misty" "b")
                 (catch Exception ex (err/error-code ex)))]
      (is (= :gym_defense_pending code)))))

(deftest nocaute-recolhe-status-persistido
  "Nocaute zera HP e deve retrair :pokemon/status — não só atualizar o EDN da batalha."
  (let [db "g48-faint-status"
        s (fresh-store! db)
        chat "chat-fs"
        player "ash"]
    (boot! s chat player :hp 5 :atk 5)
    (doseq [i [0 1 2]]
      (collection/atualizar-hp-status! s chat player i 5 "envenenado"))
    (is (every? #(= "envenenado" (:status %)) (ports/list-collection s chat player "a")))
    (start-npc! s chat player "start-fs"
                [(npc "Geodude" 200 :atk 200)
                 (npc "Sandshrew" 200 :atk 200)
                 (npc "Onix" 200 :atk 200)])
    (grind-until-done! s chat player "tfs")
    (is (nil? (ports/active-battle s chat player)))
    (let [col (ports/list-collection s chat player "a")]
      (is (every? zero? (map :hp-atual col)))
      (is (every? nil? (map :status col))))
    (let [client (persistence/client {:system system :storage-dir storage-rel})
          conn (persistence/ensure-db! client db)
          s2 (doto (store/make-store conn) trainer/bootstrap!)
          col2 (ports/list-collection s2 chat player "a")]
      (is (every? zero? (map :hp-atual col2)))
      (is (every? nil? (map :status col2))))))

(deftest cura-status-sem-mudar-hp-emite-retract
  "Cura com HP igual ainda precisa de TX; o retract usa o status anterior persistido."
  (let [colecao [{:id-pokemon "p1" :collection-index 0 :hp-atual 80 :status "adormecido"}
                 {:id-pokemon "p2" :collection-index 1 :hp-atual 80 :status nil}]
        battle {:fainted-x #{}
                :indices-ativos {:x 0}
                :hp {:x 80}
                :status {:x nil}}
        txs (vec (#'store/gym-battle-hp-txs colecao battle))]
    (is (some #{[:db/retract [:pokemon/id-pokemon "p1"] :pokemon/status "adormecido"]} txs))
    (is (not-any? (fn [op]
                    (and (vector? op)
                         (= :db/add (first op))
                         (= [:pokemon/id-pokemon "p2"] (second op))))
                  txs))))

(defn- fat-historico
  "Histórico V1 ~1.8KiB — cabe em :pokemon/historico-golpes-edn."
  []
  (into {}
        (for [i (range 18)]
          [(keyword (str "g" i))
           {:slug (str "move-hist-" i)
            :nome (str "GolpeHist" i)
            :tipo "rock"
            :poder (+ 10 i)
            :detalhe (apply str (repeat 70 "x"))}])))

(defn- fat-mon
  [nome]
  (assoc (mon nome 120 90)
         :historico-golpes (fat-historico)
         :golpes-oferecidos [{:slug "offer" :pad (apply str (repeat 40 "o"))}]
         :golpes-removidos [{:slug "rem" :pad (apply str (repeat 40 "r"))}]
         :imagem (apply str (repeat 80 "I"))
         :imagem-shiny (apply str (repeat 80 "S"))
         :hp-atual 120
         :golpes (mapv (fn [i]
                         {:slug (str "atk-" i)
                          :nome-exibicao (str "AtaqueRochaLongo" i)
                          :tipo "rock" :poder 70 :classe :fisico
                          :descricao (apply str (repeat 80 "d"))})
                       (range 4))))

(deftest gym-state-edn-slim-reservas-evita-item-too-large
  "Regressão prod Ginásio Pedra: encode só slimava pokemons x/o;
   reservas 3×3 com historico V1 → ~14KiB > 4000."
  (testing "estado cru com 6 históricos excede limite; encode-state-edn cabe"
    (let [fat-x (mapv #(assoc (fat-mon (str "X" %)) :collection-index %) (range 3))
          fat-o (mapv #(fat-mon (str "O" %)) (range 3))
          ;; Simula pré-patch: create sem slim + reservas gordas
          raw {:battle-id "gym-fat" :kind :gym :gym-id "pedra" :gym-nome "Pedra"
               :save-id "recovery-v1" :fence-generation 2
               :pokemons {:x (first fat-x) :o (first fat-o)}
               :hp {:x 120 :o 120} :status {:x nil :o nil}
               :reservas {:x (mapv (fn [p] {:collection-index (:collection-index p)
                                            :pokemon (dissoc p :collection-index)})
                                   (rest fat-x))
                          :o (vec (rest fat-o))}
               :turn-index 0 :phase :active :active? true
               :team-x-indices [0 1 2]}
          raw-bytes (count (pr-str raw))
          encoded (battle/encode-state-edn raw)
          decoded (battle/decode-compact-edn encoded)
          rx0 (get-in decoded [:reservas :x 0 :pokemon])
          ro0 (get-in decoded [:reservas :o 0])]
      (is (> raw-bytes 4000) (str "fixture gym deve exceder; got " raw-bytes))
      (is (>= raw-bytes 10000) (str "espelha ordem de grandeza prod (~14k); got " raw-bytes))
      (is (<= (count encoded) 4000) (str "encoded=" (count encoded)))
      (is (nil? (get-in decoded [:pokemons :x :historico-golpes])))
      (is (nil? (:historico-golpes rx0)))
      (is (nil? (:historico-golpes ro0)))
      (is (nil? (get-in decoded [:pokemons :x :id-pokemon])) "allowlist drop id")
      (is (seq (:golpes (get-in decoded [:pokemons :x]))) "golpes combate ok")
      (is (= 1 (:collection-index (get-in decoded [:reservas :x 0]))))
      ;; Compact path: se plain > 4000, prefixo gzip deve round-trip via decode.
      (when (str/starts-with? (str encoded) "odisseu.gz;")
        (is (map? decoded))
        (is (= :gym (:kind decoded))))))

  (testing "start-challenge recovery-v1 fence≥2 + time 3 gordos persiste Pedra"
    (let [s (fresh-store! "g48-fat-pedra")
          chat "chat-fat-gym"
          player "ash"]
      (trainer/create-trainer! s {:chat-id chat :player-id player})
      (ports/create-save! s chat player "recovery-v1")
      (trainer/switch-save! s chat player "recovery-v1")
      (doseq [n ["A" "B" "C"]]
        (collection/adicionar-pokemon! s chat player (fat-mon n) 120 nil))
      ;; Eleva fence como activate prod.
      (trainer/switch-save! s chat player "a")
      (trainer/switch-save! s chat player "recovery-v1")
      (let [w-fence (long (:fence-generation (ports/get-player s chat player) 0))
            _ (is (>= w-fence 2))
            col0 (ports/list-collection s chat player "recovery-v1")
            _ (is (= 3 (count col0)))
            hist0 (count (pr-str (:historico-golpes (first col0))))
            _ (is (> hist0 1500))
            _ (tx/set-gym-team!
               s {:chat-id chat :player-id player :save-id "recovery-v1"
                  :fence-generation w-fence :indices [0 1 2]})
            save0 (ports/get-save s chat player "recovery-v1")
            rev0 (long (:revision save0 0))
            t0 (System/currentTimeMillis)
            result (gym-app/start-challenge!
                    s chat player
                    {:operation-id "fat-pedra-1"
                     :gym-id "pedra"
                     :nome "Ash"
                     :dia "2026-10-17"
                     :agora t0
                     :candidates [(npc "Geodude" 5) (npc "Sandshrew" 5) (npc "Onix" 5)]})
            battle (ports/active-battle s chat player)
            col1 (ports/list-collection s chat player "recovery-v1")
            save1 (ports/get-save s chat player "recovery-v1")
            enc-bytes (count (battle/encode-state-edn battle))]
        (is (some? (:battle-id result)))
        (is (= :gym (:kind battle)))
        (is (= "pedra" (:gym-id battle)))
        (is (= (inc rev0) (long (:revision save1 0))) "CAS avançou — tx completa")
        (is (= 3 (count col1)) "coleção não truncada")
        (is (seq (:historico-golpes (first col1))) "histórico canônico intacto")
        (is (nil? (get-in battle [:pokemons :x :historico-golpes])))
        (is (nil? (get-in battle [:reservas :x 0 :pokemon :historico-golpes])))
        (is (some? (get-in battle [:pokemons :x :imagem])) "ativo mantém sprite")
        ;; Reservas também guardam URL de sprite — sem isso o WA mostra caixa preta no switch.
        (is (some? (get-in battle [:reservas :x 0 :pokemon :imagem])) "reserva mantém sprite")
        (is (<= enc-bytes 4000) (str "state-edn=" enc-bytes))
        ;; Turno após encode compacto não pode cair em mission_event_identity_conflict.
        (battle-app/confirm-turn!
         s chat player
         {:operation-id "fat-pedra-t0"
          :battle-id (:battle-id battle)
          :expected-turn-index 0
          :action :attack :move-index 0 :rng hit-rng
          :dia "2026-10-17" :agora (+ t0 1000)})
        (is (some? (ports/active-battle s chat player)))
        (grind-until-done! s chat player "fat-pedra-w")
        (is (nil? (ports/active-battle s chat player)))
        (is (= "2026-10-17" (get (:ginasios (ports/get-save s chat player "recovery-v1")) "pedra")))
        ;; Vitória grava snapshot. A coleção original permanece.
        (is (= 3 (count (ports/list-collection s chat player "recovery-v1"))))
        (let [ocup (ports/get-gym-occupation s chat "pedra")
              team-edn (battle/encode-gym-team-edn (:time ocup))]
          (is (= 3 (count (:time ocup))))
          (is (<= (count team-edn) 4000) (str "team-edn=" (count team-edn)))
          (is (nil? (:historico-golpes (first (:time ocup)))))))))

  (testing "falha explícita datomic_value_too_large sem batalha parcial"
    (with-redefs [battle/encode-state-edn
                  (fn [_]
                    (throw (err/error :datomic_value_too_large
                                      {:attr :battle/state-edn
                                       :bytes 14503
                                       :limit 4000})))]
      (let [s (fresh-store! "g48-too-large")
            chat "chat-tl"
            player "ash"]
        (boot! s chat player)
        (let [code (try
                     (start-npc! s chat player "tl-1"
                                 [(npc "Geodude" 5) (npc "Sandshrew" 5) (npc "Onix" 5)])
                     :ok
                     (catch Exception ex (err/error-code ex)))]
          (is (= :datomic_value_too_large code))
          (is (nil? (ports/active-battle s chat player)) "sem batalha parcial")
          (is (nil? (get (:ginasios (ports/get-save s chat player "a")) "pedra")))
          (is (= 3 (count (ports/list-collection s chat player "a")))))))))

(deftest ginasio-npc-pocoes-e-cura-http-atomicos
  (let [s (fresh-store! "gym-261-itens")
        chat "grupo-261" player "ash" outro "misty"
        _ (trainer/create-trainer! s {:chat-id chat :player-id player})
        _ (doseq [[i n] (map-indexed vector ["A" "B" "C"])]
            (collection/adicionar-pokemon! s chat player (mon n 300 100)
                                         (if (zero? i) 150 300)
                                         (when (zero? i) "adormecido")))
        _ (boot! s chat outro)
        _ (doseq [[pid items] [[player ["despertar" "paralisia" "pocao" "pocao-maxima"]]
                               [outro ["pocao"]]]
                  item items]
            (reward/admin-seed-reward! s {:operation-id (str "261-seed-" pid "-" item)
                                         :chat-id chat :player-id pid :save-id "a"
                                         :item {:item-id item :qty 1}}))
        _ (set-team! s chat player)
        ctx {:chat-id chat :player-id player :save-id "a"
             :fence-generation (fence s chat player)}
        server (bridge/start! {:store s :port 0 :token "test" :allow-test-rng true})
        client (HttpClient/newHttpClient)
        post! (fn [path body]
                (let [req (-> (HttpRequest/newBuilder (URI/create (str (:base-url server) path)))
                              (.header "Authorization" "Bearer test")
                              (.header "X-Actor-Player-Id" (:player-id body))
                              (.POST (HttpRequest$BodyPublishers/ofString (json/write-str body)))
                              .build)
                      res (.send client req (HttpResponse$BodyHandlers/ofString))]
                  [(.statusCode res) (json/read-str (.body res))]))
        qty (fn [pid item]
              (or (some #(when (= item (:item-id %)) (:qty %))
                        (ports/list-inventory s chat pid "a")) 0))
        rng (assoc hit-rng :cura-sono 99 :impede-para 0
                           :cura-confusao 99 :auto-confusao 0 :accuracy 99)
        turn! (fn [req] (post! "/v1/battles/turn" req))]
    (try
      (let [[code start] (post! "/v1/gyms/challenge"
                                (merge ctx {:operation-id "npc-261" :gym-id "pedra" :modo "insignia"
                                            :candidates [(npc "N1" 300) (npc "N2" 300) (npc "N3" 300)]}))
            _ (is (= 200 code) (pr-str start))
            bid (get-in start ["data" "battleId"])
            base (merge ctx {:battle-id bid :action "item" :rng rng})
            wrong (merge base {:operation-id "261-wrong" :expected-turn-index 0 :item-id "paralisia"})
            cure (merge base {:operation-id "261-cura" :expected-turn-index 0 :item-id "despertar"})
            foreign (merge base {:player-id outro :fence-generation (fence s chat outro)
                                 :operation-id "261-other" :expected-turn-index 0 :item-id "pocao"})]
        (is (= "adormecido" (get-in start ["data" "battle" "status" "x"])))
        (is (not= 200 (first (turn! foreign))))
        (is (= 1 (qty outro "pocao")))
        (is (= 0 (:turn-index (ports/active-battle s chat player))))
        (let [[code body] (turn! wrong)]
          (is (not= 200 code) (pr-str body))
          (is (= "wrong_status_item" (get-in body ["error" "code"])))
          (is (= 1 (qty player "paralisia"))))
        (let [[code body] (turn! cure)]
          (is (= 200 code) (pr-str body))
          (is (= "adormecido" (get-in body ["data" "battle" "lastAction" "statusCleared"])))
          (is (nil? (get-in body ["data" "battle" "status" "x"])))
          (is (= 1 (get-in body ["data" "battle" "turnIndex"])))
          (is (= 0 (qty player "despertar")))
          (is (true? (get-in (second (turn! cure)) ["data" "duplicate"])))
          (is (not= 200 (first (turn! (assoc cure :player-id outro
                                            :fence-generation (fence s chat outro))))))
          (is (= 1 (:turn-index (ports/active-battle s chat player)))))
        (let [req (merge base {:operation-id "261-pocao" :expected-turn-index 1 :item-id "pocao"})
              [code body] (turn! req)
              last-action (get-in body ["data" "battle" "lastAction"])]
          (is (= 200 code) (pr-str body))
          (is (= (min (get last-action "hpMax")
                      (+ (get last-action "hpAntes")
                         (long (Math/floor (* 0.4 (get last-action "hpMax"))))))
                 (get last-action "hpDepois")))
          (is (= "pocao" (get last-action "itemId")))
          (is (= 0 (qty player "pocao")))
          (is (= 2 (:turn-index (ports/active-battle s chat player))))
          (is (true? (get-in (second (turn! req)) ["data" "duplicate"])))
          (is (not= 200 (first (turn! (assoc req :operation-id "261-stale"))))))
        (let [req (merge base {:operation-id "261-maxima" :expected-turn-index 2 :item-id "pocao-maxima"})
              [code body] (turn! req)
              la (get-in body ["data" "battle" "lastAction"])]
          (is (= 200 code) (pr-str body))
          (is (= (get la "hpMax") (get la "hpDepois")))
          (is (= "pocao-maxima" (get la "itemId")))
          (is (= 0 (qty player "pocao-maxima")))
          (is (= 3 (:turn-index (ports/active-battle s chat player))))
          (is (true? (get-in (second (turn! req)) ["data" "duplicate"])))))
      (finally (bridge/stop! server)))))

(deftest cura-de-status-nao-e-impedida-pelo-proprio-status
  (let [p (assoc (mon "A" 300 50) :hp-atual 300 :collection-index 0)
        q (assoc (mon "B" 300 50) :hp-atual 300)
        pvp (-> (battle/create-pvp-challenge
                 {:battle-id "pvp-261" :chat-id "c" :player-id "p"
                  :save-id "a" :fence-generation 0 :pokemon-x p :hp-x 300})
                (battle/accept-pvp-challenge
                 {:player-id "o" :save-id "a" :fence-generation 0 :pokemon-o q :hp-o 300})
                (assoc :vez :x))
        gym (battle/create-gym-battle
             {:battle-id "gym-261" :chat-id "c" :player-id "p" :save-id "a"
              :fence-generation 0 :gym-id "pedra" :team-x
              [p (assoc p :collection-index 1) (assoc p :collection-index 2)]
              :team-o [q q q]})
        rng {:accuracy 99 :cura-sono 99 :impede-para 0 :cura-confusao 99
             :auto-confusao 0 :cura-gelo 99}]
    (doseq [[status item] [[:adormecido "despertar"] [:paralisado "paralisia"]
                           [:confuso "persim"] [:congelado "degelo"]]]
      (let [req {:action :item :item-id item}
            b (battle/apply-player-turn (assoc-in gym [:status :x] status) req rng)
            x (battle/apply-pvp-turn (assoc-in pvp [:status :x] status) :x req rng)]
        (is (nil? (get-in b [:status :x])))
        (is (= (name status) (get-in b [:last-action :status-cleared])))
        (is (= 1 (:turn-index b)))
        (is (nil? (get-in x [:status :x])))
        (is (= (name status) (get-in x [:last-action :status-cleared])))
        (is (= 1 (:turn-index x)))
        (is (= :o (:vez x)))))
    ;; O gate continua aplicável a ataque/poção — sem alteração de balanceamento.
    (let [b (battle/apply-player-turn (assoc-in gym [:status :x] :adormecido)
                                     {:action :item :item-id "pocao"} rng)]
      (is (true? (get-in b [:last-action :impedido?]))))))
