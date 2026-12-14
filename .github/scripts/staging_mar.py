# SPDX-License-Identifier: MPL-2.0
"""Exercise only the pinned, disposable public MARs in a fresh test directory."""

import argparse
import base64
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

FIXTURE = Path(__file__).with_name("test-mar-matrix-49310977132.zip.b64")
PIN = "6dbe6e12a8073c73d1794eebbc8416dd6c14d83fcd69eac195a3c48c8e1a8c91"
PRODUCTS = ("stable", "daylight", "starlight")


def fixtures(path=FIXTURE):
    data = base64.b64decode(b"".join(path.read_bytes().split()), validate=True)
    if hashlib.sha256(data).hexdigest() != PIN:
        raise ValueError("fixture ZIP digest mismatch")
    with ZipFile(io.BytesIO(data)) as z:
        members = {"fixture-receipt.json"} | {f"{p}.der" for p in PRODUCTS}
        members.update(
            f"{p}-for-{label}.mar"
            for p in PRODUCTS
            for label in (*PRODUCTS, "downgrade")
        )
        if len(z.infolist()) != len(members) or set(z.namelist()) != members:
            raise ValueError("unexpected fixture ZIP inventory")
        receipt = json.loads(z.read("fixture-receipt.json"))
        if (
            receipt["schema"] != "floorp-mar-signing-matrix-v2"
            or receipt["publication_authorized"] is not False
            or receipt["executor"]
            != {
                "repository": "Floorp-Projects/Floorp-Signing-Validation",
                "workflow_path": ".github/workflows/mar-signing-fixture.yml",
                "workflow_sha": "a7a16184cda3a667117be6b839708eb50259dd23",
                "run_id": 49310977132,
                "run_attempt": 1,
            }
        ):
            raise ValueError("wrong fixture receipt")
        result = {}
        for signer in PRODUCTS:
            row = receipt["products"][signer]
            der = z.read(signer + ".der")
            digest = hashlib.sha256(der).hexdigest()
            if row["certificate_sha256"] != "sha256:" + digest:
                raise ValueError("test certificate mismatch")
            samples = {}
            for label in (*PRODUCTS, "downgrade"):
                sample = row["samples"][label]
                owner = signer if label == "downgrade" else label
                version = "1.0" if label == "downgrade" else "999.0"
                filename = f"{signer}-for-{label}.mar"
                mar = z.read(filename)
                if (
                    sample["mar_name"] != filename
                    or sample["channel"] != f"test-floorp-{owner}"
                    or sample["version"] != version
                    or sample["mar_size"] != len(mar)
                    or sample["mar_sha256"]
                    != "sha256:" + hashlib.sha256(mar).hexdigest()
                    or not mar[296:].startswith(
                        f"test-floorp-{owner}\0{version}\0".encode()
                    )
                ):
                    raise ValueError("wrong channel, version or bytes in a test MAR")
                samples[label] = mar
            result[signer] = {
                "der": der,
                "digest": digest,
                "mar": samples[signer],
                "samples": samples,
            }
        return result


def native_trials(product):
    records = fixtures()
    cases = {signer: record["mar"] for signer, record in records.items()}
    own = records[product]
    for other in PRODUCTS:
        if other != product:
            cases["wrong-id-" + other] = own["samples"][other]
            cases["wrong-key-" + other] = records[other]["samples"][product]
    cases["downgrade"] = own["samples"]["downgrade"]
    # Change only one byte in the signature of the matching, pinned test MAR.
    damaged = bytearray(own["mar"])
    damaged[28] ^= 1
    cases["tampered"] = bytes(damaged)
    return cases


def publish_test_certificate(product, output):
    if product not in ("daylight", "starlight"):
        raise ValueError("unsupported test build channel")
    item = fixtures()[product]
    with output.open("xb") as der:
        der.write(item["der"])
    return item["digest"]


def check_result(product, incoming, status, data):
    if product == incoming:
        if status != "succeeded" or data.rstrip(b"\r\n") != f"new {product}".encode():
            raise ValueError(f"same-channel apply failed: {status}")
        return
    foreign = set(PRODUCTS) - {product}
    reasons = {name: 19 for name in foreign}
    reasons.update({f"wrong-id-{name}": 22 for name in foreign})
    reasons.update({f"wrong-key-{name}": 19 for name in foreign})
    reasons.update({"downgrade": 23, "tampered": 19})
    if (
        incoming not in reasons
        or status != f"failed: {reasons[incoming]}"
        or data != b"pre-update\n"
    ):
        raise ValueError(
            f"unexpected rejection or changed installed data for {incoming}: {status}"
        )


