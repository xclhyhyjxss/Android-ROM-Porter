"""Standalone checker for an unpacked full OS bundle. No device I/O by default."""

import argparse
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ORDER = (
    "boot",
    "init_boot",
    "vendor_boot",
    "vendor_kernel_boot",
    "vendor_bootconfig",
    "dtbo",
    "recovery",
    "pvmfw",
    "countrycode",
    "super",
    "vbmeta_vendor",
    "vbmeta_system",
    "vbmeta",
)
REQUIRED = {"super", "boot", "vbmeta_system", "vbmeta"}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def validate(folder=HERE):
    plan = json.loads((folder / "manifest.json").read_text("utf8"))
    require(plan["format"] == "rom-porter/2" and plan["slot"] in ("a", "b"), "Invalid package")
    require(re.fullmatch("[a-zA-Z0-9_.-]+", plan["product"]), "Invalid device ID")
    names = set(plan["partitions"])
    require(REQUIRED <= names <= set(ORDER), "Unexpected partition plan")
    require(
        type(plan.get("virtual_ab")) is bool
        and type(plan.get("super_bytes")) is int
        and plan["super_bytes"] > 0,
        "Missing or invalid super metadata",
    )
    for name in names:
        require("images/" + name + ".img" in plan["files"], "Missing image hash")
        require(
            (folder / "images" / (name + ".img")).stat().st_size == plan["partitions"][name] > 0,
            "Image size mismatch",
        )
    for name, expected in plan["files"].items():
        require(
            re.fullmatch(r"(?:images|firmware)/[a-zA-Z0-9_-]+\.[a-zA-Z0-9]+", name),
            "Invalid file name",
        )
        file = folder / name
        require(
            file.resolve().is_relative_to(folder.resolve())
            and file.is_file()
            and not file.is_symlink(),
            "Bad path",
        )
        h = hashlib.sha256()
        with file.open("rb") as f:
            for chunk in iter(lambda: f.read(8 << 20), b""):
                h.update(chunk)
        require(h.hexdigest() == expected, "Hash mismatch: " + name)
    return plan


def preflight(plan, get):
    require(get("product") == plan["product"], "Wrong product")
    require(get("unlocked") == "yes", "Unlocked bootloader required")
    require(get("current-slot") == plan["slot"], "Active slot differs")
    require(get("is-userspace") == "no", "Bootloader fastboot required")
    require(plan.get("base"), "Cannot identify target base")
    if plan["virtual_ab"]:
        require(get("snapshot-update-status") == "none", "Cannot rule out active snapshots")
    require(int(get("partition-size:super"), 0) == plan["super_bytes"], "Wrong super capacity")
    if plan.get("anti") is not None:
        require(int(get("anti"), 0) == plan["anti"], "Rollback version differs")
    names = []
    for n in ORDER:
        if n not in plan["partitions"]:
            continue
        dest = n
        if n != "super":
            require(get("has-slot:" + n) == "yes", "Cannot confirm slot for " + n)
            dest = n + "_" + plan["slot"]
            require(
                int(get("partition-size:" + dest), 0) >= plan["partitions"][n], "Too small: " + dest
            )
        names.append((n, dest))
    return names


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--apply", action="store_true", help="interactive physical write, irreversible"
    )
    parser.add_argument("--serial", help="explicit bootloader device for --apply")
    args = parser.parse_args()
    plan = validate()
    print("Verified files only. Not a boot test.", plan["product"], plan["slot"])
    print("Experimental. Do not use on a daily device. Shared super overwrites BOTH slot layouts.")
    if not args.apply:
        return
    require(args.serial and sys.stdin.isatty(), "Explicit serial and local terminal required")

    def fast(*args2):
        return subprocess.run(
            ["fastboot", "-s", args.serial, *args2],
            capture_output=True,
            text=True,
            errors="replace",
            check=True,
            timeout=1800,
        )

    def get(key):
        p = fast("getvar", key)
        vals = re.findall(
            r"(?im)^\s*(?:\(bootloader\)\s*)?" + re.escape(key) + r":\s*(\S+)\s*$",
            p.stdout + "\n" + p.stderr,
        )
        require(len(vals) == 1, "Cannot verify " + key)
        return vals[0]

    names = preflight(plan, get)
    print("Target stock base required:", plan["base"])
    print("Will replace", ", ".join(d for _, d in names))
    print("May lose root, data, telephony or boot. No fallback slot. No automatic restore.")
    print(
        "Verify exact firmware, no OTA/snapshot merge, full offline backup, NV and radio backups, and recovery method before proceeding."
    )
    phrase = "WRITE " + plan["product"] + " " + plan["slot"].upper() + " BACKUPS VERIFIED"
    require(input("Type " + phrase + " to continue: ") == phrase, "Cancelled")
    require(validate() == plan, "Package changed after confirmation")
    require(names == preflight(plan, get), "Device changed")
    for name, dest in names:
        print("Writing", dest, flush=True)
        fast("flash", dest, str(HERE / "images" / (name + ".img")))
    print("Stopped in bootloader. No reboot, slot change, wipe or relock requested.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, EOFError, subprocess.SubprocessError) as exc:
        sys.exit(
            "STOP: "
            + str(exc)
            + ". If writing started, keep bootloader open. No automatic retries."
        )
