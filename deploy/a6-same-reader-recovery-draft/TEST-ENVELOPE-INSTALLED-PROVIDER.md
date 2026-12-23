# Installed activation provider and remaining migration gate

In the candidate provider, the activation envelope selects the exact release
and object. The signed generation's opener and dispatcher contracts must
match the selected role; the generation-specific credentials must independently
authenticate the same journal, object, normalized definition, image, bridge,
generation and session. An optional root-owned current link is checked only
as a derived view, never read as a role or generation source. Docker reads
use the existing authenticated Engine peer and accept neither an arbitrary
network nor an alternative object definition.

Local focused checks verified that a genuinely Ed25519-signed predecessor
credential is rejected even when the envelope-side digest matches that
credential, and likewise an opener manifest naming the predecessor even when
its digest matches. A real divergent filesystem symlink was rejected; the
test substituted only the root ownership observation. Those are not tests
of the installed services or VM.

The exact current installation gate is `SystemdSuccessor.__init__` in
`protected_test_successor_systemd.py`: its implementation inventories must
have the same members and identical hashes except for `admission.HELPER`,
which names the dispatch generation entry. The registered successor's
separate fixed updater inventory similarly has no provider for activation.
The VM cannot accept an update to opener, dispatcher service, baseline and
recovery modules via that one-member update lane. Do not install a new
provider by copying it outside the registered package, routing around
the updater, or weakening the stable-base proof.

The activation-aware package installer and all actual official call sites
still need a distinctly reviewed migration path. The opener unit/hook,
dispatcher entry, paired baseline, runtime/proof readers and successor
measurement must all use the new provider before any reservation.
Initialization of an empty host and historical reconciliation remain
separate because neither obtains authority from a currently selected role.
