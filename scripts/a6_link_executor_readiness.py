"""Candidate-scoped readiness from the link executor, not a health report."""
import re

PURPOSE = "odisseu-link-executor-readiness-v1"
SHA = "8be1b9198ac22fa5c7f578a322c5ac00e2b93cb4"
VERSION = "0.23.0"
PINS = {
    "node": "sha256:fcfd94447f1e15975cae037e02a0fe1d04a184452372eb24c045bac1d68ee722",
    "jvm": "sha256:8863b4fa2abdfcefed02074f58fb854007177efc44456a5403718d1a0b9687b3",
}
MAX_AGE = 35
FIELDS = {
    "purpose", "sourceWindow", "sourcePlanHash", "sha", "version", "images",
    "checkedAt", "expiresAt", "imagePreparer", "backupRegistrar",
    "announcementScope", "deployStarted",
}
DEPS = ("imagePreparer", "backupRegistrar", "announcementScope")


def candidate_readiness(*, host, read_plan, read_images, clock):
    return _candidate_readiness(host=host,read_plan=read_plan,read_images=read_images,
                                clock=clock,sha=SHA,pins=PINS)


def candidate_readiness_ec0c73e(*, host, read_plan, read_images, clock):
    """Build the ec0c73e readiness body; transport signing is a separate action."""
    import a6_node_authorization_ec0c73e as candidate
    return _candidate_readiness(host=host,read_plan=read_plan,read_images=read_images,
                                clock=clock,sha=candidate.SHA,pins=candidate._digests())


def _candidate_readiness(*, host, read_plan, read_images, clock, sha, pins):
    """Only obtain signed transport input; never claim or prepare a window.

    read_plan is the executor's trusted active plan reader (plan, sealed hash).
    read_images is the canonical, read-only Docker/artifact verifier, not the
    health observer. It must return observed Docker IDs and the sealed image
    digests independently, not values supplied by HTTP or defaults.
    """
    plan, plan_hash = read_plan()
    if (type(plan) is not dict or not isinstance(plan.get("window"), str)
            or not re.fullmatch(r"[a-z0-9-]{4,80}", plan["window"])
            or not isinstance(plan_hash, str) or not re.fullmatch(r"[a-f0-9]{64}", plan_hash)
            or plan.get("planHash", plan_hash) != plan_hash or not isinstance(plan.get("sha"), str)
            or not re.fullmatch(r"[a-f0-9]{40}", plan["sha"]) or plan["sha"] == sha
            or any(not isinstance(plan.get(s), str) or not re.fullmatch(r"[a-f0-9]{64}", plan[s])
                   for s in pins)):
        raise ValueError("executor-source-not-verified")
    # Copy the plan so a mutable adapter cannot mask a drift in place.
    source = dict(plan)
    if any("sha256:" + source[s] in pins.values() for s in pins):
        raise ValueError("executor-source-is-not-candidate")
    proof = host.probe_link_only()
    if (type(proof) is not dict or set(proof) != {"baseline", *DEPS}
            or proof["baseline"] != plan_hash or any(proof[k] is not True for k in DEPS)):
        raise ValueError("executor-dependencies-not-verified")
    proof = dict(proof)
    images = read_images(sha)
    expected = {s: {"dockerId": pin, "digest": pin} for s, pin in pins.items()}
    if type(images) is not dict or images != expected:
        raise ValueError("executor-candidate-images-not-verified")
    if read_plan() != (source, plan_hash) or host.probe_link_only() != proof:
        raise ValueError("executor-source-or-dependencies-changed")
    if read_plan() != (source, plan_hash):
        raise ValueError("executor-source-changed")
    now = clock()
    if type(now) is not int or not 1_600_000_000 <= now < 4_102_444_800:
        raise ValueError("executor-clock-not-verified")
    return {"purpose": PURPOSE, "sourceWindow": source["window"], "sourcePlanHash": plan_hash,
            "sha": sha, "version": VERSION, "images": expected, "checkedAt": now,
            "expiresAt": now + MAX_AGE, **{k: True for k in DEPS}, "deployStarted": False}


def report_candidate_readiness(client, **adapters):
    receipt = candidate_readiness(**adapters)
    if client.call("executor-readiness", receipt) is not True:
        raise ValueError("executor-readiness-not-recorded")
    return receipt


def installed_candidate_reader(verify_ci, observe):
    """Build an adapter reading exact immutable IDs via the official verifier.

    verify_ci attests the pinned release artifacts; the official verifier
    compares the install's labels, tag and immutable config IDs. There is
    deliberately no download/import path in this adapter.
    """
    from a6_auto_deploy import prepare_official_images
    from a6_production_deploy import image_ref

    def read(sha):
        if sha != SHA or verify_ci(sha) is not True:
            raise ValueError("executor-artifacts-not-verified")
        measured = {}
        refs = {image_ref(s, sha, pin): s for s, pin in PINS.items()}

        def readonly(args):
            if (args[:1] != ["docker"]
                    or (args[1:] != ["info"] and tuple(args[1:3]) != ("image", "inspect"))):
                raise ValueError("executor-docker-operation-forbidden")
            result = observe(args)
            if (len(args) == 6 and args[3:5] == ["--format", "{{.Id}}"]
                    and args[5] in refs and result.returncode == 0):
                measured[refs[args[5]]] = result.stdout.strip()
            return result

        spec = {"sha": sha, **{s + "Digest": pin for s, pin in PINS.items()}}
        if prepare_official_images(spec, readonly) is not True or set(measured) != set(PINS):
            raise ValueError("executor-docker-readback-missing")
        return {s: {"dockerId": measured[s], "digest": spec[s + "Digest"]} for s in PINS}
    return read
