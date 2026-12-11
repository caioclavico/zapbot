import hashlib
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from a6_ci_load_jvm_artifact import verify_ci_jvm
from a6_production_deploy import DeployError

SHA="1"*40
ID="sha256:"+"2"*64
ENV={"GITHUB_ACTIONS":"true","RUNNER_ENVIRONMENT":"github-hosted",
     "GITHUB_REPOSITORY":"caioclavico/zapbot","GITHUB_EVENT_NAME":"push","GITHUB_REF":"refs/heads/master"}

class LoadTests(unittest.TestCase):
    def test_ci_verification_does_not_contact_remote_or_start_containers(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            images=root/"image-artifacts"
            images.mkdir()
            for svc in ("node","jvm"):
                (images/(svc+".json")).write_text(svc)
            jvm={"service":"jvm","ref":"candidate","archive":"jvm.tar.gz","sourceImageId":ID}
            calls=[]
            def execute(cmd,**kwargs):
                calls.append(cmd)
                return subprocess.CompletedProcess(cmd,0,json.dumps([{"Id":ID,"Architecture":"amd64",
                      "Config":{"Labels":{"org.opencontainers.image.revision":SHA}}}]),"")
            with (patch.object(Path,"cwd",return_value=root),
                  patch("a6_ci_load_jvm_artifact.validate_artifacts",return_value=[jvm]) as check):
                verify_ci_jvm(images,SHA,ENV,execute)
                check.assert_called_once_with(images,SHA,{n:hashlib.sha256(n.encode()).hexdigest() for n in ("node","jvm")})
                self.assertEqual([cmd[1] for cmd in calls],["load","image","tag"])
                for unsafe in ({"RUNNER_ENVIRONMENT":"self-hosted"},{"DOCKER_HOST":"ssh://example.invalid"},
                               {"GITHUB_REF":"refs/heads/dev"},{"GITHUB_REPOSITORY":"outro/zapbot"}):
                    with self.assertRaisesRegex(DeployError,"ci_artifact_runner_refused"):
                        verify_ci_jvm(images,SHA,{**ENV,**unsafe},execute)
                self.assertEqual(len(calls),3)

if __name__=="__main__":
    unittest.main()
