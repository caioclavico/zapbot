# First-install rollback, isolated systemd

This separately admitted test transaction never activates or restores a
previous generation. It requires a verified clean host, a disposable issuer
review, two immutable preflight capsules and idle Docker objects. The attempt
records creation identities as it stages the full base and registers its
three real systemd units. It deliberately ends before publication of current.
Rollback admits only recorded files, exact signed bytes, and inactive units.
An unrecorded or divergent entry causes refusal, not recursive cleanup or a
forced stop. It checks that the three units are not found and that no stage
or marker remains. The two private capsules, accepted receipt, saved
credentials, OCI roots and stopped Docker objects must be unchanged.

The isolated host exercised real daemon reload and unit readback for this
first-install cleanup. This result is distinct from update rollback, does not
establish WhatsApp recovery, and never authorizes production or deployment.
The review and proof inputs are private and are not included here.
