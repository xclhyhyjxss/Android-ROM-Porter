"""Inspect single-device Android sparse or raw super images without device access."""

import itertools
import re
from hashlib import sha256
from pathlib import Path
from struct import calcsize, unpack
from struct import unpack_from as at

ROOT = Path.cwd()
STOCK = ROOT / "stock"
BIN = ROOT / "bin"
REPORT = ROOT / "06_reports"


def check(ok, msg):
    if not ok:
        raise ValueError(msg)


def parts(file, out=None, reference=None):
    with file.open("rb") as f:
        return _read(f, file, out, reference)


def _read(f, file, out, reference):
    if f.read(4) != b"\x3a\xff\x26\xed":
        end = file.stat().st_size
        check(12288 <= end <= 128 << 30 and end % 4096 == 0, "raw super size")
        return _layout(f, end, [(0, end, 0)], out, reference)
    f.seek(0)
    header = f.read(28)
    check(len(header) == 28, "稀疏镜像头不完整 / Truncated sparse header")
    magic, v, _, fh, ch, bs, blocks, n, _ = unpack("<I4H4I", header)
    check(n <= 2_000_000 and blocks * bs <= 128 << 30, "oversized sparse image")
    check((magic, v, fh, ch, bs) == (0xED26FF3A, 1, 28, 12, 4096), "sparse header")
    end = 0
    chunks = []
    for i in range(n):
        chunk = f.read(12)
        check(len(chunk) == 12, f"稀疏镜像数据块不完整 / Truncated sparse chunk {i}")
        kind, _, count, size = unpack("<2H2I", chunk)
        length = count * bs
        check(kind in (0xCAC1, 0xCAC2, 0xCAC3, 0xCAC4), f"Unknown sparse chunk {i}")
        check(size == 12 + {0xCAC1: length, 0xCAC2: 4, 0xCAC3: 0, 0xCAC4: 4}[kind], "bad chunk")
        if kind == 0xCAC4:
            check(count == 0, "CRC chunk")
            f.read(4)
            continue
        raw = kind == 0xCAC1
        chunks.append(
            (end, end + length, f.tell() if raw else f.read(4) if kind == 0xCAC2 else bytes(4))
        )
        if raw:
            f.seek(length, 1)
        end += length
    check(end == blocks * bs and f.tell() == file.stat().st_size, "length mismatch")

    return _layout(f, end, chunks, out, reference)


def metadata_prefix(file):
    """Accept a raw super prefix containing geometry and ALL redundant LP tables."""
    size = file.stat().st_size
    check(12288 <= size <= 128 << 20 and size % 4096 == 0, "Invalid super_layout.img size")
    with file.open("rb") as f:
        return _layout(f, size, [(0, size, 0)], None, None, prefix=True)


