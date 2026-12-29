"""Optional, explicit network setup only. Does not download ROMs or execute tools."""

import hashlib
import io
import json
import os
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
PIN = json.loads((HERE / "pudding.json").read_text("utf8"))["tools"]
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


def read(url):
    with urllib.request.urlopen(url, timeout=40) as response:
        if not response.geturl().startswith("https://"):
            raise ValueError("HTTPS required")
        content = response.read(32 << 20)
        if response.read(1):
            raise ValueError("Download too large")
        return content


def verify(data, expected, name):
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError("SHA-256 mismatch. Stop and check upstream version: " + name)


def fetch(name):
    if name == "payload-dumper-go.exe":
        data = read(GO)
        verify(data, ARCHIVE, "payload archive")
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as t:
            member = t.getmember(name)
            if not member.isfile() or member.size > 32 << 20:
                raise ValueError("Unexpected archive entry")
            return t.extractfile(member).read()
    return read(AVB if name == "avbtool.py" else DNA + name)


def setup(folder):
    folder.mkdir(parents=True, exist_ok=True)
    for name, expected in PIN.items():
        path = folder / name
        if path.exists():
            verify(path.read_bytes(), expected, name)
            print("Verified", name, flush=True)
            continue
        print("Fetching", name, flush=True)
        data = fetch(name)
        verify(data, expected, name)
        with tempfile.TemporaryDirectory(dir=folder) as stage:
            temp = Path(stage) / name
            temp.write_bytes(data)
            os.link(temp, path)
    print("Tool hashes match. Install Git for Windows separately for OpenSSL.")


if __name__ == "__main__":
    if sys.argv[1:] != ["--download"]:
        sys.exit("Review THIRD_PARTY.md first. To download run: py -3 fetch_tools.py --download")
    setup(HERE.parent / "tools")
