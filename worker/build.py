"""Run only inside the orchestrator's clean work directory."""

import json
import sys
import zipfile
from pathlib import Path

import product
from super_lp import BIN, REPORT, ROOT, STOCK, check, parts, sha256


def step(text):
    print(">> " + text, flush=True)


def extract(image, folder):
    product.run(
        "extract_" + image.stem,
        [
            BIN / "extract.erofs.exe",
            "-i",
            image.relative_to(ROOT).as_posix(),
            "-T6",
            "-x",
            "-o",
            "04_tree/" + folder,
        ],
    )


def archive(slot, dest, images, compressed):
    from pack import digest

    items = {f"port_{slot}/super.img": images / f"port_{slot}/super.img"}
    items.update(
        {
            "port/" + name: ROOT / "07_build/signed" / name
            for name in ("vbmeta.img", "vbmeta_system.img")
        }
    )
    expected = {name: digest(path) for name, path in items.items()}
    method = zipfile.ZIP_DEFLATED if compressed else zipfile.ZIP_STORED
    with zipfile.ZipFile(dest, "x", method, compresslevel=1 if compressed else None) as z:
        for name, path in items.items():
            z.write(path, name)
    with zipfile.ZipFile(dest) as z:
        check(z.namelist() == list(items), "archive entries changed")
        for name, value in expected.items():
            h = sha256()
            with z.open(name) as f:
                for chunk in iter(lambda: f.read(8 << 20), b""):
                    h.update(chunk)
            check(h.hexdigest() == value, "ZIP readback failed: " + name)
    return {"sha256": digest(dest), "bytes": dest.stat().st_size, "members": expected}


def run(slots, compressed):
    profile = json.loads(
        Path(__file__).resolve().parents[1].joinpath("pudding.json").read_text("utf8")
    )
    check(slots in ("a", "b", "ab"), "invalid slot selection")
    step("Unpacking target dynamic partitions")
    xiaomi = ROOT / "03_images/pudding"
    info = parts(STOCK / "super.img", xiaomi)
    check(info == profile["source_lp"], "target LP or source partition mismatch")
    (REPORT / "pudding_lp.json").write_text(json.dumps(info))
    step("Extracting donor payload with integrity checks")
    product.run(
        "payload",
        [
            BIN / "payload-dumper-go.exe",
            "-c",
            "6",
            "-p",
            "system,system_ext,product,vbmeta_system",
            "-o",
            "03_images/flyme",
            "payload.bin",
        ],
    )
    flyme = ROOT / "03_images/flyme"
    step("Reading EROFS metadata and verifying SDK, ABI and product identity")
    for stem in ("odm_a", "product_a"):
        extract(xiaomi / (stem + ".img"), "pudding")
    extract(flyme / "product.img", "flyme")
    target = product.props(ROOT / "04_tree/pudding/odm_a/etc/build.prop")
    donor = product.props(ROOT / "04_tree/flyme/product/etc/build.prop")
    check(
        target["ro.odm.build.version.sdk"]
        == donor["ro.product.build.version.sdk"]
        == str(profile["sdk"]),
        "SDK mismatch",
    )
    check(target["ro.odm.product.cpu.abilist"] == profile["abi"], "unexpected board ABI")
    step("Adapting product and mi_ext, preserving permissions and checking readback")
    product.prepare()
    for stem in ("mi_ext", "product"):
        product.build(stem)
    step("Creating temporary test key and verifying the stock-init_boot AVB chain")
    import sign

    try:
        sign.main()
        oem = sign.pubkey(STOCK / "vbmeta.img")
        check(
            oem and oem == sign.pubkey(STOCK / "boot.img") == sign.pubkey(STOCK / "recovery.img"),
            "unexpected boot or recovery key",
        )
        (REPORT / "base.avbpubkey").write_bytes(oem)
        for stem in ("vbmeta", "vbmeta_system"):
            original = sign.parse(STOCK / (stem + ".img"))[1]
            built = sign.parse(sign.S / (stem + ".img"))[1]
            for field in ("flags", "rollback_index", "rollback_index_location"):
                check(getattr(original, field) == getattr(built, field), "AVB mismatch: " + field)
            expected = []
            if stem == "vbmeta":
                expected = [
                    "--expected_chain_partition",
                    "boot:3:../../06_reports/base.avbpubkey",
                    "--expected_chain_partition",
                    "recovery:1:../../06_reports/base.avbpubkey",
                    "--expected_chain_partition",
                    "vbmeta_system:2:../../06_reports/port.avbpubkey",
                ]
            sign.cmd("verify_image", "--image", stem + ".img", "--key", sign.KEY, *expected)
    finally:
        sign.KEY.unlink(missing_ok=True)
    import pack

    sizes = profile["result"]
    for part, (size, digest) in sizes.items():
        f = sign.S / (part + ".img")
        actual = pack.digest(f)
        check(
            f.stat().st_size == size and actual == digest,
            f"logical image differs from approved profile: {part} {f.stat().st_size} {actual}",
        )
    outputs = {}
    for slot in slots:
        step("Building slot " + slot.upper() + " and checking all logical partitions")
        report = pack.make(slot)
        step("Writing and re-reading ZIP64 for slot " + slot.upper())
        name = "pudding-Flyme12.7-EXPERIMENTAL-" + slot.upper() + ".zip"
        outputs[name] = archive(slot, ROOT / "export" / name, pack.PKG, compressed)
        check(
            outputs[name]["members"][f"port_{slot}/super.img"] == report["sparse_sha256"],
            "super changed",
        )
        (pack.PKG / f"port_{slot}/super.img").unlink()
    (ROOT / "export" / "artifacts.json").write_text(json.dumps(outputs, indent=2))
    (ROOT / "export" / "SHA256SUMS.txt").write_text(
        "".join(meta["sha256"] + "  " + name + "\n" for name, meta in outputs.items())
    )


if __name__ == "__main__":
    run(sys.argv[1], sys.argv[2] == "deflate")
