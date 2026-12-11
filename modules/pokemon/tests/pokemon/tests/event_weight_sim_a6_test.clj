(ns pokemon.tests.event-weight-sim-a6-test
  "Simulação ≥10k encontros — chance-surto=25 (RC Combat UX+Eventos)."
  (:require [clojure.set :as set]
            [clojure.test :refer [deftest is]]
            [pokemon.domain.hunt :as hunt]
            [pokemon.domain.outbreak :as outbreak]))

(defn- simular
  [n chance]
  (let [hits (count (filter #(< (mod (* % 7919) 100) chance) (range n)))]
    {:n n :chance chance :hits hits
     :pct (double (/ hits n))}))

(deftest surto-efetivo-cerca-de-25pct
  (is (= 25 hunt/chance-surto))
  (let [n 10000
        rolls (map #(mod (* % 7919) 100) (range n))
        hits (count (filter hunt/surto? rolls))
        pct (/ (double hits) n)]
    (is (< 0.22 pct 0.28) (str "chance-surto=25 → pct=" pct))
    (println "EVENT_WEIGHT_SIM" {:n n :pct pct :chance-surto hunt/chance-surto})))

(deftest surto-vs-legado-50-concentra-menos
  (let [legado (simular 10000 50)
        atual (simular 10000 hunt/chance-surto)]
    (is (< (:pct atual) (:pct legado)))
    (is (< 0.22 (:pct atual) 0.28))))

(deftest surtos-sem-presenca-fixa-nem-repeticoes-imediatas
  (let [len (count outbreak/themes) n (* len 32)
        rosters (mapv (fn [i] (outbreak/current (* i outbreak/duration-ms) {})) (range n))]
    (is (= 6 len))
    (is (every? #(= 4 (count (:especies %)) (count (set (:especies %)))) rosters))
    (is (not-any? #(some #{"eevee"} (:especies %)) rosters))
    (is (every? empty? (map (fn [a b] (set/intersection (set (:especies a)) (set (:especies b))))
                           rosters (drop len rosters))))
    (is (every? empty? (map (fn [a b] (set/intersection (set (:especies a)) (set (:especies b))))
                           rosters (rest rosters))))
    (is (every? (fn [r]
                  (let [tiers (map outbreak/eligible-tier (:especies r))]
                    (and (every? #{"comum" "incomum" "raro"} tiers)
                         (<= (count (filter #{"raro"} tiers)) 1))))
                rosters))
    (is (= (outbreak/current 0 {}) (outbreak/current (dec outbreak/duration-ms) {})))))

(deftest prioriza-pouco-capturados-na-mesma-faixa
  (let [pool ["poliwag" "shellder" "psyduck" "horsea" "tentacool"
              "magikarp" "seaking" "mew" "lugia" "ultra-necrozma" "totodile"]
        counts (zipmap pool (repeat 100))
        counts (assoc counts "psyduck" 2 "totodile" 1)
        normal (outbreak/pick pool 17 2 counts)
        especial (outbreak/pick pool 17 5 counts)]
    (is (= "psyduck" (first normal)))
    (is (some #{"seaking"} normal))
    (is (not-any? #{"mew" "lugia" "ultra-necrozma" "totodile"} normal))
    (is (= "totodile" (peek especial)))))
