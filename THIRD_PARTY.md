# External dependencies

None of these tools is shipped inside the source archive. Obtain them from their projects and review their terms. The app uses the six pinned files in `pudding.json`. Exact file hashes identify the tested versions and do not certify security or provenance.

| File | Reference |
| --- | --- |
| `payload-dumper-go.exe` | [ssut/payload-dumper-go 2.1.0](https://github.com/ssut/payload-dumper-go/releases/tag/2.1.0), Windows amd64 archive, standard build |
| `avbtool.py` | [LineageOS android_external_avb](https://github.com/LineageOS/android_external_avb/blob/50e708c56ad5c766b53a6401d18fb33d14cacdd4/avbtool.py), avbtool 1.3.0 |
| `extract.erofs.exe`, `mkfs.erofs.exe`, `lpmake.exe`, `cygwin1.dll` | [D.N.A3 Windows AMD64 tool directory](https://github.com/ColdWindScholar/D.N.A3/tree/b9dff5b871fd761399579f606dfa711571c43402/local/bin/Windows/AMD64). Check individual upstream terms, including Cygwin, before redistributing binaries. |
| OpenSSL | System prerequisite at `%ProgramFiles%\Git\usr\bin\openssl.exe` from [Git for Windows](https://gitforwindows.org/). Location is checked. The system executable is not pinned. |

`fetch_tools.py --download` is separate from the runtime. It makes HTTPS requests to GitHub and its download hosts, stages only the named files, verifies SHA-256, and never overwrites an existing tool. For the tar archive it checks both archive and member digest. It never sends any user files. Rerun to resume missing files after a connection error. A different upstream release must be reviewed and tested before updating pins.

Primary technical references include [Android LP metadata](https://android.googlesource.com/platform/system/core/+/refs/heads/main/fs_mgr/liblp/include/liblp/metadata_format.h), [VINTF matching rules](https://source.android.com/docs/core/architecture/vintf/match-rules) and [Android Verified Boot](https://android.googlesource.com/platform/external/avb/+/master/README.md).
