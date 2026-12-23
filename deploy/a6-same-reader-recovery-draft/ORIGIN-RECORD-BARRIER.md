# Exact-byte origin cannot exclude the live reconciliation binding

Measured on the active origin, without exporting payloads: the protected
member `guarded/reconciliation-binding.json` is mode 0600 and its bytes
match its guard-catalog digest. Its transaction and request digest both bind
to a matching entry in the live production journal. No transaction identifier,
digest value, record body, inventory or key was exported.

This is not a private-key finding: it is a production record embedded among
the 72 byte-sealed guarded members. An exact archive would copy that record;
omitting it fails the allowlist, and replacing it with a disposable record
fails the required catalog-byte match. Existing sealed bytes were not
changed. There is no release candidate or registration authorization here.

The included probe reads the minimum live fields locally and emits only the
logical component, protected mode and affirmative binding. It refuses the
laboratory export. Other guarded files are not classified as safe or unsafe
by this proof. No archive was created, no base was installed, and no
simulation or systemd rollback was run by this check.
