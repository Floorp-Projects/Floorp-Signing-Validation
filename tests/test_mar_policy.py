# SPDX-License-Identifier: MPL-2.0

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import hashlib
import runpy

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / ".github/scripts"


class TestMarPolicy(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.api = runpy.run_path(str(SCRIPTS / "staging_mar.py"))

    def test_fixture_has_distinct_pinned_keys_and_channels(self):
        fixture = self.api["fixtures"]()
        self.assertEqual(set(fixture), {"stable", "starlight", "daylight"})
        self.assertEqual(len({value["der"] for value in fixture.values()}), 3)
        for name, entry in fixture.items():
            self.assertIn(("test-floorp-" + name).encode() + b"\0", entry["mar"])
            self.assertEqual(hashlib.sha256(entry["der"]).hexdigest(), entry["digest"])

    def test_refuse_unpinned_fixture_bytes_and_channel_confusion(self):
        fake = self.root / "fixture"
        fake.write_text("YWJjZA==")
        with self.assertRaisesRegex(ValueError, "digest"):
            self.api["fixtures"](fake)
        with self.assertRaisesRegex(ValueError, "channel"):
            self.api["publish_test_certificate"]("stable", self.root / "stable.der")
        self.assertFalse((self.root / "stable.der").exists())

    def test_cert_is_exclusive_and_pinned(self):
        path = self.root / "cert"
        self.api["publish_test_certificate"]("starlight", path)
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(),
                         "0a41aa5f4e8cee23434ae6357d392dfb478229ae0f203486913e937c25bfc66f")
        with self.assertRaises(FileExistsError):
            self.api["publish_test_certificate"]("starlight", path)

    def test_negative_case_needs_signature_refusal_and_unchanged_payload(self):
        verify = self.api["check_result"]
        verify("starlight", "daylight", "failed: 19", b"pre-update\n")
        verify("starlight", "starlight", "succeeded", b"new starlight\n")
        for status, data in (("succeeded", b"new daylight"), ("failed: 4", b"pre-update\n"),
                             ("failed: 19", b"other"), ("pending", b"pre-update\n")):
            with self.subTest(status=status), self.assertRaises(ValueError):
                verify("starlight", "daylight", status, data)
        with self.assertRaises(ValueError):
            verify("starlight", "starlight", "succeeded", b"pre-update\n")
