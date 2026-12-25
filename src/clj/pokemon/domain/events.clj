(ns pokemon.domain.events
  "Eventos temáticos — catálogo + helpers de elegibilidade/bias.
  12.8.0: inativos (flag off + sem janelas).
  12.8.1: ocorrências por chat com janelas; flag POKEMON_THEMATIC_EVENTS_ENABLED."
  (:require [clojure.string :as str]
            [pokemon.domain.profile :as profile]
            [pokemon.domain.raid-gym-theme :as type-theme])
  (:import [java.time Instant]))

(defn thematic-events-enabled?
  "Kill-switch: default false até GO 12.8.1 no piloto."
  []
  (= "true"
     (some-> (System/getenv "POKEMON_THEMATIC_EVENTS_ENABLED")
             str
             str/lower-case
             str/trim)))

;; Famílias fósseis verificáveis (espécies-base oficiais no catálogo 1–9).
(def fossil-family-roots
  #{"omanyte" "kabuto" "aerodactyl" "lileep" "anorith" "cranidos" "shieldon"
    "tirtouga" "archen" "tyrunt" "amaura"})

(def ^:private mission-prizes
  {:facil {:items {"pokebola" 4 "grande-bola" 3 "fruta" 2
                   "ultra-bola" 1 "cartao-presente" 1}
           :candy 2}
   :media {:items {"pokebola" 6 "grande-bola" 5 "fruta" 3
                   "ultra-bola" 2 "cartao-presente" 2}
           :candy 4}
   :dificil {:items {"pokebola" 8 "grande-bola" 7 "fruta" 5
                     "ultra-bola" 4 "cartao-presente" 3}
             :candy 6}})

(defn- with-mission-prize [mission]
  (let [{:keys [items candy]} (mission-prizes (:dificuldade mission))
        family (:familia-doce mission)]
    (cond-> (assoc (dissoc mission :familia-doce)
                   :recompensas (or (:recompensas mission) items)
                   :quantidade-doce (or (:quantidade-doce mission) candy))
      family (assoc :doces {family (or (:quantidade-doce mission) candy)}))))

