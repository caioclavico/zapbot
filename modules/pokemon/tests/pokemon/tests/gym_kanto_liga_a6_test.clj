(ns pokemon.tests.gym-kanto-liga-a6-test
  "Liga de Kanto: oito ginásios, insígnia separada do território, nível efetivo."
  (:require [clojure.test :refer [deftest is testing]]
            [pokemon.domain.gym :as gym]
            [pokemon.domain.xp :as xp]))

(def ^:private legado
  #{"pedra" "agua" "eletrico" "planta" "fogo"})

(deftest oito-ginasios-e-fogo-preservado
  (is (= ["pedra" "agua" "eletrico" "planta" "venenoso" "psiquico" "fogo" "terrestre"]
         (mapv :id gym/ginasios)))
  (is (= 60 (:nivel (gym/obter-ginasio "fogo"))))
  (is (= "Blaine" (:lider (gym/obter-ginasio "fogo"))))
  (is (= "pedra-fogo" (:item (gym/obter-ginasio "🔥 Fogo"))))
  (is (= "venenoso" (gym/normalizar-id-ginasio "Koga")))
  (is (= "terrestre" (gym/normalizar-id-ginasio "Giovanni")))
  (is (= "psiquico" (gym/normalizar-id-ginasio "psíquico"))))

(deftest progresso-antigo-nao-apaga-insignia
  (testing "quem já tem Fogo continua desbloqueado nesse ginásio"
    (is (gym/desbloqueado? legado "fogo"))
    (is (gym/desbloqueado? {"fogo" "2026-01-01"} "fogo")))
  (testing "Koga abre porque Planta já foi conquistada; Sabrina ainda não"
    (is (gym/desbloqueado? legado "venenoso"))
    (is (not (gym/desbloqueado? legado "psiquico"))))
  (testing "iniciante segue a cadeia nova"
    (is (gym/desbloqueado? #{} "pedra"))
    (is (not (gym/desbloqueado? #{"pedra" "agua" "eletrico" "planta"} "fogo")))))

(deftest nivel-efetivo-nao-mexe-no-persistido
  (let [original {:nivel 100 :hp 200 :hp-atual 100 :ataque 80
                  :defesa 70 :atq-esp 60 :def-esp 50 :veloc 40}
        copia (gym/normalizar-combate original 60)]
    (is (= 100 (:nivel original)))
    (is (= 200 (:hp original)))
    (is (= 100 (:nivel-real copia)))
    (is (= 60 (:nivel-efetivo copia)))
    (is (true? (:nivel-limitado? copia)))
    (is (< (:hp copia) 200))
    (is (< (:hp-atual copia) 100))
    (is (pos? (:hp-atual copia)))
    (let [baixo (gym/normalizar-combate {:nivel 12 :hp 30 :ataque 10
                                         :defesa 10 :atq-esp 10 :def-esp 10 :veloc 10}
                                        60)]
      (is (= 30 (:hp baixo)))
      (is (false? (:nivel-limitado? baixo)))
      (is (= 12 (:nivel-efetivo baixo)))))
  (testing "o fator é o mesmo 1.03 do crescimento canônico"
    (is (= xp/fator-crescimento-por-nivel 1.03))))

(deftest especialidade-aceita-tipo-duplo
  (let [g (gym/obter-ginasio "fogo")
        time [{:id-pokemon "a" :tipos ["fire" "flying"] :hp 1}
              {:id-pokemon "b" :tipos ["fire"] :hp 1}
              {:id-pokemon "c" :tipos ["dragon" "ground"] :hp 1}]]
    (is (true? (gym/validar-especializacao! g time)))
    (is (thrown? clojure.lang.ExceptionInfo
                 (gym/validar-especializacao!
                  g [{:id-pokemon "a" :tipos ["fire"]}
                     {:id-pokemon "b" :tipos ["water"]}
                     {:id-pokemon "c" :tipos ["ground"]}])))))

(deftest modos-e-protecao
  (is (= :insignia (gym/modo-desafio "npc")))
  (is (= :territorio (gym/modo-desafio "território")))
  (is (= :legado (gym/modo-desafio nil)))
  (let [ocup {:protecao-ate 30000 :player-key "p"}]
    (is (gym/protegido? ocup 29999))
    (is (not (gym/protegido? ocup 30000)))
    (is (= 1000 (gym/protecao-restante-ms ocup 29000))))
  (is (thrown? clojure.lang.ExceptionInfo
               (gym/assert-limite-territorial! ["pedra" "agua"])))
  (is (true? (gym/assert-limite-territorial! ["pedra"]))))

(deftest economia-v2-nao-altera-v1
  (is (= 100 (gym/permanencia-bruta-moedas (* 8 60 60 1000))))
  (is (= 40 (gym/permanencia-bruta-moedas (* 8 60 60 1000) "v2")))
  (is (= 5 (gym/permanencia-bruta-moedas (* 60 60 1000) "v2")))
  (is (= 2 (gym/permanencia-bruta-moedas (* 30 60 1000) "v2")))
  (is (= 0 (:moedas (gym/recompensa-vitoria :primeira 0))))
  (let [plano (gym/plano-moedas-evento
               {:tipo :conquista :already-today 90 :economy-enabled? true})]
    (is (= 10 (:payable plano)))))

(deftest temporada-e-elite
  (is (= 16 (gym/pontos-dominio (* 12 60 60 1000))))
  (is (false? (gym/pontuacao-elegivel?
               {:modo :insignia :agora 10 :desafiante "a" :defensor "b"})))
  (is (false? (gym/pontuacao-elegivel?
               {:modo :territorio :agora 1000
                :desafiante "a" :defensor "b"
                :pares [{:par ["a" "b"] :em 900}]})))
  (is (= 0 (gym/pontos-resultado {:outcome :abandoned :elegivel? true :conquista? true})))
  (is (gym/oito-insignias? (set (map :id gym/ginasios))))
  (is (= "lorelei" (:id (gym/proximo-elite []))))
  (is (= ["lorelei"] (gym/registrar-elite [] "lorelei" true)))
  (is (= [] (gym/registrar-elite ["lorelei"] "bruno" false)))
  (is (gym/elite-completa? (mapv :id gym/elite-quatro)))
  (let [t (gym/transferir-titulo {:campeao nil :desafiante "ash" :venceu? true
                                  :agora 10 :equipe ["charizard"]})]
    (is (:transferiu? t))
    (is (= "ash" (get-in t [:campeao :player-key])))))

(deftest semana-territorial-dura-sete-dias
  (let [s (gym/semana-campo-grande 1740000000000)]
    (is (< (:inicio-ms s) 1740000000000 (:fim-ms s)))
    (is (= (* 7 24 60 60 1000) (- (:fim-ms s) (:inicio-ms s))))
    (is (= "America/Campo_Grande" (:timezone s)))))

(deftest simulacao-economica-nao-liga-a-flag
  (let [s (gym/simulacao-economia-v2)]
    (is (false? (:flag-default s)))
    (is (= 100 (:v1-ocupacao-8h s)))
    (is (= 40 (:v2-ocupacao-8h s)))
    (is (<= (:cenario-dois-territorios-8h-mais-uma-conquista s) 100))))

(deftest ranking-desempata-por-conquistas
  (let [e (-> (gym/nova-temporada "c" 1740000000000)
              (gym/registrar-pontos-temporada
               {:player-key "a" :nome "Ana" :pontos 10 :tipo :defesa :agora 1 :save-id "a"})
              (gym/registrar-pontos-temporada
               {:player-key "b" :nome "Bia" :pontos 10 :tipo :conquista :agora 1 :save-id "a"}))]
    (is (= "b" (:player-key (first (gym/ranking-ordenado e)))))
    (is (= 1 (:conquistas (first (gym/ranking-ordenado e)))))))
