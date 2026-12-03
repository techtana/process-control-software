"""Append-only record logs.

A module keeps its state as a log of records. Nothing is ever edited or
removed: a change of state is a new record appended after the old one, so the
log is also the audit trail. A module rebuilds its state by reading the log
from the start.

Two logs are provided. ``MemoryLog`` is for tests. ``JsonlLog`` writes one
JSON record per line to a file and forces each record to disk before
returning. It assumes one writing process per file.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Iterator

from ._base import ContractError, Record


class MemoryLog:
    """A record log held in memory."""

    def __init__(self) -> None:
        self._records: list[Record] = []

    def append(self, *records: Record) -> None:
        """Append records. Several records given together are kept together."""
        for r in records:
            if not isinstance(r, Record):
                raise ContractError(f"only records can be logged, got {type(r).__name__}")
        self._records.extend(records)

    def __iter__(self) -> Iterator[Record]:
        return iter(tuple(self._records))

    def __len__(self) -> int:
        return len(self._records)


class JsonlLog(MemoryLog):
    """A record log stored as JSON lines in one file.

    Existing records are read when the log is opened. A line that cannot be
    read stops the load with an error naming the line; a damaged log is never
    skipped over silently.
    """

    def __init__(self, path: str | os.PathLike) -> None:
        super().__init__()
        # Imported here: the package's __init__ imports this module.
        from . import record_from_dict
        self.path = Path(path)
        if self.path.exists():
            with self.path.open("r", encoding="utf-8") as fh:
                for number, line in enumerate(fh, start=1):
                    if not line.strip():
                        continue
                    try:
                        self._records.append(record_from_dict(json.loads(line)))
                    except (ValueError, TypeError, KeyError, AttributeError) as exc:
                        raise ContractError(
                            f"{self.path}: line {number} is not a valid record: {exc}") from exc

    def append(self, *records: Record) -> None:
        for r in records:
            if not isinstance(r, Record):
                raise ContractError(f"only records can be logged, got {type(r).__name__}")
        if not records:
            return
        # One write for the whole group, so records that belong together are
        # either all on disk or none are.
        text = "".join(json.dumps(r.to_dict(), sort_keys=True) + "\n" for r in records)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        self._records.extend(records)
