#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
set -euo pipefail
umask 077
unset GH_TOKEN GITHUB_TOKEN

# The caller downloads the exact producer ZIPs by artifact ID and verifies their
# outer SHA-256 digests before extracting. The receipt binds those identities.
exec python3 - "$@" <<'PY'
import configparser
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

RUNTIME_COMMIT = "0fe6124b76b0274bcae55583ef966c9e3c4ecc91"
RUNTIME_TREE = "1bf53c7f0f45e1880a522da470d15f05769d2650"
SDK_VERSION = "27.2"
XCODE_BUILD = "27B52"
DMG_NAME = "floorp-macOS-universal-moz-artifact.dmg"
PACKAGING_NAME = "runtime-packaging-provenance.json"


def run(*command, cwd=None, env=None):
    subprocess.run(command, cwd=cwd, env=env, check=True)


def output(*command, cwd=None):
    return subprocess.check_output(command, cwd=cwd, text=True).strip()


def digest(path):
    with path.open("rb") as stream:
        result = hashlib.sha256()
        while block := stream.read(1024**2):
            result.update(block)
        return result.hexdigest()


def check_field(receipt, field, expected, arch):
    if receipt.get(field) != expected:
        raise ValueError(f"{arch} producer {field} differs from the expected value")


def validate_product(ini, build_id, arch):
    config = configparser.ConfigParser(interpolation=None)
    config.read_string(ini)
    expected = {
        "BuildID": build_id,
        "Name": "Floorp",
        "Vendor": "Ablaze",
        "Profile": "Floorp-Daylight",
        "RemotingName": "floorp-daylight",
    }
    for key, value in expected.items():
        if config.get("App", key, fallback=None) != value:
            raise ValueError(f"{arch} application.ini {key} differs from the Daylight identity")


def input_receipt(directory, arch, artifact_key, build_id, pin):
    id_key, digest_key = f"{artifact_key}_ARTIFACT_ID", f"{artifact_key}_ARTIFACT_DIGEST"
    artifact_id = os.environ.get(id_key, "")
    artifact_digest = os.environ.get(digest_key, "").removeprefix("sha256:")
    if not re.fullmatch(r"[1-9][0-9]*", artifact_id):
        raise ValueError(f"{id_key} must be a positive Actions artifact ID")
    if not re.fullmatch(r"[0-9a-f]{64}", artifact_digest):
        raise ValueError(f"{digest_key} must be the verified Actions ZIP SHA-256")

    receipt_path = directory / f"build-receipt-{arch}.json"
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    for key, value in {
        "schema_version": 1,
        "phase": "package",
        "arch": arch,
        "runtime_commit": RUNTIME_COMMIT,
        "runtime_tree": RUNTIME_TREE,
        "build_id": build_id,
        "sdk_version": SDK_VERSION,
        "xcode_build": XCODE_BUILD,
    }.items():
        check_field(receipt, key, value, arch)

    dmg = directory / f"floorp-mac-{arch}.dmg"
    if dmg.is_symlink() or not dmg.is_file() or not dmg.stat().st_size:
        raise ValueError(f"{arch} producer DMG is missing or empty")
    dmg_sha256 = digest(dmg)
    check_field(receipt, "dmg_sha256", dmg_sha256, arch)

    source = directory / f"runtime-source-{arch}.json"
    source_receipt = json.loads(source.read_text(encoding="utf-8"))
    for key, value in {
        "schema_version": 1,
        "runtime_commit": RUNTIME_COMMIT,
        "upstream": pin["upstream"],
        "floorp_patch": pin["floorp_patch"],
    }.items():
        check_field(source_receipt, key, value, arch)

    ini = directory / f"floorp-mac-{arch}-application.ini"
    ini_bytes = ini.read_bytes()
    validate_product(ini_bytes.decode("utf-8-sig"), build_id, arch)
    return dmg, ini_bytes, {
        "artifact_id": int(artifact_id),
        "artifact_digest": "sha256:" + artifact_digest,
        "dmg_sha256": dmg_sha256,
        "build_receipt_sha256": digest(receipt_path),
        "runtime_source_sha256": digest(source),
        "application_ini_sha256": hashlib.sha256(ini_bytes).hexdigest(),
    }


def copy_app(dmg, ini, stage, mount):
    stage.mkdir()
    mount.mkdir()
    run("hdiutil", "attach", "-readonly", "-nobrowse", "-mountpoint", mount, dmg)
    try:
        apps = list(mount.glob("*.app"))
        if len(apps) != 1 or apps[0].is_symlink() or not apps[0].is_dir():
            raise ValueError(f"{dmg.name} must contain exactly one root application bundle")
        actual_ini = apps[0] / "Contents/Resources/application.ini"
        if actual_ini.read_bytes() != ini:
            raise ValueError(f"{dmg.name} application.ini differs from its producer receipt")
        app = stage / apps[0].name
        run("ditto", apps[0], app)
        return app
    finally:
        run("hdiutil", "detach", mount)


def require_arches(app, lipo, arches):
    executable = app / "Contents/MacOS/floorp"
    if executable.is_symlink() or set(output(lipo, "-archs", executable).split()) != arches:
        raise ValueError(f"{app.name} executable must contain {', '.join(sorted(arches))}")