def extract_app(archive, digest, folder, platform, channel):
    if platform == "linux":
        from verify_runtime_product import extract_linux_runtime_zip

        package, _ = extract_linux_runtime_zip(archive, folder, digest)
        target = folder / "runtime"
        with tarfile.open(package, "r:xz") as tar:
            tar.extractall(target, filter="data")
        candidates = [
            x for x in target.rglob("floorp") if x.is_file() and not x.is_symlink()
        ]
        if len(candidates) != 1:
            raise ValueError("expected one Linux product")
        return candidates[0].parent

    from verify_windows_runtime_product import (
        PACKAGE_NAME,
        copy_zip_member,
        file_digest,
        zip_members,
    )

    if file_digest(archive) != digest:
        raise ValueError("Windows runtime artifact digest mismatch")
    package = folder / "package.zip"
    with ZipFile(archive) as src:
        copy_zip_member(src, zip_members(src)[PACKAGE_NAME], package)
    with ZipFile(package) as z:
        for name, entry in zip_members(z).items():
            if not name.startswith(f"floorp-{channel}/"):
                raise ValueError("wrong Windows package root")
            copy_zip_member(z, entry, folder / name)
    return folder / f"floorp-{channel}"


def apply_fixture(root, updater, settings, product, incoming, mar):
    target = root / incoming
    updates = target / "updates/0"
    install = target / "install"
    updates.mkdir(parents=True)
    install.mkdir()
    if sys.platform == "darwin":
        if settings is not None:
            raise ValueError("macOS uses the packaged UpdateSettings framework")
    else:
        shutil.copyfile(settings, install / "update-settings.ini")
    (updates / "update.mar").write_bytes(mar)
    status = updates / "update.status"
    status.write_bytes(b"pending\n")
    payload = install / "proof.txt"
    payload.write_bytes(b"pre-update\n")
    run = subprocess.run(
        [updater, "3", updates, install, install, "first", "0"],
        cwd=updater.parent,
        timeout=90,
        check=False,
        capture_output=True,
    )
    actual = status.read_text().strip()
    print(
        f"{product} receiving {incoming}: {actual}, exit {run.returncode}", flush=True
    )
    check_result(product, incoming, actual, payload.read_bytes())
    if run.returncode != (0 if incoming == product else 1):
        raise ValueError("unexpected updater exit status")
    return {
        "status": actual,
        "exit_code": run.returncode,
        "mar_sha256": hashlib.sha256(mar).hexdigest(),
        "payload_sha256": hashlib.sha256(payload.read_bytes()).hexdigest(),
    }


def verify(args):
    if sys.platform != {"linux": "linux", "windows": "win32"}[args.platform]:
        raise ValueError("native OS mismatch")
    sys.path.insert(
        0, str(Path("runtime/.github/workflows/scripts").resolve(strict=True))
    )
    from runtime_mar_policy import verify_staging_mar_artifact

    with TemporaryDirectory(prefix="mar-") as scratch:
        root = Path(scratch)
        cert = root / "staging.der"
        digest = publish_test_certificate(args.channel, cert)
        app = extract_app(args.archive, args.digest, root, args.platform, args.channel)
        updater = app / ("updater.exe" if args.platform == "windows" else "updater")
        settings = app / "update-settings.ini"
        if not all(
            p.is_file()
            and not p.is_symlink()
            and p.resolve().is_relative_to(root.resolve())
            for p in (updater, settings)
        ):
            raise ValueError("missing native updater or settings")
        if args.platform == "linux":
            os.environ["LD_LIBRARY_PATH"] = str(app)
        info = verify_staging_mar_artifact(
            updater, settings, args.platform, args.channel, cert, digest
        )
        results = {
            key: apply_fixture(root, updater, settings, args.channel, key, value)
            for key, value in native_trials(args.channel).items()
        }
        info.update(
            publication_authorized=False,
            artifact_digest=args.digest,
            fixture_zip_sha256=PIN,
            trials=results,
            elevated_install_tested=False,
        )
        with args.output.open("x", encoding="utf-8") as out:
            json.dump(info, out, indent=2)
            out.write("\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="mode", required=True)
    cert = commands.add_parser("certificate")
    test = commands.add_parser("verify")
    for cmd in (cert, test):
        cmd.add_argument("--channel", choices=["starlight", "daylight"], required=True)
        cmd.add_argument("--output", type=Path, required=True)
    test.add_argument("--platform", choices=["linux", "windows"], required=True)
    test.add_argument("--archive", type=Path, required=True)
    test.add_argument("--digest", required=True)
    args = parser.parse_args()
    if args.mode == "certificate":
        print(publish_test_certificate(args.channel, args.output))
    else:
        verify(args)
