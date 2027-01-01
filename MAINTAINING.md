# Maintainer notes for v0.4.0-dev

## Architecture

- `fetch_tools.py` checks the six dependencies, downloads missing files and repairs mismatches. Network operations require an explicit button click or command-line flag. The Tk thread consumes queued progress and results, ignores stale folder checks and disables analysis until the tools pass. `porter.py` independently rechecks the binaries during staging and execution.
- `ui.py` owns the English and Chinese forms. A new analysis is required after changing inputs, settings or output path. `porter.py` stages pinned binaries under the selected output volume, dispatches a worker and owns the temporary directory. Build requires five explicit acknowledgements. No backup state is inferred.
- `worker/inspect_rom.py` reads the selected inputs and records both the framework and vendor SDK levels. `worker/super_lp.py` checks metadata copies and SHA-256, parses sparse or raw extents and rejects overlap, snapshots and unsupported layouts. A supported single-device layout is derived from the target. The evaluator checks selected-slot capacity before reconstruction and `worker/pack.py` checks again using actual image sizes.
- `worker/build.py` recomputes hashes over staged images and metadata, reruns the checks and compares the reviewed plan before assembly. The build uses the staged snapshot. If the original firmware changes after scanning, discard the session and rescan. Inputs are assumed to be trusted factory artifacts. External unpackers are native code and run without a sandbox. Use a non-admin account and a private output volume.
- `worker/product.py` adapts donor product identity and display configuration when present. It removes a few board-dependent properties and builds a minimal `mi_ext` only for targets with that partition. This is an experimental OEM-specific adjustment. Other target logical partitions such as vendor and ODM are retained and checked against stock hashes. No automatic HAL port, SELinux policy rewrite or root patch is implemented.
- `worker/sign.py` checks the supported AVB topology and uses a new per-build RSA key for `vbmeta` and `vbmeta_system`. It retains target rollback metadata and verification flags, checks chain keys and runs avbtool verification against staged images. Compatibility with a real bootloader and rollback fuses is unknown. The private key is removed after signing. Keep each output together.
- `worker/exports.py` packages selected images and verifies every ZIP entry by streaming SHA-256 readback. `flash_package.py` is copied only into full archives. Its no-argument invocation is strictly offline. The manifest is a local integrity check, not proof of origin. Never load untrusted packages. Keep the interactive writer separate from the desktop process. It requires an explicit serial, terminal confirmation and two matching preflights. Any unverified variable must stop the operation. It cannot verify the exact installed build, hardware revision, encryption state or backup quality.

## Verification

### Stock inputs

- `worker/firmware.py` classifies unpacked vendor structures and compares only the files the app already selected. Paths from checksum inventories are lookup keys and are never opened. Avoid claiming support for proprietary files based on directory names alone.
- `worker/ota.py` reads the bounded subset of the update manifest used here. The primary payload must be a full update. Only the dedicated companion reader accepts the observed minor 9 partial packages with a single contiguous REPLACE per partition. No source operations, extra partitions or alternative updates are allowed there.
- `worker/ota_options.py` lists local candidates without opening ZIPs. `worker/supplements.py` checks selected siblings against the outer inventory and metadata, validates payload properties and extracts only the expected data and vbmeta pair. An inventory digest, including legacy SHA-1 entries, only checks consistency. The original trust anchor and installed variant remain unknown. The worker checks the embedded parent signature, matches the child key and verifies the child tree with the pinned avbtool. Keep companion vbmeta out of the writer and the full archive policy.
- A raw LP prefix must include at least `12288 + 2 * metadata_size * slots` bytes, end no later than the first logical sector, align to 4096 bytes and fit the 128 MiB limit. A separate factory super can also supply metadata without staging its contents. The report records a digest of the parsed layout before the OTA contents are mapped. Do not derive device geometry from group ceilings.
- `target_only=True` skips B, returns an inspection report with no plan and closes its working directory. Blocked scans and inspections have no build snapshot. All buildable combinations still require a sealed request, a staged snapshot and fresh validation.

### Running tests

Run on an interactive Windows x64 desktop with Python 3.10 or 3.11, Tk and Git for Windows in its default location. Startup, both suites and source packaging use the bundled OpenSSL for offline verification. The second suite also requires the six pinned dependencies in the adjacent `tools` folder.

Keep `startup.sig` with its matching `ui.py`, `porter.py`, `integrity.py`, `fetch_tools.py`, `tools.json` and both README files. The ECDSA P-256 signature covers the SHA-256 digests of the UI, orchestrator, verifier and shared notice immediately below each README heading. The signed verifier also pins the downloader and manifest in `TOOL_SOURCES`. After reviewing changes to either file, update its digest using UTF-8 text with LF line endings and no BOM. Changes to signed components require a fresh signature from the maintainer. Other documentation edits do not require signing. Only public verification material belongs in the repository.

```powershell
py -3 -B -X utf8 test_porter.py
py -3 -B -X utf8 test_fixture.py
```

The first command exercises property parsing, ABI and API gating, VINTF names, service labels, capacity, path and selection checks, acknowledgements, session invalidation, the desktop form, installer preflight with simulated responses, altered files and source reproducibility. The second builds artificial x86_64 API 35 EROFS images, a signed AVB set and a sparse A/B super. It builds all six slot and mode variants, verifies extracted full archives offline, checks custom image provenance, inspects a raw super and rejects an API 34 donor. Artificial images contain no functional Android system. The fixture calls the internal offline compiler without making user acknowledgements. Never run these tests with Python optimization enabled because the fixture uses assertions.

The OTA fixture also checks a raw prefix, external raw and sparse references, a missing layout, a single-target scan and an invalid donor. The artificial OEM chain tests an exact stock partition readback and rejects missing choices, different group ceilings, altered trees and full archives.

Before extending support, test at least one permitted stock input for each layout and filesystem. Compare `analysis.json` with independent stock metadata and check every retained partition hash. HAL matching here compares names only. It does not resolve version ranges, instances, SKU overrides, kernel configuration or SELinux rules. Record device testing separately. Do not infer runtime support from archive verification.

## Source release

1. Keep private tools, QA reports, devices, keys and firmware outside the source tree. Review `THIRD_PARTY.md` and any changes to `tools.json`. Re-run both suites and inspect the release allowlist.
2. Run `py -3 -B release_source.py`. The script writes `Android-ROM-Porter-v0.4.0-dev-source.zip` one level above this directory and refuses to overwrite an existing release. It includes only allowlisted UTF-8 files, uses fixed ZIP metadata, checks the ZIP and prints its SHA-256.
3. Extract the ZIP into a clean workspace. Run the first suite again and compare the rebuilt ZIP hash on the same Python and zlib versions. Keep the checksum with the release. Review source license notices and publish no device files, test packages or credentials.

For local development use a writable NTFS path. Normal completion, blocked scans, configuration changes and normal shutdown remove staging. A crash can leave temporary data and a key. Verify that all workers have stopped, identify the specific abandoned `.porter-*` directory and remove only that directory. Never run a blanket cleanup on the output volume.
