"""Tiny JSON file store for the to-do list, notes and tokens (data/*.json)."""
from __future__ import annotations

import asyncio
import itertools
import json
import os
import weakref
from pathlib import Path
from typing import Any

# One lock per file, shared by every JsonStore that points at it. (Stores are made fresh for each request,
# so a lock kept on the store itself would protect nothing.) Kept per event loop, because a lock belongs to one.
_LOCKS: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, dict[str, asyncio.Lock]]" = weakref.WeakKeyDictionary()
_TMP_COUNT = itertools.count()


def lock_for(path: Path) -> asyncio.Lock:
    """The lock that guards this file (call from inside the running event loop)."""
    locks = _LOCKS.setdefault(asyncio.get_running_loop(), {})
    return locks.setdefault(os.path.abspath(path), asyncio.Lock())


def write_private(path: Path, text: str, mode: int = 0o600) -> None:
    """Write a file so a power cut leaves either the old one or the new one, never half of each."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{next(_TMP_COUNT)}.tmp")  # unique, so two writers never share it
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


class JsonStore:
    def __init__(self, path: Path, default: Any):
        self.path = path
        self.default = default

    def read(self) -> Any:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError):
            return json.loads(json.dumps(self.default))

    def write(self, data: Any) -> None:
        write_private(self.path, json.dumps(data, indent=1, ensure_ascii=False))  # notes, messages and sign-ins: this account only

    async def update(self, fn) -> Any:
        """Read-modify-write under the file's lock. fn(data) returns the new data."""
        async with lock_for(self.path):
            data = fn(self.read())
            self.write(data)
            return data
