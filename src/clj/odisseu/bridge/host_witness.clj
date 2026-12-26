(ns odisseu.bridge.host-witness
  "Verification boundary for a future independently operated physical host controller.
   Verification of a signature is NOT verification of Docker/network/credential fencing.
   No signer, file watcher, CLI, environment activation or production launch is here."
  (:require [clojure.string :as str]
            [odisseu.bridge.pro-runtime :as runtime])
  (:import [java.nio.charset StandardCharsets]
           [java.security KeyFactory Signature MessageDigest]
           [java.security.spec X509EncodedKeySpec]
           [java.util UUID]))

(def ^:private magic "ODISSEU-PHYSICAL-WITNESS-V1")
(def ^:private pin-fields
  [:scope :endpoint :host-id :host-boot-id :storage-id :topology-sha256 :source-fence-sha256 :import-proof-sha256 :claim-sha256
   :instance-id :lease-id :generation :writer-container-id :peer-container-id
   :pokemon-db-id :platform-db-id])
(def ^:private variable-fields
  [:sequence :issued-at-ms :expires-at-ms :pokemon-db-basis :platform-db-basis])
(def ^:private fields (into pin-fields variable-fields))
(def ^:private numeric-fields (set (concat [:generation] variable-fields)))
(def ^:private max-valid-ms 10000)
(defn- fail! [] (throw (ex-info "host_witness_refused" {})))
(defn- need! [ok] (when-not ok (fail!)))
(defn- uuid-string? [s]
  (and (string? s) (try (= s (str (UUID/fromString s))) (catch Exception _ false))))
