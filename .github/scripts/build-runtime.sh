#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
set -euo pipefail
shopt -s nullglob

fail() {
  printf '::error::%s\n' "$*" >&2
  exit 1
}

if (( $# < 4 || $# > 5 )); then
  fail 'Usage: build-runtime.sh CHECKOUT x86_64|aarch64 BUILD_ID OUTPUT [configure|package]'
fi
checkout=$1
arch=$2
build_id=$3
output=$4
phase=${5:-package}
[[ "$arch" == x86_64 || "$arch" == aarch64 ]] || fail 'Expected target x86_64 or aarch64'
[[ "$build_id" =~ ^[0-9]{14}$ ]] || fail 'BuildID must be 14 decimal digits'
[[ "$phase" == configure || "$phase" == package ]] || fail 'Phase must be configure or package'

readonly validation_repo=Floorp-Projects/Floorp-Signing-Validation
readonly runtime_commit=0fe6124b76b0274bcae55583ef966c9e3c4ecc91
readonly runtime_tree=1bf53c7f0f45e1880a522da470d15f05769d2650
readonly xcode_build=27B52
readonly sdk_version=27.2
[[ "${GITHUB_ACTIONS:-}" == true && "${GITHUB_REPOSITORY:-}" == "$validation_repo" ]] ||
  fail "Run this build in $validation_repo only"
python3 - "${GITHUB_EVENT_PATH:?Missing GitHub event payload}" "$validation_repo" <<'PY'
import json
import sys
from pathlib import Path

with Path(sys.argv[1]).open(encoding="utf-8") as stream:
    repository = json.load(stream).get("repository", {})
if (
    repository.get("full_name") != sys.argv[2]
    or repository.get("id") != 1490041982
    or repository.get("visibility") != "public"
    or repository.get("private") is not False
):
    sys.exit("::error::Workflow payload does not identify the expected public repository")
PY
[[ "${RUNNER_ENVIRONMENT:-}" == github-hosted && "$(uname -s)" == Darwin && "$(uname -m)" == arm64 ]] ||
  fail 'Expected a GitHub-hosted Apple Silicon macOS runner'

adapter=$(cd -P -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
cd -P -- "$checkout" || fail "Runtime checkout is inaccessible: $checkout"
export GIT_NO_REPLACE_OBJECTS=1
[[ "$(git rev-parse --show-toplevel)" == "$PWD" ]] || fail 'Use the Runtime checkout root'
[[ "$(git rev-parse HEAD)" == "$runtime_commit" &&
   "$(git rev-parse 'HEAD^{tree}')" == "$runtime_tree" ]] || fail 'Runtime commit or tree differs from the reviewed Daylight candidate'
[[ -z "$(git status --porcelain=v1)" ]] || fail 'Use a fresh, clean Runtime checkout'
case "$(git remote get-url origin)" in
  https://github.com/Floorp-Projects/Floorp-Runtime|https://github.com/Floorp-Projects/Floorp-Runtime.git) ;;
  *) fail 'Runtime origin differs from Floorp-Projects/Floorp-Runtime' ;;
esac
temp_root=$(cd -P -- "${RUNNER_TEMP:?Missing runner temporary directory}" && pwd)
[[ "$output" == /* ]] || fail 'Output directory must be an absolute path'
output_parent=$(cd -P -- "$(dirname -- "$output")" && pwd) ||
  fail 'Output parent directory does not exist'
output="$output_parent/$(basename -- "$output")"
[[ "$output" == "$temp_root/"* ]] || fail 'Output must be inside the runner temporary directory'
mkdir -- "$output" || fail 'Output directory must be a new directory'
mkdir -- "$output/logs"
scratch=$(mktemp -d "$temp_root/floorp-runtime-$arch.XXXXXXXX")

run() {
  local name=$1
  shift
  local status
  printf 'Running %s\n' "$name"
  if "$@" 2>&1 | tee "$output/logs/$name.log"; then
    return 0
  else
    status=$?
    fail "$name failed with status $status (logs/$name.log)"
  fi
}

available_kib=$(df -Pk "$PWD" | awk 'END {print $4}')
[[ "$available_kib" =~ ^[0-9]+$ ]] || fail 'Could not read checkout disk availability'
(( available_kib >= 30 * 1024 * 1024 )) ||
  fail "After checkout, expected 30 GiB free for one build, got $available_kib KiB"
printf 'After checkout: %s KiB free\n' "$available_kib"

export DEVELOPER_DIR=/Applications/Xcode_27.2.app/Contents/Developer
unset SDKROOT MACOS_SDK_DIR MOZ_SDK_DIR
xcode=$(xcodebuild -version) || fail 'Could not read installed Xcode version'
[[ "$xcode" == "$(printf 'Xcode 27.2\nBuild version %s' "$xcode_build")" ]] ||
  fail "Expected Xcode 27.2 ($xcode_build), got $xcode"
actual_sdk=$(xcrun --sdk macosx --show-sdk-version) || fail 'Could not read installed SDK version'
[[ "$actual_sdk" == "$sdk_version" ]] || fail "Expected macOS SDK $sdk_version, got $actual_sdk"
sdk=$(xcrun --sdk macosx --show-sdk-path) || fail 'Could not find installed SDK path'
sdk=$(cd -P -- "$sdk" && pwd) || fail 'SDK path is not a readable directory'
[[ "$sdk" == "$DEVELOPER_DIR/Platforms/MacOSX.platform/Developer/SDKs/"* ]] ||
  fail 'The SDK must be inside the installed Xcode package'
export FLOORP_LOCAL_MACOS_SDK="$sdk"
# The initial mach bootstrap ignores mozconfig, including --with-macos-sdk.
export MACOS_SDK_DIR="$sdk"
printf 'Runtime %s (%s), %s %s, BuildID %s\n' "$runtime_commit" "$runtime_tree" "$arch" "$phase" "$build_id"
printf '%s\nmacOS SDK %s: %s\n' "$xcode" "$actual_sdk" "$sdk"

unset GITHUB_TOKEN GH_TOKEN SCCACHE_PATH
unset FLOORP_FIREFOX_PR_TESTS RUNTIME_NATIVE_DEBUG_VALIDATION RUNTIME_NATIVE_DEBUG_ARTIFACTS
export FLOORP_RUNTIME_STAGING_MAR_CERT="$scratch/test-public.der"
export FLOORP_RUNTIME_STAGING_MAR_CERT_SHA256=d6944001824b0b50d55b50c134bd433f90eb0a69731f026e9cb61ba45641cb00
observed=$(python3 "$adapter/staging_mar.py" certificate --channel daylight --output "$FLOORP_RUNTIME_STAGING_MAR_CERT")
[[ "$observed" == "$FLOORP_RUNTIME_STAGING_MAR_CERT_SHA256" ]] || fail 'Test MAR certificate differs from the reviewed input'
export GITHUB_WORKSPACE="$PWD" MOZ_BUILD_DATE="$build_id"
export FLOORP_RUNTIME_VALIDATION_FLAVOR=daylight
export CARGO_HOME="$scratch/cargo" RUSTUP_HOME="$scratch/rustup"
export MOZBUILD_STATE_PATH="$scratch/mozbuild" MOZCONFIG="$PWD/mozconfig"
export MOZ_OBJDIR="$PWD/obj-$arch-apple-darwin"

for patch in .github/patches/upstream/*.patch; do
  run "patch-$(basename "$patch")" git apply --verbose --ignore-space-change --ignore-whitespace "$patch"
done
git show "$runtime_commit:.github/workflows/scripts/setup-floorp.sh" > "$scratch/setup-original.sh"
run prepare-setup python3 "$adapter/prepare-setup.py" "$scratch/setup-original.sh" "$scratch/setup-macos.sh"
run rust bash .github/workflows/scripts/setup-rust.sh mac "$arch" ''
run setup bash "$scratch/setup-macos.sh" mac "$arch" false false '' '' "$build_id"
# This unsigned identity rehearsal does not measure release performance.
# Keep the full native build within the hosted job limit on both targets.
printf '%s\n' 'ac_add_options --disable-optimize' >> "$MOZCONFIG"
run configure ./mach configure
run configure-report ./mach environment --format=json --verbose --output "$scratch/effective-config.json"

objdir="$MOZ_OBJDIR"
python3 - "$scratch/effective-config.json" "$output/effective-config-$arch.json" "$arch" "$sdk" "$objdir" <<'PY'
import json
import sys
from pathlib import Path

source, output, arch, sdk, objdir = sys.argv[1:]
config = json.loads(Path(source).read_text(encoding="utf-8"))
substs = config["substs"]
expected = {
    "TARGET_CPU": arch, "OS_TARGET": "Darwin", "MOZ_UPDATE_CHANNEL": "daylight",
    "ACCEPTED_MAR_CHANNEL_IDS": "test-floorp-daylight",
    "MAR_CHANNEL_ID": "test-floorp-daylight",
    "FLOORP_RUNTIME_STAGING_MAR": "test-floorp-daylight",
}
for key, value in expected.items():
    if substs.get(key) != value:
        sys.exit(f"::error::Effective {key} is {substs.get(key)!r}, expected {value!r}")
if Path(substs["MACOS_SDK_DIR"]).resolve() != Path(sdk):
    sys.exit("::error::Effective configure SDK differs from the installed SDK pin")
if Path(config["topobjdir"]).resolve() != Path(objdir):
    sys.exit("::error::Effective configure object directory differs from the requested arch")
for name in ("MOZ_OPTIMIZE", "MOZ_ARTIFACT_BUILDS", "MOZ_DEBUG", "MOZ_PROFILE_GENERATE", "MOZ_PROFILE_USE"):
    if substs.get(name) not in (None, False, 0, "", "0"):
        sys.exit(f"::error::Unexpected effective build option {name}={substs[name]!r}")
fields = (*expected, "MACOS_SDK_DIR", "CC", "CXX", "RUSTC", "CARGO")
record = {name: substs.get(name) for name in fields}
record["configure_args"] = config["mozconfig"]["configure_args"]
Path(output).write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
PY

if [[ "$phase" == package ]]; then
  # Standard xcode-27 has limited memory. Keep the native compile conservative.
  run build env MOZ_NOSPAM=1 ./mach build --jobs=2
  run package env MOZ_NOSPAM=1 ./mach package
  dist="$objdir/dist"
  dmgs=("$dist"/floorp*.mac.dmg)
  ini=("$dist"/bin/application.ini)
  if [[ ! -s "${ini[0]}" ]]; then
    ini=("$dist"/*/*.app/Contents/Resources/application.ini)
  fi
  (( ${#dmgs[@]} == 1 && ${#ini[@]} == 1 )) ||
    fail "Expected one DMG and application.ini in $dist"
  [[ -s "${dmgs[0]}" && -s "${ini[0]}" ]] ||
    fail 'Mac package contains an empty DMG or application.ini'
  cp -- "${dmgs[0]}" "$output/floorp-mac-$arch.dmg"
  cp -- "${ini[0]}" "$output/floorp-mac-$arch-application.ini"
fi

run runtime-source python3 .github/workflows/scripts/record_runtime_source.py \
  --output "$output/runtime-source-$arch.json"
python3 - "$output" "$arch" "$build_id" "$phase" "$runtime_commit" "$runtime_tree" \
  "$sdk_version" "$xcode_build" "$available_kib" <<'PY'
import configparser
import hashlib
import json
import sys
from pathlib import Path

output, arch, build_id, phase, commit, tree, sdk, xcode, disk = sys.argv[1:]
root = Path(output)
receipt = dict(
    schema_version=1, arch=arch, runtime_commit=commit, runtime_tree=tree,
    build_id=build_id, phase=phase, sdk_version=sdk, xcode_build=xcode,
    host_platform="Darwin", host_arch="arm64",
    free_kib_after_checkout=int(disk),
)
if phase == "package":
    prefix = f"floorp-mac-{arch}"
    ini = configparser.ConfigParser(interpolation=None)
    ini.read(root / f"{prefix}-application.ini", encoding="utf-8")
    app = ini["App"]
    expected = {
        "BuildID": build_id, "CodeName": "Floorp Daylight",
        "RemotingName": "floorp-daylight", "Profile": "Floorp-Daylight",
    }
    for key, value in expected.items():
        if app.get(key) != value:
            sys.exit(f"::error::Packaged {key} is {app.get(key)!r}, expected {value!r}")
    with (root / f"{prefix}.dmg").open("rb") as dmg:
        receipt["dmg_sha256"] = hashlib.file_digest(dmg, "sha256").hexdigest()
with (root / f"build-receipt-{arch}.json").open("x", encoding="utf-8") as stream:
    json.dump(receipt, stream, indent=2)
    stream.write("\n")
PY
