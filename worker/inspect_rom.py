"""Read actual stock partitions. Firmware is data; never execute bundled programs."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import firmware
import ota
import supplements
from super_lp import BIN, REPORT, ROOT, STOCK, check, metadata_prefix, parts

FRAMEWORK = ("system", "product", "system_ext")
BASE = (
    "boot",
    "init_boot",
    "dtbo",
    "vendor_boot",
    "vendor_kernel_boot",
    "pvmfw",
    "recovery",
    "countrycode",
    "vbmeta",
    "vbmeta_system",
    "vbmeta_vendor",
    "vendor_bootconfig",
)
DATA = {
    "userdata",
    "metadata",
    "persist",
    "frp",
    "modemst1",
    "modemst2",
    "fsg",
    "fsc",
    "keystore",
    "keymaster",
    "misc",
    "cache",
    "devinfo",
}
RADIO = (
    "NON-HLOS.bin",
    "MODEM-FW.bin",
    "modem.img",
    "radio.img",
    "BTFM.bin",
    "dspso.bin",
    "bluetooth.img",
    "dsp.img",
)
GIB = 1 << 30


def digest(path, image_role=None):
    h = hashlib.sha256()
    empty = image_role is not None
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(8 << 20), b""):
            h.update(chunk)
            if empty and chunk.count(0) != len(chunk):
                empty = False
    if empty:
        raise ValueError(f"{image_role} · {path.name} · 空文件或全零镜像，请重新解包 / Empty or all-zero image")
    return h.hexdigest()


def image_names():
    return [n + ".img" for n in BASE] + list(RADIO) + ["anti_version.txt"]


def step(msg):
    print(">> " + msg, flush=True)


def user_file(p):
    check(
        p.is_file() and not p.is_symlink() and p.resolve().parent == p.parent.resolve(),
        "Invalid file: " + p.name,
    )
    return p


def location(root):
    if root.is_file():
        root = root.parent
    choices = []
    folders = [root]
    for pattern in ("images", "image", "IMAGES", "IMAGE"):
        folders.extend([root / pattern, *root.glob("*/" + pattern)])
    for folder in dict.fromkeys(folders):
        if not folder.is_dir() or not folder.resolve().is_relative_to(root.resolve()):
            continue
        for name in ("super.img", "payload.bin", "system.img", "system_a.img", "system_b.img"):
            if (folder / name).is_file():
                choices.append((folder, name))
                break
    if not choices and any(
        (root / n).is_file()
        for n in ("system/system/build.prop", "system/build.prop", "build.prop")
    ):
        return root, "build.prop"
    if not choices:
        raise ValueError(firmware.missing(root))
    check(len(choices) == 1, "检测到多个固件目录，请直接选择一个 / Multiple ROMs: " +
          ", ".join(str(folder) for folder, _ in choices[:4]))
    return choices[0]


def read_layout(info):
    active = {}
    stems = set()
    for name, part in info["partitions"].items():
        if not part["size"]:
            continue
        base = re.sub("_[ab]$", "", name)
        check(base.lower() not in stems, "Both slots populated. Use a factory super without snapshots")
        stems.add(base.lower())
        forbidden = DATA | {
            "efs",
            "nvram",
            "nvdata",
            "nvcfg",
            "protect1",
            "protect2",
            "proinfo",
            "imei",
            "nv",
            "modem",
            "radio",
            "super",
            "vbmeta_oem",
            "vbmeta_vgc",
            "frp",
            "persistbak",
        }
        check(
            base.lower() not in forbidden
            and base.lower() not in BASE
            and not base.lower().endswith("-cow"),
            "Device data, snapshots or reserved name in super",
        )
        active[base] = name
    return active


def read_rom(root, role, variants=None, layout_file=None, source=None):
    label = "目标机 A / Target" if role == "target" else "供体机 B / Donor"
    source = {} if source is None else source
    root = root.parent if root.is_file() else root
    try:
        if (variants or layout_file) and (root / "payload.bin").is_file():
            folder, name = root, "payload.bin"
        else:
            folder, name = location(root)
        source.update(firmware.describe(root, folder))
        expected = firmware.checksums(root, folder, source) if name.endswith(".img") else {}
    except ValueError as exc:
        raise ValueError(f"{label} · {root} · {exc}") from exc
    if variants or layout_file:
        check(role == "target" and name == "payload.bin",
              "布局与附包需要目标 A 为全量 OTA / Select a full target OTA for these options")
    if variants:
        supplements.validate_selection(variants)
        check(set(variants.values()) <= set(supplements.candidates(folder)),
              "请重新选择目标 A 的附包 / Companion not found under target oem_zip")
    parent = ROOT / role
    parent.mkdir()
    out = parent / "images"
    out.mkdir()
    info = None
    inputs = {}

    def add(p):
        user_file(p)
        inputs[p.name] = digest(p, label if p.suffix.lower() == ".img" else None)
        if p.name.casefold() in expected:
            check(inputs[p.name] == expected[p.name.casefold()],
                  f"{label} · {p.name} · SHA-256 不匹配，请核对版本并重新解包 / Checksum mismatch")
            source.setdefault("verified", []).append(p.name)

    def copy(p, dest):
        add(p)
        shutil.copyfile(p, dest)
        check(inputs[p.name] == digest(dest), "Source changed during staging")

    step(role + " / " + name)
    if name == "build.prop":
        for n in ("system", "vendor", "odm", "product", "system_ext"):
            for sub in ("build.prop", "etc/build.prop", "system/build.prop"):
                rel = Path(n) / sub
                src = folder / rel
                if not src.is_file():
                    continue
                check(
                    src.resolve().is_relative_to(folder.resolve()),
                    "Unexpected path for " + str(rel),
                )
                dest = parent / "meta" / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(user_file(src), dest)
                inputs[rel.as_posix()] = digest(dest)
        if not (parent / "meta/system").is_dir():
            dest = parent / "meta/system/build.prop"
            dest.parent.mkdir(parents=True, exist_ok=True)
            copy(folder / "build.prop", dest)
        return "properties", None, inputs
    if name == "super.img":
        src = folder / name
        add(src)
        info = parts(src, out)
        active = read_layout(info)
        for stem, part_name in active.items():
            if stem != part_name:
                (out / (part_name + ".img")).rename(out / (stem + ".img"))
        kind = "super"
    elif name == "payload.bin":
        src = folder / name
        add(src)
        dumper = BIN / "payload-dumper-go.exe"
        manifest = ota.manifest(src, inputs[name])
        entries = manifest["partitions"]
        dynamic = {n for g in manifest["groups"].values() for n in g["members"]}
        wanted = set(FRAMEWORK) | {"odm", "vendor", "vendor_dlkm", "boot", "vbmeta_system"}
        if role == "target":
            check(not {n.lower() for n in dynamic}.intersection(
                DATA | set(BASE) | {"vbmeta_oem", "vbmeta_vgc", "super"}
            ), "Reserved partition in OTA group")
            wanted.update(dynamic, BASE)
        selected = sorted(wanted.intersection(entries))
        check("system" in selected, f"{label} · 全量 OTA 缺少 system / No system partition")
        required = sum(entries[n]["bytes"] for n in selected)
        check(required < shutil.disk_usage(ROOT).free - 2 * GIB, "Insufficient space for payload")
        step(role + " / extracting " + ", ".join(selected))
        subprocess.run(
            [dumper, "-q", "-c", "6", "-p", ",".join(selected), "-o", out, src], check=True
        )
        for n in selected:
            path = user_file(out / (n + ".img"))
            inputs[path.name] = digest(path, label)
            check(path.stat().st_size == entries[n]["bytes"] and inputs[path.name] == entries[n]["sha256"],
                  f"{label} · 分区校验失败 / OTA partition mismatch: {path.name}")
            if role == "target" and n in BASE:
                os.link(path, STOCK / path.name)
        if role == "target":
            manifest["supplemental"] = supplements.candidates(folder)
            if variants:
                step("target / 核对 OEM/VGC 附包及 AVB / verifying selected companions")
                supplements.stage(folder, variants, manifest, out, inputs)
                dynamic.update(variants)
        template = Path(layout_file) if layout_file else folder / "super_layout.img"
        check(not layout_file or template.is_file(), "原厂布局不存在 / Missing layout file")
        if role == "target" and template.exists():
            user_file(template)
            step("target / 读取原厂布局 / LP metadata: " + template.name)
            if template.name.lower() == "super_layout.img":
                layout = metadata_prefix(template)
            else:
                check(template.name.lower() == "super.img", "Expected super.img or super_layout.img")
                layout = parts(template)
            # Snapshot the actual metadata used for planning, never external partition contents.
            inputs["lp_metadata.json"] = hashlib.sha256(
                json.dumps(layout, sort_keys=True).encode()
            ).hexdigest()
            manifest["layout_supplied"] = template.name
            import sign

            waiting = not variants and (STOCK / "vbmeta.img").exists() and sign.companion_chains()
            if not waiting and not manifest.get("group_conflicts"):
                info = ota.apply_layout(layout, manifest)
                original = {n: manifest["partitions"][n]["bytes"] for n in dynamic}
                check(capacity(info, original, "a")[0], "OTA exceeds target super capacity")
        (parent / "ota.json").write_text(json.dumps(manifest), encoding="utf8")
        kind = "payload"
    else:
        suffix = name[len("system") : -4]
        for n in (*FRAMEWORK, "vendor", "odm", "vendor_dlkm", "vbmeta_system", "boot"):
            src = folder / (n + suffix + ".img")
            if src.is_file():
                copy(src, out / (n + ".img"))
        kind = "loose"
    if role == "target":
        for n in image_names():
            if kind != "payload" and (folder / n).is_file():
                copy(folder / n, STOCK / n)
    elif not (out / "vbmeta_system.img").exists() and (folder / "vbmeta_system.img").exists():
        copy(folder / "vbmeta_system.img", out / "vbmeta_system.img")
    check((out / "system.img").is_file(), "Missing system partition")
    if kind in ("loose", "super"):
        source["unchecked"] = sorted(
            n for n in inputs if n.endswith(".img") and n.casefold() not in expected
        )
    return kind, info, inputs


def read_fs(file, tree, relpaths):
    """Extract selected metadata only. EROFS uses partition name as top-level."""
    if not file.exists():
        return "absent"
    part = file.stem
    with file.open("rb") as h:
        h.seek(1024)
        magic = h.read(64)
    if magic[:4] == b"\xe2\xe1\xf5\xe0":
        for rel in relpaths:
            (tree / part / rel).parent.mkdir(exist_ok=True, parents=True)
            subprocess.run(
                [
                    BIN / "extract.erofs.exe",
                    "-i",
                    file.relative_to(ROOT).as_posix(),
                    "-X",
                    "/" + rel,
                    "-r",
                    "-f",
                    "-o",
                    tree.relative_to(ROOT).as_posix(),
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        return "erofs"
    if magic[56:58] == b"\x53\xef":
        seven = Path(r"C:\Program Files\7-Zip\7z.exe")
        if seven.exists():
            dest = tree / part
            dest.mkdir(parents=True, exist_ok=True)
            subprocess.run(
                [seven, "x", "-text", "-y", "-o" + str(dest), str(file), *relpaths],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        return "ext4"
    return "unknown"


def properties(path):
    if not path.is_file():
        return {}
    user_file(path)
    return dict(
        line.split("=", 1)
        for line in path.read_text("utf8", errors="replace").splitlines()
        if re.match(r"^[\w.-]+=", line)
    )


def services(path):
    names = set()
    for f in path.rglob("*service_contexts"):
        if f.is_file():
            names.update(
                s.split()[0]
                for s in f.read_text("utf8", errors="replace").splitlines()
                if s.strip() and not s.lstrip().startswith("#")
            )
    return names


def xml(path):
    check(path.stat().st_size < 16 << 20, "Oversized VINTF document")
    return ET.parse(path).getroot()


def hardware(tree, platform):
    base = tree / "vendor/etc/vintf"
    main = [base / "manifest.xml", base / f"manifest_{platform}.xml"]
    candidates = [p for p in main if p.is_file()]
    if not candidates:
        other = list(base.glob("manifest_*.xml"))
        if len(other) == 1:
            candidates = other
    manifests = (
        candidates
        + list((base / "manifest").glob("*.xml"))
        + list((tree / "odm/etc/vintf").rglob("*.xml"))
    )
    hals = set()
    levels = set()
    for f in manifests:
        doc = xml(f)
        if doc.tag != "manifest":
            continue
        if doc.get("target-level"):
            levels.add(doc.get("target-level"))
        hals.update(h.text for h in doc.findall("hal/name") if h.text)
    return sorted(levels), sorted(hals)


def kernel_version(path):
    if path.is_file():
        with path.open("rb") as f:
            data = f.read(64 << 20)
        match = re.search(rb"Linux version (\d+\.\d+\.\d+)", data)
        if match:
            return match[1].decode("ascii")
    return ""


def collect(role):
    parent = ROOT / role
    images = parent / "images"
    tree = parent / "meta"
    files = {
        "system": [
            "system/build.prop",
            "build.prop",
            "system/etc/vintf",
            "system/etc/selinux",
            "etc/vintf",
            "etc/selinux",
        ],
        "vendor": ["build.prop", "etc/build.prop", "etc/selinux", "etc/vintf"],
        "product": ["etc/build.prop", "build.prop", "etc/vintf", "etc/displayconfig"],
        "odm": ["etc/build.prop", "build.prop", "etc/vintf", "etc/selinux"],
        "system_ext": ["etc/build.prop", "etc/selinux", "etc/vintf"],
    }
    fs = {part: read_fs(images / (part + ".img"), tree, paths) for part, paths in files.items()}
    if fs["system"] == "absent" and (tree / "system").is_dir():
        fs["system"] = "build.prop"
    return metadata(tree, fs, STOCK / "boot.img" if role == "target" else images / "boot.img")


def metadata(tree, fs, boot):
    props = {}
    for n in ("system", "odm", "vendor", "product", "system_ext"):
        current = {}
        for p in ("system/build.prop", "build.prop", "etc/build.prop"):
            current.update(properties(tree / n / p))
        props[n] = current
    sys = props["system"]
    ven = props["vendor"]

    def first(pairs):
        return next((props[p].get(k) for p, k in pairs if props[p].get(k)), "")

    def field(k):
        return first(
            [(p, f"ro.product.{p}.{k}") for p in ("odm", "product", "vendor", "system")]
            + [("system", "ro.product." + k)]
        )

    sdk = first([("system", "ro.system.build.version.sdk"), ("system", "ro.build.version.sdk")])
    release = first(
        [("system", "ro.system.build.version.release"), ("system", "ro.build.version.release")]
    )
    abi = first(
        [
            ("system", "ro.system.product.cpu.abilist"),
            ("system", "ro.product.cpu.abilist"),
            ("system", "ro.product.cpu.abi"),
        ]
    )
    hw = first([("odm", "ro.odm.product.cpu.abilist"), ("vendor", "ro.vendor.product.cpu.abilist")])
    platform = ven.get("ro.board.platform", "")
    check(re.fullmatch("[A-Za-z0-9_.-]*", platform), "Unexpected board identifier")
    levels, hals = hardware(tree, platform)
    se = tree / "vendor/etc/selinux/plat_sepolicy_vers.txt"
    layers = {p: prop.get(f"ro.{p}.build.version.sdk", "") for p, prop in props.items()}
    return dict(
        device=field("device"),
        model=field("model"),
        release=release,
        sdk=sdk,
        abi=abi,
        hardware_abi=hw,
        incremental=first(
            [
                ("odm", "ro.odm.build.version.incremental"),
                ("vendor", "ro.vendor.build.version.incremental"),
                ("system", "ro.build.version.incremental"),
            ]
        ),
        vendor_sdk=ven.get("ro.vendor.build.version.sdk", ""),
        platform=platform,
        layer_sdks=layers,
        patch=sys.get("ro.build.version.security_patch", ""),
        formats=fs,
        levels=levels,
        hals=hals,
        policy=se.read_text().strip() if se.exists() else "",
        kernel=kernel_version(boot),
        identity={k: field(k) for k in ("device", "brand", "name", "model", "manufacturer")},
        density=props["product"].get("ro.sf.lcd_density", ""),
        fingerprint=first(
            [("system", "ro.system.build.fingerprint"), ("system", "ro.build.fingerprint")]
        ),
    )


def prepare(config):
    REPORT.mkdir(exist_ok=True)
    STOCK.mkdir(exist_ok=True)
    (ROOT / "09_logs").mkdir(exist_ok=True)
    data = {}
    roles = ("target",) if config.get("target_only") else ("target", "donor")
    for role in roles:
        variants = config.get("variants") if role == "target" else None
        layout_file = config.get("layout") if role == "target" else None
        source = {}
        kind, layout, hashes = read_rom(Path(config[role]), role, variants, layout_file, source)
        step(role + " / reading build.prop, VINTF, SELinux")
        obj = collect(role)
        obj.update(kind=kind, hashes=hashes, source=source)
        if kind == "payload":
            obj["ota"] = json.loads((ROOT / role / "ota.json").read_text("utf8"))
        data[role] = obj
        if role == "target" and layout:
            (REPORT / "layout.json").write_text(json.dumps(layout))
    (REPORT / "probe.json").write_text(json.dumps(data, indent=2), encoding="utf8")


def aidl_summary(tree, levels):
    matrices = []
    for f in (tree / "system").rglob("compatibility_matrix*.xml"):
        doc = xml(f)
        if doc.tag == "compatibility-matrix" and doc.get("type") == "framework":
            matrices.append(doc)
    available = sorted({m.get("level") for m in matrices if m.get("level")})
    selected = [m for m in matrices if m.get("level") in levels or not m.get("level")]
    requested = {
        h.findtext("name")
        for m in selected
        for h in m.findall("hal")
        if h.get("optional") != "true"
    }
    kernels = {k.get("version") for m in selected for k in m.findall("kernel")}
    return available, sorted(filter(None, requested)), sorted(filter(None, kernels))


def capacity(layout, planned, slot=None):
    end = layout["first_sector"] * 512
    align = layout["alignment"]
    usage = {}
    active = (
        read_layout(layout)
        if slot is None
        else {n[:-2]: n for n in layout["partitions"] if n.endswith("_" + slot)}
    )
    for n, label in active.items():
        group = layout["partitions"][label]["group"]
        usage[group] = usage.get(group, 0) + planned[n]
        end = (end + align - 1) // align * align + planned[n]
    fits = end <= layout["bytes"] and all(
        not g["max_bytes"] or usage.get(g["name"], 0) <= g["max_bytes"] for g in layout["groups"]
    )
    return fits, end


def compatibility(a, b, add):
    def valid(item):
        return bool(re.fullmatch(r"[1-9][0-9]{0,3}", item["sdk"]))

    for role, item in [("Target", a), ("Donor", b)]:
        val = f"{item['device'] or '?'} · Android {item['release'] or '?'} / API {item['sdk'] or '?'} · {item['abi'] or '?'}"
        add("pass" if valid(item) and item["abi"] else "block", role, val)
        add(
            "warn" if item["vendor_sdk"] and item["vendor_sdk"] != item["sdk"] else "info",
            role + " HW",
            f"{item['platform'] or '?'} · vendor API {item['vendor_sdk'] or '?'} · kernel {item['kernel'] or '?'} · {item['formats']['system']}",
        )
    compatible = valid(a) and a["sdk"] == b["sdk"]
    add(
        "pass" if compatible else "block",
        "Android",
        "Matching system API" if compatible else "Missing or different system API",
        "双方系统 API 一致" if compatible else "系统 API 缺失或不同，停止自动构建",
    )
    abi = (a["hardware_abi"] or a["abi"]).split(",")[0]
    compatible = bool(abi and abi == b["abi"].split(",")[0] and abi in a["abi"].split(","))
    add("pass" if compatible else "block", "CPU ABI", f"{abi or '?'} → {b['abi'] or '?'}")
    if not a["release"] or not b["release"]:
        add(
            "warn",
            "Release",
            "Missing release label. Comparison uses API levels.",
            "系统版本标签缺失，按 API 等级判断。",
        )
    elif a["release"] != b["release"]:
        majors = [re.match(r"^(\d+)", obj["release"]) for obj in (a, b)]
        if all(majors) and majors[0][1] != majors[1][1]:
            add(
                "block",
                "Release",
                "Conflicting Android major versions.",
                "安卓主版本冲突，停止自动构建。",
            )
        else:
            add(
                "warn",
                "Release",
                "Release labels differ. Review minor versions.",
                "系统版本标签不同，需复核次版本。",
            )
    for obj in [a, b]:
        if any(
            val and val != obj["sdk"]
            for n, val in obj["layer_sdks"].items()
            if n in ("product", "system_ext")
        ):
            add("warn", "Layer SDK", str(obj["layer_sdks"]))


def target_checks(a, layout, names_to_check, config, add):
    if not layout and a["kind"] == "payload" and a["ota"].get("layout_supplied"):
        add("block", "Layout", "Resolve companion requirements before applying LP metadata.",
            "已读取原厂布局，请先核实附包和分组限制。")
    elif not layout and a["kind"] == "payload":
        add("block", "Layout",
            "Select the matching factory super.img in OTA options, or provide super_layout.img.",
            "请在「A · OTA 布局与附包」选择匹配的原厂 super.img，或提供 super_layout.img。分组上限不能代替物理容量。")
    elif not layout:
        add(
            "block",
            "Layout",
            "Provide factory super.img or a full target OTA with matching LP metadata.",
            "目标 A 需要原厂 super.img，或带匹配布局的全量 OTA。散装镜像仅支持分析。",
        )
    required = ["boot", "vbmeta", "vbmeta_system"]
    missing_boot = [n for n in required if not (STOCK / (n + ".img")).is_file()]
    if missing_boot:
        add("block", "Boot set", "Missing target / 缺少目标文件 " + ", ".join(missing_boot))
    elif a["kind"] == "payload":
        try:
            import sign

            links = sign.companion_chains()
            selected = a["ota"].get("selected", {})
            if links and set(links) != set(selected):
                names = ", ".join("vbmeta_" + k for k in sorted(links))
                count = len(a["ota"].get("supplemental", []))
                add("block", "AVB",
                    f"Required: {names}. Found {count} archives. Select matching OEM/VGC variants.",
                    f"目标 A 还依赖 {names}。找到 {count} 个附包，请按设备版本选择 OEM/VGC。")
            if selected:
                files = ", ".join(f"{v['file']} ({v['variant']})" for v in selected.values())
                add("pass", "AVB", "Verified stock companions: " + files, "附包验签通过：" + files)
                for issue in a["ota"].get("group_conflicts", []):
                    detail = f"{issue['kind']} / {issue['group']} · {issue['main']:,} ≠ {issue['extra']:,}"
                    add("block", "Layout", f"Main and companion limits differ (bytes): {detail}. Not merged.",
                        f"主包与附包分组上限不同（字节），未合并。{detail}")
                add("block" if "full" in config["modes"] else "warn", "OEM/VGC",
                    "Only offline lite/custom output. Stock companion vbmeta is used for verification only. "
                    "The installed device variant is unknown.",
                    "仅支持离线精简或自定义输出。附包 vbmeta 仅用于验签，未核实设备实际变体。")
        except Exception as exc:
            add("block", "AVB", str(exc))
    if not missing_boot and layout:
        try:
            import sign

            sign.validate_inputs(list(names_to_check))
            add(
                "info",
                "AVB",
                "AVB chain topology supported. Output will be re-verified.",
                "支持此 AVB 链结构，构建后重新验签。",
            )
        except Exception as exc:
            add("block", "AVB", str(exc))
    if (
        not a["device"]
        or not re.fullmatch(r"[a-zA-Z0-9_.-]+", a["device"])
        or a["device"] in ("generic", "unknown", ".", "..")
    ):
        add("block", "Identity", "Cannot establish target product", "无法确定目标机设备代号")


def evaluate(config):
    data = json.loads((REPORT / "probe.json").read_text("utf8"))
    a, b = data["target"], data.get("donor")
    t, d = ROOT / "target", ROOT / "donor"
    findings = []

    def add(level, key, en, zh=None):
        findings.append([level, key, en, zh or en])

    target_only = config.get("target_only", False)
    if target_only:
        add("info", "Target", f"{a['device'] or '?'} · Android {a['release'] or '?'} / API {a['sdk'] or '?'} · {a['abi'] or '?'}")
        add("info", "Target HW", f"{a['platform'] or '?'} · vendor API {a['vendor_sdk'] or '?'} · kernel {a['kernel'] or '?'}")
        add("info", "Images", ", ".join(f"{p} ({fmt})" for p, fmt in a["formats"].items()))
    else:
        compatibility(a, b, add)
    sources = (("A", a),) if target_only else (("A", a), ("B", b))
    for role, obj in sources:
        src = obj.get("source", {})
        if src.get("ofp"):
            add("info", "OFP", f"{role} · Unpacked OFP structure detected. Only standard images are read.",
                f"{role} · 检测到 OFP 解包目录，仅识别标准镜像与属性文件。")
        if src.get("fragments") and obj["kind"] == "properties":
            names = ", ".join(src["fragments"])
            add("block", "Images", f"{role} · Split images are unsupported: {names}",
                f"{role} · 检测到分卷 {names}，请提供完整系统镜像。")
        if src.get("verified"):
            names = ", ".join(src["verified"])
            add("pass", "SHA-256", f"{role} · Matches local inventory: {names}",
                f"{role} · 以下文件与本地清单一致：{names}")
        if src.get("unknown_manifests"):
            add("warn", "SHA-256", f"{role} · Unrecognized all_files_checksum.txt format.",
                f"{role} · 无法识别 all_files_checksum.txt 的格式，未用它校验。")
        if src.get("unchecked") and (src.get("manifests") or obj["kind"] == "loose"):
            names = ", ".join(src["unchecked"])
            add("warn", "SHA-256", f"{role} · No reference digest for {names}. Check the stock files.",
                f"{role} · 缺少以下文件的参考摘要，请核对原包：{names}")
        if "ota" in obj:
            ota_data = obj["ota"]
            count = len(ota_data["partitions"])
            members = ", ".join(n for g in ota_data["groups"].values() for n in g["members"])
            add("pass", "OTA", f"{role} · {count} partitions, extracted images verified · {members}",
                f"{role} · 全量 OTA 共 {count} 个分区，已提取镜像校验通过 · {members}")
    roles = ", ".join(k for k, item in sources if item["kind"] == "properties")
    if roles:
        add(
            "block",
            "Images",
            f"{roles} · Only build.prop found. Select extracted IMAGES or a full OTA.",
            f"{roles} · 仅读取了 build.prop，请选择含实际系统镜像的 IMAGES 目录或全量 OTA。",
        )
    lpfile = REPORT / "layout.json"
    plan = {}
    layout = json.loads(lpfile.read_text()) if lpfile.exists() else None
    if target_only:
        names = read_layout(layout) if layout else {}
        if layout:
            add("info", "Layout", f"LP {layout['version']} · {layout['bytes'] / GIB:.2f} GiB · "
                + ", ".join(names))
        target_checks(a, layout, names, config, add)
        return dict(version="0.4.0-dev", target_only=True, checks=findings, inputs=data,
                    slots="", modes=[], custom=[], plan={}, options=[], device_ready=False,
                    can_build=False)
    levels, requested, kernels = aidl_summary(d / "meta", a["levels"])
    present = bool(a["levels"] and set(a["levels"]) <= set(levels))
    add(
        "info" if present else "risk",
        "VINTF",
        f"FCM {a['levels']} · donor/vendor {b['levels']} · matrices {levels}",
    )
    missing = sorted(set(requested) - set(a["hals"]))
    add(
        "warn" if missing else "unknown",
        "HAL",
        f"{len(missing)} names to review / {len(requested)} matrix entries. No runtime verification.",
        f"{len(requested)} 个矩阵名称中有 {len(missing)} 个未在目标清单找到。未验证运行状态。",
    )
    version = a["kernel"]
    plausible = any(
        version.split(".")[:2] == k.split(".")[:2]
        and int(version.split(".")[2]) >= int(k.split(".")[2])
        for k in kernels
        if version and re.fullmatch(r"\d+\.\d+\.\d+", k)
    )
    add(
        ("info" if plausible else "risk") if version and kernels else "unknown",
        "Kernel",
        f"{version or '?'} · matrix {kernels or '?'}",
    )
    mappings = {p.stem for p in (d / "meta/system").rglob("mapping/*.cil")}
    add(
        "warn" if a["policy"] in mappings else "risk",
        "SELinux",
        f"vendor {a['policy'] or '?'} / {b['policy'] or '?'} · mapping {a['policy'] in mappings}",
    )
    hw = services(t / "meta/vendor") | services(t / "meta/odm")
    absent = sorted(
        services(d / "meta/vendor")
        - hw
        - services(d / "meta/system")
        - services(d / "meta/system_ext")
    )
    if absent:
        add(
            "risk" if "realitytap" in absent else "warn",
            "Services",
            f"{len(absent)} donor-only labels · "
            + ", ".join(sorted(absent, key=lambda n: n != "realitytap")[:4]),
            f"{len(absent)} 个供体独有的服务标签 · "
            + ", ".join(sorted(absent, key=lambda n: n != "realitytap")[:4]),
        )
    add(
        "risk",
        "Device",
        "Offline only. Test key, boot, snapshots and root unverified. Do not flash.",
        "仅供离线研究。测试签名、启动、快照与 root 未实机验证，请勿刷入。",
    )
    available = {p.stem for p in (t / "images").glob("*.img") if p.stem not in DATA}
    donor = {p.stem for p in (d / "images").glob("*.img")}
    if layout:
        active = read_layout(layout)
        if a["kind"] == "payload":
            source = a["ota"]["layout_supplied"]
            add("pass", "Layout",
                f"{source} · LP geometry and partition groups match. Confirm the model and build.",
                f"{source} · 布局和分区分组校验通过，仍需确认机型与原厂版本。")
        available = set(active)
        paired = all(
            n + "_a" in layout["partitions"] and n + "_b" in layout["partitions"] for n in active
        )
        if (
            not paired
            or layout["alignment_offset"]
            or any(p["attr"] != 1 for p in layout["partitions"].values())
            or len(layout["partitions"]) != 2 * len(active)
        ):
            add(
                "block",
                "Layout",
                "Only read-only paired A/B dynamic partitions with zero alignment offset are supported.",
                "仅支持零对齐偏移的只读 A/B 成对动态分区。",
            )
        if "mi_ext" in active and "product" not in active:
            add("block", "Layout", "mi_ext requires product")
        for extra in sorted(set(FRAMEWORK).intersection(donor) - set(active)):
            add(
                "block",
                "Layout",
                "No target partition for donor " + extra,
                "目标布局无法容纳供体分区 " + extra,
            )
        for n in active:
            src = "donor" if n in FRAMEWORK else "target"
            path = ROOT / src / "images" / (n + ".img")
            if not path.is_file():
                add("block", "Missing", src + "/" + n + ".img")
                continue
            plan[n] = dict(source=src, bytes=path.stat().st_size)
        if paired and len(plan) == len(active) and len(layout["partitions"]) == 2 * len(active):
            estimates = [
                capacity(layout, {n: r["bytes"] for n, r in plan.items()}, slot)
                for slot in config["slots"]
            ]
            fits = all(ok for ok, _ in estimates)
            used = max(size for _, size in estimates)
            add(
                "info" if fits else "warn",
                "Layout",
                f"{used / GIB:.2f} / {layout['bytes'] / GIB:.2f} GiB · LP {layout['version']} · pre-repack estimate",
                f"{used / GIB:.2f} / {layout['bytes'] / GIB:.2f} GiB · LP {layout['version']} · 重打包前估算，成品将再次检查",
            )
            if not fits and "product" not in plan:
                add("block", "Capacity", "Insufficient super capacity", "目标 super 容量不足")
    target_checks(a, layout, plan, config, add)
    if "product" in available and b["formats"]["product"] == "absent":
        add("block", "product", "Donor product.img missing", "供体 B 未读取到 product.img，无法判断格式。")
    elif "product" in available and b["formats"]["product"] != "erofs":
        add(
            "block",
            "product",
            "An EROFS donor product partition is required for adaptation.",
            "适配需要供体 product 为 EROFS 格式。",
        )
    if a["platform"] and b["platform"] and a["platform"] != b["platform"]:
        add(
            "warn",
            "Board",
            "SoC differs. Keep target drivers and boot images.",
            "平台不同，保留目标机驱动和启动链。",
        )
    options = sorted(
        available
        | {"super", "vbmeta", "vbmeta_system"}
        | {n for n in BASE if (STOCK / (n + ".img")).is_file()}
    )
    modes = config["modes"]
    selected = config["custom"]
    if "custom" in modes and (not selected or not set(selected) <= set(options)):
        add(
            "block",
            "Custom",
            "Select available partitions only: " + ", ".join(options),
            "请选择有效分区：" + ", ".join(options),
        )
    if "full" in modes:
        add(
            "warn",
            "Fastboot",
            "Full OS includes stock boot and init_boot if present. Root can be lost. No lock or wipe.",
            "完整系统包包含目标原厂启动链，可能失去 root。不会回锁或清数据。",
        )
    budget = 8 * GIB
    if layout:
        base = layout["bytes"]
        budget += base * 2
        for mode in modes:
            if mode == "custom":
                size = sum(
                    base if n == "super" else plan.get(n, {}).get("bytes", 0) for n in selected
                )
            else:
                size = base
            budget += (size + sum(p.stat().st_size for p in STOCK.iterdir())) * len(config["slots"])
    free = shutil.disk_usage(ROOT).free
    add(
        "pass" if free >= budget else "block",
        "Storage",
        f"{free / GIB:.1f} GiB free · {budget / GIB:.1f} GiB reserved",
        f"剩余 {free / GIB:.1f} GiB · 预留 {budget / GIB:.1f} GiB",
    )
    return dict(
        version="0.4.0-dev",
        slots=config["slots"],
        modes=modes,
        custom=selected,
        checks=findings,
        plan=plan,
        options=options,
        device_ready=False,
        can_build=not any(c[0] == "block" for c in findings),
        inputs=data,
        hal_names_to_review=missing,
        donor_only_services=absent,
        framework_levels=levels,
        kernel_matrix=kernels,
    )
