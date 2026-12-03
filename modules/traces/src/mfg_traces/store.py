"""Storage for sensor traces (the bulk path).

Traces are large and slow to process, so they never travel inside records.
The tool reports a ``TraceRef``; the samples go here, keyed by that
reference's ``uri``. Readers get them back by the same reference.

With a folder, each trace is one ``.npy`` file and survives restarts. Without
one, traces are kept in memory, which is for tests.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

import numpy as np

from mfg_contracts import TraceRef


class TraceError(ValueError):
    """A trace was refused or could not be found."""


class TraceStore:
    def __init__(self, folder: str | os.PathLike | None = None) -> None:
        self.folder = None if folder is None else Path(folder)
        self._memory: dict[str, np.ndarray] = {}

    def _path(self, ref: TraceRef) -> Path:
        digest = hashlib.sha256(ref.uri.encode("utf-8")).hexdigest()[:16]
        safe_tool = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in ref.tool_id)
        return self.folder / safe_tool / f"{digest}.npy"

    def put(self, ref: TraceRef, samples) -> None:
        """Store the samples behind ``ref``; shape must be (sensors, samples).

        Storing the same samples again is allowed; different samples under an
        existing reference are refused.
        """
        data = np.asarray(samples, dtype=float)
        expected = (len(ref.sensors), ref.n_samples)
        if data.shape != expected:
            raise TraceError(f"trace {ref.trace_id!r} has shape {data.shape}; "
                             f"its reference says {expected}")
        if self.has(ref):
            if not np.array_equal(self.get(ref), data, equal_nan=True):
                raise TraceError(f"trace {ref.trace_id!r} is already stored with different samples")
            return
        if self.folder is None:
            self._memory[ref.uri] = data.copy()
            return
        path = self._path(ref)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp.npy")
        np.save(tmp, data)
        os.replace(tmp, path)        # a trace is either complete on disk or absent

    def has(self, ref: TraceRef) -> bool:
        if self.folder is None:
            return ref.uri in self._memory
        return self._path(ref).exists()

    def get(self, ref: TraceRef) -> np.ndarray:
        if self.folder is None:
            try:
                return self._memory[ref.uri].copy()
            except KeyError:
                raise TraceError(f"no samples stored for trace {ref.trace_id!r}") from None
        path = self._path(ref)
        if not path.exists():
            raise TraceError(f"no samples stored for trace {ref.trace_id!r}")
        return np.load(path)

    def sensor(self, ref: TraceRef, name: str) -> np.ndarray:
        """One sensor's samples."""
        if name not in ref.sensors:
            raise TraceError(f"trace {ref.trace_id!r} has no sensor {name!r}")
        return self.get(ref)[ref.sensors.index(name)]
