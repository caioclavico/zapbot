;; ONLY disposable hosted synthetic exercise. No production launcher.
(def code "/fixture-code")
(load-file (str code "/synthetic-persisted-proof/persisted.clj"))
(load-kernel! (str code "/synthetic-history-proof/history.clj"))
(load-file (str code "/rehearsal-foundation/export_plan.clj"))
(load-file (str code "/rehearsal-foundation/import_frames.clj"))
(load-file (str code "/rehearsal-streaming-target/index_commitment.clj"))
(load-file (str code "/rehearsal-protected-ci/streaming_peer.clj"))
(load-file (str code "/rehearsal-protected-ci/protected_worker.clj"))
(import '[java.io DataInputStream DataOutputStream BufferedInputStream BufferedOutputStream])
(let [[mode & extra] *command-line-args* out (DataOutputStream. (BufferedOutputStream. System/out))
      in (DataInputStream. (BufferedInputStream. System/in)) err System/err]
  (System/setOut (java.io.PrintStream. (java.io.OutputStream/nullOutputStream)))
  (System/setErr (java.io.PrintStream. (java.io.OutputStream/nullOutputStream)))
  (try
    (req (and (= "hosted-synthetic-protected-ci-v1" (System/getenv "ODISSEU_PROTECTED_SYNTHETIC")) (empty? extra)))
    (worker-phase! "read-contract")
    (let [contract (parse-edn (read-private! (path "/proof-input") "contract.edn" 10001 65536))
          raw (read-private! (path "/proof-input") "schema.edn" 10001 32768)
          checked (prepare-contract! contract raw)
          secret (when-not (= mode "typed") (str/trim (slurp "/run/secrets/rehearsal_datomic_password")))]
      (run-protected! (keyword mode) checked in out secret))
    (shutdown-agents) (System/exit 0)
    (catch Throwable e
      (let [s (or (:reason (ex-data e)) (:fixture-static-code (ex-data e)) (.getName (class e))) s (if (keyword? s) (name s) s)]
        (let [category (str (if (#{"typed" "replay" "verify"} mode) mode "unknown") "--" @worker-phase "--"
                            (if (and (string? s) (re-matches #"[A-Za-z0-9_.-]{1,45}" s)) s "unclassified"))]
          (.println err (str "SYNTHETIC_PROTECTED_WORKER_REFUSED " category))))
      (shutdown-agents) (System/exit 2))))
