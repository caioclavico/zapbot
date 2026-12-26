(ns pokemon.tests.host-witness-test
  (:require [clojure.test :refer [deftest is testing run-tests]]
            [odisseu.bridge.host-witness :as w]
            [odisseu.bridge.pro-runtime :as r]
            [pokemon.tests.pro-runtime-test :as fixture]
            [datomic.client.api :as d]
            [pokemon.application.trainer :as trainer]
            [pokemon.infrastructure.datomic.store :as pokemon]
            [odisseu.platform.infrastructure.datomic.store :as platform]
            [pokemon.infrastructure.http.bridge :as bridge]
            [pokemon.infrastructure.http.maintenance-gate :as gate])
  (:import [java.security KeyPairGenerator Signature]
           [java.nio.charset StandardCharsets]))
(defn hex [c] (apply str (repeat 64 c)))
(def pins {:scope "contabo" :endpoint "odisseu-pro-peer:8998"
           :host-id "test-host" :host-boot-id "10000000-0000-0000-0000-000000000001"
           :storage-id "synthetic-storage" :topology-sha256 (hex "a") :import-proof-sha256 (hex "b")
           :source-fence-sha256 (hex "f") :claim-sha256 (hex "1")
           :instance-id "10000000-0000-0000-0000-000000000002"
           :lease-id "10000000-0000-0000-0000-000000000003" :generation 1
           :writer-container-id (hex "c") :peer-container-id (hex "d")
           :pokemon-db-id "odisseu-pokemon-test" :platform-db-id "odisseu-platform-test"})
(defn setup []
  (let [pair (.generateKeyPair (KeyPairGenerator/getInstance "Ed25519"))
        wall (atom 1000) mono (atom 1000000000)
        a (#'w/build-authority (.getPublic pair) pins #(deref wall) #(deref mono))]
    {:pair pair :wall wall :mono mono :a a}))
(defn payload [overrides]
  (.getBytes (#'w/canonical (merge pins {:sequence 1 :issued-at-ms 1000 :expires-at-ms 7000
                                      :pokemon-db-basis 100 :platform-db-basis 80} overrides)) StandardCharsets/UTF_8))
(defn sign [pair p]
  (let [s (Signature/getInstance "Ed25519")] (.initSign s (.getPrivate pair)) (.update s p) (.sign s)))
(defn accept [ctx overrides]
  (let [p (payload overrides)] (w/accept! (:a ctx) p (sign (:pair ctx) p))))
(deftest authentic-renew-and-expiry
  (let [{:keys [a wall mono] :as c} (setup)]
    (is (nil? (r/observation a)))
    (is (true? (accept c {})))
    (let [v (r/observation a)]
      (is (= 100 (:pokemon-db-basis v)))
      (swap! wall + 1000) (swap! mono + 1000000000)
      (is (true? (accept c {})))
      (is (= (:valid-until-ns v) (:valid-until-ns (r/observation a)))))
    (is (true? (accept c {:sequence 2 :issued-at-ms 2000 :expires-at-ms 8000 :pokemon-db-basis 101})))
    (is (= 101 (:pokemon-db-basis (r/observation a))))
    (reset! mono 8000000000)
    (is (nil? (r/observation a)))
    (is (not (true? (accept c {:sequence 3 :issued-at-ms 2000 :expires-at-ms 8000}))))))
(deftest bad-evidence-permanently-refused
  (doseq [overrides [{:scope "synthetic"} {:generation 2}
                     {:storage-id "other"} {:writer-container-id (hex "e")}
                     {:pokemon-db-id "wrong"} {:import-proof-sha256 (hex "f")}
                     {:source-fence-sha256 (hex "2")} {:claim-sha256 (hex "3")}
                     {:issued-at-ms 1001} {:expires-at-ms 12001} {:expires-at-ms 999}]]
    (let [{:keys [a] :as c} (setup)]
      (is (false? (accept c overrides)))
      (is (nil? (r/observation a)))
      (is (not (true? (accept c {}))))))
  (let [{:keys [a pair] :as c} (setup) p (payload {}) sig (sign pair p)]
    (aset-byte sig 0 (unchecked-byte (bit-xor 1 (aget sig 0))))
    (is (false? (w/accept! a p sig)))
    (is (nil? (r/observation a)))))
