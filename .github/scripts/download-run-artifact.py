#!/usr/bin/env python3
"""Verify an exact artifact from this Actions run before saving it."""

import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
from pathlib import Path
from zipfile import BadZipFile, ZipFile


def find_artifact(listing, name, run_id, head):
    artifacts = listing["artifacts"]
    if (
        listing["total_count"] != 1
        or len(artifacts) != 1
        or artifacts[0]["name"] != name
    ):
        raise ValueError(f"expected exactly one artifact named {name}")
    artifact = artifacts[0]
    origin = artifact.get("workflow_run") or {}
    if origin.get("id") != run_id or origin.get("head_sha") != head:
        raise ValueError(f"artifact {name} does not belong to this run and head")
    if (
        artifact.get("expired") is not False
        or type(artifact.get("id")) is not int
        or artifact["id"] <= 0
        or type(artifact.get("size_in_bytes")) is not int
        or artifact["size_in_bytes"] <= 0
        or not re.fullmatch(r"sha256:[0-9a-f]{64}", artifact.get("digest") or "")
    ):
        raise ValueError(f"invalid or expired artifact metadata for {name}")
    return artifact


def verify_archive(path, artifact):
    artifact_id = artifact["id"]
    if path.stat().st_size != artifact["size_in_bytes"]:
        raise ValueError(f"artifact {artifact_id} archive size does not match")
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if f"sha256:{digest}" != artifact["digest"]:
        raise ValueError(f"artifact {artifact_id} archive digest does not match")


def extract_members(path, destination, names):
    if len(set(names)) != len(names):
        raise ValueError("duplicate requested artifact members")
    with ZipFile(path) as archive:
        selected = []
        for name in names:
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", name):
                raise ValueError(f"invalid member name {name!r}")
            entries = [
                entry
                for entry in archive.infolist()
                if entry.filename == name and not entry.is_dir()
            ]
            if len(entries) != 1 or stat.S_IFMT(entries[0].external_attr >> 16) not in (
                0,
                stat.S_IFREG,
            ):
                raise ValueError(f"expected exactly one regular member named {name}")
            selected.append(entries[0])
        destination.mkdir()
        for entry in selected:
            with (
                archive.open(entry) as source,
                (destination / entry.filename).open("xb") as target,
            ):
                shutil.copyfileobj(source, target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("artifact_name")
    parser.add_argument("destination", type=Path)
    parser.add_argument("members", nargs="*")
    parser.add_argument("--archive", action="store_true", help="save the original ZIP")
    args = parser.parse_args()
    if args.archive and args.members:
        parser.error("--archive cannot be combined with members")
    if not args.archive and not args.members:
        parser.error("at least one member is required without --archive")
    try:
        repo = os.environ["GITHUB_REPOSITORY"]
        run_id = int(os.environ["GITHUB_RUN_ID"])
        head = os.environ["GITHUB_SHA"]
        if repo != "Floorp-Projects/Floorp-Signing-Validation" or not re.fullmatch(
            r"[0-9a-f]{40}", head
        ):
            raise ValueError(
                "expected the official validation repository and exact workflow head"
            )
        output_path = Path(os.environ["GITHUB_OUTPUT"])
        if args.archive and args.destination.resolve() == output_path.resolve():
            raise ValueError("archive destination must differ from GITHUB_OUTPUT")
        listing = json.loads(
            subprocess.check_output(
                [
                    "gh",
                    "api",
                    "--method",
                    "GET",
                    f"repos/{repo}/actions/runs/{run_id}/artifacts",
                    "-f",
                    f"name={args.artifact_name}",
                ]
            )
        )
        artifact = find_artifact(listing, args.artifact_name, run_id, head)
        artifact_id = artifact["id"]
        with tempfile.TemporaryDirectory(dir=args.destination.parent) as temporary:
            path = Path(temporary) / "artifact.zip"
            with path.open("wb") as stream:
                subprocess.run(
                    [
                        "gh",
                        "api",
                        f"repos/{repo}/actions/artifacts/{artifact_id}/zip",
                    ],
                    stdout=stream,
                    check=True,
                )
            verify_archive(path, artifact)
            if args.archive:
                # Check the ZIP directory without unpacking or altering the bytes.
                with ZipFile(path):
                    pass
                try:
                    # The verified file and destination share a volume. Linking
                    # publishes it atomically and rejects an existing path.
                    os.link(path, args.destination)
                except FileExistsError as error:
                    raise ValueError(
                        f"archive destination already exists: {args.destination}"
                    ) from error
            else:
                extract_members(path, args.destination, args.members)
        with output_path.open("a", encoding="utf-8") as output:
            print(f"artifact_id={artifact_id}", file=output)
            print(f"artifact_digest={artifact['digest']}", file=output)
        print(f"Verified artifact {artifact_id} {artifact['digest']}")
    except (
        BadZipFile,
        KeyError,
        OSError,
        subprocess.CalledProcessError,
        TypeError,
        ValueError,
    ) as error:
        parser.exit(1, f"Artifact check failed: {error}\n")


if __name__ == "__main__":
    main()
