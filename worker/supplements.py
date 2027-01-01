"""Read selected vivo OEM/VGC siblings of a full target OTA. Never run package code."""

import base64
import hashlib
import io
import re
import tempfile
import zipfile
from copy import deepcopy
from pathlib import Path

import ota
from super_lp import STOCK, check

TYPES = ("oem", "vgc")
METADATA = "META-INF/com/android/metadata"
MAX_PACKAGE = 64 << 20


def valid_name(kind, filename):
    return kind in TYPES and isinstance(filename, str) and re.fullmatch(
        kind + r"_[A-Za-z0-9_-]{1,120}\.zip", filename
    )


def candidates(folder):
    extra = folder / "oem_zip"
    if not extra.is_dir() or extra.is_symlink() or extra.resolve() != folder.resolve() / "oem_zip":
        return []
    return sorted(
        p.name for p in extra.iterdir()
        if any(valid_name(kind, p.name) for kind in TYPES) and p.is_file() and not p.is_symlink()
    )


def validate_selection(selection):
    check(isinstance(selection, dict) and all(valid_name(k, v) for k, v in selection.items()),
          "附包文件名无效 / Invalid companion selection")


def file_data(folder, relative, limit):
    path = folder / relative
    check(path.is_file() and not path.is_symlink() and path.resolve() == folder.resolve() / relative
          and 0 < path.stat().st_size <= limit, "缺失或无效 / Invalid file: " + relative)
    with path.open("rb") as f:
        data = f.read(limit + 1)
    check(len(data) <= limit, "File too large: " + relative)
    return data


def verify_member(manifest, relative, data):
    """Bind siblings to the same package inventory. An inventory is not a trust anchor."""
    text = manifest.decode("utf-8").replace("\r\n", "\n").replace("\n ", "")
    entries = [item.splitlines()[1:] for item in text.split("\n\n")
               if item.partition("\n")[0] == "Name: " + relative]
    check(len(entries) == 1, "OTA 清单缺失或重复 / Invalid inventory: " + relative)
    found = False
    for field, method in (("SHA-256-Digest", hashlib.sha256), ("SHA1-Digest", hashlib.sha1)):
        values = [s for s in entries[0] if s.startswith(field + ": ")]
        if values:
            expected = base64.b64encode(method(data).digest()).decode()
            check(values == [field + ": " + expected], "OTA 清单校验失败 / Mismatch: " + relative)
            found = True
    check(found, "Missing digest: " + relative)


def member(archive, name, limit):
    matches = [v for v in archive.infolist() if v.filename.casefold() == name.casefold()]
    check(len(matches) == 1 and matches[0].orig_filename == name
          and 0 < matches[0].file_size <= limit and not matches[0].flag_bits & 1
          and matches[0].compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED),
          "附包条目无效 / Missing, duplicate or invalid member: " + name)
    with archive.open(matches[0]) as f:
        data = f.read(limit + 1)
    check(len(data) == matches[0].file_size, "Invalid ZIP member size: " + name)
    return data


def check_variant(kind, main, prop):
    if kind == "vgc":
        version = prop.get("ro.vgc.product.version")
        system = prop.get("ro.vgc.system.product.version")
        check(version and system and f"{system}.{version}" == main.get("post-version"),
              f"VGC 版本与主包不一致 / VGC version mismatch: {system}.{version} / "
              + main.get("post-version", "?"))
        return version
    name = prop.get("ro.vivo.default.oem.name")
    check(name and name in main.get("vota-oem", "").split(","),
          "主包未列出此 OEM 变体 / Unknown OEM variant: " + str(name))
    return name


def merge(main, extra, kind):
    groups = main["groups"]
    check(kind in TYPES and len(extra["groups"]) == 1, "Invalid companion group")
    group, record = next(iter(extra["groups"].items()))
    check(group in groups and record["members"] == [kind]
          and record["max_bytes"] == groups[group]["max_bytes"] and record["max_bytes"] > 0
          and extra["snapshot"] == main["snapshot"]
          and set(extra["partitions"]) == {kind, "vbmeta_" + kind}
          and not {k.lower() for k in main["partitions"]}.intersection(extra["partitions"]),
          "附包与主包分区或容量不匹配 / Incompatible companion partition group")
    groups[group]["members"].append(kind)
    main["partitions"].update(extra["partitions"])


