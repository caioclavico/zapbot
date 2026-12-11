"""Narrow operator transition to the hotfix before a separate full deployment.

No image import, daemon configuration, plan or deploy. The caller must supply
the official lock, source plan/backup checks and an operator-protected journal.
"""
from a6_node_baseline_lab import HOTFIX, LIVE, PREP, SAVED, need, qualify


def restore_baseline(engine, *, guard, preflight, record):
    """Run one transition, or restore the prepared Node upon a recoverable error."""
    guard()
    preflight()
    preparation, retained = engine.observe()
    old, target = qualify(preparation, retained)
    retained_name = retained["Name"]
    need(not engine.exists(SAVED), "fallback-name-in-use")
    identity = {"preparationId": old, "hotfixId": target, "retainedName": retained_name}

    def step(name, operation):
        guard()
        record({**identity, "phase": name, "status": "intent"})
        operation()
        record({**identity, "phase": name, "status": "observed"})

    def confirm(ident, expected, *, recovery=False):
        actual = engine.inspect(ident)
        need(actual["Name"] == LIVE and actual["Image"] == expected
             and actual["State"]["Running"] is True, "unverified-live-node")
        engine.wait_ready(ident)
        if recovery:
            engine.restore_phase(ident)
        else:
            engine.open(ident)
        engine.wait_ready(ident)
        engine.protect_jvm()

    try:
        step("drain-preparation", lambda: engine.drain(old))
        step("stop-preparation", lambda: engine.stop(old))
        step("park-preparation", lambda: engine.rename(old, SAVED))
        step("name-hotfix", lambda: engine.rename(target, LIVE))
        step("start-hotfix", lambda: engine.start_unique(target, peer=old))
        step("confirm-hotfix", lambda: confirm(target, HOTFIX))
        record({**identity, "phase": "hotfix", "status": "open"})
        return "hotfix-open"
    except Exception:
        # The operation might have succeeded before its response was lost.
        # Re-observe by immutable ID instead of replaying the command.
        guard()
        record({**identity, "phase": "recover-preparation", "status": "intent"})
        current, original = engine.inspect(target), engine.inspect(old)
        need(current["Image"] == HOTFIX and original["Image"] == PREP, "recovery-identity")
        need(current["Name"] in {LIVE, retained_name} and original["Name"] in {LIVE, SAVED},
             "recovery-topology")
        if current["State"]["Running"]:
            engine.stop(target)
        if current["Name"] == LIVE:
            engine.rename(target, retained_name)
        if original["Name"] == SAVED:
            engine.rename(old, LIVE)
        if not original["State"]["Running"]:
            engine.start_unique(old, peer=target)
        confirm(old, PREP, recovery=True)
        record({**identity, "phase": "preparation", "status": "restored"})
        return "preparation-restored"