(defn- sha? [s] (and (string? s) (boolean (re-matches #"[0-9a-f]{64}" s))))
(defn- positive-long? [x] (and (integer? x) (<= 1 x Long/MAX_VALUE)))
(defn- safe-id? [s] (and (string? s) (boolean (re-matches #"[A-Za-z0-9][A-Za-z0-9._:-]{0,255}" s))))
(defn- valid-pins? [p]
  (and (= (set pin-fields) (set (keys p)))
       (#{"synthetic" "contabo"} (:scope p))
       (= (:endpoint p) (case (:scope p) "synthetic" "bridge-peer:8998" "contabo" "odisseu-pro-peer:8998" nil))
       (every? uuid-string? (map p [:host-boot-id :instance-id :lease-id]))
       (every? safe-id? (map p [:host-id :storage-id :pokemon-db-id :platform-db-id]))
       (not= (:pokemon-db-id p) (:platform-db-id p))
       (not= (:instance-id p) (:lease-id p))
       (str/starts-with? (:pokemon-db-id p) (if (= "contabo" (:scope p)) "odisseu-pokemon-" "odisseu-synthetic-http-pokemon-"))
       (str/starts-with? (:platform-db-id p) (if (= "contabo" (:scope p)) "odisseu-platform-" "odisseu-synthetic-http-platform-"))
       (every? sha? (map p [:topology-sha256 :source-fence-sha256 :import-proof-sha256 :claim-sha256 :writer-container-id :peer-container-id]))
       (not= (:writer-container-id p) (:peer-container-id p))
       (= 1 (:generation p))))

(defn- canonical [m]
  (str magic "\n"
       (apply str (map #(str (name %) "=" (get m %) "\n") fields))))
(defn- parse! [^bytes payload]
  ;; All accepted characters are ASCII. Roundtrip comparison rejects malformed
  ;; UTF8, CRLF, repeated keys, alternate integer encodings and whitespace.
  (need! (<= 1 (alength payload) 4096))
  (let [s (String. payload StandardCharsets/UTF_8)
        lines (str/split s #"\n" -1)]
    (need! (and (= (+ 2 (count fields)) (count lines)) (= magic (first lines)) (= "" (last lines))))
    (let [m (into {} (map (fn [k line]
                           (let [prefix (str (name k) "=")]
                             (need! (str/starts-with? line prefix))
                             (let [v (subs line (count prefix))]
                               [k (if (numeric-fields k)
                                    (do (need! (re-matches #"[1-9][0-9]{0,18}" v))
                                        (try (Long/parseLong v) (catch NumberFormatException _ (fail!))))
                                    (do (need! (safe-id? v)) v))])))
                         fields (rest lines)))]
      (need! (= s (canonical m)))
      (need! (and (valid-pins? (select-keys m pin-fields))
                  (every? positive-long? (map m variable-fields))))
      m)))

(defn- signature-valid? [public-key ^bytes payload ^bytes signature]
  (and (= 64 (alength signature))
       (try
         (let [v (Signature/getInstance "Ed25519")]
           (.initVerify v public-key)
           (.update v payload)
           (.verify v signature))
         (catch Throwable _ false))))
(defn- payload-hash [^bytes payload]
  (format "%064x" (BigInteger. 1 (.digest (MessageDigest/getInstance "SHA-256") payload))))
(defn- now-valid? [v now-ms now-ns]
  (and (<= (:issued-at-ms v) now-ms)
       (< now-ms (:expires-at-ms v))
       (< now-ns (:valid-until-ns v))))

(defprotocol WitnessReceiver
  (accept! [authority payload signature] "Verify and atomically ingest one signed observation, or permanently latch revoked.")
  (revoke! [authority] "Permanently revoke this exact process holder; no automatic reset."))

(defn- build-authority [public-key pins wall-clock mono-clock]
  (need! (valid-pins? pins))
  (let [lock (Object.) state (atom {:revoked? false})
        revoke (fn [] (reset! state {:revoked? true}) nil)]
    (reify
      WitnessReceiver
      (accept! [_ supplied-payload supplied-signature]
        (locking lock
          (when-not (:revoked? @state)
            (try
              ;; Copy before signature checking: no concurrent mutable-array
              ;; substitution between authentication, parsing and hashing.
              (need! (and (bytes? supplied-payload) (bytes? supplied-signature)
                          (<= 1 (alength ^bytes supplied-payload) 4096)
                          (= 64 (alength ^bytes supplied-signature))))
              (let [payload (aclone ^bytes supplied-payload)
                    signature (aclone ^bytes supplied-signature)
                    _ (need! (signature-valid? public-key payload signature))
                    m (parse! payload)
                    now-ms (wall-clock) now-ns (mono-clock)
                    ttl (- (:expires-at-ms m) now-ms)
                    before @state previous (:value before)
                    hash (payload-hash payload)]
                (need! (and (not (:revoked? before)) (= pins (select-keys m pin-fields))
                            (<= (:issued-at-ms m) now-ms)
                            (<= 1 ttl max-valid-ms)
                            (<= 1 (- (:expires-at-ms m) (:issued-at-ms m)) max-valid-ms)
                            (or (nil? previous) (now-valid? previous now-ms now-ns))))
                (if (and previous (= (:sequence previous) (:sequence m)))
                  ;; Exact duplicates do not renew the monotonic deadline.
                  (do (need! (= hash (:payload-hash previous))) (= before @state))
                  (do
                    (need! (or (nil? previous)
                               (and (< (:sequence previous) (:sequence m))
                                    (<= (:pokemon-db-basis previous) (:pokemon-db-basis m))
                                    (<= (:platform-db-basis previous) (:platform-db-basis m)))))
                    (compare-and-set! state before {:revoked? false
                                                    :value (assoc m :payload-hash hash :valid-until-ns (+ now-ns (* 1000000 ttl)))}))))
              (catch Throwable _ (revoke) false)))))
      (revoke! [_] (revoke))
      runtime/PhysicalLeasePort
      (observation [_]
        ;; No lock or filesystem/network I/O on the admission path. A concurrent
        ;; revocation cannot be overwritten by accept!'s compare-and-set.
        (let [snapshot @state]
          (when-not (:revoked? snapshot)
            (when-let [v (:value snapshot)]
              (if (now-valid? v (wall-clock) (mono-clock))
                (when-not (:revoked? @state)
                  {:kind :independently-fenced-and-reconciled-v2
                 :scope (keyword (:scope v)) :endpoint (:endpoint v)
                 :instance-id (:instance-id v) :lease-id (:lease-id v) :generation (:generation v)
                 :pokemon-db-id (:pokemon-db-id v) :platform-db-id (:platform-db-id v)
                 :pokemon-db-basis (:pokemon-db-basis v) :platform-db-basis (:platform-db-basis v)
                 :valid-until-ns (:valid-until-ns v)})
                (revoke)))))))))

(defn authority
  "Create an in-memory verifier for a SINGLE exact holder. Caller must supply a
   trusted, independently enrolled Ed25519 public key and immutable physical
   pins from the verified host controller; never via runtime env/HTTP/user JSON.
   This does not mint or renew a lease. Missing signer/controller is a blocker."
  [encoded-public-key pins]
  (try
    (need! (and (bytes? encoded-public-key) (<= 32 (alength ^bytes encoded-public-key) 128)))
    (let [key (.generatePublic (KeyFactory/getInstance "Ed25519")
                               (X509EncodedKeySpec. (aclone ^bytes encoded-public-key)))]
      (build-authority key pins #(System/currentTimeMillis) #(System/nanoTime)))
    (catch Throwable _ (fail!))))

(defn start-verified!
  "Compose the existing real Pro runtime only after accepting independently
   authenticated initial evidence. Still starts frozen; no CLI or auto-resume.
   Only synthetic composition is exposed here. The future trusted controller
   must enroll its authority before real startup, feed continuous observations
   across startup and physically fence/reconcile after loss. No real launch."
  [config encoded-public-key pins payload signature]
  (need! (= :synthetic (:scope config)))
  (need! (= {:scope (name (:scope config)) :endpoint (:endpoint config)
             :instance-id (:instance-id config)
             :pokemon-db-id (:pokemon-db-id config) :platform-db-id (:platform-db-id config)}
            (select-keys pins [:scope :endpoint :instance-id :pokemon-db-id :platform-db-id])))
  (let [a (authority encoded-public-key pins)]
    (need! (true? (accept! a payload signature)))
    (try {:http (runtime/start! config a) :authority a}
         (catch Throwable e (revoke! a) (throw e)))))
