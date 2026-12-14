# SPDX-License-Identifier: MPL-2.0
"""Run the action's exact generator in a temporary directory, then verify its public files."""

import hashlib
import json
import os
import subprocess
import sys
import textwrap
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

WORKFLOW = (
    Path(__file__).resolve().parents[1] / ".github/workflows/mar-signing-fixture.yml"
)
NAMES = ("stable", "daylight", "starlight")


class Fixture(unittest.TestCase):
    def test_official_read_only_creation_only(self):
        source = WORKFLOW.read_text(encoding="utf-8")
        for needle in (
            "branches: [codex/mar-signing-matrix-01]",
            "github.event.created",
            "!github.event.deleted",
            "github.repository_id == '1490041982'",
            "github.repository == 'Floorp-Projects/Floorp-Signing-Validation'",
            "github.event.repository.visibility == 'public'",
            "contents: read",
            "overwrite: false",
            "github.run_attempt == 1",
        ):
            self.assertIn(needle, source)
        for needle in ("secrets.", ": write", "actions/checkout", "environment:"):
            self.assertNotIn(needle, source)
        self.assertEqual(
            [
                s.strip().split("/")[-1]
                for s in source.splitlines()
                if "runner.temp }}/signing-fixture-receipt/" in s
            ],
            ["*.der", "*.mar", "fixture-receipt.json"],
        )

    def test_public_matrix_is_complete_and_each_signature_verifies_independently(self):
        source = (
            WORKFLOW.read_text(encoding="utf-8")
            .split("python3 - <<'PY'\n", 1)[1]
            .split("\n          PY\n", 1)[0]
        )
        with TemporaryDirectory() as name:
            root = Path(name)
            subprocess.run(
                [sys.executable, "-I", "-"],
                input=textwrap.dedent(source).encode(),
                cwd=root,
                check=True,
                env={
                    **os.environ,
                    "RUNNER_TEMP": name,
                    "GITHUB_REPOSITORY": "Floorp-Projects/Floorp-Signing-Validation",
                    "GITHUB_WORKFLOW_SHA": "1" * 40,
                    "GITHUB_RUN_ID": "111",
                    "GITHUB_RUN_ATTEMPT": "1",
                },
            )
            folder = root / "signing-fixture-receipt"
            self.assertEqual(list(root.iterdir()), [folder])
            receipt = json.loads((folder / "fixture-receipt.json").read_bytes())
            self.assertIs(receipt["publication_authorized"], False)
            self.assertEqual(receipt["schema"], "floorp-mar-signing-matrix-v2")
            expected = {f"{p}.der" for p in NAMES} | {"fixture-receipt.json"}
            seen = set()
            for signer in NAMES:
                certificate = folder / f"{signer}.der"
                subprocess.run(
                    [
                        "openssl",
                        "x509",
                        "-inform",
                        "DER",
                        "-in",
                        certificate,
                        "-checkend",
                        "172800",
                        "-noout",
                    ],
                    check=True,
                )
                public = subprocess.check_output(
                    [
                        "openssl",
                        "x509",
                        "-inform",
                        "DER",
                        "-in",
                        certificate,
                        "-pubkey",
                        "-noout",
                    ]
                )
                self.assertNotIn(public, seen)
                seen.add(public)
                (root / "public").write_bytes(public)
                for channel in (*NAMES, "downgrade"):
                    filename = f"{signer}-for-{channel}.mar"
                    expected.add(filename)
                    entry = receipt["products"][signer]["samples"][channel]
                    self.assertEqual(entry["mar_name"], filename)
                    data = (folder / filename).read_bytes()
                    self.assertEqual(
                        "sha256:" + hashlib.sha256(data).hexdigest(),
                        entry["mar_sha256"],
                    )
                    self.assertEqual(len(data), entry["mar_size"])
                    owner = signer if channel == "downgrade" else channel
                    version = "1.0" if channel == "downgrade" else "999.0"
                    self.assertTrue(
                        data[296:].startswith(
                            f"test-floorp-{owner}\0{version}\0".encode()
                        )
                    )
                    (root / "signature").write_bytes(data[28:284])
                    subprocess.run(
                        [
                            "openssl",
                            "dgst",
                            "-sha384",
                            "-verify",
                            root / "public",
                            "-signature",
                            root / "signature",
                        ],
                        input=data[:28] + data[284:],
                        check=True,
                    )
            self.assertEqual({p.name for p in folder.iterdir()}, expected)


if __name__ == "__main__":
    unittest.main()
