(ns pokemon.domain.gym
  "Ginásios — catálogo, motivação, recompensas e ocupação (puro).
  Espelha aventuras.cljs + ginasios.cljs + finalizar-ginasio do core."
  (:require [clojure.string :as str]
            [pokemon.domain.errors :as err]
            [pokemon.domain.mundo :as mundo]
            [pokemon.domain.rng :as rng]
            [pokemon.domain.xp :as xp])
  (:import [java.time Instant LocalDate ZoneId]
           [java.time.format DateTimeFormatter]))

(def motivacao-maxima 100)
(def motivacao-minima 20)
(def perda-motivacao-por-hora 5)
(def perda-motivacao-por-defesa 12)

;; --- Permanência / moedas (política canônica; crédito gated por flag) ---
(def ^:private segundo-ms 1000)
(def permanencia-minima-ms (* 30 60 segundo-ms))    ;; 30 min
(def permanencia-max-remunerada-ms (* 8 60 60 segundo-ms)) ;; 8 h
(def permanencia-teto-ocupacao 100)                 ;; moedas / ocupação
(def permanencia-teto-diario 100)                   ;; moedas / dia / treinador
(def permanencia-tz-padrao mundo/default-timezone)

;; Legado (docs/compat): antiga política flat 6h→50 e slot 10min.
(def permanencia-moedas-ms (* 6 60 60 1000))
(def permanencia-moedas 50)
(def permanencia-slot-ms (* 10 60 1000))

(def xp-permanencia-slot-ms (* 30 60 1000))

(defn permanence-rewards-enabled?
  "Kill-switch econômico. Default false até homologação em produção."
  []
  (= "true"
     (some-> (System/getenv "POKEMON_GYM_PERMANENCE_REWARDS_ENABLED")
             str/lower-case
             str/trim)))

