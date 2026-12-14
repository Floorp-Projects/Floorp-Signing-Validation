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

The Windows and Linux workflows consume pinned Runtime commits from the official repository.
A new, named validation branch starts one test build. The shared concurrency group serializes
the builds. All Actions permissions are read-only. The ZIPs expire after one day. Treat them
as unsigned test inputs. Never install them over an existing browser or use them in an offer.

The fixture in `.github/scripts/test-mar-49085692593.zip.b64` is the unmodified public
[signing run](https://github.com/Floorp-Projects/Floorp-Signing-Validation/actions/runs/49085692593)
artifact 16664052987 encoded as Base64. It contains three public DER certificates, three
one-file signed test MARs and the non-publication receipt. No private keys are included.
The producer binds a snapshot name and the corresponding single test certificate and MAR
channel to a fresh build. The verifier checks the archive and source before native execution.
It uses a temporary install directory with a marker file, requires the matching test update
to succeed, and requires both foreign signatures to fail without changing the marker.
This exercise does not certify elevation, platform signing or a production update.

Run `python -B -m unittest discover -s tests -v` with Python 3.12 and PyYAML for contract tests.
Use actionlint on each workflow. Keep each native result and MAR report with its producer ZIP
digest and its run and attempt numbers.
