"""Local orchestration for the Tk app. No phone access or network."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from integrity import verify_startup

APP = Path(__file__).resolve().parent
STARTUP_NOTICE = verify_startup(APP)
PIN = json.loads((APP / "tools.json").read_text("utf8"))
MODES = ("full", "lite", "custom")
CONSENT = ("firmware_rights", "full_backup", "radio_backup", "recovery", "experimental")


def sha(path):
    with path.open("rb") as f:
        h = hashlib.sha256()
        for data in iter(lambda: f.read(8 << 20), b""):
            h.update(data)
        return h.hexdigest()


def verify_tools(tools):
    for n, expected in PIN.items():
        file = tools / n
        if not file.is_file() or file.is_symlink() or sha(file) != expected:
            raise ValueError("Missing or unverified tool / 工具缺失或校验失败: " + n)


class FirmwareError(RuntimeError):
    """Expected scan failure with a message suitable for the desktop."""


def settings(target, donor, tools, output, slots, modes, custom, compressed, *,
             layout="", variants=None, target_only=False):
    from worker.ota_options import validate_selection

    variants = {} if variants is None else variants
    validate_selection(variants)
    if layout:
        file = Path(layout)
        if (file.name.lower() not in ("super.img", "super_layout.img") or file.is_symlink()
                or not file.is_file()):
            raise ValueError("请选择原厂布局文件 / Select super.img or super_layout.img")
        layout = str(file.resolve(strict=True))
    if (
        slots not in ("a", "b", "ab")
        or not modes
        or not set(modes) <= set(MODES)
        or len(set(modes)) != len(modes)
    ):
        raise ValueError("Invalid layout or output type")
    required = (target, tools, output) if target_only else (target, tools, output, donor)
    if any(not str(p).strip() for p in required):
        if target_only:
            raise ValueError("请选择目标 A、工具和输出目录 / Select target A, tools and output")
        raise ValueError("Select both input folders, tools and output / 请选齐四个目录")
    paths = [Path(p).resolve(strict=True) for p in required]
    if not all(p.is_dir() for p in paths):
        raise ValueError("Choose folders")
    target, tools, output = paths[:3]
    inputs = [target, tools, APP]
    if not target_only:
        donor = paths[3]
        inputs.append(donor)
    if not target_only and target.samefile(donor):
        raise ValueError("Use different input folders / 两个输入不能是同一目录")
    if any(output.is_relative_to(p) for p in inputs):
        raise ValueError("Choose a separate output folder outside the source and inputs")
    if isinstance(custom, str):
        custom = [n.strip() for n in custom.replace("，", ",").split(",") if n.strip()]
    if target_only or "custom" not in modes:
        custom = []
    if len(set(custom)) != len(custom) or any(
        not re.fullmatch("[a-zA-Z0-9_-]+", n) for n in custom
    ):
        raise ValueError("Invalid custom partition list. Enter names without .img")
    return dict(
        target=str(target),
        donor="" if target_only else str(donor),
        target_only=bool(target_only),
        tools=str(tools),
        output=str(output),
        slots=slots,
        modes=[] if target_only else list(modes),
        custom=list(custom),
        compressed=bool(compressed),
        layout=layout or "",
        variants=dict(variants),
    )


class Session:
    """One scan, at most one build. Temporary files never live under source or inputs."""

    def __init__(self, config):
        self.cfg = config.copy()
        self.folder = None
        self.report = None

    def close(self):
        if self.folder:
            # Windows can briefly keep a just-exited extractor or its DLL mapped.
            # Retry only the TemporaryDirectory belonging to this session.
            for delay in (0, 0.1, 0.25, 0.5, 1, 2):
                if delay:
                    time.sleep(delay)
                try:
                    self.folder.cleanup()
                except OSError as exc:
                    if delay == 2 or getattr(exc, "winerror", None) not in (5, 32, 33, 145, 267):
                        raise
                else:
                    self.folder = None
                    return

    def _run(self, operation, notify):
        verify_tools(self.work / "bin")
        git = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Git/usr/bin"
        if not (git / "openssl.exe").is_file():
            raise ValueError("Git for Windows OpenSSL required")
        env = dict(
            os.environ,
            PATH=str(git) + os.pathsep + os.environ["PATH"],
            PYTHONUTF8="1",
            PYTHONDONTWRITEBYTECODE="1",
            TEMP=str(self.work),
            TMP=str(self.work),
        )
        args = [
            sys.executable,
            "-E",
            "-s",
            "-B",
            "-X",
            "utf8",
            str(APP / "worker/build.py"),
            operation,
        ]
        with subprocess.Popen(
            args,
            cwd=self.work,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            text=True,
            encoding="utf8",
            errors="replace",
        ) as child:
            tail = []
            for line in child.stdout:
                if line.startswith(">> "):
                    notify(line.strip())
                tail = (tail + [line.rstrip()])[-12:]
            code = child.wait()
            if code == 2 and tail and tail[-1].startswith("!! "):
                raise FirmwareError(json.loads(tail[-1][3:]))
            if code:
                raise RuntimeError("\n".join(tail))

    def analyze(self, notify=print):
        self.close()
        verify_startup(APP)
        cfg = self.cfg
        output = Path(cfg["output"])
        tools = Path(cfg["tools"])
        verify_tools(tools)
        self.folder = tempfile.TemporaryDirectory(prefix=".porter-", dir=output)
        self.work = Path(self.folder.name)
        try:
            (self.work / "bin").mkdir()
            for name in PIN:
                shutil.copyfile(tools / name, self.work / "bin" / name)
            request = self.work / "request.json"
            request.write_text(json.dumps(cfg), encoding="utf8")
            self._run("scan", notify)
            review = self.work / "review.json"
            self.seal = (sha(request), sha(review))
            self.report = json.loads(review.read_text("utf8"))
            self.report.pop("snapshot")
            if not self.report["can_build"]:
                self.close()
            return self.report
        except BaseException:
            self.close()
            raise

    def build(self, ack, notify=print):
        if set(ack) != set(CONSENT) or not all(ack[k] is True for k in CONSENT):
            raise ValueError("Five acknowledgements required")
        return self._compile(notify)

    def _compile(self, notify=print):
        if not self.folder or not self.report or not self.report["can_build"]:
            raise ValueError("Analyze first / 请先完成兼容性检查")
        try:
            verify_startup(APP)
            if self.seal != (sha(self.work / "request.json"), sha(self.work / "review.json")):
                raise ValueError("Report or request changed")
            if json.loads((self.work / "request.json").read_text("utf8")) != self.cfg:
                raise ValueError("Session settings changed")
            notify(">> Rechecking all staged inputs")
            self._run("build", notify)
            out = self.work.parent / (
                "TEST-" + datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid4().hex[:6]
            )
            (self.work / "export").rename(out)
            return out
        finally:
            self.close()
