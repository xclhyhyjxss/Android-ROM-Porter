"""Filename-only OTA options shared by the desktop and the isolated worker."""

import re

TYPES = ("oem", "vgc")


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
    if not isinstance(selection, dict) or not all(valid_name(k, v) for k, v in selection.items()):
        raise ValueError("附包文件名无效 / Invalid companion selection")