(def catalog
  "Definições estáveis. Janelas de ocorrência vivem no schedule/ocorrência (não no catálogo)."
  (mapv #(update % :missoes (fn [missions] (mapv with-mission-prize missions)))
     [{:id "festival-dragoes"
      :nome "Festival dos Dragões"
      :emoji "🐉"
      :categoria "especial"
      :tipos-favorecidos #{"dragon"}
      :familias-doce ["dratini" "bagon" "gible" "axew" "deino" "goomy" "jangmo-o" "dreepy" "frigibax"]
      :missoes [{:id "cap-dragao" :nome "Capture Pokémon Dragão" :meta 3 :dificuldade :dificil
                 :objetivo "Capturar 3 Pokémon do tipo Dragão"
                 :acao "captura" :tipos ["dragon"]
                 :familia-doce "dratini"}
                {:id "evo-dragao" :nome "Evolua um Dragão" :meta 1 :dificuldade :media
                 :objetivo "Evoluir 1 Pokémon de família Dragão"
                 :acao "evolucao" :familias ["dratini" "bagon" "gible" "axew" "deino" "goomy" "jangmo-o" "dreepy" "frigibax"]
                 :familia-doce "bagon"}
                {:id "raid-dragao" :nome "Participe de raids" :meta 2 :dificuldade :facil
                 :objetivo "Participar de 2 raids"
                 :acao "raid-join"}]
      :bias-tipos 20}
     {:id "noite-sombras"
      :nome "Noite das Sombras"
      :emoji "👻"
      :categoria "especial"
      :tipos-favorecidos #{"ghost" "dark"}
      :familias-doce ["gastly" "litwick" "zorua" "pawniard"]
      :missoes [{:id "cap-sombra" :nome "Capture Fantasma ou Sombrio" :meta 4 :dificuldade :dificil
                 :objetivo "Capturar 4 Pokémon Fantasma/Sombrio"
                 :acao "captura" :tipos ["ghost" "dark"]
                 :familia-doce "gastly"}
                {:id "bat-sombra" :nome "Vença batalhas temáticas" :meta 2 :dificuldade :facil
                 :objetivo "Vencer 2 batalhas"
                 :acao "batalha"}]
      :bias-tipos 18}
     {:id "tempestade-eletrica"
      :nome "Tempestade Elétrica"
      :emoji "⚡"
      :categoria "comum"
      :tipos-favorecidos #{"electric"}
      :familias-doce ["pikachu" "elekid" "magnemite"]
      :missoes [{:id "cap-eletrico" :nome "Capture Elétricos" :meta 5 :dificuldade :dificil
                 :objetivo "Capturar 5 Pokémon Elétricos"
                 :acao "captura" :tipos ["electric"]
                 :familia-doce "pikachu"}
                {:id "evo-eletrico" :nome "Evolua um Elétrico" :meta 1 :dificuldade :media
                 :objetivo "Evoluir 1 família Elétrica"
                 :acao "evolucao" :familias ["pikachu" "elekid" "magnemite"]
                 :familia-doce "elekid"}]
      :bias-tipos 18}
     {:id "mare-misteriosa"
      :nome "Maré Misteriosa"
      :emoji "🌊"
      :categoria "comum"
      :tipos-favorecidos #{"water"}
      :familias-doce ["magikarp" "squirtle" "poliwag" "horsea" "spheal"]
      :missoes [{:id "cap-agua" :nome "Capture Pokémon Água" :meta 5 :dificuldade :dificil
                 :objetivo "Capturar 5 Pokémon Água"
                 :acao "captura" :tipos ["water"]
                 :familia-doce "magikarp"}
                {:id "raid-agua" :nome "Raids durante a maré" :meta 1 :dificuldade :facil
                 :objetivo "Participar de 1 raid"
                 :acao "raid-join"}]
      :bias-tipos 18}
     {:id "despertar-floresta"
      :nome "Despertar da Floresta"
      :emoji "🌿"
      :categoria "comum"
      :tipos-favorecidos #{"grass" "bug"}
      :familias-doce ["bulbasaur" "oddish" "scyther"]
      :missoes [{:id "cap-planta" :nome "Capture Planta/Inseto" :meta 5 :dificuldade :dificil
                 :objetivo "Capturar 5 Pokémon Planta ou Inseto"
                 :acao "captura" :tipos ["grass" "bug"]
                 :familia-doce "bulbasaur"}
                {:id "evo-planta" :nome "Evolua na floresta" :meta 1 :dificuldade :media
                 :objetivo "Evoluir 1 família Planta/Inseto"
                 :acao "evolucao" :familias ["bulbasaur" "oddish" "scyther"]
                 :familia-doce "oddish"}]
      :bias-tipos 18}
     {:id "era-fosseis"
      :nome "Era dos Fósseis"
      :emoji "🦴"
      :categoria "especial"
      :tipos-favorecidos #{"rock" "water" "flying"}
      :familias-doce (vec (sort fossil-family-roots))
      :classificacao "fossil-family-roots"
      :missoes [{:id "cap-fossil" :nome "Capture um fóssil" :meta 3 :dificuldade :dificil
                 :objetivo "Capturar 3 Pokémon de famílias fósseis"
                 :acao "captura" :familias (vec (sort fossil-family-roots))
                 :familia-doce "kabuto"}
                {:id "evo-fossil" :nome "Evolua um fóssil" :meta 1 :dificuldade :media
                 :objetivo "Evoluir 1 família fóssil"
                 :acao "evolucao" :familias (vec (sort fossil-family-roots))
                 :familia-doce "omanyte"}]
      :bias-tipos 15}
     {:id "eclipse-mistico"
      :nome "Eclipse Místico"
      :emoji "🌙"
      :categoria "raro"
      :tipos-favorecidos #{"psychic" "ghost" "fairy"}
      :familias-doce ["ralts" "abra" "eevee" "gastly"]
      :missoes [{:id "cap-mistico" :nome "Desafio do Eclipse" :meta 7 :dificuldade :media
                 :objetivo "Capturar 7 Pokémon Psíquico/Fantasma/Fada"
                 :acao "captura" :tipos ["psychic" "ghost" "fairy"]
                 :familia-doce "ralts"}
                {:id "raid-mistico" :nome "Raids difíceis" :meta 2 :dificuldade :dificil
                 :objetivo "Vencer 2 raids"
                 :acao "raid-win"}]
      :bias-tipos 12}
     {:id "natal-em-kanto-2026"
      :nome "Natal em Kanto" :emoji "🎄" :categoria "especial"
      :seasonal true :claim-command "natal" :seasonal-window {:start "2026-12-23" :end "2026-12-30"}
      :tipos-favorecidos #{"ice"} :bias-tipos 20
      :familias-doce ["snorunt" "spheal"]
      :missoes [{:id "natal-capturas" :nome "Neve em Kanto"
                 :objetivo "Capturar 3 Pokémon do tipo Gelo" :acao "captura"
                 :tipos ["ice"] :meta 3 :dificuldade :media
                 :recompensas {"pokebola" 4 "grande-bola" 2 "fruta" 2}
                 :quantidade-doce 0}
                {:id "natal-ovo" :nome "Presente surpresa"
                 :objetivo "Chocar 1 ovo (Pokémon entregue)" :acao "egg-hatch"
                 :meta 1 :dificuldade :media
                 :recompensas {"ultra-bola" 1 "fruta-dourada" 1}
                 :familia-doce "snorunt" :quantidade-doce 2}
                {:id "natal-raid" :nome "Reunião de Natal"
                 :objetivo "Participar de 1 raid" :acao "raid-join"
                 :meta 1 :dificuldade :facil
                 :recompensas {"grande-bola" 2 "fruta-dourada" 1}
                 :familia-doce "spheal" :quantidade-doce 2}]}
     {:id "festival-da-virada-2026-2027"
      :nome "Festival da Virada" :emoji "🎆" :categoria "especial"
      :seasonal true :claim-command "virada"
      :seasonal-window {:start "2026-12-30" :end "2027-01-04"}
      :tipos-favorecidos #{"electric"} :bias-tipos 20
      :familias-doce ["pikachu" "voltorb"]
      :missoes [{:id "virada-evolucao" :nome "Nova jornada"
                 :objetivo "Evoluir 1 Pokémon pelo comando de evolução" :acao "evolucao"
                 :meta 1 :dificuldade :media
                 :recompensas {"grande-bola" 2 "pedra-trovao" 1}
                 :quantidade-doce 0}
                {:id "virada-tipos" :nome "Novos horizontes"
                 :objetivo "Capturar 3 tipos diferentes de Pokémon" :acao "captura-tipos"
                 :meta 3 :dificuldade :media
                 :recompensas {"pokebola" 4 "grande-bola" 2}
                 :familia-doce "pikachu" :quantidade-doce 2}
                {:id "virada-raid" :nome "Festa em equipe"
                 :objetivo "Participar de 1 raid" :acao "raid-join"
                 :meta 1 :dificuldade :facil
                 :recompensas {"ultra-bola" 1}
                 :familia-doce "voltorb" :quantidade-doce 2}]}]))

