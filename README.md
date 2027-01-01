# Android ROM Porter

> [https://github.com/xclhyhyjxss/Android-ROM-Porter](https://github.com/xclhyhyjxss/Android-ROM-Porter) 关注塔菲谢谢喵><
>
> 本项目永久免费开源，如有倒卖，请联系作者喵

**v0.4.0-dev · Windows x64 · Offline research tool · [简体中文](README.zh-CN.md)**

Use a target phone’s factory firmware as the hardware base and a donor ROM as the Android framework source. The app reads both builds, checks whether it can assemble the selected layout, and writes local ZIP64 archives. Device support depends on the partition layout, filesystems and AVB chain.

>Back up the full device storage, baseband firmware, device-specific NV and calibration partitions, and personal files to independent storage. Check your recovery plan. Replacing a shared `super` can destroy the fallback slot.

## Get started

1. Install 64-bit Python with Tcl/Tk and the Windows launcher. Use Python 3.10 or 3.11 and Git for Windows in its default location. Use a private, writable local NTFS volume with room for extraction, repacking and the selected outputs. The tool estimates space again after staging.
2. Review [third-party dependencies](THIRD_PARTY.md) and start `Launch.cmd`. The app checks all six tools locally at startup and when you change the tools folder. The default is `tools` beside the source folder. Existing v0.2.0 tools work if their hashes match.
3. Choose **Download missing** to fetch only absent files or **Repair mismatches** to replace only files that failed SHA-256. You can also supply the files offline and choose **Recheck**. Once the app shows **Tools 6/6**, select two separately extracted, trusted ROMs and an independent output directory such as `runs`.
4. Select A, B or A + B **on the target**. These letters are independent of the target and donor roles. Pick an output type, then choose **Analyze compatibility**. Save the JSON for review. Changes to settings discard the staged files and require another analysis.
5. If analysis allows an offline build, review the warnings and five confirmations before generating any archive. Cancel if any statement is untrue. The app cannot verify that backups exist. It does not store the answers, contact a phone or upload files.

## Tool checks and recovery

Only the download and repair actions contact GitHub. The app shows the file name, position in the batch, bytes received and percentage when the server provides a total. A failed transfer leaves the original file in place and the remaining downloads continue. Review the error next to the file, resolve any connection or permission issue, then retry. Close any programs using a locked file. A link or directory with a tool’s name requires manual review.

The source ZIP contains no firmware or third-party binaries. For command-line setup, run `py -3 -B -X utf8 fetch_tools.py --check` from the source folder. Use `--download` or `--repair` in place of `--check` for the corresponding action. See [tool setup](THIRD_PARTY.md) for folder selection and exit status.

## Inspect one package

Choose the target A directory, tools and output. Click **Inspect A** to inspect the target without a donor. Save the results as `target-inspection.json`. The app removes staging after inspection and keeps builds disabled. Once you have B, run **Analyze compatibility** for a two-package `compatibility.json` report.

Select the folder containing the images or a parent with a single `image` or `images` directory. When several candidates exist, select the intended image directory directly. An unpacked OFP folder can contain `ofp_version.txt`, `IMAGES` and `SYSTEM`. The app reads standard images and properties. It does not decrypt OFP files, concatenate split images or run vendor scripts. A property-only folder supports version inspection.

Empty and all-zero input images are rejected. For an additional check, supply a trusted `SHA256SUMS` or `SHA256SUMS.txt` alongside images or in the selected parent. Each line should contain a SHA-256 digest and relative filename. The report distinguishes matches, unlisted images and unrecognized vendor inventories. `all_files_checksum.txt` is used only if it follows this format. A matching local inventory cannot establish origin.

## Full OTA targets

1. Select the folder containing `payload.bin`. Preserve its properties, metadata and companions. Extracted images are checked against their lengths and SHA-256 hashes in the OTA manifest. When `payload_properties.txt` is present the payload and metadata must match it.
2. Under **OTA options**, select a raw or sparse factory `super.img` from the same device model and build. Only its LP metadata is used. Alternatively select `super_layout.img` or leave the field blank to look for it beside the payload. This raw prefix starts at byte zero and includes both geometry copies and every metadata slot. Group limits alone cannot determine physical capacity. A matching layout cannot prove device identity.
3. If the report requires `vbmeta_oem` or `vbmeta_vgc`, choose the matching `oem_zip` companions from that OTA. Leave them blank if the device variant is unknown. The supported complete-replacement companions must pass package inventory, metadata, partition hash, chain key and AVB tree checks. Conflicting group limits block merging even after successful signature verification.
4. Companion builds are restricted to offline lite or custom archives. Companion vbmeta images are used only for verification. Main payloads must be full updates. A missing layout, mismatched system API or unsupported chain blocks assembly. Do not flash experimental outputs.

## What can be inspected or built

| Source | Target | Donor |
| --- | --- | --- |
| Factory directory with one sparse or raw `super.img` | Build when the boot set, layout and AVB checks pass | Supported for compatible logical images |
| Extracted full OTA with `payload.bin` | Inspect or build with matching LP metadata and compatible inputs | Supported for compatible full payloads |
| Directory of raw logical images starting with `system.img` or a consistent slot suffix | Inspect | Supported when all required images and AVB descriptors are present |
| System `build.prop` or expanded property tree | Version inspection | Version inspection |

The builder supports single-device dynamic partitions with paired, read-only A/B entries, one populated copy per partition, matching metadata copies, 4 KiB blocks and zero alignment offset. It needs target `boot.img`, `vbmeta.img`, chained `vbmeta_system.img` and every referenced stock dependency. The donor must supply the corresponding `system`, `system_ext` and `product` partitions present in the target layout. Product adaptation requires EROFS. Ext4 metadata inspection via 7-Zip is experimental. Multi-device super, snapshots, incremental OTAs, split sparse files and arbitrary vendor installers are outside this release.

Checks compare system API levels, Android release labels and CPU ABI. Vendor SDK, platform, kernel, VINTF framework levels, HAL names and SELinux labels are reported separately. A **block** prevents generation. A **risk**, **review** or **unknown** requires investigation even if the build is possible. This tool does not run the platform VINTF matcher or load the policies. Every report keeps `device_ready` false.

## Choose an output

| Mode | Archive contents |
| --- | --- |
| Full Fastboot | Complete OS set for the supported layout, including rebuilt `super` and AVB images, available target boot images, manifest, standalone verifier, Windows and shell launchers. Selected stock firmware may be present as reference files only. |
| System only | Exactly `port_a/super.img` or `port_b/super.img`, `port/vbmeta.img` and `port/vbmeta_system.img`. |
| Custom | Only selected, validated images under `images/`. Choose whole super or logical partitions and supported boot files. No installer is included. |

The full bundle is for an existing matching stock base. It omits OEM provisioning, bootloader recovery, data formatting and device-specific calibration. The desktop app has no flashing operation. Running the extracted full bundle’s `flash_all.bat` or `flash_package.py` without arguments performs **offline verification only**. The separate writer has an explicit interactive write mode for developers. No physical write path has been validated. Stock boot images can remove root. Never mix images or keys from separate runs.

Each selected slot gets its own ZIP. Only one slot has populated logical partitions in each rebuilt super. The other slot is empty. The output folder also contains warning text, `analysis.json`, `artifacts.json`, `SHA256SUMS.txt`, layout readbacks and, when applicable, `product_changes.json`. Store mode is faster. Deflate may reduce disk use. A new temporary AVB key is used per run and discarded afterwards. Verification checks internal consistency only. OEM trust remains unverified.

## Maintenance and licensing

Read [maintenance and test instructions](MAINTAINING.md) and the [v0.2.0 migration guide in Chinese](UPGRADE-v0.2.0.zh-CN.md). Original code and documentation are available under [Apache-2.0](LICENSE). Firmware, generated images, external programs and trademarks are outside that grant. Use only firmware you may lawfully process. Do not distribute vendor files without permission. This independent project provides no guarantee of bootability or recovery.
