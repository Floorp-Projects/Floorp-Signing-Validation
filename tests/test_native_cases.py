# SPDX-License-Identifier: MPL-2.0
import hashlib
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".github/scripts"))
import staging_mar as mar


class NativeCases(unittest.TestCase):
    def test_each_package_checks_both_other_ids_both_other_keys_and_downgrade(self):
        fixtures = mar.fixtures()
        self.assertEqual(
            fixtures["daylight"]["digest"],
            "d6944001824b0b50d55b50c134bd433f90eb0a69731f026e9cb61ba45641cb00",
        )
        for product, row in fixtures.items():
            cases = mar.native_trials(product)
            self.assertEqual(len(cases), 9)
            self.assertEqual(
                len({hashlib.sha256(data).digest() for data in cases.values()}),
                len(cases),
            )
            self.assertEqual(cases[product], row["mar"])
            mar.check_result(product, product, "succeeded", f"new {product}\n".encode())
            self.assertEqual(cases["downgrade"], row["samples"]["downgrade"])
            mar.check_result(product, "downgrade", "failed: 23", b"pre-update\n")
            mar.check_result(product, "tampered", "failed: 19", b"pre-update\n")
            for other in set(fixtures) - {product}:
                self.assertEqual(cases[other], fixtures[other]["mar"])
                self.assertEqual(
                    cases["wrong-key-" + other], fixtures[other]["samples"][product]
                )
                self.assertEqual(cases["wrong-id-" + other], row["samples"][other])
                mar.check_result(product, other, "failed: 19", b"pre-update\n")
                mar.check_result(
                    product, "wrong-key-" + other, "failed: 19", b"pre-update\n"
                )
                mar.check_result(
                    product, "wrong-id-" + other, "failed: 22", b"pre-update\n"
                )

    def test_wrong_rejection_reason_or_payload_change_must_fail(self):
        for incoming, status in (
            ("wrong-id-stable", "failed: 19"),
            ("downgrade", "failed: 22"),
            ("unknown", "failed: 19"),
            ("wrong-key-daylight", "failed: 19"),
        ):
            with self.subTest(incoming=incoming), self.assertRaises(ValueError):
                mar.check_result("daylight", incoming, status, b"pre-update\n")
        with self.assertRaises(ValueError):
            mar.check_result("daylight", "wrong-id-stable", "failed: 22", b"changed")


if __name__ == "__main__":
    unittest.main()
