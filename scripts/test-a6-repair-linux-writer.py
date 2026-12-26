#!/usr/bin/env python3
"""Real Docker + persistent synthetic Datomic staged-writer regression.

Only the host identity and coordinator receipts/locks are fixture seams.
The executor's actual Docker commands, volume/mount checks, cold-holder
inspection, StagedWriter (including proof file and repeated inspect), kernel
guard, Datomic derive/CAS/strict delta/audit and independent verify-after
are real. No host production scripts or storage are accessed. This is not
authorization for a live repair.
"""
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
from unittest.mock import patch
import uuid

import a6_repair_apply_executor as ex
from a6_rollback_replacement import Book, clean_stopped, source_fingerprint
from a6_snapshot_backup import digest


def require(condition, reason):
    if not condition:
        raise AssertionError(reason)


def docker(*args, timeout=30):
    # Use only the root-local daemon: mirrors executor._run's minimal env.
    p = subprocess.run(["docker", *args], capture_output=True, stdin=subprocess.DEVNULL,
                       text=True, timeout=timeout,
                       env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C.UTF-8"})
    require(p.returncode == 0, "fixture_docker_command_failed:" + args[0])
    return p.stdout.strip()


def inspect_container(cid):
    rows = json.loads(docker("inspect", "--type=container", cid))
    require(type(rows) is list and len(rows) == 1 and rows[0]["Id"] == cid,
            "fixture_container_identity")
    return rows[0]


def check_ci():
    # Fail closed before inspecting/creating any resource outside a hosted
    # disposable runner, even if this file was mistakenly invoked as root.
    require(os.geteuid() == 0 and os.uname().sysname == "Linux"
            and os.uname().nodename.split(".")[0] != ex.VM["hostname"]
            and os.environ.get("GITHUB_REPOSITORY") == "caioclavico/zapbot"
            and os.environ.get("GITHUB_EVENT_NAME") in ("pull_request", "push")
            and (os.environ.get("GITHUB_EVENT_NAME") != "push"
                 or os.environ.get("GITHUB_REF") == "refs/heads/master")
            and not os.environ.get("DOCKER_HOST") and not os.environ.get("DOCKER_CONTEXT")
            and os.environ.get("GITHUB_ACTIONS") == "true"
            and os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted"
            and os.environ.get("GITHUB_JOB") == "homologation"
            and os.environ.get("A6_REPAIR_SYNTHETIC_CI") == "yes",
            "fixture_requires_hosted_linux_ci")
    require(stat.S_ISSOCK(Path("/var/run/docker.sock").stat().st_mode),
            "fixture_requires_local_daemon")
    require(docker("context", "inspect", "--format", "{{.Endpoints.docker.Host}}")
            == "unix:///var/run/docker.sock", "fixture_remote_daemon_refused")
    require(docker("info", "--format", "{{.DockerRootDir}}") == "/var/lib/docker",
            "fixture_unexpected_docker_root")
    require(not docker("ps", "-aq"), "fixture_requires_empty_container_inventory")
    require(not any(ex.DATOMIC_VOLUME in name for name in
                    docker("volume", "ls", "--format", "{{.Name}}").splitlines()),
            "fixture_existing_live_marker_volume_refused")
    image = os.environ.get("A6_REPAIR_TEST_IMAGE", "")
    require(re.fullmatch(r"sha256:[0-9a-f]{64}", image) is not None,
            "fixture_requires_local_immutable_image")
    require(docker("image", "inspect", "--format", "{{.Id}}", image) == image,
            "fixture_image_mismatch")
    require(docker("image", "inspect", "--format", "{{.Architecture}}", image) == "amd64",
            "fixture_wrong_architecture")
    sha = os.environ.get("SOURCE_SHA", "")
    require(re.fullmatch(r"[0-9a-f]{40}", sha) is not None, "fixture_candidate_sha")
    manifest = Path.cwd().resolve() / "image-artifacts" / "jvm.json"
    require(manifest.is_file() and not manifest.is_symlink()
            and manifest.stat().st_size <= 65_536, "fixture_candidate_manifest")
    # The workflow's previous step has already authenticated and loaded this
    # exact artifact; do not permit a substituted local tag or image.
    artifact = json.loads(manifest.read_text())
    require(artifact["sourceImageId"] == image and
            docker("image", "inspect", "--format",
                   '{{index .Config.Labels "org.opencontainers.image.revision"}}', image) == sha,
            "fixture_candidate_identity")
    return image



# Diagnostics are confined to this synthetic-only hosted fixture. They never
# print an inspect document, exception message, path, id, hash or Datomic row.
# Compare complete documents, then test only known unordered mount fields.
def inspect_difference(left, right):
    if type(left) is not dict or type(right) is not dict:
        return "unobserved"
    if left == right:
        return "exact"

    def ordered(doc, fields):
        # Deep copy: comparison MUST NOT alter anything passed to the executor.
        result = json.loads(json.dumps(doc))
        for field in fields:
            container = result if field == "Mounts" else result.get("HostConfig")
            if type(container) is not dict or type(container.get("Mounts")) is not list:
                continue
            container["Mounts"].sort(key=lambda value: json.dumps(value, sort_keys=True))
        return result

    for fields, label in ((("Mounts",), "mount_order_only"),
                          (("HostConfig.Mounts",), "host_mount_order_only"),
                          (("Mounts", "HostConfig.Mounts"), "both_mount_orders_only")):
        if ordered(left, fields) == ordered(right, fields):
            return label
    return "other_difference"


class FixtureDiagnostics:
    # Match only exact static labels known in the synthetic tested paths.
    SAFE = frozenset({
        "repair_apply_binding_refused", "repair_apply_writer_uncertain",
        "repair_apply_created_identity_refused", "repair_apply_created_definition_refused",
        "repair_apply_created_mount_refused", "repair_apply_created_env_refused",
        "repair_apply_created_claim_refused", "repair_apply_proof_file_refused",
        "repair_apply_inventory_refused", "repair_apply_live_identity_refused",
        "repair_apply_previous_refused", "repair_apply_live_writer_present",
        "repair_apply_live_mount_refused", "repair_apply_mount_source_refused",
        "repair_apply_live_bind_present", "repair_apply_volume_refused",
        "repair_apply_cold_guard_changed", "repair_apply_prewrite_refused",
        "repair_physical_inventory_unverified", "repair_physical_tree_invalid",
        "repair_physical_mount_inventory_untrusted", "repair_physical_nested_mount_refused",
        "replacement_datomic_mount_divergent", "replacement_not_stopped",
        "replacement_original_exit_unknown",
        "fixture_staged_type", "fixture_holder_drift", "fixture_node_not_running",
        "fixture_prewrite_changed", "fixture_staged_not_never_started",
        "fixture_staged_receipt_unbound", "fixture_wrong_identity_accepted",
        "fixture_negative_started_writer"
    })

    def __init__(self):
        self.first = None
        self.last = None
        self.bulk = None
        self.failures = {}

    def created(self, original, *args, **kwargs):
        doc = original(*args, **kwargs)
        if not kwargs.get("probe", False):
            if self.first is None:
                self.first = doc
            self.last = doc
        return doc

    def inventory(self, original):
        rows = original()
        if self.first is not None:
            found = [row for row in rows if row.get("Id") == self.first.get("Id")]
            self.bulk = found[0] if len(found) == 1 else None
        return rows

    def observe(self, stage, fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except Exception as exc:
            reason = exc.args[0] if type(exc) in (ValueError, AssertionError) and len(exc.args) == 1 else None
            self.failures[stage] = reason if type(reason) is str and reason in self.SAFE else "unknown"
            raise

    def report(self):
        for stage in ("validate", "stable", "cold", "prewrite"):
            print("fixture_prestart_diagnostic:" + stage + "=" + self.failures.get(stage, "not_refused"), flush=True)
        print("fixture_prestart_diagnostic:initial_vs_latest=" + inspect_difference(self.first, self.last), flush=True)
        print("fixture_prestart_diagnostic:bulk_vs_latest=" + inspect_difference(self.bulk, self.last), flush=True)


def run_fixture():
    image = check_ci()
    token = uuid.uuid4().hex
    label = "org.odisseu.a6.synthetic-repair"
    volume = ex.DATOMIC_VOLUME + "-ci-" + token
    temp = Path(tempfile.mkdtemp(prefix="a6-repair-linux-fixture-", dir="/root"))
    root = temp / "book"
    root.mkdir(mode=0o700)
    window = "repair-apply-0241-ci-" + token[:16]
    dest = root / window
    dest.mkdir(mode=0o700)
    generation = temp / hashlib.sha256(token.encode()).hexdigest()
    generation.mkdir(mode=0o700)
    for name in ex.CODE:
        shutil.copyfile(Path(__file__).resolve().parent / name, generation / name)
        (generation / name).chmod(0o400)
    seed = temp / "seed"
    seed.mkdir(mode=0o700)
    node_data = temp / "non-live"
    node_data.mkdir(mode=0o700)
    seed_script = Path(__file__).with_name("test-a6-repair-linux-seed.clj").resolve(strict=True)
    require(docker("volume", "create", "--driver", "local", "--label", label + "=" + token,
                   volume) == volume, "fixture_create_volume")
    vdoc = json.loads(docker("volume", "inspect", volume))
    require(len(vdoc) == 1, "fixture_volume_inspect")
    vdoc = vdoc[0]
    source = Path(vdoc["Mountpoint"])
    require(vdoc["Name"] == volume and vdoc["Driver"] == "local" and vdoc["Scope"] == "local"
            and (vdoc.get("Labels") or {}).get(label) == token
            and source == Path("/var/lib/docker/volumes") / volume / "_data"
            and source.resolve(strict=True) == source and not any(source.iterdir()),
            "fixture_volume_ownership")

    # Seed via the original runtime test functions with an empty private
    # storage bind, not via the named-volume guard or the real database.
    r = docker("run", "--rm", "--pull=never", "--network=none", "--cap-drop=ALL",
               "--security-opt=no-new-privileges", "--memory=2g", "--memory-swap=2g",
               "--cpus=2.0", "--pids-limit=256", "--user=0:0", "--no-healthcheck",
               "--name", "a6-repair-linux-seed-" + token,
               "--mount=type=bind,src=" + str(seed) + ",dst=/seed",
               "--mount=type=bind,src=" + str(node_data) + ",dst=/data/datomic-local,readonly",
               "--mount=type=bind,src=" + str(seed_script) + ",dst=/fixture-seed.clj,readonly",
               "--entrypoint=clojure", image, "-J-Xms64m", "-J-Xmx1280m",
               "-M", "/fixture-seed.clj", timeout=240)
    require(r.splitlines()[-1:] == ["SYNTHETIC_SEED_READY"], "fixture_seed_not_completed")
    require(not docker("ps", "-aq"), "fixture_seed_container_retained")
    before_files = ex.physical._tree(seed)
    shutil.copytree(seed, source, dirs_exist_ok=True, symlinks=True)
    require(ex.physical._tree(source) == before_files, "fixture_live_seed_diverged")
    ex.physical._copy(seed, dest / "restore-isolated", before_files)

    # Independently inspect the reopened persistent synthetic seed's native
    # migration019 log and history, not the aggregate's own calculation.
    # The storage backend may emit 0 or 1 extra copy; the executor's strict
    # duplicate-shape and history-count validation itself is never changed.
    observer = temp / "native-duplicate-observer"
    ex.physical._copy(seed, observer, before_files)
    duplicate_script = Path(__file__).with_name("test-a6-repair-linux-native-duplicate.clj").resolve(strict=True)
    observed = docker("run", "--rm", "--pull=never", "--network=none", "--cap-drop=ALL",
                      "--security-opt=no-new-privileges", "--memory=2g", "--memory-swap=2g",
                      "--cpus=1.0", "--pids-limit=256", "--user=0:0", "--no-healthcheck",
                      "--log-driver=none", "--name", "a6-repair-linux-duplicate-" + token,
                      "--mount=type=bind,src=" + str(observer) + ",dst=/synthetic-observer",
                      "--mount=type=bind,src=" + str(node_data) + ",dst=/data/datomic-local,readonly",
                      "--mount=type=bind,src=" + str(duplicate_script) + ",dst=/fixture-duplicate.clj,readonly",
                      "--entrypoint=clojure", image, "-J-Xms64m", "-J-Xmx1280m",
                      "-M", "/fixture-duplicate.clj", timeout=240)
    native_marker = observed.splitlines()[-1:]
    require(native_marker in (["SYNTHETIC_NATIVE_MIGRATION019_DUPLICATE_COUNT=0"],
                              ["SYNTHETIC_NATIVE_MIGRATION019_DUPLICATE_COUNT=1"]),
            "fixture_native_migration019_observer_refused")
    native_duplicate_count = int(native_marker[0][-1])
    require(not docker("ps", "-aq") and ex.physical._tree(seed) == before_files,
            "fixture_native_observer_changed_seed")
    print(native_marker[0])

    # Rehearsal aggregate on a separate *synthetic* retained pair. The only
    # seams are fixed incident paths/image and coordinator authorization;
    # actual Docker flags (including implicit VOLUME mask), Local filesystem
    # open, independent fresh persistent tmpfs bootstrap, page scans and wire are real.
    import a6_rehearsal_aggregate_host as rehearsal
    ex.physical._copy(seed, dest / "data", before_files)
    for asset in rehearsal.CODE:
        shutil.copyfile(Path(__file__).resolve().parent / asset, generation / asset)
        (generation / asset).chmod(0o400)
    with patch.object(rehearsal.physical, "REPAIR_ROOT", root), \
         patch.object(rehearsal, "WINDOW", window), \
         patch.object(rehearsal, "DATOMIC_SOURCE", str(source)), \
         patch.object(rehearsal, "IMAGE", image):
        agg = rehearsal._run_copy(generation, dest / "restore-isolated", lambda: True)
        # _run_copy has already validated the exact finite wire contract.
        # Emit only its allowlisted static refusal category, never raw output.
        if agg["status"] == "refused":
            raise AssertionError("fixture_rehearsal_aggregate_refused_" + agg["reason"])
        require(agg["status"] == "aggregate-only", "fixture_rehearsal_aggregate_status")
        require(agg["bootstrapMatches"] is True, "fixture_rehearsal_aggregate_bootstrap")
        require(agg["indexes"]["historyCountMatches"] is True, "fixture_rehearsal_aggregate_history_count")
        require(agg["duplicateControls"] == native_duplicate_count, "fixture_rehearsal_aggregate_duplicate_control_count")
        require(all(agg[k] is False for k in ("sourceIdentityVerified","indexEquivalenceVerified",
                                             "opaqueSemanticsVerified","exportAuthority","releaseAuthority")),
                "fixture_rehearsal_aggregate_authority")
    require(ex.physical._tree(seed) == before_files and ex.physical._tree(source) == before_files
            and ex.physical._tree(dest/"data") == before_files and
            ex.physical._tree(dest/"restore-isolated") == before_files and not docker("ps", "-aq"),
            "fixture_rehearsal_changed_source")
    print("SYNTHETIC_LINUX_REHEARSAL_AGGREGATE_VERIFIED")

    # Real holder metadata. The fixed names are safe only after the empty
    # inventory check above on a hosted local runner. These dummy processes
    # do not open Datomic or run the bot; they reproduce stopped/running
    # lifecycle and named-volume observations used by _live_cold.
    owned = {}
    for name in ("odisseu-a6-node", "odisseu-a6-jvm", "odisseu-a6-jvm-previous"):
        node = name == "odisseu-a6-node"
        mount = ("--mount=type=bind,src=" + str(node_data) + ",dst=/data/datomic-local,readonly"
                 if node else "--mount=type=volume,src=" + volume +
                 ",dst=/data/datomic-local,volume-nocopy")
        cid = docker("create", "--pull=never", "--network=none", "--no-healthcheck",
                     "--cap-drop=ALL", "--security-opt=no-new-privileges", "--read-only",
                     "--restart=no", "--label", label + "=" + token, "--name", name,
                     mount, "--entrypoint=sh", image, "-c", "sleep 1800" if node else "exit 0")
        require(re.fullmatch(r"[0-9a-f]{64}", cid) is not None, "fixture_holder_id")
        owned[name] = cid
        docker("start", cid) if node else docker("start", "-a", cid)
    prev = inspect_container(owned["odisseu-a6-jvm-previous"])
    clean_stopped(prev, "exited")
    live_ids = {"node": owned["odisseu-a6-node"], "jvm": owned["odisseu-a6-jvm"]}
    previous = {"containerId": prev["Id"], "imageDigest": prev["Image"],
                "fingerprint": source_fingerprint(prev)}
    root_book, book = Book(root), Book(dest)

    # Stand-in for the real coordinator's VM-local lock/HOLD/intent scope.
    # _live_cold still inspects the whole actual Docker inventory and /proc
    # open handles, validates both original holders, and verifies the staged
    # writer definition. No mock of Docker, process state, proof or Datomic.
    def stable(staged=None):
        if staged is not None:
            require(type(staged) is ex.StagedWriter, "fixture_staged_type")
            staged.validate()
        for name, cid in owned.items():
            doc = inspect_container(cid)
            require(doc["Name"] == "/" + name and doc["Image"] == image
                    and doc["Config"]["Labels"][label] == token, "fixture_holder_drift")
            if name == "odisseu-a6-node":
                require(doc["State"]["Running"] is True, "fixture_node_not_running")
            else:
                clean_stopped(doc, "exited")
        return True

    def scope(arg_gen, arg_window, witness):
        require(arg_gen == generation and arg_window == window and witness() is True,
                "fixture_scope_mismatch")
        return generation, root_book, book

    staged_ids = []
    with ExitStack() as stack:
        stack.enter_context(patch.object(ex, "ROOT", root))
        stack.enter_context(patch.object(ex, "IMAGE", image))
        stack.enter_context(patch.object(ex, "DATOMIC_VOLUME", volume))
        stack.enter_context(patch.object(ex, "DATOMIC_SOURCE", str(source)))
        stack.enter_context(patch.object(ex, "_scope", side_effect=scope))
        require(ex.run_guard_probe(generation, window, stable) is True,
                "fixture_guard_probe")
        require(ex.verify_guard_probe(generation) is True, "fixture_guard_receipt")
        expected = ex.derive(generation, window, "fresh", stable, cold=True)
        require(expected["status"] == "MIRROR_ONLY_CANDIDATE", "fixture_derive_refused")
        require(ex.physical._tree(source) == before_files and
                ex.physical._tree(dest / "restore-isolated") == before_files,
                "fixture_derive_changed_retained_data")

        # Fixture-only root books model the coordinator's admitted intent and
        # copy proof. They are not evidence for production baseline/HOLD.
        intent = {"kind": "a6-repair-apply-only-v1", "window": window,
                  "originSha256": expected["originSha256"], "baselineSequence": 12,
                  "baselineSha256": "8eac0e3e7df8bfd2740476447f96e44590d13b8811b132195b3ab6a656947ef6",
                  "liveContainers": live_ids, "previousJvm": previous,
                  **ex.NO_AUTHORITY}
        proof = {"kind": "a6-repair-apply-physical-result-v1", "window": window,
                 "intentSha256": digest(intent), "originSha256": expected["originSha256"],
                 "physicalManifestVerified": True, "sourcePreserved": True,
                 "restoreIsolated": True, **ex.NO_AUTHORITY}
        plan = {"kind": "a6-repair-apply-fresh-plan-v1", "window": window,
                "intentSha256": digest(intent), "physicalReceiptSha256": digest(proof),
                "originSha256": expected["originSha256"], "aggregate": expected,
                **ex.NO_AUTHORITY}
        binding = {"intentSha256": digest(intent), "physicalReceiptSha256": digest(proof),
                   "freshPlanReceiptSha256": digest(plan),
                   "originSha256": expected["originSha256"]}
        book.seal(ex.INTENT, intent)
        root_book.seal(ex.SINGLETON, {"window": window, "intentSha256": digest(intent)})
        book.seal(ex.PHYSICAL, proof)
        book.seal(ex.FRESH_PLAN, plan)

        def prewrite(staged=None):
            require(ex.physical._tree(source) == before_files and
                    ex.physical._tree(seed) == before_files,
                    "fixture_prewrite_changed")
            if staged is not None:
                doc = staged.validate()
                staged_ids.append(staged.id)
                require(doc["State"]["Status"] == "created"
                        and doc["State"]["Pid"] == 0
                        and stat.S_IMODE(staged.proof.stat().st_mode) == 0o400,
                        "fixture_staged_not_never_started")
                require(book.read(ex.WRITE_STARTED) == staged.claim and
                        book.read(ex.STAGED_RECORD) == staged.record,
                        "fixture_staged_receipt_unbound")
                # A wrong expected identity against the actual Docker JSON
                # must be rejected with no start; keep the correct stage intact.
                try:
                    ex._created_document(staged.id, "wrong-synthetic-name", staged.command,
                                         staged.proof, str(source))
                except ValueError:
                    pass
                else:
                    raise AssertionError("fixture_wrong_identity_accepted")
                require(staged.validate()["State"]["Status"] == "created",
                        "fixture_negative_started_writer")
            return True

        diagnostic = FixtureDiagnostics()
        original_created = ex._created_document
        original_inventory = ex.physical._raw_documents
        original_validate = ex.StagedWriter.validate
        original_cold = ex._live_cold
        # Observe only, without changing return values, order or exceptions.
        with ExitStack() as observation:
            observation.enter_context(patch.object(ex, "_created_document", side_effect=lambda *a, **kw:
                diagnostic.created(original_created, *a, **kw)))
            observation.enter_context(patch.object(ex.physical, "_raw_documents", side_effect=lambda:
                diagnostic.inventory(original_inventory)))
            observation.enter_context(patch.object(ex.StagedWriter, "validate", new=lambda self:
                diagnostic.observe("validate", original_validate, self)))
            observation.enter_context(patch.object(ex, "_live_cold", side_effect=lambda *a, **kw:
                diagnostic.observe("cold", original_cold, *a, **kw)))
            try:
                result = ex.apply(generation, window, expected, binding,
                    lambda *a: diagnostic.observe("stable", stable, *a),
                    prewrite=lambda *a: diagnostic.observe("prewrite", prewrite, *a))
            except ex.ApplyRefused:
                diagnostic.report()
                raise
        require(result["status"] == "APPLIED_VERIFIED", "fixture_apply_not_verified")
        require(len(staged_ids) == 1 and book.read(ex.STAGED_RECORD)["containerId"] == staged_ids[0]
                and ex.writer_absent(window), "fixture_writer_not_consumed")
        require(not list(dest.glob("executor-write-*")) and not list(dest.glob("executor-work-*")),
                "fixture_uncertain_work_retained")
        # The real strict Datomic proof includes the two changed datom streams,
        # exact single tx (3 history datoms) and post-repair audit; verification
        # must recompute that same aggregate from a separate disposable copy.
        after = ex.physical._tree(source)
        require(after != before_files, "fixture_apply_did_not_change_bytes")
        verified = ex.verify_after(generation, window, expected, stable)
        require(verified == result, "fixture_verify_after_diverged")
        require(ex.physical._tree(source) == after and
                ex.physical._tree(seed) == before_files and
                ex.physical._tree(dest / "restore-isolated") == before_files,
                "fixture_verify_after_changed_source")
        try:
            ex.apply(generation, window, expected, binding, stable, prewrite=prewrite)
        except ValueError:
            pass
        else:
            raise AssertionError("fixture_repeat_writer_accepted")
        require(ex.writer_absent(window) and ex.physical._tree(source) == after,
                "fixture_repeat_mutated_source")

    # Cleanup only after a fully verified outcome. On error/timeout/ambiguity
    # leave everything to the ephemeral runner (not a force remove).
    for name, cid in owned.items():
        doc = inspect_container(cid)
        require(doc["Name"] == "/" + name and doc["Image"] == image
                and doc["Config"]["Labels"][label] == token, "fixture_cleanup_identity")
        if name == "odisseu-a6-node":
            docker("stop", "--time", "1", cid)
        else:
            clean_stopped(doc, "exited")
        require(inspect_container(cid)["State"]["Running"] is False,
                "fixture_cleanup_running")
        docker("rm", cid)
    require(not docker("ps", "-aq"), "fixture_cleanup_other_container")
    require(json.loads(docker("volume", "inspect", volume)) == [vdoc],
            "fixture_cleanup_volume_identity")
    docker("volume", "rm", volume)
    require(volume not in docker("volume", "ls", "--format", "{{.Name}}").splitlines(),
            "fixture_cleanup_volume_retained")
    ex.physical._no_nested_mounts(temp, ex.physical._mountinfo())
    shutil.rmtree(temp)
    print("SYNTHETIC_LINUX_STAGED_WRITER_VERIFIED")


if __name__ == "__main__":
    run_fixture()
