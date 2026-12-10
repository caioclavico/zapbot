(ns zapbot.ajuda-test
  (:require [clojure.string :as str]
            [zapbot.ajuda :as ajuda]
            #?(:clj [clojure.test :refer [deftest is]]
               :cljs [cljs.test :refer-macros [deftest is]])))

(deftest ajuda-geral-e-compacta-e-separada-do-jogo
  (let [texto (ajuda/texto "Odisseu" "!")
        categorias (map #(str/index-of texto %) ["*Grupo*" "*Utilidades*" "*Jogos*" "*Administração*"])]
    (is (every? some? categorias))
    (is (apply < categorias))
    (is (= ["!pk" "!pk ajuda" "!pk novidades"]
           (map second (re-seq #"`(!pk[^`]*)`" texto))))
    (is (< (count texto) 2100))
    (is (not (re-find #"Cassandra|\.env|�|ADMIN_NUMBERS" texto)))))

(deftest ajuda-respeita-o-prefixo-e-preserva-o-comando-resuma
  (let [texto (ajuda/texto "Odisseu" "/")]
    (is (str/includes? texto "`/pk ajuda`"))
    (is (str/includes? texto "`/enquete fechar`"))
    (is (str/includes? texto "`/bloquear anúncio`"))
    (is (str/includes? texto "`/desbloquear anúncio`"))
    (is (str/includes? texto "`/resuma [30m|8h|hoje|ontem]`"))
    (is (not (str/includes? texto "`!")))))
