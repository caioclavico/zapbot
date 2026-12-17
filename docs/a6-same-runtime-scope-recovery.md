# A6 scope recovery: same-runtime admission blocker

Status: **not admitted for production maintenance**. This note does not install or authorize an executor.

## What was measured

The inactive scope opener left two pathname sockets. Inspection found no live socket or descriptor in the inspected network namespaces, but the healthy Node still mounts the directory read-only. The installed opener guard reports a live dependent and forbids endpoint retirement. The releaser must not act on mere pathname existence or treat a read-only bind as absence of a dependent.

## Same-runtime contract verification

The installed transition methods were exercised with synthetic identities and a non-dispatching Engine stub. They reject assigning the same object to the prior and new-reader roles (`active-reader-invalid-role-or-health-criterion`) and reject starting the prior object (`active-reader-docker-action-refused`). Entries reserved for claim, reader handoff, or rollback handoff make the existing resume entry refuse each respective transition as possibly consumed. Zero Engine requests were dispatched. This is a negative contract test, not a live recovery rehearsal.

## Admission for an independent recovery route

- Admit only the retained runtime definition, the inactive opener and the exact two orphaned endpoints. Check the current boot, journal and recovery marker; refuse unprovable history, conflicting records, changed sockets or competing transitions.
- Persist exact intent and the recovery marker before a single voluntary Node drain. Do not retire endpoints until the exact stopped Node and voluntary exit are proved, and recheck both the absence of dependent containers and absence of live sockets and descriptors.
- Bind the official opener startup and authenticated handoff to the same container and image, with durable receipts at each dispatch boundary. Prove how recovery can return that runtime after every interruption, including an uncertain one-shot descriptor transfer, without redispatching the same claim or removing the original endpoints a second time.
- Preserve the registered guards and sealed executors. Test the additional independent path in isolation, including the refusal and interruption paths, before considering production admission. Production closure still requires WhatsApp READY, active Chromium and two identical authenticated reads covering the ten approved groups; never log group identities.

The currently installed transitions do not satisfy these admission conditions. Do not drain production to find out whether a plain restart works.
