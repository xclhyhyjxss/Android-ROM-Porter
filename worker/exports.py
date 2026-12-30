"""Explicit output policies, integrity manifest and ZIP64 readback."""

import json
import zipfile
from pathlib import Path

from inspect_rom import BASE, RADIO, digest, step
from super_lp import REPORT, ROOT, STOCK, check, sha256

S = ROOT / "07_build/signed"
APP = Path(__file__).resolve().parents[1]
WARNING = (
    "EXPERIMENTAL / 未验证实机启动，请勿直接刷入。\n"
    "Only for a matching target, firmware base and active slot. Boot, data and root are not guaranteed.\n"
    "Back up device storage, radio, NV and personal data offline. Shared super has no fallback slot.\n"
    "Use flash_all.bat for OFFLINE VERIFICATION ONLY. No device commands unless explicitly requested.\n"
    "The optional firmware directory is reference material only. No radio, bootloader, erase or lock commands.\n"
    "Do not mix files across builds or redistribute vendor images without permission.\n"
)


def bundle(mode, slot, super_image, report):
    images = {n: S / (n + ".img") for n in report["options"] if n != "super"}
    images["super"] = super_image
    if mode == "lite":
        return {
            f"port_{slot}/super.img": super_image,
            "port/vbmeta.img": images["vbmeta"],
            "port/vbmeta_system.img": images["vbmeta_system"],
        }
    if mode == "custom":
        chosen = report["custom"]
        check(bool(chosen) and set(chosen) <= images.keys(), "Invalid custom selection")
        return {f"images/{n}.img": images[n] for n in chosen}
    check(mode == "full", "Unknown output mode")
    stock = report["inputs"]["target"]
    os_parts = {n: p for n, p in images.items() if n in BASE or n == "super"}
    check({"super", "boot", "vbmeta", "vbmeta_system"} <= os_parts.keys(), "Incomplete boot set")
    content = {f"images/{n}.img": p for n, p in os_parts.items()}
    for name in (*RADIO, "anti_version.txt"):
        if (STOCK / name).is_file():
            content["firmware/" + name] = STOCK / name
    anti = STOCK / "anti_version.txt"
    layout = json.loads((REPORT / "layout.json").read_text())
    metadata = {
        "format": "rom-porter/2",
        "product": stock["device"],
        "slot": slot,
        "base": stock.get("incremental") or stock["fingerprint"],
        "super_bytes": layout["bytes"],
        "virtual_ab": bool(layout["flags"] & 1),
        "anti": int(anti.read_text("utf-8-sig").strip()) if anti.is_file() else None,
        "partitions": {n: p.stat().st_size for n, p in os_parts.items()},
        "files": {k: digest(p) for k, p in content.items()},
    }
    return {
        **content,
        "manifest.json": json.dumps(metadata, indent=2).encode(),
        "flash_package.py": APP / "flash_package.py",
        "flash_all.bat": b'@echo off\r\ncd /d "%~dp0"\r\npy -3 -B flash_package.py %*\r\nif errorlevel 1 pause\r\n',
        "flash_all.sh": b'#!/bin/sh\nset -eu\ncd "$(dirname "$0")"\nexec python3 -B flash_package.py "$@"\n',
        "READ-FIRST.txt": WARNING.encode(),
    }


def archive(path, items, compressed):
    hashes = {
        n: (sha256(p).hexdigest() if isinstance(p, bytes) else digest(p)) for n, p in items.items()
    }
    method = zipfile.ZIP_DEFLATED if compressed else zipfile.ZIP_STORED
    with zipfile.ZipFile(
        path, "x", method, compresslevel=1 if compressed else None, allowZip64=True
    ) as z:
        for name, source in items.items():
            if isinstance(source, bytes):
                z.writestr(name, source)
            else:
                z.write(source, name)
    step("Readback / " + path.name)
    with zipfile.ZipFile(path) as z:
        check(z.namelist() == list(items), "Unexpected ZIP members")
        for name in items:
            h = sha256()
            with z.open(name) as file:
                for buf in iter(lambda: file.read(8 << 20), b""):
                    h.update(buf)
            check(h.hexdigest() == hashes[name], "ZIP mismatch: " + name)
    return {"sha256": digest(path), "bytes": path.stat().st_size, "members": hashes}


def export_slot(report, slot, super_image, compressed):
    results = {}
    target = report["inputs"]["target"]
    donor = report["inputs"]["donor"]
    for mode in report["modes"]:
        filename = f"{target['device']}-API{donor['sdk']}-TEST-{slot.upper()}-{mode}.zip"
        step("ZIP64 / " + filename)
        items = bundle(mode, slot, super_image, report)
        results[filename] = archive(ROOT / "export" / filename, items, compressed)
        for k, v in results[filename]["members"].items():
            if k.endswith("/super.img"):
                check(
                    v == json.loads((REPORT / f"port_{slot}_lp.json").read_text())["sparse_sha256"],
                    "super changed",
                )
    return results
