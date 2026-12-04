"""Owns the one ``Site`` of this process and runs the automatic loop.

Every web request and every scheduler step takes the same lock, so the
single-threaded runtime never sees two callers at once.
"""

from __future__ import annotations

import logging
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable, Iterator

from mfg_contracts import JsonlLog, ToolDef
from mfg_runtime import SimEquipment, Site, ToolOnHold

from .config import ServiceConfig

log = logging.getLogger("mfg_service")


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def load_master_data(path) -> tuple[list[ToolDef], list[ToolDef]]:
    """Tools and facility assets from a JSON-lines file of ``ToolDef`` records.

    A tool type starting with ``facility:`` marks a facility asset.
    """
    tools, assets = [], []
    if path is None:
        return tools, assets
    for record in JsonlLog(path):
        if isinstance(record, ToolDef):
            (assets if record.tool_type.startswith("facility:") else tools).append(record)
    return tools, assets


def open_site(config: ServiceConfig, clock: Callable[[], datetime] = _utc_now) -> Site:
    tools, assets = load_master_data(config.master_data)
    equipment = []
    sim = None
    if config.equipment == "sim":
        from mfg_sim import build_line
        sim = build_line(seed=config.sim_seed, **dict(config.sim_options))
        if sim.tool.tool_id not in {t.tool_id for t in tools}:
            tools.append(sim.tool)
        equipment.append(SimEquipment(sim.line))
    elif config.equipment == "opcua":
        from mfg_opcua import OpcUaStation, load_mapping
        known = {t.tool_id for t in tools}
        for path in config.stations:
            mapping = load_mapping(path)
            if mapping.tool_id not in known:
                tools.append(mapping.tool_def())
                known.add(mapping.tool_id)
            equipment.append(OpcUaStation(mapping))
    site = Site(config.site_folder, tools, equipment=equipment, facility_assets=assets,
                clock=clock)
    if sim is not None:
        done = site.collection.run_count(tool_id=sim.tool.tool_id)
        site.equipment[sim.tool.tool_id].fast_forward(done, sim.recipe)
    return site


@dataclass
class LoopHealth:
    started_at: datetime | None = None
    last_tick: datetime | None = None
    last_error: str | None = None
    errors: int = 0
    dispatched: int = 0
    skipped_on_hold: int = 0
    next_dispatch: dict = field(default_factory=dict)


class Runner:
    def __init__(self, site: Site, config: ServiceConfig,
                 clock: Callable[[], datetime] = _utc_now) -> None:
        self.site = site
        self.config = config
        self.clock = clock
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.health = LoopHealth()

    @contextmanager
    def locked(self) -> Iterator[Site]:
        with self._lock:
            yield self.site

    # ----- the loop -----

    def step(self) -> None:
        """One pass: collect, check facility sensors, dispatch what is due."""
        now = self.clock()
        with self._lock:
            try:
                self.site.tick(now)
                self.site.check_facility(now)
            except Exception as exc:          # noqa: BLE001 - keep the loop alive
                self._failed("collection", exc)
            for d in self.config.dispatch:
                key = (d.tool, d.recipe)
                due = self.health.next_dispatch.get(key, 0.0)
                if time.monotonic() < due:
                    continue
                self.health.next_dispatch[key] = time.monotonic() + d.every_seconds
                try:
                    if self.site.process_next(d.tool, d.recipe) is not None:
                        self.health.dispatched += 1
                except ToolOnHold as exc:
                    self.health.skipped_on_hold += 1
                    log.info("dispatch skipped: %s", exc)
                except Exception as exc:      # noqa: BLE001
                    self._failed(f"dispatch {d.tool}/{d.recipe}", exc)
            self.health.last_tick = now

    def _failed(self, what: str, exc: Exception) -> None:
        self.health.errors += 1
        self.health.last_error = f"{what}: {type(exc).__name__}: {exc}"
        log.exception("%s failed", what)

    def start(self) -> None:
        if self._thread is not None:
            return
        self.health.started_at = self.clock()
        self._stop.clear()

        def run():
            while not self._stop.is_set():
                self.step()
                self._stop.wait(self.config.tick_seconds)

        self._thread = threading.Thread(target=run, name="mfg-loop", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=30)
            self._thread = None

    @property
    def alive(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def close(self) -> None:
        """Stop the loop, collect what equipment has already reported, release the site."""
        self.stop()
        with self._lock:
            try:
                self.site.tick(self.clock())
            except Exception as exc:          # noqa: BLE001 - still release the folder
                self._failed("final collection", exc)
            for eq in self.site.equipment.values():
                if hasattr(eq, "close"):
                    eq.close()
            self.site.close()
