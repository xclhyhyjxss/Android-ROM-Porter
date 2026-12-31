"""Read only the required fields from AOSP update_engine/update_metadata.proto."""

import base64
import hashlib
import re
import struct
from pathlib import Path

from super_lp import check


def fields(data):
    pos = 0

    def integer():
        nonlocal pos
        result = 0
        for shift in range(0, 70, 7):
            check(pos < len(data), "Truncated OTA integer")
            byte = data[pos]
            pos += 1
            result |= (byte & 127) << shift
            if byte < 128:
                check(result < 1 << 64, "OTA integer overflow")
                return result
        raise ValueError("Invalid OTA integer")

    while pos < len(data):
        key, wire = divmod(integer(), 8)
        check(key and wire in (0, 1, 2, 5), "Invalid OTA field")
        if wire == 0:
            yield key, integer()
        else:
            length = integer() if wire == 2 else 8 if wire == 1 else 4
            end = pos + length
            check(end <= len(data), "Truncated OTA field")
            yield key, data[pos:end]
            pos = end


def name(raw):
    text = raw.decode("ascii")
    check(re.fullmatch("[a-zA-Z0-9_-]{1,64}", text) and not Path(text).is_reserved(),
          "Invalid OTA partition name")
    return text


def manifest(path, digest):
    with path.open("rb") as f:
        header = f.read(24)
        check(len(header) == 24, "Truncated payload.bin")
        magic, version, length, sig_size = struct.unpack(">4sQQI", header)
        check(magic == b"CrAU" and version == 2 and 0 < length <= 32 << 20, "Invalid A/B OTA")
        data = f.read(length)
    size = path.stat().st_size
    check(len(data) == length and 24 + length + sig_size <= size, "Truncated OTA metadata")
    props = path.with_name("payload_properties.txt")
    if props.exists():
        check(not props.is_symlink() and props.stat().st_size < 65536, "Invalid payload properties")
        values = dict(line.split("=", 1) for line in props.read_text("utf-8-sig").splitlines() if "=" in line)
        for k, raw in (("FILE_HASH", bytes.fromhex(digest)),
                       ("METADATA_HASH", hashlib.sha256(header + data).digest())):
            check(values.get(k) == base64.b64encode(raw).decode(), "OTA 校验失败 / mismatch: " + k)
        check(int(values.get("FILE_SIZE", -1)) == size and
              int(values.get("METADATA_SIZE", -1)) == 24 + length, "OTA 文件长度不符 / size mismatch")
    partitions, groups = {}, {}
    snapshot = False
    for k, value in fields(data):
        if k in (12, 16):
            check(value == 0, "不支持增量或局部 OTA / Full OTA required")
        elif k == 13:
            part = {i: v for i, v in fields(value) if i in (1, 6, 7)}
            check(6 not in part and 1 in part and 7 in part, "Full OTA partition info required")
            n = name(part[1])
            info = dict(fields(part[7]))
            check(n not in partitions and 0 < info.get(1, 0) <= 128 << 30 and
                  len(info.get(2, b"")) == 32, "Invalid OTA partition: " + n)
            partitions[n] = dict(bytes=info[1], sha256=info[2].hex())
        elif k == 15:
            for field, entry in fields(value):
                if field == 2:
                    snapshot = bool(entry)
                if field != 1:
                    continue
                group = list(fields(entry))
                g = name(dict(group)[1])
                check(g not in groups, "Duplicate OTA partition group")
                groups[g] = dict(max_bytes=dict(group).get(2, 0),
                                 members=[name(v) for i, v in group if i == 3])
    members = [n for g in groups.values() for n in g["members"]]
    check(len(members) == len(set(members)) and set(members) <= partitions.keys(),
          "Invalid OTA dynamic partitions")
    check(len(set(n.lower() for n in partitions)) == len(partitions), "Ambiguous OTA partition names")
    return dict(partitions=partitions, groups=groups, snapshot=snapshot)


def apply_layout(layout, manifest):
    """Keep the physical device geometry. Supply logical contents from verified OTA images."""
    groups = manifest["groups"]
    check(groups and bool(layout["flags"] & 1) == manifest["snapshot"],
          "OTA 与原厂布局的快照设置不符 / OTA snapshot mismatch")
    check(layout["flags"] in (0, 1) and layout["groups"][0]["name"] == "default",
          "Unsupported LP flags or groups")
    limits = {g["name"]: g["max_bytes"] for g in layout["groups"][1:]}
    expected = {g + s: v["max_bytes"] for g, v in groups.items() for s in ("_a", "_b")}
    check(limits == expected and len(limits) == len(layout["groups"]) - 1 and all(limits.values()),
          "OTA 与原厂分组容量不符 / OTA group limits mismatch")
    members = {n: g for g, v in groups.items() for n in v["members"]}
    parts = layout["partitions"]
    check(members and set(parts) == {n + s for n in members for s in ("_a", "_b")},
          "OTA 与原厂分区列表不符 / OTA partition list mismatch")
    for n, group in members.items():
        entry = manifest["partitions"][n]
        check(entry["bytes"] % layout["block_size"] == 0, "Unaligned OTA partition: " + n)
        for suffix in ("_a", "_b"):
            p = parts[n + suffix]
            check(p["attr"] == 1 and p["group"] == group + suffix, "OTA group mismatch: " + n)
            p.update(size=entry["bytes"] if suffix == "_a" else 0, ranges=[])
            if suffix == "_a":
                p["sha256"] = entry["sha256"]
    return layout
