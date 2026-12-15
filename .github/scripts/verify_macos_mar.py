# SPDX-License-Identifier: MPL-2.0
"""Check the updater from the exact universal DMG on disposable macOS runners."""

import argparse
import hashlib
import json
import os
import platform
import re
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from staging_mar import PIN, apply_fixture, native_trials, publish_test_certificate

RUNTIME_SHA = "89636e493a61cfabe77203fbedafba3f2c6c5cb0"
RUNTIME_TREE = "10f49f5a1182f24827c30f49a8aecf304f9bf543"
UPSTREAM_SHA = "d16cf53fe0e6733c8d21820ab3c2c8eb59acf8df"
PRODUCT = "daylight"
BUNDLE = "app.floorp.FloorpDaylight"


def validate_observation(data, arch, artifact_id, digest, build_id):
    expected = {
        "platform": "Darwin",
        "arch": arch,
        "artifact_id": artifact_id,
        "artifact_digest": digest,
        "observed_build_id": build_id,
        "observed_update_channel": PRODUCT,
        "bundle_id": BUNDLE,
        "helper_ids": {
            role: f"{BUNDLE}.{role}" for role in ("updater", "dmgInstallHelper")
        },
    }
    if (
        data != expected
        or type(data["artifact_id"]) is not int
        or artifact_id <= 0
        or not re.fullmatch("sha256:[a-f0-9]{64}", digest)
        or not re.fullmatch("[0-9]{14}", build_id)
    ):
        raise ValueError("macOS native observation differs from the verified package")


def validate_assembly(assembly, build_id, dmg_sha):
    if (
        assembly["schema_version"] != 1
        or assembly["publication_authorized"] is not False
        or assembly["build_id"] != build_id
        or assembly["universal_dmg_sha256"] != dmg_sha
        or assembly["runtime_commit"] != RUNTIME_SHA
        or assembly["runtime_tree"] != RUNTIME_TREE
        or assembly["upstream"]["tracking_ref"] != "refs/heads/beta"
        or assembly["upstream"]["commit"] != UPSTREAM_SHA
        or set(assembly["inputs"]) != {"x86_64", "aarch64"}
    ):
        raise ValueError("wrong Daylight assembly receipt")
    ids, digests = set(), set()
    for row in assembly["inputs"].values():
        if (
            type(row["artifact_id"]) is not int
            or row["artifact_id"] <= 0
            or not re.fullmatch("sha256:[0-9a-f]{64}", row["artifact_digest"])
        ):
            raise ValueError("invalid producer receipt")
        ids.add(row["artifact_id"])
        digests.add(row["artifact_digest"])
    if len(ids) != 2 or len(digests) != 2:
        raise ValueError("the two producer receipts must be distinct")


def copy_product(image, root):
    mount = root / "mount"
    mount.mkdir()
    subprocess.run(
        [
            "/usr/bin/hdiutil",
            "attach",
            "-readonly",
            "-nobrowse",
            "-mountpoint",
            mount,
            image,
        ],
        check=True,
        timeout=90,
    )
    try:
        apps = list(mount.glob("*.app"))
        if len(apps) != 1 or not apps[0].is_dir() or apps[0].is_symlink():
            raise ValueError("expected one regular app in the disk image")
        app = root / apps[0].name
        subprocess.run(["/usr/bin/ditto", apps[0], app], check=True, timeout=180)
        subprocess.run(["/usr/bin/diff", "-qr", apps[0], app], check=True, timeout=180)
    finally:
        subprocess.run(["/usr/bin/hdiutil", "detach", mount], check=True, timeout=90)
    return app


def verify(args):
    if (
        sys.platform != "darwin"
        or os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted"
        or platform.machine() != ("arm64" if args.arch == "aarch64" else "x86_64")
    ):
        raise ValueError("requires a matching hosted macOS runner")
    native = json.loads(args.native.read_bytes())
    validate_observation(
        native, args.arch, args.artifact_id, args.artifact_digest, args.build_id
    )
    with args.dmg.open("rb") as stream:
        sha = hashlib.file_digest(stream, "sha256").hexdigest()
    assembly = json.loads(args.assembly.read_bytes())
    validate_assembly(assembly, args.build_id, sha)
    sys.path.insert(
        0, str(Path("runtime/.github/workflows/scripts").resolve(strict=True))
    )
    from runtime_macos_identity import verify_macos_bundle
    from runtime_mar_policy import verify_staging_mar_artifact

    for key in ("GH_TOKEN", "GITHUB_TOKEN", "XUL_APP_FILE"):
        os.environ.pop(key, None)
    with TemporaryDirectory(prefix="test-daylight-mar-") as directory:
        root = Path(directory).resolve(strict=True)
        app = copy_product(args.dmg.resolve(strict=True), root)
        _, ids, _ = verify_macos_bundle(app, PRODUCT)
        base = app / "Contents/MacOS/updater.app/Contents"
        updater = base / "MacOS" / ids["updater"]
        settings = base / "Frameworks/UpdateSettings.framework/UpdateSettings"
        for file in (updater, settings):
            if (
                not file.is_file()
                or file.is_symlink()
                or not file.resolve(strict=True).is_relative_to(app)
                or set(
                    subprocess.check_output(
                        ["/usr/bin/lipo", "-archs", file], text=True
                    ).split()
                )
                != {"x86_64", "arm64"}
            ):
                raise ValueError(
                    "expected a universal binary inside the verified bundle"
                )
        cert = root / "test-public.der"
        digest = publish_test_certificate(PRODUCT, cert)
        info = verify_staging_mar_artifact(
            updater, settings, "mac", PRODUCT, cert, digest
        )
        results = {
            key: apply_fixture(root, updater, None, PRODUCT, key, value)
            for key, value in native_trials(PRODUCT).items()
        }
        info.update(
            native=native,
            dmg_sha256=sha,
            fixture_zip_sha256=PIN,
            trials=results,
            elevated_install_tested=False,
            publication_authorized=False,
        )
        with args.output.open("x", encoding="utf-8") as stream:
            json.dump(info, stream, indent=2)
            stream.write("\n")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--arch", choices=["x86_64", "aarch64"], required=True)
    cli.add_argument("--artifact-id", type=int, required=True)
    cli.add_argument("--artifact-digest", required=True)
    cli.add_argument("--build-id", required=True)
    for name in ("dmg", "assembly", "native", "output"):
        cli.add_argument("--" + name, type=Path, required=True)
    verify(cli.parse_args())