def _layout(f, end, chunks, out, reference, prefix=False):
    def stream(pos, size):
        for a, b, data in chunks:
            if b <= pos:
                continue
            if not size:
                break
            if isinstance(data, int):
                f.seek(data + pos - a)
            while pos < b and size:
                m = min(8 * 1024**2, b - pos, size)
                piece = f.read(m) if isinstance(data, int) else data * (m // 4)
                check(len(piece) == m, "unexpected end")
                yield piece
                pos += m
                size -= m
        check(not size, "incomplete image")

    def read(p, s):
        return b"".join(stream(p, s))

    g = read(4096, 4096)
    check(g == read(8192, 4096) and at("<II", g) == (0x616C4467, 52), "geometry")
    check(sha256(g[:8] + bytes(32) + g[40:52]).digest() == g[8:40], "geometry sha")
    cap, slots, logical = at("<III", g, 40)
    check(
        1 <= slots <= 8 and 256 <= cap <= 4194304 and cap % 4096 == 0 and logical == 4096,
        "unsupported geometry",
    )
    meta = read(12288, cap)
    for i in range(1, 2 * slots):
        check(meta == read(12288 + cap * i, cap), "different metadata slot")
    major, minor, sz = at("<HHI", meta, 4)
    check(at("<I", meta)[0] == 0x414C5030 and major == 10 and sz in [128, 256], "header")
    check(sha256(meta[:12] + bytes(32) + meta[44:sz]).digest() == meta[12:44], "metadata sha")
    check(at("<I", meta, 44)[0] <= cap - sz, "invalid table")
    tab = meta[sz : sz + at("<I", meta, 44)[0]]
    check(sha256(tab).digest() == meta[48:80], "table sha")

    def table(idx, fmt):
        start, num, stride = at("<III", meta, 80 + idx * 12)
        check(stride == calcsize(fmt) and start + num * stride <= len(tab), "stride")
        return [at(fmt, tab, start + j * stride) for j in range(num)]

    def name(n):
        s = n.split(b"\0")[0].decode("ascii")
        check(re.fullmatch("[a-zA-Z0-9_-]+", s), "name")
        check(not Path(s).is_reserved(), "reserved name")
        return s

    ext = table(1, "<QIQI")
    groups = [
        {"name": name(n), "flags": flags, "max_bytes": limit}
        for n, flags, limit in table(2, "<36sIQ")
    ]
    check(groups and len(groups) == len({g["name"].lower() for g in groups}),
          "Missing or duplicate LP group")
    devices = table(3, "<QIIQ36sI")
    check(len(devices) == 1, "Expected one physical super device")
    first, align, off, total, disk, _flags = devices[0]
    if prefix:
        check(12288 + slots * cap * 2 <= end <= first * 512 <= total <= 128 << 30,
              "Invalid LP metadata prefix or physical size")
        check(total % logical == 0 and not _flags, "Invalid LP physical device")
        end = total
    check(total == end and name(disk) == "super", "device")
    info = {
        "device": name(disk),
        "bytes": total,
        "first_sector": first,
        "alignment": align,
        "alignment_offset": off,
        "metadata_size": cap,
        "slots": slots,
        "block_size": logical,
        "version": f"{major}.{minor}",
        "flags": at("<I", meta, 128)[0] if sz == 256 else 0,
        "groups": groups,
        "partitions": {},
    }
    check(align > 0 and 12288 + slots * cap * 2 <= first * 512 <= end, "device size or alignment")
    spans = []
    names = set()
    for lab, attr, start, count, grp in table(0, "<36s4I"):
        label = name(lab)
        check(label.lower() not in names and start + count <= len(ext) and grp < len(groups),
              "Duplicate partition or invalid LP index: " + label)
        names.add(label.lower())
        ranges = []
        for sectors, kind, sector, src in ext[start : start + count]:
            check(
                kind == src == 0 and sectors > 0 and first <= sector and
                (sector + sectors) * 512 <= end, "extent"
            )
            ranges.append([sector * 512, sectors * 512])
            spans.append((sector, sector + sectors))
        size = sum(length for _, length in ranges)
        info["partitions"][label] = {
            "group": groups[grp]["name"],
            "attr": attr,
            "size": size,
            "ranges": ranges,
        }
    spans.sort()
    check(all(x[1] <= y[0] for x, y in itertools.pairwise(spans)), "overlap")
    for gr in groups:
        used = sum(p["size"] for p in info["partitions"].values() if p["group"] == gr["name"])
        check(not gr["max_bytes"] or used <= gr["max_bytes"], "group overflow")
    if out:
        out.mkdir(exist_ok=True, parents=True)
    for label, p in info["partitions"].items():
        if not p["size"]:
            continue
        print(label, p["size"], flush=True)
        if not (out or reference):
            continue
        dest = out / (label + ".img") if out else None
        target = dest.open("xb") if dest else None
        h = sha256()
        try:
            for pos, length in p["ranges"]:
                for chunk in stream(pos, length):
                    if target:
                        target.write(chunk)
                    h.update(chunk)
        finally:
            if target:
                target.close()
        p["sha256"] = h.hexdigest()
        if reference:
            check(reference[label] == h.hexdigest(), label + " readback mismatch")

    return info
