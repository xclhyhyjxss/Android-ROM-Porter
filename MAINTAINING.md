# Maintainer handover

## What is implemented

`ui.py` owns the Tk main thread, localized report and acknowledgement dialog. Changing a path or slot invalidates the visible assessment. `porter.py` inspects the two headers and matches exact firmware and tool digests. It repeats checks on build, copies inputs to a new staging directory, verifies those copies, then starts a separate Python worker there. The UI never invokes a phone utility. `fetch_tools.py` is isolated from runtime.

The worker assumes verified local inputs and a fresh current directory. Never invoke a worker module directly on a working firmware tree. It is an internal build implementation, not a general parser for untrusted images.

1. `super_lp.py` decodes this single-device Android sparse layout, checks geometry, table hashes, overlaps and group limits, and reads back partitions. The donor dumper verifies its full OTA payload.
2. `product.py` uses target ODM identity, 520 DPI and two display profiles. It retains the donor's system and system_ext unchanged, creates a minimal mi_ext and checks new EROFS files against the modified tree. Vendor, ODM and both DLKM partitions retain target hashes.
3. `sign.py` uses the pinned avbtool interface to build test VBMeta. `build.py` checks the OEM boot/recovery public keys and the new system chain, including rollback locations. It deletes the temporary key after signing. A forced termination may leave private staging data. Restrict local access and inspect abandoned .porter-* directories before cleaning them.
4. `pack.py` rebuilds the original LP geometry once per requested slot. Output partitions are read back and checked against their sources. `build.py` compares all eight logical images to the profile and verifies ZIP member names, CRC and SHA-256. The parent delivers both outputs together only after success.

## Adding a profile

This release supports exactly one pair. Changing a name or file hash is insufficient. For a new target, review extraction, trusted sources, Android compatibility matrices, HALs, SELinux policy and service names, mount points, board properties, partition geometry, boot chain, key ownership and an independent recovery plan. Supply a new device-specific recipe, evidence and tests. Keep unfamiliar binaries blocked. Never silently accept a different tool build or a different boot descriptor. New profile data must exclude private paths and device-derived data.

## Before publishing a source release

- Review rights to the contributions, license and dependency terms for the intended jurisdictions. Do not imply a vendor partnership. Preserve this software's notices and keep third-party tools separate.
- Run `py -3 -B -X utf8 test_porter.py -v`. Exercise both languages on a desktop. Check incomplete consent, changed files, unknown firmware and a full local test build with legitimately held inputs.
- Review only tracked source. In this directory run `py -3 -B release_source.py` to create a source-only archive in the parent directory. The script never publishes or contacts GitHub. It refuses unlisted files inside the archive and refuses to replace an existing output. Inspect the resulting contents before sharing.
- Never upload a parent workspace, `tools`, `runs`, test ZIPs, screenshots with private paths, device dumps, license-restricted binaries, credentials or keys. Request minimal redacted bug reports. CI should use synthetic inputs only.

## Unresolved

The board reports policy level 202504 and the donor 202404. Investigate Binder registration of realitytap independently from availability of the vendor haptic HAL. No policy fix is included. No physical boot, data migration, cellular, display, camera, audio, root retention or recovery claim is made. The quality of backups remains the operator's responsibility.
