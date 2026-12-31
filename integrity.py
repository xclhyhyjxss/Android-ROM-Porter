"""Offline ECDSA P-256 verification for the signed desktop startup notice."""

import base64
import hashlib
import os
import re
import subprocess
import tempfile
from pathlib import Path

PUBLIC_KEY = b"""-----BEGIN PUBLIC KEY-----
MFkwEwYHKoZIzj0CAQYIKoZIzj0DAQcDQgAEzKDBVimquvYdFTFGd6A1MImPv/lE
GsDsfXF0Ic2FwOWlKMT0G7ytYEwQibCdaWPRrXdRyPXrfzhasspTrSBaDw==
-----END PUBLIC KEY-----
"""

# Bind the download sources and the tested pins to this signed verifier.
TOOL_SOURCES = {
    "tools.json": "47a7dd9460e8244cd264773f4acecfdbb32e7e3581b6a2a483356243a040e7eb",
    "fetch_tools.py": "69bafe7cbddd2666a525c5c331ca56bcafb3bcf9591f668f9ce583e842d27ecb",
}


class IntegrityError(RuntimeError):
    """A signed component is missing, changed, or could not be verified."""


def startup_payload(root):
    """Return the signed bytes and the display text from the same read of the documents."""
    # Universal newlines keep Git's LF/CRLF conversions out of the signature.
    def read(name):
        return (root / name).read_text(encoding="utf-8-sig")

    for name, expected in TOOL_SOURCES.items():
        if hashlib.sha256(read(name).encode("utf8")).hexdigest() != expected:
            raise IntegrityError(f"完整性校验失败，{name} 已更改，请重新获取完整源码。")

    blocks = []
    for name in ("README.md", "README.zh-CN.md"):
        title, block, _ = read(name).split("\n\n", 2)
        if not re.fullmatch(r"# [^\n<>]+", title):
            raise ValueError("Invalid heading")
        blocks.append(block)
    match = re.fullmatch(r"> \[(https://[^\]\n]+)\]\(\1\)([^\n]+)\n>\n> ([^\n]+)", blocks[0])
    if not match or blocks[0] != blocks[1]:
        raise ValueError("Invalid startup notice")
    url, caption, message = match.groups()
    # Bind the rendering code and verifier as well as the exact visible Markdown.
    components = (read("ui.py"), read("porter.py"), read("integrity.py"), blocks[0])
    payload = b"Android-ROM-Porter/startup/v1\0" + b"".join(
        hashlib.sha256(part.encode("utf8")).digest() for part in components
    )
    return payload, f"{url}{caption}\n{message}"


def verify_startup(root):
    """Fail closed without accessing any firmware, phone, or network."""
    openssl = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Git/usr/bin/openssl.exe"
    if not openssl.is_file():
        raise IntegrityError("完整性校验失败，请检查 Git for Windows 的 OpenSSL 安装。")
    try:
        payload, notice = startup_payload(root)
        signature = base64.b64decode((root / "startup.sig").read_bytes().strip(), validate=True)
        # OpenSSL dgst expects filenames. Only public verification material is staged.
        with tempfile.TemporaryDirectory() as temp:
            (Path(temp) / "public.pem").write_bytes(PUBLIC_KEY)
            (Path(temp) / "notice.der").write_bytes(signature)
            subprocess.run(
                [openssl, "dgst", "-sha256", "-verify", "public.pem", "-signature", "notice.der"],
                cwd=temp,
                input=payload,
                capture_output=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                timeout=10,
                check=True,
            )
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise IntegrityError("完整性校验失败，请从官方仓库重新获取完整源码。") from exc
    return notice
