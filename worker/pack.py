"""Produce independently readable slot-specific super images without changing the active slot."""

import hashlib
import json
import subprocess as sp

from super_lp import BIN, REPORT, ROOT, check, parts

LP = json.loads((REPORT / "layout.json").read_text())
PKG = ROOT / "output"
S = ROOT / "07_build/signed"


def digest(p):
    h = hashlib.sha256()
    with p.open("rb") as f:
        for buf in iter(lambda: f.read(8388608), b""):
            h.update(buf)
    return h.hexdigest()


def make(slot):
    label = "port" + "_" + slot
    dst = PKG / label
    dst.mkdir(parents=True, exist_ok=True)
    file = dst / "super.img"
    check(not file.exists(), "existing output " + str(file))
    check(slot in ("a", "b"), "unknown slot")
    device = LP["device"]
    args = [
        BIN / "lpmake.exe",
        "--metadata-size",
        LP["metadata_size"],
        "--metadata-slots",
        LP["slots"],
        "--super-name",
        device,
        "--device",
        f"{device}:{LP['bytes']}:{LP['alignment']}:{LP['alignment_offset']}",
        *(["--virtual-ab"] if LP["flags"] & 1 else []),
        "--sparse",
        "--block-size",
        LP["block_size"],
    ]
    for group in LP["groups"][1:]:
        args += ["--group", group["name"] + ":" + str(group["max_bytes"])]
    hashes = {}
    from inspect_rom import capacity, read_layout

    planned = {stem: (S / (stem + ".img")).stat().st_size for stem in read_layout(LP)}
    check(capacity(LP, planned, slot)[0], "super group capacity exceeded")
    for name, p in LP["partitions"].items():
        stem = name[:-2]
        check(p["attr"] == 1 and name[-2:] in ("_a", "_b"), "invalid partition " + name)
        source = S / (stem + ".img")
        size = source.stat().st_size if name.endswith("_" + slot) else 0
        args += ["--partition", f"{name}:readonly:{size}:{p['group']}"]
        if size:
            args += ["--image", name + "=" + source.relative_to(ROOT).as_posix()]
            hashes[name] = digest(source)
            if stem not in ("system", "system_ext", "product", "mi_ext"):
                check(
                    hashes[name] == LP["partitions"][read_layout(LP)[stem]]["sha256"],
                    name + " differs from stock",
                )
    args += ["--output", file.relative_to(ROOT).as_posix()]
    with (ROOT / "09_logs" / (label + "_lpmake.log")).open("wb") as out:
        sp.run(list(map(str, args)), stdout=out, stderr=sp.STDOUT, cwd=ROOT, check=True)
    info = parts(file, reference=hashes)
    for k in LP.keys() - {"partitions"}:
        check(info[k] == LP[k], f"{k}: {info[k]} != {LP[k]}")
    check(info["partitions"].keys() == LP["partitions"].keys(), "partition names")
    for n, p in info["partitions"].items():
        check(p["group"] == LP["partitions"][n]["group"] and p["attr"] == 1, "attributes " + n)
        check(bool(p["size"]) == n.endswith("_" + slot), "incorrect slot")
    info["sparse_sha256"] = digest(file)
    info["sparse_size"] = file.stat().st_size
    (REPORT / (label + "_lp.json")).write_text(json.dumps(info, indent=2))
    print(label, "readback passed", info["sparse_sha256"], flush=True)
    return info
