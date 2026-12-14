# SPDX-License-Identifier: MPL-2.0

from pathlib import Path
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]


class ValidationBoundary(unittest.TestCase):
    def workflows(self):
        for platform in ("windows", "linux"):
            source = (ROOT / ".github/workflows" / f"{platform}-channel-native.yml").read_text()
            yield platform, source, yaml.safe_load(source)

    def test_only_approved_validation_repository_and_branch(self):
        for platform, source, workflow in self.workflows():
            with self.subTest(platform=platform):
                self.assertEqual(workflow["on"], {
                    "push": {"branches": [f"codex/{platform}-channel-unsigned-starlight-01"]}
                })
                self.assertEqual(workflow["permissions"], {})
                self.assertEqual(workflow["concurrency"], {
                    "group": "floorp-channel-validation", "cancel-in-progress": False
                })
                self.assertEqual(list(workflow["jobs"]), ["context", "produce", "verify"])
                context = workflow["jobs"]["context"]["if"]
                for guard in ("github.repository == 'Floorp-Projects/Floorp-Signing-Validation'",
                              "github.repository_id == '1490041982'",
                              "github.event.repository.visibility == 'public'",
                              "github.event.created", "!github.event.deleted", "github.run_attempt <= 3"):
                    self.assertIn(guard, context)
                self.assertNotIn("secrets.", source)
                self.assertNotIn("environment:", source)

    def test_immutable_source_and_artifact_provenance(self):
        for platform, source, workflow in self.workflows():
            with self.subTest(platform=platform):
                self.assertEqual(workflow["env"]["RUNTIME_SHA"], "f5ad7136dbd1690626d3b0f8f97abb1f5f6c9eed")
                self.assertEqual(workflow["env"]["RUNTIME_TREE"], "1dd4626aa1d86431ecdfe53c9a0ecce511f6f69e")
                self.assertGreaterEqual(source.count("HEAD^{tree}"), 2)
                self.assertIn("PRODUCER_ARTIFACT_ID", source)
                self.assertIn("PRODUCER_ARTIFACT_DIGEST", source)
                self.assertIn("verify-runtime-source-provenance.py", source)
                self.assertIn("verify_" + ("windows_" if platform == "windows" else "") + "runtime_product.py", source)
                for job in workflow["jobs"].values():
                    self.assertTrue(set(job["permissions"]) <= {"actions", "contents"})
                    self.assertEqual(set(job["permissions"].values()), {"read"})
                    self.assertIn(job["runs-on"], ["ubuntu-24.04", "windows-2025"])
                    for step in job["steps"]:
                        if "uses" in step:
                            self.assertRegex(step["uses"], r"^actions/[a-z-]+@[0-9a-f]{40}$")
                            opts = step.get("with", {})
                            if "checkout" in step["uses"]:
                                self.assertIs(opts["persist-credentials"], False)
                            if "upload-artifact" in step["uses"]:
                                self.assertEqual(opts["retention-days"], 1)
                                self.assertIs(opts["overwrite"], False)
                                self.assertEqual(opts["if-no-files-found"], "error")

    def test_staging_trust_and_native_rehearsal(self):
        for platform, source, workflow in self.workflows():
            with self.subTest(platform=platform):
                producer = workflow["jobs"]["produce"]
                native = workflow["jobs"]["verify"]
                self.assertEqual(producer["needs"], "context")
                self.assertEqual(set(native["needs"]), {"context", "produce"})
                self.assertNotIn("GH_TOKEN", str(producer))
                package = next(s for s in producer["steps"] if s.get("id") == "package")
                commands = package["run"]
                for var in ("FLOORP_RUNTIME_STAGING_MAR_CERT", "FLOORP_RUNTIME_STAGING_MAR_CERT_SHA256"):
                    self.assertIn("export " + var + "=", commands)
                self.assertIn("export FLOORP_RUNTIME_VALIDATION_FLAVOR=starlight", commands)
                self.assertLess(commands.index("staging_mar.py certificate"), commands.index("setup-floorp.sh"))
                self.assertIn("staging_mar.py verify", str(native["steps"]))
                self.assertIn("mar-observation.json", source)
                self.assertNotIn("github.token", str(native["steps"][-2]))
