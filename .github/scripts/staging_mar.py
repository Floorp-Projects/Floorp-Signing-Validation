# SPDX-License-Identifier: MPL-2.0
"""Exercise only the pinned, disposable public MARs in a fresh test directory."""

import argparse
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
from zipfile import ZipFile

FIXTURE = Path(__file__).with_name("test-mar-49085692593.zip.b64")
PIN = "72fd6e5aad1a1f9f529f7a0f5628f796d18155e79e22d9dd6f529ca6966eaa40"
PRODUCTS = ("stable", "daylight", "starlight")


def fixtures(path=FIXTURE):
    data = base64.b64decode(b"".join(path.read_bytes().split()), validate=True)
    if hashlib.sha256(data).hexdigest() != PIN:
        raise ValueError("fixture ZIP digest mismatch")
    with ZipFile(io.BytesIO(data)) as z:
        receipt = json.loads(z.read("fixture-receipt.json"))
        if receipt["publication_authorized"] is not False or receipt["executor"] != {
            "repository": "Floorp-Projects/Floorp-Signing-Validation",
            "workflow_path": ".github/workflows/mar-signing-fixture.yml",
            "workflow_sha": "fe357f320acc300b0ab04fa44d13c9aaac7ba348",
            "run_id": 49085692593,
            "run_attempt": 1,
        }:
            raise ValueError("wrong fixture receipt")
        result = {}
        for name in PRODUCTS:
            row = receipt["products"][name]
            der, mar = z.read(name + ".der"), z.read(name + ".mar")
            digest = hashlib.sha256(der).hexdigest()
            if (row["certificate_sha256"] != "sha256:" + digest
                    or row["mar_sha256"] != "sha256:" + hashlib.sha256(mar).hexdigest()
                    or row["mar_size"] != len(mar) or row["test_channel"] != f"test-floorp-{name}"):
                raise ValueError("invalid channel fixture")
            result[name] = {"der": der, "digest": digest, "mar": mar}
    return result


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
    elif status != "failed: 19" or data != b"pre-update\n":
        raise ValueError(f"expected signature rejection without changing installed data: {status}")


def extract_app(archive, digest, folder, platform, channel):
    if platform == "linux":
        from verify_runtime_product import extract_linux_runtime_zip

        package, _ = extract_linux_runtime_zip(archive, folder, digest)
        target = folder / "runtime"
        with tarfile.open(package, "r:xz") as tar:
            tar.extractall(target, filter="data")
        candidates = [x for x in target.rglob("floorp") if x.is_file() and not x.is_symlink()]
        if len(candidates) != 1:
            raise ValueError("expected one Linux product")
        return candidates[0].parent

    from verify_windows_runtime_product import PACKAGE_NAME, copy_zip_member, file_digest, zip_members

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
    shutil.copyfile(settings, install / "update-settings.ini")
    (updates / "update.mar").write_bytes(mar)
    status = updates / "update.status"
    status.write_bytes(b"pending\n")
    payload = install / "proof.txt"
    payload.write_bytes(b"pre-update\n")
    run = subprocess.run([updater, "3", updates, install, install, "first", "0"],
                         cwd=updater.parent, timeout=90, capture_output=True)
    actual = status.read_text().strip()
    print(f"{product} receiving {incoming}: {actual}, exit {run.returncode}", flush=True)
    check_result(product, incoming, actual, payload.read_bytes())
    if run.returncode != (0 if incoming == product else 1):
        raise ValueError("unexpected updater exit status")
    return {"status": actual, "exit_code": run.returncode,
            "mar_sha256": hashlib.sha256(mar).hexdigest(),
            "payload_sha256": hashlib.sha256(payload.read_bytes()).hexdigest()}


def verify(args):
    if sys.platform != {"linux": "linux", "windows": "win32"}[args.platform]:
        raise ValueError("native OS mismatch")
    sys.path.insert(0, str(Path("runtime/.github/workflows/scripts").resolve(strict=True)))
    from runtime_mar_policy import verify_staging_mar_artifact

    with TemporaryDirectory(prefix="mar-") as scratch:
        root = Path(scratch)
        cert = root / "staging.der"
        digest = publish_test_certificate(args.channel, cert)
        app = extract_app(args.archive, args.digest, root, args.platform, args.channel)
        updater = app / ("updater.exe" if args.platform == "windows" else "updater")
        settings = app / "update-settings.ini"
        if not all(p.is_file() and not p.is_symlink() and p.resolve().is_relative_to(root.resolve())
                   for p in (updater, settings)):
            raise ValueError("missing native updater or settings")
        if args.platform == "linux":
            os.environ["LD_LIBRARY_PATH"] = str(app)
        info = verify_staging_mar_artifact(updater, settings, args.platform, args.channel, cert, digest)
        results = {key: apply_fixture(root, updater, settings, args.channel, key, value["mar"])
                   for key, value in fixtures().items()}
        info.update(publication_authorized=False, artifact_digest=args.digest,
                    fixture_zip_sha256=PIN, trials=results, elevated_install_tested=False)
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
