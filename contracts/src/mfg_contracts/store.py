"""Append-only record logs, and how modules look records up in them.

A module keeps its state as a log of records. Nothing is ever edited or
removed: a change of state is a new record appended after the old one, so the
log is also the audit trail.

Every log answers the same lookups, so a module never has to load a whole
log into memory:

    find(Type, **keys)      records of a type matching index fields, in order
    latest(Type, **keys)    the most recent such record
    count(Type, **keys)     how many
    current(Type, **keys)   the latest copy of each record (by its first index
                            field), filtered on that latest copy
    distinct(Type)          how many different records (by first index field)

Only the index fields listed in ``INDEX`` can be used as keys, so a lookup
is always cheap in the database store.

Three stores are provided:

- ``MemoryLog``: in memory, for tests. Lookups scan.
- ``JsonlLog``: one JSON line per record in a file, forced to disk per write;
  read whole on open. Lookups scan. Kept for small sites and for migration.
- ``SqliteStore`` / ``SqliteLog``: one SQLite database per site holding many
  named logs, with indexed lookups and nothing loaded at open. Use this for a
  real site.

All assume one writing process.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from enum import Enum
from pathlib import Path
from typing import Iterable, Iterator

from ._base import ContractError, Record

#: Index fields per record type, by type name. The first is the record's
#: identity: copies with the same first field are versions of one record.
INDEX: dict[str, tuple[str, ...]] = {
    "Lot": ("lot_id",),
    "Run": ("run_id", "lot_id", "tool_id", "recipe_id"),
    "Measurement": ("measurement_id", "lot_id", "run_id", "parameter"),
    "TraceRef": ("trace_id", "run_id", "tool_id"),
    "MaterialUse": ("run_id", "material_lot_id"),
    "ChangeRequest": ("change_id", "target_kind", "target_id", "status"),
    "RecipeVersion": ("recipe_id", "version", "status"),
    "RecipeAdjustment": ("adjustment_id", "tool_id", "recipe_id", "change_id"),
    "AdjustmentLimits": ("recipe_id", "change_id"),
    "Alarm": ("alarm_id", "source", "tool_id", "run_id"),
    "ControlLimits": ("chart_id", "change_id"),
    "Hold": ("hold_id", "tool_id"),
    "Ticket": ("ticket_id", "asset_id"),
    "UserAccount": ("user_id", "change_id"),
    "AccessDenied": ("actor", "action"),
    "ControllerSetting": ("tool_id", "recipe_id"),
    "ToolDef": ("tool_id",),
    "ParameterDef": ("name",),
    "FacilityReading": ("asset_id", "sensor"),
    "MaterialLot": ("material_lot_id", "supplier_id", "material_id"),
    "CertificateValue": ("material_lot_id", "parameter"),
    "QualityDisposition": ("disposition_id", "subject_id"),
    "Complaint": ("complaint_id",),
    "Unit": ("unit_id", "lot_id", "panel_id", "product_id"),
    "Assembly": ("parent_unit_id", "child_id", "run_id", "child_kind"),
    "TestResult": ("result_id", "unit_id", "tool_id", "test_name"),
    "Defect": ("defect_id", "unit_id", "tool_id", "code"),
    "UnitRun": ("unit_id", "run_id"),
}
_N = 4                                  # index columns in the database


def _key(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, Enum):
        return str(value.value)
    return str(value)


def index_of(record: Record) -> tuple[str | None, ...]:
    fields = INDEX.get(type(record).__name__, ())
    vals = [_key(getattr(record, f)) for f in fields]
    return tuple(vals + [None] * (_N - len(vals)))


def _positions(type_name: str, keys: dict) -> list[tuple[int, str]]:
    fields = INDEX.get(type_name, ())
    out = []
    for name, value in keys.items():
        if name not in fields:
            raise ContractError(f"{type_name} cannot be looked up by {name!r}; "
                                f"index fields are {list(fields)}")
        out.append((fields.index(name), _key(value)))
    return out


def _check(records) -> None:
    for r in records:
        if not isinstance(r, Record):
            raise ContractError(f"only records can be logged, got {type(r).__name__}")


class _Lookups:
    """Lookups by scanning, for stores that keep records in a list."""

    _records: list[Record]

    def _matching(self, type_, keys):
        name = type_.__name__
        pos = _positions(name, keys)
        for r in self._records:
            if type(r) is type_:
                idx = index_of(r)
                if all(idx[i] == v for i, v in pos):
                    yield r

    def find(self, type_, *, newest_first: bool = False, limit: int | None = None,
             **keys) -> list:
        found = list(self._matching(type_, keys))
        if newest_first:
            found.reverse()
        return found if limit is None else found[:limit]

    def latest(self, type_, **keys):
        found = self.find(type_, newest_first=True, limit=1, **keys)
        return found[0] if found else None

    def count(self, type_, **keys) -> int:
        return sum(1 for _ in self._matching(type_, keys))

    def current(self, type_, *, newest_first: bool = False, limit: int | None = None,
                **keys) -> list:
        pos = _positions(type_.__name__, keys)
        last: dict = {}
        order: list = []
        for r in self._records:
            if type(r) is type_:
                k = index_of(r)[0]
                if k not in last:
                    order.append(k)
                last[k] = r
        out = [last[k] for k in order if all(index_of(last[k])[i] == v for i, v in pos)]
        if newest_first:
            out.reverse()
        return out if limit is None else out[:limit]

    def distinct(self, type_) -> int:
        return len({index_of(r)[0] for r in self._records if type(r) is type_})


class MemoryLog(_Lookups):
    """A record log held in memory."""

    def __init__(self) -> None:
        self._records: list[Record] = []

    def append(self, *records: Record) -> None:
        """Append records. Several records given together are kept together."""
        _check(records)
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
        self.path = Path(path)
        if self.path.exists():
            for record in read_jsonl(self.path):
                self._records.append(record)

    def append(self, *records: Record) -> None:
        _check(records)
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


def read_jsonl(path: Path) -> Iterator[Record]:
    """Records from a JSON-lines log, one at a time."""
    from . import record_from_dict
    with Path(path).open("r", encoding="utf-8") as fh:
        for number, line in enumerate(fh, start=1):
            if not line.strip():
                continue
            try:
                yield record_from_dict(json.loads(line))
            except (ValueError, TypeError, KeyError, AttributeError) as exc:
                raise ContractError(f"{path}: line {number} is not a valid record: {exc}") from exc


class SqliteStore:
    """One SQLite database holding a site's named logs.

    Writes are durable when ``append`` returns (write-ahead log, full sync).
    The store is safe to call from several threads of one process, one call at
    a time; it is not meant for several processes.
    """

    def __init__(self, path: str | os.PathLike) -> None:
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._lock = threading.RLock()
        with self._lock:
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.execute("PRAGMA synchronous=FULL")
            self._db.execute(
                "CREATE TABLE IF NOT EXISTS records (seq INTEGER PRIMARY KEY AUTOINCREMENT, "
                "log TEXT NOT NULL, type TEXT NOT NULL, k1 TEXT, k2 TEXT, k3 TEXT, k4 TEXT, "
                "body TEXT NOT NULL)")
            for i in range(1, _N + 1):
                self._db.execute(f"CREATE INDEX IF NOT EXISTS ix_k{i} "
                                 f"ON records(log, type, k{i})")
            self._db.execute("CREATE INDEX IF NOT EXISTS ix_log ON records(log, type, seq)")

    def log(self, name: str) -> "SqliteLog":
        return SqliteLog(self, name)

    def logs(self) -> list[str]:
        with self._lock:
            return [r[0] for r in self._db.execute("SELECT DISTINCT log FROM records ORDER BY log")]

    def backup(self, dest: str | os.PathLike) -> None:
        """A consistent copy of the whole database, taken while it is in use."""
        Path(dest).parent.mkdir(parents=True, exist_ok=True)
        target = sqlite3.connect(str(dest))
        try:
            with self._lock:
                self._db.backup(target)
        finally:
            target.close()

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # ----- internal -----

    def _append(self, log: str, records: Iterable[Record]) -> None:
        rows = []
        for r in records:
            rows.append((log, type(r).__name__, *index_of(r),
                         json.dumps(r.to_dict(), sort_keys=True)))
        if not rows:
            return
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                self._db.executemany(
                    "INSERT INTO records (log, type, k1, k2, k3, k4, body) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)", rows)
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            self._db.execute("COMMIT")

    def _query(self, sql: str, params) -> list:
        from . import record_from_dict
        with self._lock:
            rows = self._db.execute(sql, params).fetchall()
        return [record_from_dict(json.loads(r[0])) for r in rows]

    def _scalar(self, sql: str, params) -> int:
        with self._lock:
            return int(self._db.execute(sql, params).fetchone()[0])


class SqliteLog:
    """One named log inside a ``SqliteStore``."""

    def __init__(self, store: SqliteStore, name: str) -> None:
        self.store = store
        self.name = name

    def append(self, *records: Record) -> None:
        _check(records)
        self.store._append(self.name, records)

    def __iter__(self) -> Iterator[Record]:
        """Every record in order, read in batches (never all at once)."""
        from . import record_from_dict
        last = 0
        while True:
            with self.store._lock:
                rows = self.store._db.execute(
                    "SELECT seq, body FROM records WHERE log = ? AND seq > ? "
                    "ORDER BY seq LIMIT 1000", (self.name, last)).fetchall()
            if not rows:
                return
            for _, body in rows:
                yield record_from_dict(json.loads(body))
            last = rows[-1][0]

    def __len__(self) -> int:
        return self.store._scalar("SELECT COUNT(*) FROM records WHERE log = ?", (self.name,))

    def _where(self, type_, keys, alias=""):
        pos = _positions(type_.__name__, keys)
        sql = f"{alias}log = ? AND {alias}type = ?"
        params: list = [self.name, type_.__name__]
        for i, v in pos:
            if v is None:
                sql += f" AND {alias}k{i + 1} IS NULL"
            else:
                sql += f" AND {alias}k{i + 1} = ?"
                params.append(v)
        return sql, params

    def find(self, type_, *, newest_first: bool = False, limit: int | None = None,
             **keys) -> list:
        where, params = self._where(type_, keys)
        sql = (f"SELECT body FROM records WHERE {where} ORDER BY seq "
               f"{'DESC' if newest_first else 'ASC'}")
        if limit is not None:
            sql += f" LIMIT {int(limit)}"
        return self.store._query(sql, params)

    def latest(self, type_, **keys):
        found = self.find(type_, newest_first=True, limit=1, **keys)
        return found[0] if found else None

    def count(self, type_, **keys) -> int:
        where, params = self._where(type_, keys)
        return self.store._scalar(f"SELECT COUNT(*) FROM records WHERE {where}", params)

    def current(self, type_, *, newest_first: bool = False, limit: int | None = None,
                **keys) -> list:
        where, params = self._where(type_, keys, alias="r.")
        sql = ("SELECT r.body FROM records r JOIN (SELECT k1, MAX(seq) AS last, "
               "MIN(seq) AS first FROM records WHERE log = ? AND type = ? GROUP BY k1) g "
               f"ON r.seq = g.last WHERE {where} ORDER BY g.first "
               f"{'DESC' if newest_first else 'ASC'}")
        if limit is not None:
            sql += f" LIMIT {int(limit)}"
        return self.store._query(sql, [self.name, type_.__name__, *params])

    def distinct(self, type_) -> int:
        return self.store._scalar(
            "SELECT COUNT(DISTINCT k1) FROM records WHERE log = ? AND type = ?",
            (self.name, type_.__name__))
