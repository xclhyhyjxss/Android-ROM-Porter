"""Make a reproducible, explicitly allowlisted source handover. No network calls."""

import os
import tempfile
import zipfile
from hashlib import sha256
from pathlib import Path

from integrity import verify_startup

ROOT = Path(__file__).resolve().parent
PREFIX = "Android-ROM-Porter"
SOURCES = (
    ".gitignore",
    "LICENSE",
    "README.md",
    "README.zh-CN.md",
    "MAINTAINING.md",
    "UPGRADE-v0.2.0.zh-CN.md",
    "THIRD_PARTY.md",
    "Launch.cmd",
    "tools.json",
    "fetch_tools.py",
    "porter.py",
    "ui.py",
    "integrity.py",
    "startup.sig",
    "release_source.py",
    "test_porter.py",
    "test_fixture.py",
    "worker/build.py",
    "worker/inspect_rom.py",
    "worker/firmware.py",
    "worker/ota.py",
    "worker/ota_options.py",
    "worker/supplements.py",
    "worker/exports.py",
    "flash_package.py",
    "worker/super_lp.py",
    "worker/product.py",
    "worker/pack.py",
    "worker/sign.py",
)


def package(root, output):
    verify_startup(root)
    with tempfile.TemporaryDirectory(dir=output.parent) as stage:
        archive = Path(stage) / "src.zip"
        with zipfile.ZipFile(archive, "x") as z:
            for name in sorted(SOURCES):
                src = root / name
                if (
                    src.resolve() != src.absolute()
                    or not src.is_file()
                    or src.stat().st_size > 512000
                ):
                    raise ValueError("Unexpected source: " + name)
                data = src.read_bytes()
                if "\x00" in data.decode("utf8"):
                    raise ValueError("Non-text file: " + name)
                z.writestr(
                    zipfile.ZipInfo(PREFIX + "/" + name), data, compress_type=zipfile.ZIP_DEFLATED
                )
        with zipfile.ZipFile(archive) as z:
            if z.namelist() != [PREFIX + "/" + name for name in sorted(SOURCES)] or z.testzip():
                raise ValueError("Source package verification failed")
        os.link(archive, output)
    return sha256(output.read_bytes()).hexdigest()


if __name__ == "__main__":
    path = ROOT.parent / "Android-ROM-Porter-v0.4.0-dev-source.zip"
    print(package(ROOT, path), path.name)
