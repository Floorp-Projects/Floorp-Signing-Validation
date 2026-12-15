# SPDX-License-Identifier: MPL-2.0
import sys
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / ".github/scripts"
RUNTIME = "89636e493a61cfabe77203fbedafba3f2c6c5cb0"
TREE = "10f49f5a1182f24827c30f49a8aecf304f9bf543"
OTHER_RUNTIME = "45f5d6fbe688bef14684375c58167316203cf4df"
OTHER_TREE = "2ad384632ebc11581486db44c2511c874035654f"
sys.path.insert(0, str(SCRIPTS))


class DaylightController(unittest.TestCase):
    def test_exact_source_and_read_only_triggers(self):
        for os in ("macos", "windows", "linux"):
            with self.subTest(platform=os):
                attempt = "03" if os == "macos" else "01"
                suffix = "macos" if os == "macos" else f"{os}-daylight"
                source = (
                    ROOT / f".github/workflows/{suffix}-channel-native.yml"
                ).read_text()
                spec = yaml.safe_load(source)
                self.assertEqual(
                    spec["on"],
                    {
                        "push": {
                            "branches": [
                                f"codex/{os}-channel-unsigned-daylight-{attempt}"
                            ],
                        }
                    },
                )
                self.assertEqual(spec["permissions"], {})
                self.assertIs(spec["concurrency"]["cancel-in-progress"], False)
                self.assertEqual(
                    spec["concurrency"]["group"],
                    "floorp-macos-validation"
                    if os == "macos"
                    else "floorp-channel-validation",
                )
                for required in [
                    "github.repository_id == '1490041982'",
                    "github.event.created",
                    "!github.event.deleted",
                    "github.event.repository.visibility == 'public'",
                    "github.repository == 'Floorp-Projects/Floorp-Signing-Validation'",
                ]:
                    self.assertIn(required, spec["jobs"]["context"]["if"])
                pinned = (
                    (RUNTIME, TREE) if os == "macos" else (OTHER_RUNTIME, OTHER_TREE)
                )
                for item in (*pinned, "daylight", "github.run_attempt"):
                    self.assertIn(item, source)
                for forbidden in (
                    "secrets.",
                    "environment:",
                    "starlight",
                    "contents: write",
                ):
                    self.assertNotIn(forbidden, source)
                for job in spec["jobs"].values():
                    self.assertEqual(set(job["permissions"].values()), {"read"})
                    self.assertLessEqual(
                        set(job["permissions"]), {"actions", "contents"}
                    )
                    for step in job["steps"]:
                        if "uses" in step:
                            self.assertRegex(
                                step["uses"], r"^actions/[a-z-]+@[0-9a-f]{40}$"
                            )
                            if "checkout@" in step["uses"]:
                                self.assertIs(
                                    step["with"]["persist-credentials"], False
                                )
                            if "upload-artifact@" in step["uses"]:
                                self.assertEqual(step["with"]["retention-days"], 1)
                                self.assertIs(step["with"]["overwrite"], False)
                                self.assertEqual(
                                    step["with"]["if-no-files-found"], "error"
                                )

    def test_macos_uses_one_receipt_bound_universal_and_two_native_probes(self):
        source = (ROOT / ".github/workflows/macos-channel-native.yml").read_text()
        jobs = yaml.safe_load(source)["jobs"]
        self.assertEqual(jobs["intel"]["needs"], "context")
        self.assertEqual(jobs["arm"]["needs"], ["context", "intel"])
        self.assertEqual(jobs["intel"]["env"]["ARCH"], "x86_64")
        self.assertEqual(jobs["arm"]["env"]["ARCH"], "aarch64")
        self.assertEqual(jobs["intel"]["steps"], jobs["arm"]["steps"])
        for job in ("intel", "arm"):
            self.assertEqual(jobs[job]["runs-on"], "xcode-27")
            self.assertNotIn("if", jobs[job])
            self.assertNotIn("continue-on-error", jobs[job])
            self.assertIn("${{ env.ARCH }}", jobs[job]["steps"][-1]["with"]["name"])
        self.assertEqual(jobs["assemble"]["needs"], ["context", "intel", "arm"])
        self.assertEqual(jobs["verify"]["needs"], ["context", "assemble"])
        self.assertEqual(
            {
                (r["arch"], r["runner"])
                for r in jobs["verify"]["strategy"]["matrix"]["include"]
            },
            {("x86_64", "macos-15-intel"), ("aarch64", "macos-15")},
        )
        self.assertIs(jobs["verify"]["strategy"]["fail-fast"], False)
        self.assertEqual(source.count(f"ref: {RUNTIME}"), 3)
        self.assertIn("mac-universal-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT", source)
        self.assertLess(
            source.index("verify_macos_runtime_product.py"),
            source.index("verify_macos_mar.py"),
        )
        self.assertIn("sysctl.proc_translated", source)
        for name in ("build-runtime.sh", "assemble-runtime.sh"):
            data = (SCRIPTS / name).read_text()
            self.assertIn(RUNTIME, data)
            self.assertIn(TREE, data)
            self.assertIn("Floorp-Daylight", data)
            self.assertNotIn("starlight", data)
        build = (SCRIPTS / "build-runtime.sh").read_text()
        self.assertIn("export FLOORP_RUNTIME_VALIDATION_FLAVOR=daylight", build)
        self.assertIn(
            "FLOORP_RUNTIME_STAGING_MAR_CERT_SHA256=d6944001824b0b50d55b50c134bd433f90eb0a69731f026e9cb61ba45641cb00",
            build,
        )
        self.assertIn('"ACCEPTED_MAR_CHANNEL_IDS": "test-floorp-daylight"', build)
        self.assertIn('"MAR_CHANNEL_ID": "test-floorp-daylight"', build)
        self.assertIn('"FLOORP_RUNTIME_STAGING_MAR": "test-floorp-daylight"', build)
        self.assertLess(build.index("staging_mar.py"), build.index("run setup "))
        self.assertEqual(build.count("--disable-optimize"), 1)
        self.assertIn("MOZ_OPTIMIZE", build)

    def test_mac_observation_cannot_be_reused_for_a_different_input(self):
        from verify_macos_mar import validate_observation

        obs = {
            "platform": "Darwin",
            "arch": "x86_64",
            "artifact_id": 123,
            "artifact_digest": "sha256:" + "a" * 64,
            "observed_build_id": "20261214015532",
            "observed_update_channel": "daylight",
            "bundle_id": "app.floorp.FloorpDaylight",
            "helper_ids": {
                name: f"app.floorp.FloorpDaylight.{name}"
                for name in ("updater", "dmgInstallHelper")
            },
        }

        def check(data):
            validate_observation(
                data, "x86_64", 123, obs["artifact_digest"], "20261214015532"
            )

        check(obs)
        for key in obs:
            with self.subTest(key=key), self.assertRaises(ValueError):
                check({**obs, key: "other"})
        with self.assertRaises(ValueError):
            check(
                {
                    **obs,
                    "helper_ids": {
                        **obs["helper_ids"],
                        "updater": "org.mozilla.updater",
                    },
                }
            )
        with self.assertRaises(ValueError):
            check({**obs, "unexpected": True})

    def test_reject_mixed_or_incomplete_universal_provenance(self):
        from verify_macos_mar import UPSTREAM_SHA, validate_assembly

        sha = "0" * 64
        build = "20261214015532"
        intel = {"artifact_id": 111, "artifact_digest": "sha256:" + "a" * 64}
        arm = {"artifact_id": 222, "artifact_digest": "sha256:" + "b" * 64}
        data = {
            "schema_version": 1,
            "build_id": build,
            "universal_dmg_sha256": sha,
            "runtime_commit": RUNTIME,
            "runtime_tree": TREE,
            "publication_authorized": False,
            "upstream": {"tracking_ref": "refs/heads/beta", "commit": UPSTREAM_SHA},
            "inputs": {"x86_64": intel, "aarch64": arm},
        }
        validate_assembly(data, build, sha)
        for changes in (
            {"runtime_commit": "f" * 40},
            {"runtime_tree": "a" * 40},
            {"build_id": "20261214015531"},
            {"publication_authorized": True},
            {"universal_dmg_sha256": "b" * 64},
            {"inputs": {"x86_64": intel}},
            {"inputs": {"x86_64": intel, "aarch64": intel}},
            {
                "upstream": {
                    "tracking_ref": "refs/heads/release",
                    "commit": UPSTREAM_SHA,
                }
            },
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                validate_assembly({**data, **changes}, build, sha)


if __name__ == "__main__":
    unittest.main()
