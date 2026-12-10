import hashlib
import json
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import a6_link_health_lab as lab
from a6_image_transfer import runtime_contract


class LabTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.source = self.root / "source"
        self.source.mkdir()
        self.dest = self.root / "dest"
        self.dest.mkdir()
        self.env = dict(GITHUB_ACTIONS="true", RUNNER_ENVIRONMENT="github-hosted",
                        RUNNER_OS="Linux", RUNNER_ARCH="X64", GITHUB_REPOSITORY="caioclavico/zapbot",
                        RUNNER_TEMP=str(self.root), GITHUB_WORKSPACE=str(self.dest))

    def pins(self, *, extra=False, symlink=False):
        pins = {}
        for svc, (aid, _, image) in lab.PINS.items():
            archive = f"{svc}.tar.gz"
            data = b"fixture archive"
            manifest = dict(schema=1, service=svc, revision=lab.SHA, platform="linux/amd64",
                            ref=lab.image_tag(svc, lab.SHA), archive=archive, archiveBytes=len(data),
                            archiveSha256=hashlib.sha256(data).hexdigest(), imageBytes=1024,
                            sourceImageId=image, contentSha256="f"*64, runtimeContract=runtime_contract(svc))
            path = self.source / (svc+".zip")
            with zipfile.ZipFile(path, "w") as z:
                z.writestr(svc+".json", json.dumps(manifest))
                if symlink:
                    link = zipfile.ZipInfo(archive)
                    link.create_system = 3
                    link.external_attr = (stat.S_IFLNK | 0o777) << 16
                    z.writestr(link, data)
                else:
                    z.writestr(archive, data)
                if extra:
                    z.writestr("../bad", "blocked")
            pins[svc] = (aid, lab.digest_file(path), image)
        return pins

    def test_rejects_local_or_nonlocal_docker_settings(self):
        self.assertEqual(lab.paths(self.env), (self.root, self.dest))
        for settings in ({"DOCKER_HOST": ""}, {"RUNNER_ENVIRONMENT": "self-hosted"},
                         {"PRODUCTION_AUTHORIZATION": "yes"}, {"A6_EXECUTE": "1"}):
            with self.subTest(settings=settings), self.assertRaises(RuntimeError):
                lab.paths({**self.env, **settings})

    def test_stages_only_pinned_pair(self):
        rows = lab.stage_artifacts(self.source, self.dest, self.pins())
        self.assertEqual({r["service"]: r["sourceImageId"] for r in rows},
                         {s: p[2] for s,p in lab.PINS.items()})

    def test_wrong_zip_hash_is_rejected_before_extracting(self):
        pins = self.pins()
        p = self.source / "node.zip"
        p.write_bytes(p.read_bytes()+b"changed")
        with self.assertRaisesRegex(RuntimeError, "wrong_zip_digest"):
            lab.stage_artifacts(self.source, self.dest, pins)
        self.assertEqual(list(self.dest.iterdir()), [])

    def test_extra_zip_paths_rejected(self):
        with self.assertRaisesRegex(RuntimeError, "bad_zip_inventory"):
            lab.stage_artifacts(self.source, self.dest, self.pins(extra=True))

    def test_symlink_member_rejected(self):
        with self.assertRaisesRegex(RuntimeError, "bad_zip_member"):
            lab.stage_artifacts(self.source, self.dest, self.pins(symlink=True))

    def test_rejects_preexisting_image_even_with_different_tag(self):
        def docker(*args, **kwargs):
            if args[0]=="info": return "linux/x86_64"
            if args[0]=="container": return ""
            if args[:2]==("image","ls"): return lab.PINS["jvm"][2]+" changed:alias"
            self.fail("must not load")
        with self.assertRaisesRegex(RuntimeError, "already_present"):
            lab.load_exact(docker, self.root, [])

    def test_network_scope_and_both_http_probes_precede_success(self):
        calls = []
        jvm, node = "1"*64, "2"*64
        def docker(*args, **kwargs):
            calls.append(args)
            if args[0]=="run":
                svc = "jvm" if lab.NAMES["jvm"] in args else "node"
                self.assertIn("--pull=never", args)
                if svc=="node":
                    self.assertIn("--network=container:"+jvm,args)
                    self.assertIn("WHATSAPP_TRANSPORT=disabled",args)
                else:
                    self.assertIn("--network=none",args)
                return jvm if svc=="jvm" else node
            if args[0]=="exec":
                self.assertIn("/health",args[-1])
                self.assertIn("DISABLED",args[-1])
                return '{"node":true,"jvm":true}'
            if args[:2]==("container","inspect"):
                cid=args[-1]
                svc="jvm" if cid==jvm else "node"
                return json.dumps([{"Id":cid,"Image":lab.PINS[svc][2],"State":{"Running":True},
                                    "HostConfig":{"NetworkMode":"none" if svc=="jvm" else "container:"+jvm,
                                                  "Privileged":False,"PortBindings":{},"AutoRemove":False,
                                                  "Binds":None},"Mounts":[]}])
            self.fail(args)
        lab.start_and_verify(docker)
        self.assertEqual([x[0] for x in calls],
                         ["run","run","container","container","exec","container","container"])
        self.assertEqual(lab.build_receipt(123)["verified"]["node"],
                         {"digest":lab.PINS["node"][2],"health":"healthy"})

    def test_http_never_runs_if_mount_not_isolated(self):
        jvm, node = "1"*64, "2"*64
        def docker(*args, **kwargs):
            if args[0]=="run": return jvm if lab.NAMES["jvm"] in args else node
            if args[:2]==("container","inspect"):
                return json.dumps([{"Id":jvm,"Image":lab.PINS["jvm"][2],"State":{"Running":True},
                                    "HostConfig":{"NetworkMode":"none","Privileged":False,
                                     "PortBindings":{},"AutoRemove":False,"Binds":None},
                                    "Mounts":[{"Type":"bind","Destination":"/data/datomic-local"}]}])
            self.fail("must not run HTTP probe")
        with self.assertRaisesRegex(RuntimeError, "isolation_failed"):
            lab.start_and_verify(docker)


if __name__ == "__main__":
    unittest.main()
