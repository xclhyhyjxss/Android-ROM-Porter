"""Separate process rooted in a private, disposable run directory."""

import json
import shutil
import sys
from pathlib import Path

from exports import export_slot
from inspect_rom import REPORT, ROOT, check, digest, evaluate, prepare, step


def snapshot():
    return {
        p.relative_to(ROOT).as_posix(): digest(p)
        for name in ("target", "donor", "stock", "06_reports")
        for p in (ROOT / name).rglob("*")
        if p.is_file()
    }


def scan(config):
    prepare(config)
    report = evaluate(config)
    if report["can_build"]:
        step("Recording the staged image set")
        report["snapshot"] = snapshot()
    else:
        report["snapshot"] = {}
    (ROOT / "review.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf8"
    )


def compile_rom(config, report):
    import pack
    import product
    import sign

    check(report["can_build"], "Compatibility checks blocked this build")
    check(report["snapshot"] == snapshot(), "Staged files changed. Analyze again.")
    fresh = evaluate(config)
    check(
        fresh["can_build"]
        and all(
            fresh[k] == report[k] for k in ("inputs", "plan", "modes", "slots", "custom", "options")
        ),
        "Compatibility or available storage changed",
    )
    target = report["inputs"]["target"]
    plan = report["plan"]
    step("Adapting product and checking EROFS readback")
    if "product" in plan:
        product.prepare(target, "mi_ext" in plan)
        for name in ("product", "mi_ext"):
            if name in plan:
                product.build(name)
    else:
        check("mi_ext" not in plan, "mi_ext requires product")
    step("Generating and verifying a temporary AVB chain")
    try:
        sign.main(plan)
    finally:
        sign.KEY.unlink(missing_ok=True)
    out = ROOT / "export"
    out.mkdir()
    results = {}
    for slot in report["slots"]:
        step("Packing and reading back slot " + slot.upper())
        pack.make(slot)
        shutil.copyfile(REPORT / f"port_{slot}_lp.json", out / f"port_{slot}_lp.json")
        image = pack.PKG / f"port_{slot}/super.img"
        results.update(export_slot(report, slot, image, config["compressed"]))
        image.unlink()
    (out / "artifacts.json").write_text(json.dumps(results, indent=2))
    if (REPORT / "product_changes.json").is_file():
        shutil.copyfile(REPORT / "product_changes.json", out / "product_changes.json")
    (out / "SHA256SUMS.txt").write_text(
        "".join(meta["sha256"] + "  " + name + "\n" for name, meta in results.items())
    )
    report.pop("snapshot")
    (out / "analysis.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf8"
    )
    (out / "READ-FIRST.txt").write_text(
        "EXPERIMENTAL. Do not flash. Offline checks do not establish bootability.\n"
        "Shared super replaces both slot layouts. No automatic fallback. Back up the device, NV, radio and personal data.\n"
        "Lite and custom ZIPs are image sets only. Inspect analysis.json and artifacts.json before use.\n"
        "实验包暂勿刷入。请离机备份字库、基带和个人数据。切槽无法恢复共享 super。",
        encoding="utf8",
    )


if __name__ == "__main__":
    config = json.loads(Path("request.json").read_text("utf8"))
    if sys.argv[1] == "scan":
        try:
            scan(config)
        except ValueError as exc:
            print("!! " + json.dumps(str(exc), ensure_ascii=False), flush=True)
            sys.exit(2)
    elif sys.argv[1] == "build":
        compile_rom(config, json.loads(Path("review.json").read_text("utf8")))
    else:
        sys.exit("Unknown operation")
