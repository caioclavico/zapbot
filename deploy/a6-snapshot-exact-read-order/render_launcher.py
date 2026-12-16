"""Render the new verb on the exact protected launcher; never install it here."""
import ast
import hashlib

REQUIRED = frozenset({
    "a6_fresh_snapshot_emission.py", "a6_operational_window.py", "a6_retained_rollback.py",
    "a6_root_backup.py", "a6_restore_disk_observation.py", "a6_snapshot_window_host.py",
    "a6_snapshot_window_producer.py",
    "a6_snapshot_audit_coordinator.py", "a6_snapshot_archive_link.py", "a6_snapshot_backup.py",
    "a6_production_deploy.py", "a6_supervised_deploy.py", "a6_post_v3_upgrade.py",
    "a6_window_journal.py", "a6_rollback_replacement.py", "a6_production_contract.py",
    "a6_production_backup.py", "a6_post_v3_backup.py", "a6_post_v3_restore_audit.clj",
    "xp_reconciliation.clj",
})


def render(previous, *, previous_sha256, release_files):
    h=lambda b:hashlib.sha256(b).hexdigest()
    if h(previous) != previous_sha256 or not REQUIRED <= set(release_files):
        raise ValueError("snapshot_window_launcher_base_or_members_divergent")
    expected={n:h(release_files[n]) for n in sorted(REQUIRED)}
    source=previous.decode()
    anchor='    if sys.argv[1:2] in (["--snapshot-status"], ["--snapshot-proof-begin"], ["--snapshot-proof-drain"], ["--snapshot-proof-source"], ["--snapshot-proof-seal"], ["--snapshot-proof-finish"], ["--snapshot-proof-reopen"]):\n'
    if source.count(anchor)!=1 or "--snapshot-proof-submit" in source:
        raise ValueError("snapshot_window_launcher_entry_divergent")
    end=source.index('    if sys.argv[1:2]==["--guarded-reader-reconcile"]:',source.index(anchor))
    branch='''    if sys.argv[1:2] in (["--snapshot-status"], ["--snapshot-proof-begin"], ["--snapshot-proof-drain"], ["--snapshot-proof-source"], ["--snapshot-proof-submit"], ["--snapshot-proof-seal"], ["--snapshot-proof-finish"], ["--snapshot-proof-reopen"]):
        import hashlib, os, re, stat
        if (os.geteuid()!=0 or len(sys.argv)!=3
                or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}",sys.argv[2])
                or incoming.parent!=Path("/usr/local/lib/odisseu-a6/releases")):
            raise SystemExit(2)
        for n, expected in PINS.items():
            path=incoming/n
            st=path.lstat()
            if (path.resolve(strict=True)!=path or not stat.S_ISREG(st.st_mode)
                    or st.st_uid!=0 or st.st_gid!=0 or st.st_nlink!=1
                    or stat.S_IMODE(st.st_mode)!=0o644
                    or hashlib.sha256(path.read_bytes()).hexdigest()!=expected):
                print("snapshot_entry_component_divergent",file=sys.stderr)
                raise SystemExit(2)
        sys.path[:0]=[str(incoming/"guarded"),str(incoming)]
        from a6_root_backup import cli
        raise SystemExit(cli())
'''.replace("PINS",repr(expected))
    updated=source[:source.index(anchor)]+branch+source[end:]
    ast.parse(updated)
    return updated.encode()
