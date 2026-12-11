"""The only module that writes files (SP-9). Writes land in /tmp/gsc-ai/ or raise."""

from __future__ import annotations

import os
import re
from pathlib import Path

from . import constants

_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,128}$")


class FilesystemWriteBlocked(PermissionError):
    """Raised for any write outside the declared directory (SP-9)."""


def _base() -> Path:
    return Path(constants.TMP_DIR)


def safe_path(name: str) -> Path:
    """Resolve a plain file name inside the declared directory (SP-9)."""
    if not _NAME_RE.match(name) or name in (".", ".."):
        raise FilesystemWriteBlocked("file name not allowed")
    base = _base()
    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    real_base = base.resolve(strict=True)
    if base.is_symlink() or real_base != base.absolute():
        raise FilesystemWriteBlocked("declared directory is a symlink")
    target = real_base / name
    if target.is_symlink() or target.resolve().parent != real_base:
        raise FilesystemWriteBlocked("path escapes declared directory")
    return target


def write_text(name: str, text: str) -> Path:
    """Write `text` to /tmp/gsc-ai/<name>, refusing to follow symlinks (SP-9)."""
    target = safe_path(name)
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(target, flags, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)
    return target
