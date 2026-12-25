(ns pokemon.tests.shop-item-details-test
  (:require [clojure.test :refer [deftest is]]
            [odisseu.persistence.datomic :as persistence]
            [pokemon.application.trainer :as trainer]
            [pokemon.domain.shop :as shop]
            [pokemon.infrastructure.datomic.store :as store]
            [pokemon.infrastructure.http.bridge :as bridge]
            [pokemon.infrastructure.http.json :as json])
  (:import [java.net URI URLEncoder]
           [java.net.http HttpClient HttpRequest HttpRequest$BodyPublishers HttpResponse$BodyHandlers]
           [java.nio.file Files]
           [java.nio.file.attribute FileAttribute]))

(deftest descricao-por-id-nome-ou-alias
  (doseq [it (shop/catalogo-loja)]
    (is (= (:item-id it) (:item-id (shop/item-detalhes (:nome it)))))
    (is (seq (:descricao (shop/item-detalhes (:item-id it))))))
  (is (= "pocao-maxima" (:item-id (shop/item-detalhes "Porção Máxima"))))
  (is (= "pedra-solar" (:item-id (shop/item-detalhes "Pedra do Sol"))))
  (is (= nil (:preco (shop/item-detalhes "Chicote Doce"))))
  (is (nil? (shop/item-detalhes "arquivo/fora/do/catalogo"))))

(deftest bridge-detalhes-sem-save-e-loja-sem-descricao
  (let [dir (str (Files/createTempDirectory "odisseu-shop-item" (make-array FileAttribute 0)))
        db-client (persistence/client {:system "odisseu-item-details-tests" :storage-dir dir})
        s (store/make-store (persistence/ensure-db! db-client "item-details"))
        _ (trainer/bootstrap! s)
        _ (trainer/create-trainer! s {:chat-id "test-group" :player-id "test-owner"})
        srv (bridge/start! {:port 0 :token "fixture-token" :store s})
        client (HttpClient/newHttpClient)
        call (fn [path method auth?]
               (let [req (-> (HttpRequest/newBuilder (URI/create (str "http://127.0.0.1:" (:port srv) path)))
                             (.method method (HttpRequest$BodyPublishers/noBody)))
                     _ (when auth? (.header req "Authorization" "Bearer fixture-token"))
                     resp (.send client (.build req) (HttpResponse$BodyHandlers/ofString))]
                 [(.statusCode resp) (try (json/read-str (.body resp)) (catch Exception _ nil))]))
        detail (fn [name] (str "/v1/shop/item?item=" (URLEncoder/encode name "UTF-8")))
        get-item (fn [name] (get-in (second (call (detail name) "GET" true)) ["data" "item"]))]
    (try
      (is (= 401 (first (call (detail "restos") "GET" false))))
      (is (= 405 (first (call (detail "restos") "POST" true))))
      (is (= 400 (first (call "/v1/shop/item" "GET" true))))
      (is (= 400 (first (call (detail (apply str (repeat 101 "x"))) "GET" true))))
      (is (nil? (get-item "não existe")))
      (let [band (get-item "Faixa de Foco")
            food (get-item "restos")
            reward (get-item "Magmarizador")
            [_ list-dto] (call "/v1/shop?chatId=test-group&playerId=test-owner" "GET" true)
            items (get-in list-dto ["data" "itens"])]
        (is (= "faixa-foco" (get band "itemId")))
        (is (= 55 (get band "preco")))
        (is (re-find #"HP cheio.+1 HP.+uma vez por batalha" (get band "descricao")))
        (is (re-find #"1/16.+fim do turno" (get food "descricao")))
        (is (re-find #"Magmar.+Magmortar" (get reward "descricao")))
        (is (nil? (get reward "preco")))
        (is (seq items))
        (is (every? #(not (contains? % "descricao")) items))
        (is (not-any? #(= "magmarizador" (get % "itemId")) items)))
      (finally (bridge/stop! srv)))))
