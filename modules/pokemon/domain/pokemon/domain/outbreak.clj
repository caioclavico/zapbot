(ns pokemon.domain.outbreak
  "Seleção de destaques em uma janela de caça. Não altera raridade nem captura."
  (:require [pokemon.domain.rarity :as rarity]))

(def duration-ms (* 6 60 60 1000))
(def chance 25)

;; Duas listas disjuntas por tema: nem empates nem mudanças nas capturas
;; permitem que uma espécie volte na próxima ocorrência desse tema.
(def themes
  [{:id "agua" :emoji "🌊" :nome "Festival das Águas"
    :lanes [["poliwag" "shellder" "psyduck" "horsea" "tentacool" "goldeen" "seaking" "staryu"]
            ["magikarp" "wooper" "marill" "finneon" "buizel" "wingull" "pelipper" "totodile"]]}
   {:id "eletrico" :emoji "⚡" :nome "Faíscas no Campo"
    :lanes [["magnemite" "mareep" "electrike" "blitzle" "joltik" "pikachu" "shinx" "elekid"]
            ["voltorb" "chinchou" "emolga" "dedenne" "yamper" "pachirisu" "togedemaru" "tynamo"]]}
   {:id "fogo" :emoji "🔥" :nome "Trilha em Chamas"
    :lanes [["vulpix" "ponyta" "numel" "slugma" "fletchinder" "pansear" "litleo" "charmander"]
            ["growlithe" "houndour" "darumaka" "litwick" "salandit" "sizzlipede" "larvesta" "cyndaquil"]]}
   {:id "floresta" :emoji "🌿" :nome "Floresta em Festa"
    :lanes [["oddish" "exeggcute" "hoppip" "budew" "seedot" "sewaddle" "petilil" "chikorita"]
            ["bellsprout" "sunkern" "shroomish" "deerling" "bounsweet" "fomantis" "lombre" "turtwig"]]}
   {:id "caverna" :emoji "🪨" :nome "Ecos da Caverna"
    :lanes [["geodude" "zubat" "diglett" "roggenrola" "drilbur" "whismur" "woobat" "onix"]
            ["sandshrew" "cubone" "sandile" "dwebble" "aron" "nosepass" "sableye" "makuhita"]]}
   {:id "vento" :emoji "💨" :nome "Ventos da Rota"
    :lanes [["pidgey" "spearow" "taillow" "starly" "rookidee" "swablu" "natu" "pikipek"]
            ["hoothoot" "pidove" "ducklett" "rufflet" "vullaby" "doduo" "murkrow" "chatot"]]}])

(defn window-start [ms]
  (* duration-ms (Math/floorDiv (long ms) (long duration-ms))))

(defn eligible-tier
  "Conservador entre os perfis oficiais e o teto de poder da regra legada.
   Exclui espécies sem dados mínimos, lendárias, míticas, Paradox, e épicas."
  [species]
  (let [{:keys [bst-raw taxa-captura has-encounters?] :as row} (rarity/lookup-species species)
        a (when row (rarity/classificar row :oficial-a))
        b (when row (rarity/classificar row :oficial-b))
        allowed #{"comum" "incomum" "raro"}
        ;; Cada um dos seis stats suavizados pode arredondar para cima.
        upper (when bst-raw (+ 6 bst-raw))]
    (when (and (allowed a) (allowed b) (number? taxa-captura) (> taxa-captura 10)
               has-encounters? upper (<= upper 540))
      (cond
        (or (= "raro" a) (= "raro" b) (<= taxa-captura 45) (> upper 480)) "raro"
        (or (= "incomum" a) (= "incomum" b) (<= taxa-captura 120) (> upper 400)) "incomum"
        :else "comum"))))

(defn- rank-by-captures [window counts species]
  (sort-by (fn [s] [(get counts s 0) (hash [window s]) s]) species))

(defn pick
  "Até 4 espécies. Comuns e incomuns são comparados dentro da faixa; raro
   normal só pode ocupar uma vaga e só em uma de cada quatro ocorrências."
  [pool window occurrence counts]
  (let [groups (group-by eligible-tier pool)
        ranked (fn [tier] (rank-by-captures window counts (get groups tier)))
        common (ranked "comum")
        uncommon (ranked "incomum")
        rare (when (#{0 5} (mod occurrence 8)) (first (ranked "raro")))
        target (if rare 3 4)
        normal (take target (distinct (concat (take 2 common) (take 2 uncommon) common uncommon)))]
    (cond-> (vec normal) (and rare (= target (count normal))) (conj rare))))

(defn current [ms counts]
  (let [period (quot (window-start ms) duration-ms)
        turn (Math/floorDiv (long period) (long (count themes)))
        {:keys [id nome emoji lanes]} (nth themes (mod period (count themes)))
        pool (nth lanes (mod turn (count lanes)))]
    {:id id
     :nome nome
     :emoji emoji
     :fim (* (inc period) duration-ms)
     :chance chance
     :especies (pick pool period turn counts)}))
