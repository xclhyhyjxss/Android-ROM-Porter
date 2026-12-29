"""Build board-specific product and empty Xiaomi overlay partition in an isolated tree."""

import json
import re
import shutil
import subprocess as sp
import xml.etree.ElementTree as ET

from super_lp import BIN, REPORT, ROOT, check, sha256

P = ROOT / "04_tree/pudding"
F = ROOT / "04_tree/flyme"
D = ROOT / "05_port"
B = ROOT / "07_build/images"


def props(file):
    return dict(
        line.split("=", 1)
        for line in file.read_text(encoding="utf8").splitlines()
        if re.match(r"^[\w.-]+=", line)
    )


def prepare():
    (D / "config").mkdir(parents=True, exist_ok=True)
    B.mkdir(parents=True, exist_ok=True)
    x = props(P / "odm_a/etc/build.prop")
    xp = props(P / "product_a/etc/build.prop")
    check(
        x["ro.product.odm.device"] == "pudding" and xp["ro.sf.lcd_density"] == "520", "wrong target"
    )
    check(
        props(F / "product/etc/build.prop")["ro.product.product.device"] == "Meizu22",
        "wrong source",
    )
    dest = D / "product"
    shutil.copytree(F / "product", dest, dirs_exist_ok=True)
    new = {
        "ro.product.product." + k: x["ro.product.odm." + k]
        for k in ["device", "name", "brand", "model", "manufacturer"]
    }
    new["ro.sf.lcd_density"] = xp["ro.sf.lcd_density"]
    prop = dest / "etc/build.prop"
    text = prop.read_text(encoding="utf8").splitlines()
    keep = [
        l
        for l in text
        if l.split("=", 1)[0]
        not in [
            *new,
            "ro.product.cpu.bigcoremask",
            "ro.product.cmiit_id",
            "persist.vendor.meizu.smart_zram",
            "persist.sys.disable_rescue",
        ]
    ]
    keep += ["", "# Xiaomi 17 / pudding - board identity and display density"] + [
        k + "=" + v for k, v in new.items()
    ]
    prop.write_bytes(("\n".join(keep) + "\n").encode())
    dis = dest / "etc/displayconfig"
    dis.mkdir(exist_ok=True)
    panel = sorted((P / "product_a/etc/displayconfig").glob("display_id_*.xml"))
    check(len(panel) == 2, "panel set")
    for file in panel:
        check(ET.parse(file).getroot().tag == "displayConfiguration", "display configuration")
        shutil.copyfile(file, dis / file.name)
    for kind in ("fs_config", "file_contexts"):
        n = "product_" + kind
        lines = (F / "config" / n).read_text("utf8").splitlines()
        for f in [dis, *sorted(dis.glob("display_id_*.xml"))]:
            path = f.relative_to(D).as_posix()
            if kind == "fs_config":
                lines.append(path + " 0 0 " + ("0755" if f.is_dir() else "0644"))
            else:
                lines.append("/" + path.replace(".", r"\.") + " u:object_r:system_file:s0")
        (D / "config" / n).write_bytes(("\n".join(lines) + "\n").encode())
    (D / "mi_ext/etc").mkdir(parents=True, exist_ok=True)
    (D / "mi_ext/etc/build.prop").write_bytes(b"# pudding: no HyperOS app or framework overlays\n")
    cfg = """/ 0 0 0755
mi_ext/ 0 0 0755
mi_ext/etc 0 0 0755
mi_ext/etc/build.prop 0 0 0644
"""
    (D / "config/mi_ext_fs_config").write_bytes(cfg.encode())
    (D / "config/mi_ext_file_contexts").write_bytes(
        b"/ u:object_r:system_file:s0\n/mi_ext(/.*)? u:object_r:system_file:s0\n"
    )
    (REPORT / "product_changes.json").write_text(
        json.dumps({"properties": new, "panels": [p.name for p in panel]}, indent=2)
    )


def run(tag, cmd):
    with (ROOT / "09_logs" / (tag + ".log")).open("wb") as log:
        sp.run([str(i) for i in cmd], stdout=log, stderr=sp.STDOUT, cwd=ROOT, check=True)


def build(part):
    print("building", part, flush=True)
    image = B / (part + ".img")
    cfg = "05_port/config/" + part
    run(
        "mkfs_" + part,
        [
            BIN / "mkfs.erofs.exe",
            "--quiet",
            "-zlz4hc,9",
            "-T1230768000",
            "-U40b7ffff-0700-0000-7765-4b76f87f0000",
            "--mount-point=/" + part,
            "--fs-config-file=" + cfg + "_fs_config",
            "--file-contexts=" + cfg + "_file_contexts",
            image.relative_to(ROOT).as_posix(),
            "05_port/" + part,
        ],
    )
    readback = "07_build/readback"
    run(
        "unpack_" + part,
        [
            BIN / "extract.erofs.exe",
            "-i",
            image.relative_to(ROOT).as_posix(),
            "-x",
            "-f",
            "-T4",
            "-o",
            readback,
        ],
    )
    run(
        "labels_" + part,
        [BIN / "extract.erofs.exe", "-i", image.relative_to(ROOT).as_posix(), "-p"],
    )

    def files(folder):
        return {
            f.relative_to(folder).as_posix(): sha256(f.read_bytes()).hexdigest()
            for f in folder.rglob("*")
            if f.is_file()
        }

    src = files(D / part)
    got = files(ROOT / readback / part)
    check(
        src == got,
        "file readback mismatch: "
        + str([k for k in src.keys() | got.keys() if src.get(k) != got.get(k)][:8]),
    )
    (REPORT / (part + "_erofs.json")).write_text(json.dumps(got, indent=2))
    print(part, len(got), "files verified", image.stat().st_size, flush=True)
