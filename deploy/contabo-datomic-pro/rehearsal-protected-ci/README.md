# Protected handoff candidate, hosted synthetic proof only

Depends on the reviewed streaming replay and isolated provision code (#348 and
#349). This workflow is not a deployment, does not contact user hosts, and
accepts no real source or target metadata, credentials, paths or authorization.
It generates two separate in-memory Local fixtures (27 transactions each),
including structured strings and typed refs. Each source has its own encrypted
spool, signed handoff receipt and independently measured current/history
witness. Disposable PostgreSQL/TLS and two empty Pro databases are prepared by
the exact target profile; Native and fresh Client-Pro metadata must identify
both full opaque IDs and bases. Temporary RO Peer is stopped before replay.
The candidate controller and worker reuse the signed source/target contract,
full typed validation, one-shot durable disk-map pending before GO, verified
native report/log and fresh per-t, current and historical index parity. Each
bank must leave the other unchanged. All outputs are aggregate, synthetic.
No authorization or activation entrypoint is supplied for real hosts. Physical
host admission, continuously exclusive writer and target/recipient provisioning
remain separate requirements; opaque literal semantics and all-as-of parity
remain unproven. Known migration019 multiset projection is narrowly checked in
the candidate kernel, not asserted by this fixture. No production traffic or
release authority.