(defn challenges-enabled?
  "Gate de contenção para novos desafios 3×3. Default true.
  Contenção: POKEMON_GYM_CHALLENGES_ENABLED=false|0|off|no.
  Consultas, ranking, histórico, raids e temáticos não usam este gate."
  []
  (let [v (some-> (System/getenv "POKEMON_GYM_CHALLENGES_ENABLED")
                  str/lower-case
                  str/trim)]
    (not (#{"0" "false" "no" "off"} v))))

(defn permanence-timezone
  []
  (or (some-> (System/getenv "POKEMON_GYM_PERMANENCE_TZ") str/trim not-empty)
      permanencia-tz-padrao))

(defn day-key
  "Chave do teto diário no fuso da política (default America/Sao_Paulo)."
  ([agora-ms] (day-key agora-ms (permanence-timezone)))
  ([agora-ms tz]
   (-> (Instant/ofEpochMilli (long agora-ms))
       (.atZone (ZoneId/of tz))
       (.toLocalDate)
       (.format DateTimeFormatter/ISO_LOCAL_DATE))))

(defn occupation-reward-id
  "Identidade estável da recompensa de uma ocupação (não reutiliza pokemon-id)."
  [occupation-key desde-ms]
  (str "gym-reward:" (str occupation-key) ":" (long desde-ms)))

(def permanencia-moedas-por-hora-v2 5)
(def permanencia-teto-ocupacao-v2 40)

(defn permanencia-v2-moedas
  "Política v2: 5 moedas/hora proporcionais, teto de 8 h = 40 por ocupação.
   Ocupações sem :politica \"v2\" continuam na fórmula anterior (não reduz
   permanência já em curso)."
  [duration-ms]
  (let [ms (min permanencia-max-remunerada-ms (max 0 (long (or duration-ms 0))))
        hora-ms (* 60 60 segundo-ms)
        bruta (quot (* ms permanencia-moedas-por-hora-v2) hora-ms)]
    (min permanencia-teto-ocupacao-v2 (long bruta))))

(defn permanencia-bruta-moedas
  "Moedas brutas por ocupação (sem teto diário, sem flag).
   v1 (default): < 30 min → 0; senão min(100, floor(segundos * 100 / 28800)).
   v2: 5/hora proporcional, teto 40."
  ([duration-ms] (permanencia-bruta-moedas duration-ms nil))
  ([duration-ms politica]
   (if (= "v2" (some-> politica str))
     (permanencia-v2-moedas duration-ms)
     (let [ms (max 0 (long (or duration-ms 0)))]
       (if (< ms permanencia-minima-ms)
         0
         (let [seg (quot (min ms permanencia-max-remunerada-ms) segundo-ms)
               bruta (quot (* seg permanencia-teto-ocupacao) 28800)]
           (min permanencia-teto-ocupacao (long bruta))))))))

(defn aplicar-teto-diario
  "Aplica teto compartilhado entre ginásios do mesmo treinador no dia."
  [bruta ja-hoje]
  (let [bruta (max 0 (long (or bruta 0)))
        ja (max 0 (long (or ja-hoje 0)))
        restante (max 0 (- permanencia-teto-diario ja))]
    (min bruta restante)))

(defn plano-recompensa-permanencia
  "Plano determinístico de pagamento (puro).
   :payable é 0 quando a flag econômica está off."
  [{:keys [duration-ms already-today economy-enabled? politica]}]
  (let [bruta (permanencia-bruta-moedas duration-ms politica)
        capped (aplicar-teto-diario bruta already-today)
        enabled? (if (nil? economy-enabled?)
                   (permanence-rewards-enabled?)
                   (boolean economy-enabled?))
        eligible? (and enabled? (pos? capped))]
    {:gross bruta
     :capped capped
     :payable (if eligible? capped 0)
     :eligible? eligible?
     :below-minimum? (and (pos? (long (or duration-ms 0)))
                          (< (long duration-ms) permanencia-minima-ms))
     :daily-remaining (max 0 (- permanencia-teto-diario (max 0 (long (or already-today 0)))))
     :economy-enabled? enabled?}))

(def ginasios
  "Oito ginásios de Kanto. `:id` é estável (a insígnia de Fogo continua \"fogo\").
   `:time` = referência de UI; `:pool` = sorteio do líder NPC.
   `:tipo` = especialidade canônica (inglês, tabela de tipos do motor)."
  [{:id "pedra" :nome "🪨 Pedra" :lider "Brock" :nivel 10 :tipo "rock"
    :item "pedra-lua" :insignia "Insígnia da Pedra"
    :time ["geodude" "sandshrew" "onix"]
    :pool ["geodude" "sandshrew" "onix" "graveler" "rhyhorn" "cubone" "golem"]}
   {:id "agua" :nome "💧 Água" :lider "Misty" :nivel 20 :tipo "water"
    :item "pedra-agua" :insignia "Insígnia da Água"
    :time ["psyduck" "staryu" "starmie"]
    :pool ["psyduck" "staryu" "starmie" "goldeen" "seaking" "horsea" "seadra" "gyarados"]}
   {:id "eletrico" :nome "⚡ Elétrico" :lider "Lt. Surge" :nivel 30 :tipo "electric"
    :item "pedra-trovao" :insignia "Insígnia do Trovão"
    :time ["voltorb" "pikachu" "raichu"]
    :pool ["voltorb" "pikachu" "raichu" "magnemite" "magneton" "electabuzz" "electrode"]}
   {:id "planta" :nome "🍃 Planta" :lider "Erika" :nivel 40 :tipo "grass"
    :item "pedra-folha" :insignia "Insígnia da Folha"
    :time ["tangela" "weepinbell" "vileplume"]
    :pool ["tangela" "weepinbell" "vileplume" "oddish" "gloom" "bellsprout" "victreebel" "exeggcute"]}
   {:id "venenoso" :nome "☠️ Venenoso" :lider "Koga" :nivel 45 :tipo "poison"
    :item "cristal-venenoso" :insignia "Insígnia da Alma"
    :time ["koffing" "muk" "weezing"]
    :pool ["koffing" "muk" "weezing" "grimer" "venonat" "venomoth" "golbat" "arbok"]}
   {:id "psiquico" :nome "🔮 Psíquico" :lider "Sabrina" :nivel 50 :tipo "psychic"
    :item "cristal-psiquico" :insignia "Insígnia do Pântano"
    :time ["kadabra" "mr-mime" "alakazam"]
    :pool ["kadabra" "mr-mime" "alakazam" "abra" "hypno" "slowbro" "jynx" "exeggcute"]}
   {:id "fogo" :nome "🔥 Fogo" :lider "Blaine" :nivel 60 :tipo "fire"
    :item "pedra-fogo" :insignia "Insígnia do Vulcão"
    :time ["ponyta" "magmar" "arcanine"]
    :pool ["ponyta" "magmar" "arcanine" "vulpix" "growlithe" "rapidash" "ninetales" "charizard"]}
   {:id "terrestre" :nome "🏜️ Terrestre" :lider "Giovanni" :nivel 70 :tipo "ground"
    :item "cristal-terrestre" :insignia "Insígnia da Terra"
    :time ["rhyhorn" "dugtrio" "nidoqueen"]
    :pool ["rhyhorn" "dugtrio" "nidoqueen" "nidoking" "rhydon" "sandslash" "marowak" "persian"]}])

(def ^:private aliases-ginasio
  {"pedra" "pedra" "rock" "pedra" "brock" "pedra"
   "agua" "agua" "water" "agua" "misty" "agua"
   "eletrico" "eletrico" "electric" "eletrico" "surge" "eletrico" "ltsurge" "eletrico"
   "planta" "planta" "grass" "planta" "grama" "planta" "erika" "planta"
   "venenoso" "venenoso" "veneno" "venenoso" "poison" "venenoso" "koga" "venenoso"
   "psiquico" "psiquico" "psychic" "psiquico" "sabrina" "psiquico"
   "fogo" "fogo" "fire" "fogo" "blaine" "fogo"
   "terrestre" "terrestre" "terra" "terrestre" "ground" "terrestre" "giovanni" "terrestre"})

(defn- sem-acento
  [s]
  (-> (java.text.Normalizer/normalize (str s) java.text.Normalizer$Form/NFD)
      (str/replace #"\p{M}+" "")
      str/lower-case
      str/trim
      (str/replace #"[^a-z0-9]+" "")))

(defn normalizar-id-ginasio
  "Aceita id, nome, líder, com ou sem acento. Nil se não for ginásio."
  [token]
  (let [k (sem-acento token)]
    (when (seq k)
      (or (get aliases-ginasio k)
          (some (fn [g]
                  (when (or (= k (sem-acento (:id g)))
                            (= k (sem-acento (:nome g)))
                            (= k (sem-acento (:lider g))))
                    (:id g)))
                ginasios)))))

(defn obter-ginasio
  [id]
  (when-let [nid (or (normalizar-id-ginasio id)
                     (when (some #(= id (:id %)) ginasios) id))]
    (some #(when (= nid (:id %)) %) ginasios)))

(defn pool-npc
  "Espécies elegíveis para desafio NPC. Fallback = `:time` de referência."
  [ginasio-or-id]
  (let [g (if (map? ginasio-or-id)
            ginasio-or-id
            (obter-ginasio (str ginasio-or-id)))
        pool (or (seq (:pool g)) (seq (:time g)))]
    (mapv str pool)))

(defn sortear-especies-npc
  "Sorteia 3 espécies distintas do pool do ginásio (desafio NPC).
   RNG injetável via `pokemon.domain.rng` (chaves :npc-pick-0..2).
   Não usar para ginásios ocupados por jogadores."
  ([ginasio-or-id] (sortear-especies-npc ginasio-or-id nil))
  ([ginasio-or-id rng]
   (let [pool (vec (distinct (pool-npc ginasio-or-id)))]
     (when (< (count pool) 3)
       (throw (err/error :invalid_gym_npc_pool
                         {:pool pool :need 3})))
     (loop [restantes pool
            acc []
            i 0]
       (if (= 3 (count acc))
         (vec acc)
         (let [idx (rng/roll rng (keyword (str "npc-pick-" i)) (count restantes))
               escolhido (nth restantes idx)
               restantes' (into [] (concat (subvec restantes 0 idx)
                                          (subvec restantes (inc idx))))]
           (recur restantes' (conj acc escolhido) (inc i))))))))

(defn seed->npc-rng
  "Deriva mapa de RNG determinístico a partir de seed (ex.: operationId)."
  [seed]
  (let [h (long (hash (str seed)))]
    {:npc-pick-0 (Math/abs h)
     :npc-pick-1 (Math/abs (bit-xor h (unchecked-int 0x9e3779b9)))
     :npc-pick-2 (Math/abs (bit-xor h (unchecked-int 0x85ebca6b)))}))

(defn desbloqueado?
  "Cadeia linear das insígnias. Quem já possui o id continua desbloqueado
   (revanche e insígnia de Fogo anteriores à inserção de Koga/Sabrina)."
  [insignias id]
  (let [id (or (:id (obter-ginasio id)) (str id))
        ids (set (if (map? insignias) (keys insignias) insignias))
        anteriores (take-while #(not= id (:id %)) ginasios)]
    (and (obter-ginasio id)
         (or (contains? ids id)
             (every? #(contains? ids (:id %)) anteriores)))))

(defn escalar-nivel
  "Escala stats base ao nível do ginásio (fator 1.03^(nivel-1))."
  [pokemon nivel]
  (let [nivel (long nivel)
        fator (Math/pow xp/fator-crescimento-por-nivel (dec nivel))
        scale (fn [v] (Math/round (* (double (or v 0)) fator)))]
    (-> pokemon
        (assoc :nivel nivel)
        (update :hp scale)
        (update :ataque scale)
        (update :defesa scale)
        (update :atq-esp scale)
        (update :def-esp scale)
        (update :veloc scale))))

(defn motivacoes
  "Queda por tempo sob demanda (sem cron)."
  [ocupacao agora]
  (let [quantidade (count (or (:time ocupacao) (get ocupacao "time") []))
        base (vec (or (seq (or (:motivacao ocupacao) (get ocupacao "motivacao")))
                      (repeat quantidade motivacao-maxima)))
        atualizado-em (or (:motivacao-em ocupacao)
                          (get ocupacao "motivacao-em")
                          (:desde ocupacao)
                          (get ocupacao "desde")
                          agora)
        horas (long (Math/floor (/ (max 0 (- (long agora) (long atualizado-em)))
                                   (* 60 60 1000))))
        perda (* horas perda-motivacao-por-hora)]
    (mapv #(max motivacao-minima (- (long (or % motivacao-maxima)) perda)) base)))

(defn fator-motivacao
  [motivacao]
  (+ 0.5 (* 0.5 (/ (double motivacao) motivacao-maxima))))

(defn aplicar-motivacao-pokemon
  "Cópia de combate; não altera coleção do dono.
   HP efetivo de defesa = max motivado; hp-atual da cópia começa cheio nesse max
   (evita barras vazias quando o snapshot tinha hp-atual 0/stale)."
  [pokemon motivacao]
  (let [fator (fator-motivacao motivacao)
        scale (fn [v] (max 1 (Math/round (* (double (or v 0)) fator))))
        hp' (scale (:hp pokemon))]
    (-> pokemon
        (assoc :hp hp' :hp-atual hp')
        (update :ataque scale)
        (update :defesa scale)
        (update :atq-esp scale)
        (update :def-esp scale)
        (update :veloc scale)
        (assoc :motivacao-ginasio motivacao))))

(defn normalizar-combate
  "Cópia de combate limitada ao nível de referência do ginásio.
   Não altera nível, XP nem atributos persistidos. Não eleva quem está abaixo.
   Usa o mesmo fator 1.03^(nivel-1) de `escalar-nivel` / `xp/crescer`."
  [pokemon nivel-teto]
  (let [real (max 1 (long (or (:nivel pokemon) (get pokemon "nivel") 1)))
        teto (max 1 (long (or nivel-teto real)))
        efetivo (min real teto)]
    (if (<= real teto)
      (assoc pokemon :nivel-real real :nivel-efetivo efetivo :nivel-limitado? false)
      (let [fator (/ (Math/pow xp/fator-crescimento-por-nivel (dec efetivo))
                     (Math/pow xp/fator-crescimento-por-nivel (dec real)))
            scale (fn [v] (max 1 (Math/round (* (double (or v 0)) fator))))
            hp-base (double (or (:hp pokemon) (get pokemon "hp") 1))
            hp' (scale hp-base)
            atual (or (:hp-atual pokemon) (get pokemon "hp-atual"))
            ratio (if (and (some? atual) (pos? hp-base))
                     (/ (double atual) hp-base)
                     1.0)]
        (assoc pokemon
               :nivel real
               :nivel-real real
               :nivel-efetivo efetivo
               :nivel-limitado? true
               :hp hp'
               :hp-atual (max 0 (long (Math/round (* (double hp') ratio))))
               :ataque (scale (or (:ataque pokemon) (get pokemon "ataque") 0))
               :defesa (scale (or (:defesa pokemon) (get pokemon "defesa") 0))
               :atq-esp (scale (or (:atq-esp pokemon) (get pokemon "atq-esp") 0))
               :def-esp (scale (or (:def-esp pokemon) (get pokemon "def-esp") 0))
               :veloc (scale (or (:veloc pokemon) (get pokemon "veloc") 0)))))))

(defn time-defensor
  ([ocupacao agora] (time-defensor ocupacao agora nil))
  ([ocupacao agora nivel-teto]
  (let [regs (or (:time ocupacao) (get ocupacao "time") [])
        mots (motivacoes ocupacao agora)]
    (mapv (fn [registro motivacao]
            (let [poke (if (:hp registro)
                         registro
                         ;; registro string-keyed legado
                         {:nome (get registro "nome")
                          :hp (get registro "hp")
                          :ataque (get registro "ataque")
                          :defesa (get registro "defesa")
                          :atq-esp (get registro "atq-esp")
                          :def-esp (get registro "def-esp")
                          :veloc (get registro "veloc")
                          :tipos (get registro "tipos")
                          :nivel (get registro "nivel" 1)
                          :habilidade (get registro "habilidade")
                          :golpes (get registro "golpes")
                          :shiny (get registro "shiny")
                          :id-pokemon (get registro "id-pokemon")})]
              (->> (if nivel-teto (normalizar-combate poke nivel-teto) poke)
                   (#(aplicar-motivacao-pokemon % motivacao)))))
          regs
          mots))))

(defn desgastar-motivacao
  [ocupacao agora]
  (let [novas (mapv #(max motivacao-minima (- % perda-motivacao-por-defesa))
                    (motivacoes ocupacao agora))]
    (assoc ocupacao :motivacao novas :motivacao-em agora
           "motivacao" novas "motivacao-em" agora)))

(defn recuperar-motivacao
  [ocupacao indice agora pontos]
  (let [atuais (motivacoes ocupacao agora)]
    (when-not (and (integer? indice) (<= 0 indice (dec (count atuais))))
      (throw (err/error :invalid_motivation_index {:idx indice})))
    (when (>= (get atuais indice) motivacao-maxima)
      (throw (err/error :motivation_full {:idx indice})))
    (let [antes (get atuais indice)
          depois (min motivacao-maxima (+ antes (long pontos)))
          novas (assoc atuais indice depois)]
      {:ocupacao (assoc ocupacao :motivacao novas :motivacao-em agora
                        "motivacao" novas "motivacao-em" agora)
       :antes antes :depois depois})))

(defn duracao-ms
  [ocupacao agora]
  (let [desde (or (:desde ocupacao) (get ocupacao "desde") agora)]
    (max 0 (- (long agora) (long desde)))))

(defn recompensa-permanencia
  "Bruta pela duração (fórmula 8h→100). Sem teto diário.
   Pagamento real e teto ficam em `plano-recompensa-permanencia` + gym-store."
  [ocupacao agora]
  (if ocupacao
    (permanencia-bruta-moedas (duracao-ms ocupacao agora))
    0))

(defn recompensa-permanencia-pagamento
  "Valor a creditar no encerramento (0 se flag off ou abaixo do mínimo)."
  [ocupacao agora already-today]
  (:payable (plano-recompensa-permanencia
             {:duration-ms (duracao-ms ocupacao agora)
              :already-today already-today
              :economy-enabled? (permanence-rewards-enabled?)})))

(defn xp-permanencia
  [ocupacao agora]
  (let [ms (duracao-ms ocupacao agora)]
    (if (pos? ms)
      (min 24 (max 1 (long (Math/floor (/ ms xp-permanencia-slot-ms)))))
      0)))

(defn registro-apos-derrota
  [registro]
  (-> registro
      (assoc :hp-atual 0 :status nil)
      (assoc "hp-atual" 0 "status" nil)))

;; --- Recompensas imediatas por batalha (growth-v1 / schema 036+037) ---
;; PE e pontos de atividade são centralizados aqui. Conquista/defesa são
;; bônus separados do resultado da batalha e NÃO reaplicam XP de combate.

(def pe-vitoria-batalha 10)
(def pe-derrota-batalha 4)
(def pe-por-nocaute 2)
(def pe-conquista-ginasio 15)
(def pe-defesa-sucesso 8)

(def atividade-vitoria-batalha 4)
(def atividade-derrota-batalha 2)
(def atividade-por-nocaute 1)

;; Limite canônico 3×3: um mon causa no máximo 3 nocautes (time adversário).
(def nocautes-max-por-participante 3)

(defn- parse-participacao-idx
  "Índice canônico ≥0 ou ::invalid."
  [k]
  (let [idx (cond
              (integer? k) (long k)
              (string? k) (try (Long/parseLong (str/trim k))
                               (catch Exception _ ::invalid))
              (keyword? k) (try (Long/parseLong (name k))
                                (catch Exception _ ::invalid))
              :else ::invalid)]
    (cond
      (= ::invalid idx) ::invalid
      (neg? (long idx)) ::invalid
      :else (long idx))))

(defn- parse-participacao-nocautes
  "Nocautes inteiro 0..max ou ::invalid. Rejeita fracionários/negativos."
  [v]
  (if-not (integer? v)
    ::invalid
    (let [n (long v)]
      (if (or (neg? n) (> n nocautes-max-por-participante))
        ::invalid
        n))))

(defn assert-participacao!
  "Valida e normaliza participação. Falha explícita em dados malformados.
  opts: `:collection-size` — rejeita índice ≥ tamanho da coleção.
  Chaves duplicadas após normalização (ex. 0 e \"0\"): mesmo valor → uma
  entrada; valores conflitantes → erro (não soma)."
  ([participacao] (assert-participacao! participacao nil))
  ([participacao {:keys [collection-size]}]
   (let [raw (or participacao {})]
     (when-not (map? raw)
       (throw (err/error :invalid_gym_participation
                         {:reason :not-a-map :value raw})))
     (reduce-kv
      (fn [acc k v]
        (let [idx (parse-participacao-idx k)
              kos (parse-participacao-nocautes v)]
          (when (= ::invalid idx)
            (throw (err/error :invalid_gym_participation
                              {:reason :invalid-index :key k})))
          (when (= ::invalid kos)
            (throw (err/error :invalid_gym_participation
                              {:reason :invalid-knockouts :key k :value v
                               :max nocautes-max-por-participante})))
          (when (and (some? collection-size) (not (neg? (long collection-size)))
                     (>= idx (long collection-size)))
            (throw (err/error :invalid_gym_participation
                              {:reason :index-out-of-bounds
                               :idx idx :size (long collection-size)})))
          (if (contains? acc idx)
            (let [prev (get acc idx)]
              (if (= prev kos)
                acc
                (throw (err/error :invalid_gym_participation
                                  {:reason :duplicate-index-conflict
                                   :idx idx :a prev :b kos}))))
            (assoc acc idx kos))))
      {}
      raw))))

(defn normalizar-participacao
  "Normaliza idx→nocautes. Delega a `assert-participacao!` (falha em inválidos).
  Compat: 1-arity sem bound de coleção; 2-arity aceita opts ou collection-size."
  ([participacao]
   (assert-participacao! participacao nil))
  ([participacao opts-or-size]
   (assert-participacao!
    participacao
    (cond
      (map? opts-or-size) opts-or-size
      (integer? opts-or-size) {:collection-size (long opts-or-size)}
      (nil? opts-or-size) nil
      :else (throw (err/error :invalid_gym_participation
                              {:reason :bad-opts :value opts-or-size}))))))

(defn total-nocautes
  [participacao]
  (reduce + 0 (vals (assert-participacao! participacao nil))))

(defn atividade-participante
  "Pontos de atividade (não XP oficial) para um Pokémon que participou.
  Base por resultado + bônus por nocautes comprovados do próprio mon.
  O cap anti-exploit aplica-se ao total via `calcular-ganho-pokemon`."
  [venceu? nocautes]
  (+ (if venceu? atividade-vitoria-batalha atividade-derrota-batalha)
     (* atividade-por-nocaute (max 0 (long (or nocautes 0))))))

(defn xp-ginasio-participante
  "Pontos de atividade do participante. `premio` é ignorado (compat de assinatura):
  XP de combate não depende mais de conquista/revanche — só de vitória/derrota + KO."
  [venceu? _premio nocautes]
  (atividade-participante venceu? nocautes))

(defn pe-resultado-batalha
  "PE imediato do resultado da batalha (vitória/derrota + nocautes).
  Sem bônus de conquista/defesa."
  [venceu? participacao]
  (+ (if venceu? pe-vitoria-batalha pe-derrota-batalha)
     (* pe-por-nocaute (total-nocautes participacao))))

(defn conquista?
  "Conquista: primeira insígnia do ginásio OU dethrone de outro líder."
  [premio ocupacao-anterior desafiante-player-key]
  (or (= premio :primeira)
      (and ocupacao-anterior
           (some? (:player-key ocupacao-anterior))
           (not= (:player-key ocupacao-anterior) desafiante-player-key))))

(defn defesa-sucesso?
  "Líder jogador defendeu: desafiante perdeu e havia ocupação."
  [venceu? ocupacao]
  (and (not venceu?) (some? ocupacao) (some? (:player-key ocupacao))))

(defn plano-recompensa-batalha
  "Plano puro e determinístico das recompensas de uma batalha de ginásio.
  Retorna breakdown de PE + atividade por participante (sem XP oficial).
  `collection-size` opcional: rejeita índices fora da coleção."
  [{:keys [venceu? participacao premio ocupacao desafiante-player-key
           collection-size conquista-forcada?]}]
  (let [parts (assert-participacao! participacao
                                    (when (some? collection-size)
                                      {:collection-size collection-size}))
        pe-bat (pe-resultado-batalha venceu? parts)
        pe-ko (* pe-por-nocaute (total-nocautes parts))
        pe-base (- pe-bat pe-ko)
        conquistou? (boolean (and venceu?
                                  (or conquista-forcada?
                                      (conquista? premio ocupacao desafiante-player-key))))
        defendeu? (defesa-sucesso? venceu? ocupacao)
        pe-conquista (if conquistou? pe-conquista-ginasio 0)
        pe-defesa (if defendeu? pe-defesa-sucesso 0)
        participantes
        (mapv (fn [[idx kos]]
                {:idx (long idx)
                 :nocautes (long kos)
                 :atividade (atividade-participante venceu? kos)})
              (sort-by key parts))]
    {:venceu? (boolean venceu?)
     :participacao parts
     :participantes participantes
     :pe-batalha pe-base
     :pe-nocautes pe-ko
     :pe-conquista pe-conquista
     :pe-defesa pe-defesa
     :pe-desafiante (+ pe-bat pe-conquista)
     :pe-defensor pe-defesa
     :conquistou? conquistou?
     :defendeu? defendeu?}))

(defn registrar-insignia
  "Retorna :primeira | :revanche | nil (já resgatou hoje)."
  [insignias-map gym-id dia]
  (let [anterior (get insignias-map gym-id)]
    (when (not= anterior dia)
      (if anterior :revanche :primeira))))

(defn recompensa-vitoria
  "Pedra/insígnia conforme premio — **sem moedas** e **sem PE de batalha**.
  PE de vitória/conquista vive em `plano-recompensa-batalha`.
  pedra-roll 0–99 injetável."
  [premio pedra-roll]
  (when premio
    (let [primeira? (= premio :primeira)]
      {:moedas 0
       :pe 0
       :vitoria-treinador? true
       :pedra? (or primeira? (< (long (or pedra-roll 100)) 25))})))

(defn pe-derrota
  "Compat: PE base de derrota na batalha (sem nocautes)."
  []
  pe-derrota-batalha)

(defn validar-time-ocupacao!
  [indices registros]
  (when-not (and (= 3 (count indices))
                 (= 3 (count (set indices)))
                 (= 3 (count registros))
                 (every? some? registros))
    (throw (err/error :invalid_gym_team
                      {:indices indices :count (count registros)})))
  true)

(def protecao-inicial-ms (* 30 60 segundo-ms))

(defn nova-ocupacao
  [{:keys [player-id save-id nome time agora politica protecao?]}]
  (cond-> {:pid player-id
           :save-id save-id
           :nome nome
           :time (vec time)
           :desde agora
           :motivacao (vec (repeat 3 motivacao-maxima))
           :motivacao-em agora}
    politica (assoc :politica (str politica))
    protecao? (assoc :protecao-ate (+ (long agora) protecao-inicial-ms))))

(defn assert-can-occupy!
  "CAS lógico: anterior ainda é o líder; desafiante ≠ líder atual."
  [atual esperado-anterior desafiante-pid]
  (let [atual-pid (or (:pid atual) (get atual "pid"))
        exp-pid (or (:pid esperado-anterior) (get esperado-anterior "pid"))]
    (when-not (= atual-pid exp-pid)
      (throw (err/error :gym_cas_conflict
                        {:expected exp-pid :actual atual-pid})))
    (when (= desafiante-pid atual-pid)
      (throw (err/error :cannot_challenge_own_gym {:pid desafiante-pid})))
    true))

(def limite-territorios 2)
(def moedas-conquista-territorial 20)
(def moedas-defesa-territorial 5)
(def recompensa-liga-completa "pedra-rei")

(def ^:private alias-tipo
  {"rock" "rock" "pedra" "rock"
   "water" "water" "agua" "water"
   "electric" "electric" "eletrico" "electric" "electrico" "electric"
   "grass" "grass" "planta" "grass" "grama" "grass"
   "poison" "poison" "veneno" "poison" "venenoso" "poison"
   "psychic" "psychic" "psiquico" "psychic"
   "fire" "fire" "fogo" "fire"
   "ground" "ground" "terra" "ground" "terrestre" "ground"
   "flying" "flying" "voador" "flying"
   "bug" "bug" "inseto" "bug"
   "ghost" "ghost" "fantasma" "ghost"
   "dragon" "dragon" "dragao" "dragon"
   "ice" "ice" "gelo" "ice"
   "fighting" "fighting" "lutador" "fighting" "luta" "fighting"
   "normal" "normal" "steel" "steel" "aco" "steel"
   "dark" "dark" "sombrio" "dark" "fairy" "fairy" "fada" "fairy"})

(defn tipo-canonico [t]
  (let [n (sem-acento t)]
    (get alias-tipo n n)))

(defn tipos-de-registro [p]
  (mapv tipo-canonico (or (:tipos p) (get p "tipos") [])))

(defn especialidade [ginasio-or-id]
  (let [g (if (map? ginasio-or-id) ginasio-or-id (obter-ginasio ginasio-or-id))]
    (tipo-canonico (or (:tipo g) ""))))

(defn contar-especialidade [ginasio registros]
  (let [esp (especialidade ginasio)]
    (count (filter #(contains? (set (tipos-de-registro %)) esp) registros))))

(defn validar-especializacao!
  "Exatamente três identidades e pelo menos dois Pokémon da especialidade.
   Tipo duplo conta. Não altera a coleção."
  [ginasio registros]
  (validar-time-ocupacao! (range (count registros)) registros)
  (let [ids (keep #(or (:id-pokemon %) (get % "id-pokemon")) registros)]
    (when (and (seq ids) (not= (count ids) (count (set ids))))
      (throw (err/error :gym_team_duplicate_identity {:ids (vec ids)}))))
  (let [n (contar-especialidade ginasio registros)
        esp (especialidade ginasio)]
    (when (< n 2)
      (throw (err/error :gym_team_specialty
                        {:gym-id (:id ginasio) :tipo esp :encontrados n :exigidos 2}))))
  true)

(defn modo-desafio
  "nil/desconhecido = legado (insígnia e território juntos, compatível com batalhas em curso)."
  [v]
  (case (sem-acento v)
    ("territorio" "territorial") :territorio
    ("insignia" "npc") :insignia
    ("elite") :elite
    ("campeao") :campeao
    :legado))

(defn protecao-ate [ocupacao]
  (or (:protecao-ate ocupacao) (get ocupacao "protecao-ate")))

(defn protegido?
  [ocupacao agora]
  (let [ate (protecao-ate ocupacao)]
    (boolean (and ocupacao ate (< (long agora) (long ate))))))

(defn protecao-restante-ms
  [ocupacao agora]
  (let [ate (protecao-ate ocupacao)]
    (if (and ate (< (long agora) (long ate)))
      (- (long ate) (long agora))
      0)))

(defn assert-limite-territorial!
  [gym-ids]
  (let [ids (vec (distinct (remove str/blank? (map str gym-ids))))]
    (when (>= (count ids) limite-territorios)
      (throw (err/error :gym_territory_limit
                        {:limite limite-territorios :ginasios ids})))
    true))

(defn conquista-territorial?
  "Vitória contra NPC do território ou contra outro líder. Não olha insígnia."
  [ocupacao desafiante-player-key]
  (or (nil? (:player-key ocupacao))
      (not= (:player-key ocupacao) desafiante-player-key)))

(defn plano-moedas-evento
  "Moedas de conquista/defesa territorial contra o mesmo teto diário de 100.
   Payable 0 com a flag econômica desligada."
  [{:keys [tipo already-today economy-enabled?]}]
  (let [bruta (case tipo
                :conquista moedas-conquista-territorial
                :defesa moedas-defesa-territorial
                0)
        capped (aplicar-teto-diario bruta already-today)
        enabled? (boolean economy-enabled?)]
    {:gross bruta
     :capped capped
     :payable (if (and enabled? (pos? capped)) capped 0)
     :economy-enabled? enabled?}))

(def pontos-conquista 25)
(def pontos-defesa 10)
(def pontos-derrota 3)
(def pontos-hora 2)
(def horas-pontos-max 8)
(def janela-mesmo-par-ms (* 12 60 60 1000))

(defn pontos-dominio
  [duration-ms]
  (* pontos-hora
     (min horas-pontos-max
          (quot (max 0 (long (or duration-ms 0))) (* 60 60 1000)))))

(defn par-jogadores [a b]
  (vec (sort [(str a) (str b)])))

(defn pontuacao-elegivel?
  "O mesmo par não pontua de novo dentro da janela. NPC de insígnia não entra."
  [{:keys [modo pares desafiante defensor agora]}]
  (if (= modo :insignia)
    false
    (let [alvo (par-jogadores desafiante defensor)
          limite (- (long (or agora 0)) janela-mesmo-par-ms)]
      (not (some (fn [{:keys [par em]}]
                   (and (= par alvo)
                        (>= (long (or em 0)) limite)))
                 pares)))))

(defn pontos-resultado
  "Pontos de temporada. Desistência e timeout não pontuam."
  [{:keys [outcome conquista? defesa? duration-ms elegivel?]}]
  (if-not elegivel?
    0
    (case outcome
      :win (if conquista? pontos-conquista 0)
      :lose (if defesa? pontos-defesa pontos-derrota)
      (:abandoned :idle-timeout) 0
      0)))

(def elite-quatro
  [{:id "lorelei" :nome "Lorelei" :especialidade "Gelo" :tipo "ice" :nivel 75
    :pool ["dewgong" "cloyster" "jynx" "lapras"]}
   {:id "bruno" :nome "Bruno" :especialidade "Lutador" :tipo "fighting" :nivel 78
    :pool ["onix" "hitmonchan" "hitmonlee" "machamp"]}
   {:id "agatha" :nome "Agatha" :especialidade "Fantasma" :tipo "ghost" :nivel 80
    :pool ["gengar" "golbat" "haunter" "arbok"]}
   {:id "lance" :nome "Lance" :especialidade "Dragão" :tipo "dragon" :nivel 82
    :pool ["gyarados" "dragonair" "aerodactyl" "dragonite"]}])

(def campeao-npc
  {:id "campeao"
   :nome "Campeão Pokémon"
   :lider "Campeão"
   :nivel 85
   :tipo "dragon"
   :pool ["venusaur" "charizard" "blastoise"]
   :time ["venusaur" "charizard" "blastoise"]})

(def regras-elite
  "A Elite é em sequência. Derrota ou desistência volta para Lorelei.
   Entre um membro e outro o time precisa estar saudável — não há cura automática.
   Use a Enfermeira Joy ou itens antes de continuar.")

(defn oito-insignias?
  [insignias]
  (let [ids (set (if (map? insignias) (keys insignias) insignias))]
    (every? #(contains? ids (:id %)) ginasios)))

(defn proximo-elite
  "Índice do próximo membro. Progresso é o vetor de ids derrotados em ordem.
   Qualquer quebra reinicia."
  [progresso]
  (let [esperado (mapv :id elite-quatro)
        prog (vec (or progresso []))]
    (if (and (<= (count prog) (count esperado))
             (= prog (subvec esperado 0 (count prog))))
      (when (< (count prog) (count esperado))
        (nth elite-quatro (count prog)))
      (first elite-quatro))))

(defn registrar-elite
  "Vitória avança só se o membro é o próximo. Derrota zera."
  [progresso membro-id venceu?]
  (if-not venceu?
    []
    (let [prox (:id (proximo-elite progresso))]
      (if (= prox (str membro-id))
        (conj (vec (or progresso [])) (str membro-id))
        (vec (or progresso []))))))

(defn elite-completa?
  [progresso]
  (= (mapv :id elite-quatro) (vec progresso)))

(def protecao-campeao-ms protecao-inicial-ms)

(defn pode-desafiar-campeao?
  [{:keys [elite-completa?]}]
  (boolean elite-completa?))

(defn transferir-titulo
  "Vitória válida troca o campeão. Derrota, desistência e timeout mantêm.
   Sem campeão, a vitória registra o desafiante no lugar do NPC."
  [{:keys [campeao desafiante venceu? agora equipe nome save-id]}]
  (cond
    (and venceu? desafiante)
    {:campeao {:player-key desafiante
               :save-id save-id
               :nome (or nome desafiante)
               :desde agora
               :equipe (vec equipe)
               :defesas 0
               :protecao-ate (+ (long agora) protecao-campeao-ms)}
     :anterior campeao
     :transferiu? true}
    :else
    {:campeao (when campeao
                (cond-> campeao
                  (not venceu?) (update :defesas (fnil inc 0))))
     :anterior campeao
     :transferiu? false}))

(def ^:private calendario-territorial (ZoneId/of mundo/default-timezone))
(def ^:private calendario-territorial-anterior (ZoneId/of "America/Campo_Grande"))

(defn- inicio-do-dia-ms [^LocalDate dia ^ZoneId zona]
  (-> dia (.atStartOfDay zona) .toInstant .toEpochMilli))

(defn semana-territorial
  "Segunda 00h até a próxima segunda 00h, no horário de São Paulo."
  [agora-ms]
  (let [data (-> (Instant/ofEpochMilli (long agora-ms))
                 (.atZone calendario-territorial)
                 (.toLocalDate))
        segunda (.minusDays data (dec (.getValue (.getDayOfWeek data))))]
    {:week (str segunda)
     :inicio-ms (inicio-do-dia-ms segunda calendario-territorial)
     :fim-ms (inicio-do-dia-ms (.plusDays segunda 7) calendario-territorial)
     :timezone mundo/default-timezone}))

(defn ajustar-calendario-temporada
  "Converte os limites de temporadas abertas persistidas no calendário antigo.
  Sem mudar chave semanal, pontos, prêmios ou o histórico já encerrado."
  [{:keys [week inicio-ms fim-ms closed?] :as estado}]
  (if (and (not closed?) (string? week) (number? inicio-ms) (number? fim-ms))
    (try
      (let [segunda (LocalDate/parse week)
            proxima (.plusDays segunda 7)]
        (if (and (= 1 (.getValue (.getDayOfWeek segunda)))
                 (= inicio-ms (inicio-do-dia-ms segunda calendario-territorial-anterior))
                 (= fim-ms (inicio-do-dia-ms proxima calendario-territorial-anterior)))
          (assoc estado
                 :inicio-ms (inicio-do-dia-ms segunda calendario-territorial)
                 :fim-ms (inicio-do-dia-ms proxima calendario-territorial))
          estado))
      (catch java.time.format.DateTimeParseException _ estado))
    estado))

(defn nova-temporada
  [chat-id agora-ms]
  (let [s (semana-territorial agora-ms)]
    {:chat-id (str chat-id)
     :week (:week s)
     :inicio-ms (:inicio-ms s)
     :fim-ms (:fim-ms s)
     :ranking {}
     :pares []
     :closed? false}))

(defn registrar-tentativa-par
  "Marca o par mesmo quando a pontuação é zero, para a janela anti-farm valer."
  [estado {:keys [desafiante defensor agora]}]
  (if (or (:closed? estado) (str/blank? (str desafiante)))
    estado
    (update estado :pares
            (fn [pares]
              (->> (conj (vec pares)
                         {:par (par-jogadores desafiante defensor)
                          :em (long (or agora 0))})
                   (take-last 40)
                   vec)))))

(defn ranking-ordenado
  "Desempate: pontos, conquistas, defesas, nome, player-key."
  [estado]
  (->> (or (:ranking estado) {})
       (map (fn [[k v]] (assoc v :player-key (str k))))
       (sort-by (juxt (comp - long :pontos)
                      (comp - long :conquistas)
                      (comp - long :defesas)
                      #(or (:nome %) "")
                      :player-key))
       vec))

(defn registrar-pontos-temporada
  [estado {:keys [player-key nome pontos tipo agora defensor save-id]}]
  (let [pontos (long (or pontos 0))]
    (if (or (:closed? estado) (not (pos? pontos)) (str/blank? (str player-key)))
      estado
      (let [k (str player-key)
            row (merge {:pontos 0 :conquistas 0 :defesas 0 :participacoes 0 :nome nome}
                       (get (:ranking estado) k))
            row (-> row
                    (update :pontos + pontos)
                    (assoc :nome (or nome (:nome row) k))
                    (update :conquistas + (if (= tipo :conquista) 1 0))
                    (update :defesas + (if (= tipo :defesa) 1 0))
                    (update :participacoes inc))]
        (-> estado
            (assoc-in [:ranking k] row)
            (update :pares
                    (fn [pares]
                      (->> (conj (vec pares)
                                 {:par (par-jogadores k defensor)
                                  :em (long (or agora 0))})
                           (take-last 40)
                           vec)))
            (assoc-in [:ranking k :save-id] (or save-id (:save-id row))))))))

(def premios-temporada
  "Títulos sempre. Moedas só se a flag econômica estiver ligada na liquidação."
  {1 {:titulo "Mestre dos Ginásios" :moedas 30}
   2 {:titulo "Guardião de Kanto" :moedas 20}
   3 {:titulo "Líder de Elite" :moedas 10}})

(defn premio-lugar
  [lugar economy-enabled?]
  (when-let [p (get premios-temporada (long lugar))]
    {:lugar (long lugar)
     :titulo (:titulo p)
     :moedas (if economy-enabled? (long (:moedas p)) 0)}))

(defn encerrar-temporada
  [estado]
  (let [ranking (ranking-ordenado estado)]
    (assoc estado
           :closed? true
           :ranking-final ranking
           :premios (mapv (fn [i row]
                            (merge row (premio-lugar (inc i) false)))
                          (range) (take 3 ranking)))))

(defn simulacao-economia-v2
  "Comparação v1 × v2 sem creditar nada. A flag continua desligada por padrão."
  []
  (let [h (* 60 60 1000)]
    {:flag-default false
     :v1-ocupacao-8h (permanencia-bruta-moedas (* 8 h))
     :v2-ocupacao-8h (permanencia-bruta-moedas (* 8 h) "v2")
     :conquista moedas-conquista-territorial
     :defesa moedas-defesa-territorial
     :teto-diario permanencia-teto-diario
     :cenario-dois-territorios-8h-mais-uma-conquista
     (min permanencia-teto-diario
          (+ (permanencia-bruta-moedas (* 8 h) "v2")
             (permanencia-bruta-moedas (* 8 h) "v2")
             moedas-conquista-territorial))
     :nota "Ocupação sem política permanece na v1. Nada é recalculado para trás."}))

(defn obter-elite
  [id]
  (let [nid (sem-acento id)]
    (some #(when (or (= nid (sem-acento (:id %)))
                     (= nid (sem-acento (:nome %))))
             (assoc % :lider (:nome %)
                    :nome (str "Elite — " (:nome %))
                    :item nil
                    :time (:pool %)))
          elite-quatro)))
