"""Describe extracted vendor packages and check optional local SHA-256 inventories."""

import re

from super_lp import check


def describe(root, folder):
    parents = [root, folder]
    if folder.name.lower() in ("image", "images") and folder != root:
        parents.append(folder.parent)
    ofp = any((p / "ofp_version.txt").is_file() or
              ((p / "grouped_file.json").is_file() and (p / "MY_MANIFEST").is_dir())
              for p in parents)
    fragments = set()
    for path in dict.fromkeys([folder, root / "IMAGES", root / "images", root / "image"]):
        if not path.is_dir() or not path.resolve().is_relative_to(root.resolve()):
            continue
        for entry in path.glob("super*"):
            if re.fullmatch(r"super(?:\.img)?[._-](?:sparsechunk[._-]?)?\d+(?:\.img)?",
                            entry.name, re.IGNORECASE):
                fragments.add(entry.name)
    return dict(ofp=ofp, fragments=sorted(fragments)[:5])


def missing(root):
    details = describe(root, root)
    label = "OFP · " if details["ofp"] else ""
    if details["fragments"]:
        names = ", ".join(details["fragments"])
        return (label + f"检测到分卷 {names}，请选择含完整 super.img 或 system.img 的目录。"
                " / Split super images require a complete image.")
    if details["ofp"]:
        return ("已识别 OFP 解包目录，IMAGES 内未找到完整系统镜像。"
                " / Extracted OFP requires super.img or system.img under IMAGES.")
    if any(root.glob("*.ofp")):
        return ("检测到 OFP 文件，请提供已解出的 IMAGES 目录。"
                " / Select unpacked OFP images.")
    return "未找到系统镜像 / Select a folder with super.img, payload.bin or system.img"


def _records(text):
    values = {}
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        match = re.fullmatch(r"([0-9a-fA-F]{64})[ \t]+\*?(.+)", line)
        check(match, "Invalid SHA-256 line")
        key = match[2].replace("\\", "/").removeprefix("./").casefold()
        check(":" not in key and all(part not in ("", ".", "..") for part in key.split("/"))
              and key not in values, "Invalid or duplicate SHA-256 path")
        values[key] = match[1].lower()
    check(values, "Empty SHA-256 manifest")
    return values


def checksums(root, folder, source):
    """Use filenames only as lookup keys. A manifest can never request a file read."""
    expected = {}
    for base in dict.fromkeys((folder, root)):
        prefix = "" if base == folder else folder.relative_to(base).as_posix().casefold() + "/"
        for name in ("SHA256SUMS", "SHA256SUMS.txt", "all_files_checksum.txt"):
            file = base / name
            if not file.exists():
                continue
            check(file.is_file() and not file.is_symlink() and file.stat().st_size <= 4 << 20,
                  "无效或过大的校验清单 / Invalid checksum file: " + name)
            try:
                records = _records(file.read_text("utf-8-sig"))
            except ValueError as exc:
                if name == "all_files_checksum.txt":
                    source.setdefault("unknown_manifests", []).append(name)
                    continue
                raise ValueError(f"{name} · SHA-256 清单格式错误 / {exc}") from exc
            source.setdefault("manifests", []).append(file.relative_to(root).as_posix())
            for key, value in records.items():
                if key.startswith(prefix) and "/" not in key[len(prefix):]:
                    leaf = key[len(prefix):]
                    check(leaf not in expected or expected[leaf] == value,
                          "清单内容冲突 / Conflicting SHA-256: " + leaf)
                    expected[leaf] = value
    return expected
