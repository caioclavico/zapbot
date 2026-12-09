(ns zapbot.pokemon.legacy.ajuda-test
  (:require [cljs.test :refer-macros [deftest is]]
            [clojure.string :as str]
            [zapbot.pokemon.legacy.ajuda :as ajuda]))

(deftest ajuda-de-ataque-aceita-comando-e-atalho
  (let [texto (ajuda/resposta "atacar ajuda")]
    (is (str/includes? texto "Como usar: atacar"))
    (is (= texto (ajuda/resposta "atk ajuda") (ajuda/resposta "ajuda ataque")))
    (is (nil? (ajuda/resposta "atacar 1")))))

(deftest ajd-exibe-todos-os-atalhos-pokemon
  (let [texto (ajuda/resposta "ajd")]
    (is (str/includes? texto "Comandos Pokémon abreviados"))
    (doseq [atalho ["ajd" "atk" "def" "cur" "pot" "pmax" "sai"
                    "cac" "cap" "ini" "dex" "pdx" "tm" "mch" "fav" "tre"
                    "gin" "lig" "evt" "des" "dsf" "fru" "ran" "hist"
                    "abr" "ent" "sal" "usa" "exc" "apa" "rm"
                    "evo" "troca" "doa" "eqp" "esc" "rmg" "apr" "reap"
                    "rev" "can" "mis" "pre" "res"]]
      (is (str/includes? texto (str "`" atalho "`")) atalho)))
  (is (= (ajuda/resposta "ajd") (ajuda/resposta "ajuda atalhos"))))
