# Android ROM Porter

**0.1.0 · Windows x64 · Offline research build · [简体中文](README.zh-CN.md)**

Compare a target factory image set with a donor Android OTA payload. Produce local, slot-specific research archives for one pinned device pair. No flashing, device access, network calls at runtime or firmware distribution.

> **Do not flash these outputs.** Boot on physical hardware has not been demonstrated. An unresolved RealityTap service dependency may prevent startup. The stock boot chain and the new test key do not establish OEM trust. Back up full device storage, the baseband, device-specific NV and calibration partitions, and personal files to independent storage. Verify a recovery plan. Switching slots cannot restore the shared super partition.

## Supported inputs

| Role | Device and build | Select this folder |
| --- | --- | --- |
| Target phone A | Xiaomi 17 China standard model, pudding, OS3.0.318.0.WPCCNXM | Extracted factory `images` with sparse `super.img` and nine boot-chain inputs |
| Donor phone B | Meizu 22, Flyme 12.7.0.0A | Folder containing full `payload.bin`, CrAU v2 |

Phone A/B identify roles. Slot A/B identify two alternative layouts on the target. This version accepts extracted folders. Unpack any outer archive first. A valid file header alone cannot enable building. Other pairs and changed binaries fail closed. The public profile contains file hashes, layout data and sizes only.

## Quick start

1. Install 64-bit Python 3.10 or 3.11 with Tcl/Tk and the Windows Python launcher. Install Git for Windows in its default location for OpenSSL. Use a short, writable local NTFS path outside synced folders. A local administrator account is unnecessary.
2. Review [external tools](THIRD_PARTY.md). In this source directory, either place the six exact dependencies in a sibling `tools` directory or explicitly request the optional one-time download with `py -3 fetch_tools.py --download`. No ROMs are downloaded. Do not use untrusted tool builds.
3. Double-click `Launch.cmd` or run `py -3 -B -X utf8 ui.py`. Choose the two input folders, local tools and a **private** output folder. Allow 85 GiB free for one slot or 100 GiB for both, including temporary extraction and readback.
4. Select A, B or A + B. Click **Analyze compatibility**. Save the JSON report if needed. Review risks even when offline assembly is available. For unsupported pairs stop here. Do not override mismatching hashes.
5. For an authorized local experiment only, choose **Build test ZIPs** and review all five acknowledgements. Cancel if any is untrue. This app never verifies backup quality or reads a phone. Confirmation is not stored. All input hashes are checked again. Extraction and compression can take minutes. Wait for completion.

## Interpreting results

- **Pass** applies only to the stated offline check. **Blocked** prevents generation. **Boot risk** prevents any claim of device readiness. **Review** requires manual investigation. **Unknown** has no direct evidence.
- The SDK, ABI, FCM and service notes in the preview come from a profile selected by exact SHA-256. The build additionally checks target and donor SDK properties, target ABI, original LP metadata, product identity, filesystem readback, AVB descriptors, rollback data and all eight resulting partitions. This is not a full VINTF, SELinux or hardware test.
- Each new output directory contains `analysis.json`, `artifacts.json`, `SHA256SUMS.txt`, a warning and one ZIP64 per selected slot. ZIPs use Store by default. Optional Deflate trades time for space. Archive filenames contain the selected slot. A ZIP holds exactly `port_{a|b}/super.img` and `port/vbmeta{,_system}.img`. There are no install scripts, OTA installers, modem files or backup images.
- A fresh temporary RSA-4096 key is generated per run. The worker retains the original stock init_boot descriptor. It does not consume patched root images. Identical super images can have different archive hashes because each run signs new metadata. Never mix separate builds.
- Both variants allocate all eight logical images to one slot and zero bytes to the other. The archives are alternatives. Neither is a recovery path. No support is claimed for root, encrypted data, cellular service, cameras, hotspot, updates or a usable desktop.

## Maintenance

Run `py -3 -B -X utf8 test_porter.py -v` on an interactive Windows desktop for synthetic negative tests and the consent dialog checks. No vendor files are required. See [maintenance and release checklist](MAINTAINING.md) for the worker contract and test boundaries.

## License and rights

Original code and documentation in this source bundle are offered under [Apache-2.0](LICENSE). This grant does not cover OEM firmware, generated system images, trademarks or third-party programs. This project is independent of Xiaomi, Meizu and Google. Use only inputs you have the right to process. Do not distribute generated images without the required permissions. The software is provided as-is, subject to applicable law. No guarantee of recovery or fitness for a particular device is made.