(deftest replay-and-basis-regression
  (doseq [bad [{:sequence 1 :pokemon-db-basis 101}
               {:sequence 2 :pokemon-db-basis 99}
               {:sequence 2 :platform-db-basis 79}]]
    (let [{:keys [a] :as c} (setup)]
      (is (true? (accept c {})))
      (is (false? (accept c bad)))
      (is (nil? (r/observation a)))))
  (let [{:keys [a wall] :as c} (setup)]
    (is (true? (accept c {}))) (reset! wall 999)
    (is (nil? (r/observation a)))))
(deftest canonical-and-explicit-revocation
  (let [{:keys [a pair] :as c} (setup)
        p (.getBytes (str (String. (payload {}) StandardCharsets/UTF_8) "\n") StandardCharsets/UTF_8)]
    (is (false? (w/accept! a p (sign pair p))))
    (is (nil? (r/observation a))))
  (let [{:keys [a] :as c} (setup)]
    (is (true? (accept c {}))) (w/revoke! a)
    (is (nil? (r/observation a)))))


(deftest concurrent-revocation-never-overwritten
  (let [{:keys [a pair] :as c} (setup)
        ready (promise) release (promise) check-signature @#'w/signature-valid?]
    (is (true? (accept c {})))
    (with-redefs-fn {#'w/signature-valid? (fn [& args] (deliver ready true) @release (apply check-signature args))}
      #(let [worker (future (accept c {:sequence 2 :pokemon-db-basis 101}))]
         (try
           (is (= true (deref ready 2000 :timeout)))
           ;; Hot observation must not wait for signature verification.
           (is (= 100 (:pokemon-db-basis (r/observation a))))
           (w/revoke! a)
           (finally (deliver release true)))
         (is (not (true? (deref worker 2000 :timeout))))
         (is (nil? (r/observation a)))))))

(deftest signed-witness-real-frozen-synthetic-bridge
  (let [[pconn qconn] (fixture/dbs)
        c (fixture/config (fixture/tmp))
        pair (.generateKeyPair (KeyPairGenerator/getInstance "Ed25519"))]
    (fixture/frozen! (:maintenance-dir c))
    (trainer/bootstrap! (pokemon/make-store pconn))
    (platform/make-store qconn)
    (let [before [(:t (d/db pconn)) (:t (d/db qconn))]
          p (merge pins {:scope "synthetic" :endpoint (:endpoint c)
                         :instance-id (:instance-id c)
                         :pokemon-db-id (:pokemon-db-id c) :platform-db-id (:platform-db-id c)})
          now (System/currentTimeMillis)
          raw (.getBytes (#'w/canonical (merge p {:sequence 1 :issued-at-ms now :expires-at-ms (+ now 10000)
                                                  :pokemon-db-basis (first before) :platform-db-basis (second before)})) StandardCharsets/UTF_8)
          key (.getEncoded (.getPublic pair))]
      (with-redefs-fn {#'r/connect-pro! (fn [& _] [pconn qconn])
                       #'r/validate-db-identity! (fn [conn _ _ expected]
                                                  (is (= expected (if (identical? conn pconn) (:pokemon-db-id c) (:platform-db-id c)))))}
        #(let [{:keys [http authority]} (w/start-verified! c key p raw (sign pair raw))]
           (try
             (is (= :frozen (:phase (gate/status (:maintenance-gate http)))))
             (is (= 503 (fixture/call http "POST" "/v1/trainer/ensure" "Authorization" (str "Bearer " (:token c))
                                      "{\"chatId\":\"fixture-chat\",\"playerId\":\"fixture-player\"}")))
             (w/revoke! authority)
             (is (nil? (r/observation authority)))
             (is (= before [(:t (d/db pconn)) (:t (d/db qconn))]))
             (finally (bridge/stop! http)))))
      (is (thrown? Exception (w/start-verified! (assoc c :scope :contabo) key p raw (sign pair raw)))))))
