"""Check tools offline. Download or repair only on explicit request, without running them."""

import argparse
import hashlib
import io
import json
import os
import stat
import sys
import tarfile
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
PIN = json.loads((HERE / "tools.json").read_text("utf8"))
DNA = (
    "https://raw.githubusercontent.com/ColdWindScholar/D.N.A3/"
    "b9dff5b871fd761399579f606dfa711571c43402/local/bin/Windows/AMD64/"
)
AVB = (
    "https://raw.githubusercontent.com/LineageOS/android_external_avb/"
    "50e708c56ad5c766b53a6401d18fb33d14cacdd4/avbtool.py"
)
GO = (
    "https://github.com/ssut/payload-dumper-go/releases/download/2.1.0/"
    "payload-dumper-go_2.1.0_windows_amd64.tar.gz"
)
ARCHIVE = "45483c54bdd9219b8dcdb757256e7ce7a2bf9552d0e43f32e03389a1f0c55b15"
LIMIT = 32 << 20
URLS = {
    "avbtool.py": AVB,
    "payload-dumper-go.exe": GO,
    "lpmake.exe": DNA + "lpmake.exe",
    "mkfs.erofs.exe": DNA + "mkfs.erofs.exe",
    "extract.erofs.exe": DNA + "extract.erofs.exe",
    "cygwin1.dll": DNA + "cygwin1.dll",
}
if PIN.keys() != URLS.keys():
    sys.exit("Unexpected file list in tools.json / 工具清单异常，请重新获取完整源码")


@dataclass(frozen=True)
class Tool:
    state: str
    detail: str = ""


def linked(info):
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def check_file(path, expected):
    try:
        info = path.lstat()
        if linked(info) or not stat.S_ISREG(info.st_mode):
            return Tool("error", "Not a regular file or is a link / 不是普通文件或为链接")
        digest = hashlib.sha256()
        with path.open("rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                digest.update(chunk)
        actual = digest.hexdigest()
        if actual != expected:
            return Tool("mismatch", f"SHA-256 {actual} ≠ {expected}")
        return Tool("ok")
    except FileNotFoundError:
        return Tool("missing")
    except OSError as exc:
        return Tool("error", str(exc))


def check_tools(folder):
    """Report all six states, even if the selected directory does not yet exist."""
    if not str(folder).strip():
        raise ValueError("Select a tools folder / 请选择工具目录")
    folder = Path(folder)
    try:
        info = folder.lstat()
    except FileNotFoundError:
        return dict.fromkeys(PIN, Tool("missing"))
    if linked(info) or not stat.S_ISDIR(info.st_mode):
        raise ValueError(f"Expected a folder, not a file or link / 请选择非链接目录 · {folder}")
    return {name: check_file(folder / name, expected) for name, expected in PIN.items()}


def read(url, notify=None):
    if not url.startswith("https://"):
        raise ValueError("HTTPS required / 仅支持 HTTPS")
    with urllib.request.urlopen(url, timeout=40) as response:
        if not response.geturl().startswith("https://"):
            raise ValueError("HTTPS required / 仅支持 HTTPS")
        header = response.headers.get("Content-Length")
        total = int(header) if header and header.isdecimal() else None
        if total and total > LIMIT:
            raise ValueError("Download exceeds 32 MiB / 下载超过 32 MiB")
        content = bytearray()
        while chunk := response.read(64 << 10):
            if len(content) + len(chunk) > LIMIT:
                raise ValueError("Download exceeds 32 MiB / 下载超过 32 MiB")
            content.extend(chunk)
            if notify:
                notify(len(content), total)
        if total is not None and len(content) != total:
            raise ValueError(f"Incomplete download / 下载不完整 · {len(content)} / {total} B")
        return bytes(content)


def verify(data, expected, name):
    actual = hashlib.sha256(data).hexdigest()
    if actual != expected:
        raise ValueError(f"{name} · SHA-256 mismatch / 校验失败 · {actual} ≠ {expected}")


def fetch(name, notify=None):
    data = read(URLS[name], notify)
    if name == "payload-dumper-go.exe":
        verify(data, ARCHIVE, "payload archive")
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as t:
            member = t.getmember(name)
            if not member.isfile() or not 0 < member.size <= LIMIT:
                raise ValueError("Unexpected archive entry / 压缩包成员类型或大小异常")
            return t.extractfile(member).read()
    return data


def error_text(exc):
    reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
    message = f"{type(exc).__name__}: {exc}"
    if isinstance(exc, urllib.error.HTTPError):
        return f"HTTP {exc.code} · {exc.reason}"
    if isinstance(reason, TimeoutError):
        return "请求超时 / " + message
    if isinstance(exc, PermissionError):
        return "权限不足或文件被占用 / " + message
    if isinstance(exc, (urllib.error.URLError, ConnectionError)):
        return "网络连接失败 / " + message
    return message


def install(folder, action, notify=None, completed=None):
    """Retry only the requested category. Keep successful files if another tool fails."""
    wanted = {"download": "missing", "repair": "mismatch"}[action]
    before = check_tools(folder)
    folder = Path(folder)
    names = [name for name, item in before.items() if item.state == wanted]
    errors = {}
    if names:
        folder.mkdir(parents=True, exist_ok=True)
    for index, name in enumerate(names, 1):
        def progress(received, total, name=name, index=index):
            if notify:
                notify(name, index, len(names), received, total)

        try:
            progress(0, None)
            data = fetch(name, progress)
            verify(data, PIN[name], name)
            with tempfile.TemporaryDirectory(dir=folder) as stage:
                temp = Path(stage) / name
                temp.write_bytes(data)
                staged = check_file(temp, PIN[name])
                if staged.state != "ok":
                    raise ValueError("Staged file check failed / 临时文件校验失败 · " + staged.detail)
                path = folder / name
                if linked(folder.lstat()) or check_file(path, PIN[name]) != before[name]:
                    raise ValueError("Destination changed, recheck / 目标已变动，请重新检查")
                if action == "download":
                    os.link(temp, path)  # Never overwrite an existing file.
                else:
                    os.replace(temp, path)  # Same volume, verified before replacement.
        except Exception as exc:
            errors[name] = error_text(exc)
        if completed:
            completed(name, check_file(folder / name, PIN[name]), errors.get(name))
    return check_tools(folder), errors


def progress_text(name, index, count, received, total):
    size = f"{received / 1024:,.1f} KiB"
    if total:
        size += f" / {total / 1024:,.1f} KiB   {received / total:.0%}"
    return f"[{index}/{count}]  {name}   {size}"


def main():
    parser = argparse.ArgumentParser(description="Review THIRD_PARTY.md before downloading.")
    action = parser.add_mutually_exclusive_group(required=True)
    for name in ("check", "download", "repair"):
        action.add_argument("--" + name, action="store_const", dest="action", const=name)
    parser.add_argument("--folder", type=Path, default=HERE.parent / "tools")
    args = parser.parse_args()

    def progress(*event):
        print("\r" + progress_text(*event).ljust(85), end="", flush=True)

    try:
        if args.action == "check":
            result, errors = check_tools(args.folder), {}
        else:
            result, errors = install(args.folder, args.action, progress)
            print()
    except (ValueError, OSError) as exc:
        sys.exit(str(exc))
    for name, item in result.items():
        print(name, item.state, item.detail, errors.get(name, ""))
    return int(bool(errors) or any(item.state != "ok" for item in result.values()))


if __name__ == "__main__":
    sys.exit(main())
