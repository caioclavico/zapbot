(ns pokemon.domain.raid-capture-stats
  "Conversão de chefe em Pokémon novo, sem herdar escala de combate.
   Fonte: stats brutos exatos da mesma revisão PokeAPI do catálogo local Node.
   O catálogo de chefes e o combate não são modificados."
  (:require [clojure.edn :as edn]
            [clojure.java.io :as io]
            [clojure.string :as str]
            [pokemon.domain.errors :as err]
            [pokemon.domain.growth :as growth]
            [pokemon.domain.hunt :as hunt]
            [pokemon.domain.species-hp :as hp]))

(def catalog-version "raid-capture-base-stats-v1")
(def catalog-resource "pokemon/domain/data/raid_capture_base_stats_v1.edn")

(defn- unavailable!
  [species reason]
  (throw (err/error :raid_capture_species_data_missing
                    {:species species :reason reason})))

(defonce ^:private snapshot
  (delay
    (try
      (let [resource (io/resource catalog-resource)
            data (when resource (edn/read-string (slurp resource)))]
        (when-not (and (= catalog-version (:version data))
                       (string? (:source-revision data))
                       (map? (:species data)))
          (unavailable! nil :catalog-invalid))
        data)
      (catch Exception e
        (if (= :raid_capture_species_data_missing (err/error-code e))
          (throw e)
          (unavailable! nil :catalog-unreadable))))))

(defn catalog
  "Revisão local imutável; sem I/O de rede."
  []
  @snapshot)

(defn- field [m k]
  (get m k (get m (name k))))

(defn- slug [value]
  (when (and (string? value) (not (str/blank? value)))
    (-> value str/trim str/lower-case (str/replace #"\s+" "-"))))

(defn capture-template
  "Monta registro novo Nv1, antes da rolagem/débito.
   A identidade é resolvida por espécie canônica exata (nome legado apenas
   na ausência de species); dex-id presente precisa concordar. Não há
   arredondamento inverso de boss nem fallback para stats inventados.
   Preserva os golpes/raridade/tipo/shiny do encontro e ignora estado de
   combate/XP/nível/IDs que não pertencem ao novo Pokémon."
  [boss]
  (let [explicit (field boss :species)
        species (if (nil? explicit) (slug (field boss :nome)) (slug explicit))
        {:keys [id stats]} (get-in (catalog) [:species species])
        boss-dex (field boss :dex-id)
        _ (when-not (and (integer? id) (pos? id)
                         (vector? stats) (= 6 (count stats))
                         (every? #(and (integer? %) (pos? %)) stats))
            (unavailable! species :stats-missing-or-invalid))
        _ (when (and (some? boss-dex) (not= boss-dex id))
            (unavailable! species :species-dex-mismatch))
        [base-hp atk def spa spd spe] stats
        hp-fields (hp/aplicar-hp-especie {:base-hp base-hp :nivel 1 :full? true})
        shiny? (boolean (or (field boss :shiny) (field boss :shiny?)))
        record (merge hp-fields
                      {:species species
                       :nome (or (field boss :nome) species)
                       :nivel 1
                       :ataque (hunt/suavizar-stat atk)
                       :defesa (hunt/suavizar-stat def)
                       :atq-esp (hunt/suavizar-stat spa)
                       :def-esp (hunt/suavizar-stat spd)
                       :veloc (hunt/suavizar-stat spe)
                       :xp-desde-nivel 0
                       :amizade 70
                       :status nil
                       :raridade (or (field boss :raridade) "comum")
                       :tipos (vec (or (field boss :tipos) []))
                       :golpes (vec (or (field boss :golpes) []))
                       :shiny shiny?})]
    (growth/ensure-flat9-v2
     (reduce (fn [r k]
               (if-let [v (field boss k)] (assoc r k v) r))
             record
             [:imagem :imagem-shiny :habilidade :taxa-captura]))))