(def christmas-id "natal-em-kanto-2026")
(def new-year-id "festival-da-virada-2026-2027")

(defn by-id [id]
  (some #(when (= id (:id %)) %) catalog))

(defn seasonal? [catalog-id]
  (true? (:seasonal (by-id catalog-id))))

(defn status-at
  "upcoming|active|ended|inactive — inactive quando sem janela."
  [event instant]
  (let [now (or instant (Instant/now))
        start (or (some-> (:inicio event) Instant/parse)
                  (when (:inicio-ms event) (Instant/ofEpochMilli (long (:inicio-ms event)))))
        end (or (some-> (:fim event) Instant/parse)
                (when (:fim-ms event) (Instant/ofEpochMilli (long (:fim-ms event)))))]
    (cond
      (or (nil? start) (nil? end)) "inactive"
      (.isBefore now start) "upcoming"
      (.isBefore now end) "active"
      :else "ended")))

(defn occurrence->event-view
  "Une definição do catálogo com janela da ocorrência."
  [occurrence]
  (when-let [base (by-id (:catalog-id occurrence))]
    (merge base
           (select-keys occurrence [:occurrence-id :chat-id :inicio-ms :fim-ms :status
                                    :announced-start? :announced-end?])
           {:inicio (when (:inicio-ms occurrence)
                      (str (Instant/ofEpochMilli (long (:inicio-ms occurrence)))))
            :fim (when (:fim-ms occurrence)
                   (str (Instant/ofEpochMilli (long (:fim-ms occurrence)))))})))

(defn active-events
  "Eventos ativos. Com flag off → [].
  Aceita allowlist de catalog-ids OU lista de ocorrências já materializadas."
  ([instant] (active-events instant nil))
  ([instant allowed-or-occs]
   (if-not (thematic-events-enabled?)
     []
     (cond
       ;; Lista de ocorrências (maps com :catalog-id / :inicio-ms)
       (and (sequential? allowed-or-occs)
            (some #(or (contains? % :catalog-id) (contains? % :inicio-ms)) allowed-or-occs))
       (->> allowed-or-occs
            (map occurrence->event-view)
            (filter #(= "active" (status-at % instant)))
            vec)

       :else
       (let [allow? (if (seq allowed-or-occs) (set allowed-or-occs) (constantly true))]
         (->> catalog
              (filter #(and (allow? (:id %)) (= "active" (status-at % instant))))
              vec))))))

(defn favored-types
  [events]
  (into #{} (mapcat :tipos-favorecidos events)))

(defn type-bias-chance
  "Chance extra (0–35). Não empilha: usa o maior bias."
  [events]
  (min 35 (long (reduce max 0 (map #(long (or (:bias-tipos %) 0)) events)))))

(defn combined-type-roll-bands
  "Ordem de aplicação no sorteio de tipos (documentada):
  1) bias evento (0..bias)
  2) clima (bias .. bias+35) — 35pp fixos do clima
  3) bioma (resto)
  Total bias+clima ≤ 70 → diversidade preservada."
  [active-events]
  (let [bias (type-bias-chance active-events)]
    {:evento bias
     :clima 35
     :bioma (- 100 bias 35)
     :ordem [:evento :clima :bioma]}))

(defn pick-candy-family
  [event draw]
  (let [pool (vec (or (:familias-doce event) []))
        n (count pool)]
    (when (pos? n)
      (nth pool (mod (long (or (draw) 0)) n)))))

(defn grant-candy-map
  [doces]
  (reduce-kv (fn [m fam qty]
               (let [root (profile/family fam)
                     q (long qty)]
                 (cond-> m (pos? q) (update root (fnil + 0) q))))
             {}
             (or doces {})))

(defn species-matching-types
  "Filtra species-type-index {species #{types}} pelos tipos favorecidos.
  Não inventa espécies; índice vem do catálogo real (injetado)."
  [species-type-index favored-type-set]
  (let [fav (set (map str/lower-case favored-type-set))]
    (->> (or species-type-index {})
         (filter (fn [[_ types]]
                   (some fav (map str/lower-case types))))
         (map (comp str/lower-case key))
         sort
         vec)))

(defn species-matching-families
  [species-list family-roots]
  (let [roots (set (map #(profile/family %) family-roots))]
    (->> (or species-list [])
         (filter #(contains? roots (profile/family %)))
         (map str/lower-case)
         sort
         vec)))

(defn fossil-family?
  [species-or-family]
  (contains? fossil-family-roots (profile/family species-or-family)))

(defn merge-type-sets
  [base-tipos event-tipos]
  (into (set base-tipos) event-tipos))

(defn with-windows
  [event-id inicio fim]
  (-> (by-id event-id)
      (assoc :inicio inicio :fim fim)))

(defn- favored-types-text [event]
  (let [labels (->> (:tipos-favorecidos event)
                    (keep #(get-in type-theme/type-venues [(type-theme/normalize-type %) :label-pt]))
                    distinct
                    sort
                    (mapv #(str "*" % "*")))]
    (case (count labels)
      0 nil
      1 (str "Pokémon do tipo " (first labels) " aparecem com mais frequência!")
      (str "Pokémon dos tipos " (str/join ", " (pop labels)) " e " (peek labels)
           " aparecem com mais frequência!"))))

(defn announce-start-text
  [event duration-label]
  (str (:emoji event) "🔥 *" (str/upper-case (:nome event)) " COMEÇOU!*\n\n"
       (when-let [bonus (favored-types-text event)]
         (str bonus "\n\n"))
       "⏳ Duração: " duration-label "\n"
       "🎯 Complete missões exclusivas.\n"
       "🍬 Ganhe Doces Pokémon de famílias especiais.\n"
       (cond
         (= christmas-id (:id event)) "🎁 Até 2 Frambo Douradas por save. Resgate até 24h após o fim.\n"
         (= new-year-id (:id event)) "🎁 Itens de captura e uma Pedra do Trovão. Resgate até 24h após o fim.\n"
         :else "🍓 Consiga Frutas Frambo e itens de captura.\n")
       "\n"
       "📜 Consulte:\n`!pk missoes evento`"))

(def ^:private event-finales
  {"festival-dragoes"
   ["🐉" "OS DRAGÕES VOLTARAM"
    "O último bater de asas ecoou pelo vale. Os dragões voltaram às montanhas, e o bônus de aparição chegou ao fim."
    "Valeu a quem encarou os céus. Que venham os próximos voos!"]
   "tempestade-eletrica"
   ["⚡" "A TEMPESTADE PASSOU"
    "O último trovão sumiu no horizonte. O céu abriu, e os Pokémon Elétricos voltaram ao ritmo normal de aparição."
    "Valeu a quem saiu pra caçar mesmo com o céu carregado!"]
   "mare-misteriosa"
   ["🌊" "A MARÉ BAIXOU"
    "O mar recuou e deixou conchas na areia. O bônus de aparição dos Pokémon de Água se despediu com a última onda."
    "Valeu a quem explorou a costa. Até a próxima maré!"]
   "despertar-floresta"
   ["🌿" "A FLORESTA RESPIRA"
    "A luz atravessou as copas e a trilha ficou quieta de novo. Os Pokémon Planta e Inseto voltaram ao ritmo normal de aparição."
    "Valeu a quem se aventurou entre as árvores!"]
   "era-fosseis"
   ["🦴" "A PEDRA GUARDA A HISTÓRIA"
    "A poeira baixou no cânion. A expedição acabou e o bônus de aparição terminou, mas os Pokémon que vocês encontraram continuam com vocês."
    "Valeu a quem desenterrou um pedaço dessa história!"]
   "eclipse-mistico"
   ["🌙" "A LUA SE DESPEDIU"
    "O último anel de luz se apagou, e o céu voltou a clarear. O bônus de aparição dos Pokémon Psíquicos, Fantasmas e Fadas terminou."
    "Valeu a quem saiu à caça sob o eclipse!"]})

(defn announce-end-text
  [event]
  (cond
    (= christmas-id (:id event))
    (str "🎄 *NATAL EM KANTO TERMINOU!*\n\n"
         "A neve deu lugar ao ritmo normal das caçadas. Obrigado por celebrar com Odisseu!\n"
         "🎁 Resgate missões concluídas em até 24h com `!pk missoes evento resgatar natal`.")
    (= new-year-id (:id event))
    (str "🎆 *FESTIVAL DA VIRADA TERMINOU!*\n\n"
         "Os fogos se despediram, mas a nova jornada continua. Obrigado por celebrar com Odisseu!\n"
         "🎁 Resgate missões concluídas em até 24h com `!pk missoes evento resgatar virada`.")
    (= "noite-sombras" (:id event))
    (str "🌅 *AS SOMBRAS RECUARAM*\n"
         "_Noite das Sombras · Capítulo final_\n\n"
         "O sol voltou a nascer. Os Pokémon Fantasma e Sombrio voltaram a aparecer no ritmo normal, "
         "mas os que você capturou nessa noite continuam com você. 👻\n\n"
         "Valeu a quem encarou a escuridão. Até a próxima, treinadores!\n\n"
         "📌 *Próximo comando*\n"
         "`!pk cacar` para partir pra próxima caçada.")

    (contains? event-finales (:id event))
    (let [[emoji title story farewell] (get event-finales (:id event))]
      (str emoji " *" title "*\n"
           "_" (:nome event) " · Capítulo final_\n\n"
           story "\n\n" farewell "\n\n"
           "📌 *Próximo comando*\n"
           "`!pk cacar` para partir pra próxima caçada."))

    :else
    (str "🏁 *" (str/upper-case (:nome event)) " ENCERRADO!*\n\n"
         "O bônus de aparição terminou.\n"
         "Obrigado a todos os treinadores que participaram!")))
