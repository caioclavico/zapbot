(ns pokemon.tests.level-evolution-catalog-test
  (:require [clojure.edn :as edn]
            [clojure.java.io :as io]
            [clojure.test :refer [deftest is testing]]
            [pokemon.domain.level-evolution :as evo]))

(defn- registro [species nivel]
  {:id-pokemon "fixture" :species species :nome "apelido"
   :nivel nivel :xp-total 120 :xp-desde-nivel 3 :shiny true
   :hp 60 :hp-atual 0 :status "desmaiado" :golpes []})

(deftest todas-as-regras-novas-preservam-o-pokemon
  (let [{:keys [source rules]}
        (-> "pokemon/domain/data/level_evolution_linear_v1.edn" io/resource slurp edn/read-string)]
    (is (re-find #"/tree/[0-9a-f]{40}/" source))
    (is (= 234 (count rules)))
    (doseq [[species {:keys [target nivel-min nome-oficial hp]}] rules]
      (testing species
        (is (= {:species target :nome nome-oficial :nivel-min nivel-min
                :amizade-min 0 :catalog-version evo/catalog-version}
               (evo/proxima (registro species 1))))
        (is (nil? (evo/prepare (registro species (dec nivel-min)))))
        (doseq [nivel (distinct [nivel-min (min 100 (+ nivel-min 3))])]
          (let [antes (registro species nivel)
                plano (evo/prepare antes)
                depois (evo/apply-prepared antes plano)
                preservar [:id-pokemon :nivel :xp-total :xp-desde-nivel :shiny :hp-atual]]
            (is (= target (:target plano) (:species depois)))
            (is (= hp (get-in plano [:dados :hp-base])))
            (is (= (select-keys antes preservar) (select-keys depois preservar)))))))))

(deftest especiais-e-formas-nao-herdam-regras-diferentes
  (doseq [species ["eevee" "riolu" "pikachu" "nincada" "kadabra" "clamperl"
                   "sandshrew-alola" "meowth-galar" "cosmoem" "infernape"]]
    (is (nil? (evo/prepare (registro species 100))) species))
  (is (= ["sandslash" 22] ((juxt :species :nivel-min) (evo/proxima (registro "sandshrew" 22)))))
  (is (= ["monferno" 14] ((juxt :species :nivel-min) (evo/proxima (registro "chimchar" 14)))))
  (is (= ["infernape" 36] ((juxt :species :nivel-min) (evo/proxima (registro "monferno" 36)))))
  (is (= ["charmeleon" 16] ((juxt :species :nivel-min) (evo/proxima (registro "charmander" 16))))))
