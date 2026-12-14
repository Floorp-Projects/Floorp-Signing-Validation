# Floorp Signing Validation

This repository hosts public CI experiments for Floorp browser builds and
update signing. It uses disposable signing fixtures and standard GitHub-hosted
runners. Validation artifacts are test data and are unsuitable for installation
or distribution as releases.

## Contributing

Treat workflow logs and uploaded artifacts as public. Keep signing keys,
production credentials, private builds and SDK archives out of this repository
and its Actions outputs. Use the SDK installed on the runner.

## License

The source code is licensed under the [Mozilla Public License 2.0](LICENSE)
(SPDX identifier `MPL-2.0`). Third-party dependencies retain their own licenses.

## Native snapshot validation

Each workflow requires the exact named branch to be created in this public repository.
Windows and Linux jobs share a queue. The macOS workflow builds Intel and ARM serially
using the preinstalled Xcode 27.2 SDK, combines both images from the same run and attempt,
then uses two native runners to observe one verified universal image. The optimization
override is local to this unsigned macOS exercise. No action is authorized to publish a release.

The current producer uses the unmodified public [fixture matrix](https://github.com/Floorp-Projects/Floorp-Signing-Validation/actions/runs/49310977132)
artifact 16763199179 in `.github/scripts/test-mar-matrix-49310977132.zip.b64`.
The ZIP includes three ephemeral public DER certificates, twelve signed one-file test MARs
and their receipt. The private keys were discarded on the runner. The older 49085692593
archive is retained solely for replay of historical verification. Generate new fixtures
before expiry, verify all signatures independently, then update the ZIP and certificate
digests in both build and verification jobs. Never use these test artifacts for distribution.

Each native updater works in a temporary install directory. A matching offer must replace
the marker. Both other products, a matching channel with each wrong key and an altered
signature must return error 19. With a valid signature under the product's own key, each
foreign channel must return error 22 and a downgrade must return 23. Every rejected update
must leave the marker unchanged. Signing for release, elevation, notarization, and a
complete product upgrade have separate acceptance criteria.

Run `python -B -m unittest discover -s tests -v` with Python 3.12, OpenSSL 3 and PyYAML.
Use actionlint with the hosted `xcode-27` label configured. Keep the original ZIPs, SHA-256
digests and all observation receipts together with the workflow head, run and attempt.
Native validation artifacts expire after one day.