def extract(archive, kind, main, out):
    import sign

    with zipfile.ZipFile(io.BytesIO(archive)) as z:
        check(len(z.infolist()) <= 1024, "Too many companion files")
        meta = ota.properties(member(z, METADATA, 65536))
        check(meta.get("package-type") == "full," + kind and main.get("package-type") == "full"
              and main.get("ota-type") == meta.get("ota-type") == "AB"
              and all(main.get(k) and main[k] == meta.get(k)
                      for k in ("hardware-device", "avb_pk_hash", "anti-rollback-level")),
              "附包与目标机不匹配 / Companion metadata mismatch: " + kind)
        variant = check_variant(kind, main, ota.properties(member(z, kind + ".prop", 65536)))
        payload = member(z, "payload.bin", MAX_PACKAGE)
        props = member(z, "payload_properties.txt", 65535)
    with tempfile.TemporaryDirectory(dir=out.parent) as temp:
        path = Path(temp) / "payload.bin"
        path.write_bytes(payload)
        path.with_name("payload_properties.txt").write_bytes(props)
        extra = ota.manifest(path, hashlib.sha256(payload).hexdigest(), companion=kind)
        for n, info in extra["partitions"].items():
            pos = info.pop("offset")
            image = payload[pos:pos + info["bytes"]]
            check(hashlib.sha256(image).hexdigest() == info["sha256"] and any(image),
                  "附包分区校验失败 / Companion image mismatch: " + n)
            with (Path(temp) / (n + ".img")).open("xb") as f:
                f.write(image)
        sign.verify_companion(kind, Path(temp))
        for n in extra["partitions"]:
            dest = (out if n == kind else STOCK) / (n + ".img")
            check(not dest.exists(), "Duplicate target partition: " + n)
            dest.hardlink_to(Path(temp) / dest.name)
    return extra, variant


def stage(folder, selection, manifest, out, inputs):
    import sign

    validate_selection(selection)
    required = sign.companion_chains()
    check(set(selection) == set(required) and set(selection.values()) <= set(candidates(folder)),
          "请选择目标 A 同包内所需的全部附包 / Select all required companions: "
          + ", ".join(sorted(required)))
    inventory = file_data(folder, "META-INF/MANIFEST.MF", 1 << 20)
    meta = file_data(folder, METADATA, 65536)
    props = file_data(folder, "payload_properties.txt", 65535)
    for name, data in ((METADATA, meta), ("payload_properties.txt", props)):
        verify_member(inventory, name, data)
    main = ota.properties(meta)
    check(ota.properties(props).get("FILE_HASH") ==
          base64.b64encode(bytes.fromhex(inputs["payload.bin"])).decode(),
          "Main payload properties changed")
    selected, conflicts = {}, []
    combined = deepcopy(manifest)
    for kind, filename in sorted(selection.items()):
        relative = "oem_zip/" + filename
        try:
            archive = file_data(folder, relative, MAX_PACKAGE)
            verify_member(inventory, relative, archive)
            extra, variant = extract(archive, kind, main, out)
            group, record = next(iter(extra["groups"].items()))
            limit = manifest["groups"].get(group, {}).get("max_bytes")
            if limit and limit != record["max_bytes"]:
                conflicts.append(dict(kind=kind, group=group, main=limit, extra=record["max_bytes"]))
            else:
                merge(combined, extra, kind)
        except (zipfile.BadZipFile, ValueError, OSError) as exc:
            raise ValueError(f"目标 A / {filename} · {exc}") from exc
        inputs[relative] = hashlib.sha256(archive).hexdigest()
        for n, entry in extra["partitions"].items():
            inputs[n + ".img"] = entry["sha256"]
        selected[kind] = dict(file=filename, variant=variant, manifest=extra)
    if conflicts:
        manifest["group_conflicts"] = conflicts
    else:
        manifest.update(combined)
    manifest["selected"] = selected
