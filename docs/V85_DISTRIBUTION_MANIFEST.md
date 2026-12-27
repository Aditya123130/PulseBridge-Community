# V8.5 distribution manifest

The distribution files built by hosted qualification of candidate
**13ec681183652a3cbeafb82ed822fdb45b52970d** ("Software qualification", run 50637486961).
**These are qualification artifacts, not a release.** Nothing has been published to PyPI
or attached to a GitHub release, and no provenance attestation was made.

## 1. Blocking owner decision: version identity

`pi/version.py` still says 8.4.0, so every file below is named `8.4.0` and carries
`Version: 8.4.0` in its metadata. 8.4.0 is already a published release. These files must
therefore not be distributed, and the workflow's provenance stage was deliberately not
run: an attestation would publicly bind V8.5 content to the released 8.4.0 name.

Before any staging for release, the owner chooses the version, for example `8.5.0rc1`
or `8.5.0`. Then the qualification workflow is dispatched again with `provenance: true`
on the commit that carries it. That run stages, attests and verifies the release files.

## 2. Files

Built on GitHub-hosted runners: x86_64 on `ubuntu-24.04`, aarch64 on the native
`ubuntu-24.04-arm` runner. Each job's own `dist-SHA256SUMS.txt` matches the downloaded
files.

| File | Builder | Bytes | SHA-256 |
|---|---|---|---|
| `pulsebridge_community-8.4.0-py3-none-manylinux_2_28_x86_64.whl` | x86_64 | 369,715 | `78b36635de25d0e410a6db8dd2f69df162f563b69c68a20b8062e9debf1d3397` |
| `pulsebridge_community-8.4.0-py3-none-manylinux_2_28_aarch64.whl` | aarch64 | 366,096 | `f9a4bc89e191f8b3a860db0ac09e8641cbd8a2da6cc0cfe043d01e379271607b` |
| `pulsebridge_community-8.4.0-py3-none-any.whl` | x86_64 | 198,139 | `826f954add18a6f74da7f8118501ce152cdbcde5eb468ff55e344dcb539c305d` |
| `pulsebridge_community-8.4.0-py3-none-any.whl` | aarch64 | 198,139 | `cf4b37a7e67ec8694cb46a39f4270f8cf88dea6ba35624a7c67743b1a8ca3c49` |
| `pulsebridge_community-8.4.0.tar.gz` | x86_64 | 1,016,577 | `8e8d16485e4ed0d8a3263651660d0544effcc4f479bc0a26ff92200de320ba70` |
| `pulsebridge_community-8.4.0.tar.gz` | aarch64 | 1,016,473 | `5ed5971bdafc7a8bfb7ac64b3fd2ddb1537fb491508faad61bd6044180021a0c` |

The pure wheel and the sdist were built on both runners, and the two copies differ by
hash. The two pure wheels hold the same files with identical contents. They differ in
the archive timestamps (14:37 and 14:28 UTC), so the builds are not byte-reproducible
across builders. The provenance stage stages exactly four files, and takes the pure
wheel and the sdist from x86_64 only (`software-qualification.yml`, "Stage exactly four
release files").

## 3. What was checked

| Check | x86_64 | aarch64 |
|---|---|---|
| Platform wheel holds both native libraries | `libpulsebridge_capture.so` (ABI 2, 283,584 B), `libpulsebridge_dataplane.so` (ABI 1, 141,840 B) | Capture (ABI 2, 332,928 B), data plane (ABI 1, 264,968 B) |
| Newest glibc symbol required | Capture 2.25, data plane 2.17, both within `manylinux_2_28` | Same |
| Libraries linked | Only the C library, `libm`, `libpthread` and the loader | Same |
| Installed platform wheel, Python 3.12 | Capture `auto` selects native; a 200-record capture completes | Same |
| Installed pure wheel | Python engine; native reported `not_installed`, not an error | Same |
| Pure wheel holds no shared library | 0 `.so` files | — |
| Metadata | `License-Expression: Apache-2.0`, `License-File: LICENSE`, `Requires-Python: >=3.10` | Same |
| sdist | Contains `LICENSE` and the 13 native sources and headers | — |

The inspection and installation records are in the qualification evidence
(`wheels-x86_64/`, `wheels-aarch64/`), whose 117 SHA-256 sums verify.

## 4. Node 20 annotations

At V8.4 `main` (run 50351582292), every job that ran had one Node.js 20 deprecation
annotation. V8.5 pins every action by full commit SHA to a Node 24 release (b30ee26).
Annotation counts per job:

| Commit | Runs | Jobs with any annotation |
|---|---|---|
| 4898118 (V8.4 `main`) | 50351582292 | Every job that ran: one Node 20 annotation each |
| 0cdd01f | 50599804679, 50599804720 | None |
| b9a3b6f | 50626053671, 50626053592 | None |
| 13ec681 (candidate) | 50637485125, 50637490188 (dispatch run: includes `arm64` and firmware) | None |

The per-job counts are kept as raw evidence (`m16-node20-*.txt`,
`final-13ec681/node20.txt`) and were made with `scripts/node20_annotations.sh`.

## 5. Licence

- `LICENSE` is unchanged since V8.4. The Apache-2.0 terms were not edited.
- The GitHub licence API reports `Apache-2.0` for the repository.
- The built metadata declares `License-Expression: Apache-2.0` with `LICENSE` included.
- No historical release asset was changed.
