"""An exclusive lock on a site folder, so only one process writes its logs."""

from __future__ import annotations

import os
from pathlib import Path


class SiteLocked(RuntimeError):
    """Another process already has this site folder open."""


class SiteLock:
    """Held from ``acquire`` until ``release`` (or process exit).

    Uses the operating system's file locking, so a lock left by a crashed
    process is released automatically when that process ends.
    """

    def __init__(self, folder: Path) -> None:
        self.path = Path(folder) / "site.lock"
        self._fh = None

    def acquire(self) -> None:
        fh = open(self.path, "a+")
        try:
            if os.name == "nt":
                import msvcrt
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            fh.close()
            raise SiteLocked(f"{self.path.parent} is already open in another process") from None
        fh.seek(0)
        fh.truncate()
        fh.write(str(os.getpid()))
        fh.flush()
        self._fh = fh

    def release(self) -> None:
        if self._fh is None:
            return
        try:
            if os.name == "nt":
                import msvcrt
                self._fh.seek(0)
                msvcrt.locking(self._fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self._fh.fileno(), fcntl.LOCK_UN)
        finally:
            self._fh.close()
            self._fh = None

    @property
    def held(self) -> bool:
        return self._fh is not None
