# External dependencies

Obtain external tools from their projects and review their terms. The app uses the six pinned files in `tools.json`. Hashes identify the tested files. They provide no assurance about upstream security or provenance. This source archive excludes external programs.

| File | Reference |
| --- | --- |
| `payload-dumper-go.exe` | [ssut/payload-dumper-go 2.1.0](https://github.com/ssut/payload-dumper-go/releases/tag/2.1.0), Windows amd64 archive, standard build |
| `avbtool.py` | [LineageOS android_external_avb](https://github.com/LineageOS/android_external_avb/blob/50e708c56ad5c766b53a6401d18fb33d14cacdd4/avbtool.py), avbtool 1.3.0 |
| `extract.erofs.exe`, `mkfs.erofs.exe`, `lpmake.exe`, `cygwin1.dll` | [D.N.A3 Windows AMD64 tool directory](https://github.com/ColdWindScholar/D.N.A3/tree/b9dff5b871fd761399579f606dfa711571c43402/local/bin/Windows/AMD64). Check individual upstream terms, including Cygwin, before redistributing binaries. |
| OpenSSL | System prerequisite at `%ProgramFiles%\Git\usr\bin\openssl.exe` from [Git for Windows](https://gitforwindows.org/). Location is checked. The system executable is not pinned. |
| 7-Zip | Optional [7-Zip](https://www.7-zip.org/) at `C:\Program Files\7-Zip\7z.exe` for experimental ext4 metadata extraction. |
| Fastboot | [Android SDK Platform-Tools](https://developer.android.com/tools/releases/platform-tools) for the separate experimental device writer. Offline verification and the desktop app do not use it. |

## Tool setup

Startup, folder changes and **Recheck** only inspect local files. The desktop buttons and `fetch_tools.py` use the same six pinned files. Git for Windows supplies OpenSSL separately and is required to launch the app. The app does not install system prerequisites or optional utilities.

| Desktop action | Command-line flag | Effect |
| --- | --- | --- |
| Recheck | `--check` | Verify local files without creating a directory or downloading anything. |
| Download missing | `--download` | Create the tools directory if necessary. Only install absent files. |
| Repair mismatches | `--repair` | Replace only regular files with a different SHA-256. Keep the original until the replacement has passed verification. |

Run `py -3 -B -X utf8 fetch_tools.py --check` from the source folder, substituting the desired flag. The default tools folder sits beside the source folder. Append `--folder "D:\ROM\tools"` to select another location. The command exits with 0 when all files pass and no operation failed. If both missing and mismatched files exist, run both operations.

Downloads use HTTPS to GitHub and its download hosts. The downloader stages files on the same volume, checks both the archive and member digests for the tar file, and verifies the installed set again. No firmware or local files are sent. A failed item does not stop the rest. Retry the affected action after resolving the displayed error. Review and test a different upstream release before updating pins.

Primary technical references include [Android LP metadata](https://android.googlesource.com/platform/system/core/+/refs/heads/main/fs_mgr/liblp/include/liblp/metadata_format.h), [VINTF matching rules](https://source.android.com/docs/core/architecture/vintf/match-rules) and [Android Verified Boot](https://android.googlesource.com/platform/external/avb/+/master/README.md).