def main(args):
    if len(args) != 5:
        raise ValueError("usage: assemble-runtime.sh CHECKOUT BUILD_ID X86_DIR ARM_DIR OUTPUT_DIR")
    source, x86_dir, arm_dir, destination = map(Path, (args[0], *args[2:]))
    build_id = args[1]
    if not re.fullmatch(r"[0-9]{14}", build_id):
        raise ValueError("BuildID must be exactly 14 decimal digits")
    if not all(path.is_absolute() for path in (x86_dir, arm_dir, destination)):
        raise ValueError("producer directories and output directory must be absolute")
    if destination.is_symlink() or (
        destination.exists() and (not destination.is_dir() or any(destination.iterdir()))
    ):
        raise ValueError("output directory must be absent or empty")
    if output("uname", "-s") != "Darwin":
        raise ValueError("assembly requires macOS with an installed Xcode SDK")
    if (
        output("git", "rev-parse", "HEAD", cwd=source) != RUNTIME_COMMIT
        or output("git", "rev-parse", "HEAD^{tree}", cwd=source) != RUNTIME_TREE
    ):
        raise ValueError("checkout must match exact the reviewed Daylight candidate commit and tree")
    run("git", "diff", "--quiet", "HEAD", "--", cwd=source)

    version = output("xcrun", "--sdk", "macosx", "--show-sdk-version")
    if version != SDK_VERSION or f"Build version {XCODE_BUILD}" not in output(
        "xcodebuild", "-version"
    ).splitlines():
        raise ValueError(f"assembly requires installed SDK {SDK_VERSION}, Xcode {XCODE_BUILD}")
    sdk = Path(output("xcrun", "--sdk", "macosx", "--show-sdk-path"))
    lipo = output("xcrun", "--find", "lipo")
    if not sdk.is_absolute() or not sdk.is_dir() or not Path(lipo).is_absolute():
        raise ValueError("installed Xcode SDK or lipo path is invalid")

    pin = json.loads((source / ".github/runtime-upstream.json").read_text(encoding="utf-8"))
    x86_dmg, x86_ini, x86_receipt = input_receipt(x86_dir, "x86_64", "X86", build_id, pin)
    arm_dmg, arm_ini, arm_receipt = input_receipt(arm_dir, "aarch64", "ARM", build_id, pin)
    if x86_receipt["artifact_id"] == arm_receipt["artifact_id"]:
        raise ValueError("Intel and ARM producer artifact IDs must differ")

    env = {
        **os.environ,
        "LIPO": lipo,
        "MOZ_BUILD_DATE": build_id,
        "SDKROOT": str(sdk),
        "MACOS_SDK_DIR": str(sdk),
        "MOZ_SDK_DIR": str(sdk),
    }
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".floorp-mac-universal-", dir=destination.parent) as tmp:
        work = Path(tmp)
        stage = work / "universal"
        staged_output = work / "outputs"
        staged_output.mkdir()
        x86_app = copy_app(x86_dmg, x86_ini, stage, work / "mount-intel")
        arm_app = copy_app(arm_dmg, arm_ini, work / "arm", work / "mount-arm")
        if x86_app.name != arm_app.name:
            raise ValueError("Intel and ARM application bundle names differ")
        require_arches(x86_app, lipo, {"x86_64"})
        require_arches(arm_app, lipo, {"arm64"})

        run(
            "./mach", "python", "toolkit/mozapps/installer/unify.py", x86_app, arm_app,
            cwd=source, env=env,
        )
        require_arches(x86_app, lipo, {"arm64", "x86_64"})
        shutil.rmtree(arm_app.parent)
        provenance = staged_output / PACKAGING_NAME
        run(
            "./mach", "python", ".github/workflows/scripts/repack_mac_debug_runtime.py",
            "--app", x86_app, "--expected-build-id", build_id,
            "--compiled-source-commit", RUNTIME_COMMIT, "--evidence", provenance,
            cwd=source, env=env,
        )
        packaging = json.loads(provenance.read_text(encoding="utf-8"))
        if packaging.get("compiled_source_commit") != RUNTIME_COMMIT or packaging.get(
            "build_id"
        ) != build_id:
            raise ValueError("packaging provenance differs from the exact source or BuildID")
        final_dmg = staged_output / DMG_NAME
        run(
            "./mach", "python", "-m", "mozbuild.action.make_dmg", stage, final_dmg,
            cwd=source, env=env,
        )
        if not final_dmg.is_file() or not final_dmg.stat().st_size:
            raise ValueError("universal DMG is missing or empty")
        assembly = {
            "schema_version": 1,
            "runtime_commit": RUNTIME_COMMIT,
            "runtime_tree": RUNTIME_TREE,
            "upstream": pin["upstream"],
            "build_id": build_id,
            "sdk_version": SDK_VERSION,
            "xcode_build": XCODE_BUILD,
            "inputs": {"x86_64": x86_receipt, "aarch64": arm_receipt},
            "universal_dmg_sha256": digest(final_dmg),
            "packaging_provenance_sha256": digest(provenance),
            "publication_authorized": False,
        }
        (staged_output / "runtime-assembly-provenance.json").write_text(
            json.dumps(assembly, indent=2) + "\n", encoding="utf-8"
        )
        staged_output.rename(destination)


try:
    main(sys.argv[1:])
except (ValueError, KeyError, OSError, configparser.Error, subprocess.SubprocessError) as error:
    sys.exit(f"macOS Runtime assembly failed: {error}")
PY
