(try
  (load-file "/proof-code/persisted.clj")
  (when-not ((resolve (quote run-main)) *command-line-args*) (throw (ex-info "refused" {})))
  (println "SYNTHETIC_PERSISTED_PROOF_PASS")
  (shutdown-agents) (System/exit 0)
  (catch Throwable _
    ;; Never print external exception/SQL URI, credentials, rows or EIDs.
    (println "SYNTHETIC_PERSISTED_PROOF_REFUSED")
    (shutdown-agents) (System/exit 2)))
