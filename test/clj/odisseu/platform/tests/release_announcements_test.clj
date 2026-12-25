(ns odisseu.platform.tests.release-announcements-test
  (:require [clojure.test :refer [deftest is testing]]
            [odisseu.platform.domain.release-announcements :as release]))

(deftest deterministic-key-and-event
  (let [input {:version "12.8.7" :content-hash "abc" :chat-id "pilot@g.us"}]
    (is (= "12.8.7:abc:pilot@g.us" (release/idempotency-key input)))
    (is (= {:type :release :release-version "12.8.7" :content-hash "abc"
            :chat-id "pilot@g.us" :idempotency-key "12.8.7:abc:pilot@g.us"
            :eligibility :eligible} (release/event input)))))

(deftest all-gates-and-allowlist-required
  (let [base {:enabled? true :jvm-healthy? true :node-healthy? true
              :datomic-accessible? true :whatsapp-ready? true
              :version-confirmed? true :rollback-complete? true}]
    (is (false? (release/eligible? base)))
    (is (true? (release/eligible? (assoc base :authorized? true))))
    (doseq [gate [:jvm-healthy? :node-healthy? :datomic-accessible?
                  :whatsapp-ready? :version-confirmed? :rollback-complete?]]
      (is (false? (release/eligible? (assoc base :authorized? true gate false))) gate))))

(deftest invalid-key-cannot-create-event
  (is (nil? (release/idempotency-key {:version "12.8.7" :content-hash "" :chat-id "pilot@g.us"})))
  (is (nil? (release/event {:version "12.8.7" :content-hash "abc" :chat-id nil}))))

(deftest scoped-batch-has-no-pilot-fallback
  (let [pilot "11111@g.us"
        first-active "22222@g.us"
        second-active "33333-44444@g.us"
        scope (str "0.21.1|events-gifts-v0.21.1|" first-active "," second-active)
        base {:chat-id first-active :version "0.21.1" :content-hash "events-gifts-v0.21.1"}
        can? (fn [s m] (release/allowed-target? pilot s m (release/idempotency-key m)))]
    (is (can? nil (assoc base :chat-id pilot)))
    (is (not (can? nil base)))
    (is (can? scope base))
    (is (can? scope (assoc base :chat-id second-active)))
    (is (not (can? scope (assoc base :chat-id pilot))) "O piloto já atendido não sai de novo")
    (is (not (can? scope (assoc base :chat-id "99999@g.us"))))
    (is (not (can? scope (assoc base :chat-id "22222@c.us"))))
    (is (not (can? scope (assoc base :version "0.21.2"))))
    (is (not (can? scope (assoc base :content-hash "different"))))
    (is (not (release/allowed-target? pilot scope base "forged-key")))
    (doseq [bad ["" "*" (str scope "," first-active) (str scope ",99999@c.us")]]
      (is (not (can? bad base)))
      (is (not (can? bad (assoc base :chat-id pilot)))))))
