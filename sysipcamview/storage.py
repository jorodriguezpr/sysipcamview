# Copyright 2026 Jose Rodriguez Arroyo
# SPDX-License-Identifier: Apache-2.0
"""Recording retention: delete old recordings by age and by total size."""
from __future__ import annotations

import os
import time
from pathlib import Path

RECORDING_EXT = (".mkv", ".mov")


def recordings(folder: Path) -> list[Path]:
    if not folder.exists():
        return []
    return [p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in RECORDING_EXT]


def usage(folder: Path) -> tuple[int, int]:
    """(file count, total bytes)."""
    files = recordings(folder)
    return len(files), sum(_size(p) for p in files)


def cleanup(folder: Path, days: int, max_gb: float, busy: set[str] | None = None) -> list[Path]:
    """Delete recordings older than `days` and then the oldest until total <= max_gb.

    Files in `busy` (being written) are never touched. Returns deleted paths.
    """
    busy = {os.path.normcase(os.path.abspath(b)) for b in (busy or set()) if b}
    files = [p for p in recordings(folder) if os.path.normcase(str(p.resolve())) not in busy]
    files.sort(key=_mtime)
    deleted: list[Path] = []
    if days and days > 0:
        cutoff = time.time() - days * 86400
        for p in list(files):
            if _mtime(p) < cutoff and _remove(p):
                deleted.append(p)
                files.remove(p)
    if max_gb and max_gb > 0:
        limit = int(max_gb * 1024 ** 3)
        total = sum(_size(p) for p in recordings(folder))
        for p in list(files):
            if total <= limit:
                break
            sz = _size(p)
            if _remove(p):
                deleted.append(p)
                total -= sz
    return deleted


def _mtime(p: Path) -> float:
    try:
        return p.stat().st_mtime
    except OSError:
        return 0.0


def _size(p: Path) -> int:
    try:
        return p.stat().st_size
    except OSError:
        return 0


def _remove(p: Path) -> bool:
    try:
        p.unlink()
        return True
    except OSError:
        return False
