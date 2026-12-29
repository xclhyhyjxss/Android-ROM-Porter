"""Offline inspection and isolated test build. Does not communicate with a device."""

import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from uuid import uuid4

APP = Path(__file__).resolve().parent
PROFILE = json.loads((APP / "pudding.json").read_text("utf8"))
GIB = 1 << 30
CONSENT = ("firmware_rights", "full_backup", "radio_backup", "recovery", "experimental")


def sha(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for data in iter(lambda: f.read(8 << 20), b""):
            h.update(data)
    return h.hexdigest()


def locate(folder, name):
    root = Path(folder).resolve(strict=True)
    if root.is_file():
        if root.name != name:
            raise ValueError("Expected " + name)
        return root
    choices = [root / name, root / "images" / name]
    if name == "super.img":
        choices.extend(root.glob("*/images/super.img"))
    choices = [f for f in choices if f.is_file()]
    if len(choices) != 1:
        raise ValueError("Select one folder containing " + name)
    return choices[0]


def header(path, payload):
    with path.open("rb") as f:
        raw = f.read(28)
    if len(raw) < 28:
        raise ValueError("Truncated file: " + path.name)
    if payload:
        magic, version, length, signature = struct.unpack(">4sQQI", raw[:24])
        if (
            magic != b"CrAU"
            or version != 2
            or length < 1
            or length + signature + 24 > path.stat().st_size
        ):
            raise ValueError("Invalid or unsupported OTA payload (expected CrAU v2)")
        return f"CrAU v{version} · {length:,} B manifest"
    magic, version, _, fh, ch, bs, blocks, chunks, _ = struct.unpack("<I4H4I", raw)
    if (magic, version, fh, ch) != (0xED26FF3A, 1, 28, 12) or not bs or not blocks or not chunks:
        raise ValueError("Expected Android sparse super.img v1")
    return f"Sparse v1 · {bs * blocks / GIB:.2f} GiB · {chunks:,} chunks"


def sources(target, donor, tools):
    stock = locate(target, "super.img").parent
    payload = locate(donor, "payload.bin")
    files = {
        name: (payload if name == "payload.bin" else stock / name) for name in PROFILE["inputs"]
    }
    return files, {name: Path(tools).resolve() / name for name in PROFILE["tools"]}


def openssl():
    found = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Git/usr/bin/openssl.exe"
    return found if found.is_file() else None


def estimate(sizes, lp):
    alignment = lp["alignment"]
    end = lp["first_sector"] * 512
    for size, _ in sizes.values():
        end = (end + alignment - 1) // alignment * alignment + size
    return end, sum(item[0] for item in sizes.values())


def analyze(target, donor, tools, output, slots, notify=lambda msg: None):
    if slots not in ("a", "b", "ab"):
        raise ValueError("Choose A, B or both output slots")
    if not all(str(p).strip() for p in (target, donor, tools, output)):
        raise ValueError("Select both inputs, tools and output")
    files, binaries = sources(target, donor, tools)
    report = {"version": "0.1.0", "slots": slots, "checks": [], "hashes": {}, "device_ready": False}

    def add(level, key, en, zh=None):
        report["checks"].append([level, key, en, zh or en])

    match = {}
    for filename, role in [("super.img", "Target"), ("payload.bin", "Donor")]:
        path = files[filename]
        notify("SHA-256 · " + filename)
        detail = header(path, filename == "payload.bin")
        digest = sha(path)
        report["hashes"][filename] = digest
        match[role] = digest == PROFILE["inputs"][filename]
        if match[role]:
            add("pass", role, PROFILE[role.lower()] + " · " + detail)
        else:
            add("block", role, detail + " · No matching profile", detail + " · 未匹配适配配置")
    issues = []
    for name, path in files.items():
        if name not in report["hashes"]:
            if path.is_file():
                report["hashes"][name] = sha(path)
            if report["hashes"].get(name) != PROFILE["inputs"][name]:
                issues.append(name)
    add(
        "block" if issues else "pass",
        "Boot set",
        ", ".join(issues) or "9 stock images verified",
        ", ".join(issues) or "9 份原厂引导链文件摘要通过",
    )
    if all(match.values()):
        lp = PROFILE["source_lp"]
        end, used = estimate(PROFILE["result"], lp)
        fits = end <= lp["bytes"] and all(
            used <= g["max_bytes"] for g in lp["groups"] if g["max_bytes"]
        )
        add(
            "pass",
            "Android",
            "SDK 36 · arm64-v8a · fingerprint profile",
            "SDK 36 · arm64-v8a · 依据已匹配的固件配置",
        )
        add(
            "pass" if fits else "block",
            "Layout",
            f"{end / GIB:.2f} / {lp['bytes'] / GIB:.2f} GiB · LP 10.2 · 8 partitions",
            f"{end / GIB:.2f} / {lp['bytes'] / GIB:.2f} GiB · LP 10.2 · 8 个逻辑分区",
        )
        add(
            "warn",
            "VINTF",
            "FCM 202504 vs 202404. HAL compatibility unverified.",
            "FCM 202504 与 202404 不同，硬件接口兼容性待验证",
        )
        add(
            "risk",
            "SELinux",
            "RealityTap service label unresolved. May prevent boot.",
            "RealityTap 服务标签待适配，存在无法开机风险",
        )
    add(
        "risk",
        "AVB",
        "Stock init_boot only. Test key not OEM-trusted. Root and boot unknown.",
        "仅使用原厂 init_boot，测试签名未经厂商信任，无法保证开机或保留 root",
    )
    add(
        "unknown",
        "Device",
        "Active slot, snapshots, radio and recovery not checked.",
        "未连接手机，当前槽位、快照、通信及恢复能力未知",
    )
    missing = [n for n, p in binaries.items() if not p.is_file() or sha(p) != PROFILE["tools"][n]]
    if not openssl():
        missing.append("Git for Windows / OpenSSL")
    add(
        "block" if missing else "pass",
        "Tools",
        ", ".join(missing) or "6 pinned files + OpenSSL",
        ", ".join(missing) or "6 个工具摘要通过，已找到 OpenSSL",
    )
    output = Path(output).resolve(strict=True)
    if not output.is_dir():
        raise ValueError("Select an output directory")
    free = shutil.disk_usage(output).free / GIB
    required = 100 if slots == "ab" else 85
    add(
        "pass" if free >= required else "block",
        "Storage",
        f"{free:.1f} GiB free · {required} GiB required",
        f"可用 {free:.1f} GiB · 建议预留 {required} GiB",
    )
    report["can_build"] = not any(c[0] == "block" for c in report["checks"])
    return report


def stage(inputs, expected, dest):
    for name, src in inputs.items():
        path = dest / name
        with src.open("rb") as inp, path.open("xb") as out:
            shutil.copyfileobj(inp, out, 8 << 20)
        if sha(path) != expected[name]:
            raise ValueError("Changed or mismatched input: " + name)


def build(target, donor, tools, output, slots, compressed, acknowledgements, notify=print):
    if set(acknowledgements) != set(CONSENT) or not all(
        acknowledgements[k] is True for k in CONSENT
    ):
        raise ValueError("All five acknowledgements are required")
    report = analyze(target, donor, tools, output, slots, notify)
    if not report["can_build"]:
        raise ValueError("Build blocked. Review the compatibility report.")
    return _compile(target, donor, tools, Path(output).resolve(), slots, compressed, report, notify)


def _compile(target, donor, tools, output, slots, compressed, report, notify):
    """Offline backend. Integration tests can exercise it without making user assertions."""
    if not report["can_build"] or slots != report["slots"]:
        raise ValueError("Profile check required")
    files, binaries = sources(target, donor, tools)
    name = "test-" + datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid4().hex[:6]
    result = output / name
    with tempfile.TemporaryDirectory(prefix=".porter-", dir=output) as temp:
        w = Path(temp)
        for folder in [
            "bin",
            "stock",
            "06_reports",
            "09_logs",
            "export",
            "04_tree/flyme",
            "04_tree/pudding",
        ]:
            (w / folder).mkdir(parents=True)
        notify(">> Staging verified inputs in a private work folder")
        stage(binaries, PROFILE["tools"], w / "bin")
        stage({"payload.bin": files.pop("payload.bin")}, PROFILE["inputs"], w)
        stage(files, PROFILE["inputs"], w / "stock")
        env = dict(
            os.environ,
            PATH=str(openssl().parent) + os.pathsep + os.environ["PATH"],
            PYTHONUTF8="1",
            PYTHONDONTWRITEBYTECODE="1",
            TMP=temp,
            TEMP=temp,
        )
        args = [
            sys.executable,
            "-E",
            "-s",
            "-B",
            "-X",
            "utf8",
            str(APP / "worker/build.py"),
            slots,
            "deflate" if compressed else "store",
        ]
        with subprocess.Popen(
            args,
            cwd=w,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            text=True,
            encoding="utf8",
            errors="replace",
        ) as process:
            tail = []
            for line in process.stdout:
                tail = (tail + [line.rstrip()])[-16:]
                if line.startswith(">> ") or "readback passed" in line:
                    notify(line.strip())
            if process.wait():
                logs = sorted((w / "09_logs").glob("*.log"), key=lambda p: p.stat().st_mtime)
                if logs:
                    with logs[-1].open("rb") as log:
                        log.seek(max(0, logs[-1].stat().st_size - 800))
                        tail.append(log.read().decode("utf8", "replace"))
                raise RuntimeError("\n".join(tail))
        export = w / "export"
        (export / "analysis.json").write_text(
            json.dumps(report, indent=2, ensure_ascii=False), encoding="utf8"
        )
        (export / "DO-NOT-FLASH.txt").write_text(
            "Experimental system images only. Boot is not verified. Do not flash.\n"
            "Shared super replaces the other slot. No recovery, boot or radio images.\n"
            "Only stock init_boot metadata. Test AVB key. RealityTap remains unresolved.\n"
            "Back up full device storage, baseband, NV, calibration and personal files offline.\n"
            "实验镜像，未验证实机启动，暂勿刷入。共享 super 不可切槽回退。请离机备份字库、基带及数据。\n",
            encoding="utf8",
        )
        export.rename(result)
    return result
