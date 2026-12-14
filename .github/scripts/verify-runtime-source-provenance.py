#!/usr/bin/env python3
"""Bind a verified Runtime artifact ZIP to the reviewed source checkout."""

import argparse
import json
import re
import sys
from pathlib import Path
from zipfile import BadZipFile, ZipFile

MEMBER = "runtime-source-provenance.json"
MAX_RECEIPT_BYTES = 128 * 1024


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON key: {key!r}")
        result[key] = value
    return result


def verify_source(archive: Path, pin: Path, commit: str) -> None:
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("Expected a complete Runtime SHA")

    expected_pin = json.loads(pin.read_bytes(), object_pairs_hook=unique_object)
    expected = {"schema_version": 1, "runtime_commit": commit}
    for key in ("upstream", "floorp_patch"):
        if not isinstance(expected_pin, dict) or not isinstance(
            expected_pin.get(key), dict
        ):
            raise TypeError(f"Reviewed Runtime pin lacks the {key} object")
        expected[key] = expected_pin[key]

    with ZipFile(archive) as zip_file:
        members = [info for info in zip_file.infolist() if info.orig_filename == MEMBER]
        if len(members) != 1:
            raise ValueError(f"Expected exactly one root {MEMBER} member")
        member = members[0]
        if not 0 < member.file_size <= MAX_RECEIPT_BYTES:
            raise ValueError(f"Unexpected {MEMBER} size: {member.file_size}")
        observed = json.loads(zip_file.read(member), object_pairs_hook=unique_object)

    if not isinstance(observed, dict) or observed.keys() != expected.keys():
        raise ValueError("Runtime provenance fields differ from schema 1")
    for key, value in expected.items():
        if json.dumps(observed[key], sort_keys=True) != json.dumps(
            value, sort_keys=True
        ):
            raise ValueError(
                f"Runtime provenance {key} differs from the reviewed source"
            )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--archive", required=True, type=Path, help="Already verified outer ZIP"
    )
    parser.add_argument(
        "--pin", required=True, type=Path, help="Pin from exact reviewed checkout"
    )
    parser.add_argument("--runtime-sha", required=True)
    args = parser.parse_args()
    try:
        verify_source(args.archive, args.pin, args.runtime_sha)
    except (BadZipFile, OSError, RuntimeError, TypeError, ValueError) as error:
        print(
            f"Runtime source provenance verification failed: {error}", file=sys.stderr
        )
        return 1
    print(f"Verified Runtime source provenance for {args.runtime_sha}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
