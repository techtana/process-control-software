"""The OPC UA station adapter.

It implements the site runtime's equipment interface for a station that runs
by itself (an assembly or robot cell): units arrive and cycles finish on the
station's own schedule. So:

- ``next_lot()`` is always None, and ``autonomous`` is True: the runtime does
  not hand it lots; it pushes the released recipe with :meth:`process`.
- :meth:`process` writes the dispatched setpoints (and the recipe name, if a
  program node is mapped) only when they change.
- :meth:`poll` reads the cycle counter. For each finished cycle it reads the
  serial number, result, fault code and measured values, and returns shared
  records: the work order (``Lot``), the ``Unit``, a ``Run`` naming the unit,
  one ``TestResult`` per measured value plus one for the cycle result, and a
  ``Defect`` when the cycle was not OK.
- :meth:`set_hold` writes the hold node, so a hold placed at the site stops
  the station. The station's own logic must honour that bit.

Only the latest cycle's values can be read. If the counter moved by more than
one between polls, the cycles in between are lost; ``missed_cycles`` counts
them. Poll faster than the station's cycle time, or have the station buffer.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from mfg_contracts import Defect, Lot, Record, Run, TestResult, Unit

from .mapping import StationMapping


class StationError(ConnectionError):
    """The station could not be reached or answered unexpectedly."""


class OpcUaStation:
    autonomous = True

    def __init__(self, mapping: StationMapping, *, client_factory=None) -> None:
        self.mapping = mapping
        self.tool_id = mapping.tool_id
        self._client_factory = client_factory
        self._client = None
        self._ns: int | None = None
        self._last_counter: int | None = None
        self._dispatch = None
        self._written: dict[str, Any] = {}
        self._hold: bool | None = None
        self.missed_cycles = 0
        self.cycles = 0
        self._attempts: dict[tuple[str, str], int] = {}

    # ----- connection -----

    def _connect(self):
        if self._client is not None:
            return self._client
        client = None
        try:
            if self._client_factory is not None:
                client = self._client_factory(self.mapping.endpoint)
            else:
                from asyncua.sync import Client
                client = Client(self.mapping.endpoint, timeout=self.mapping.poll_timeout_s)
            client.connect()
            ns = client.get_namespace_index(self.mapping.namespace)
        except Exception as exc:              # noqa: BLE001 - report as a station error
            self._discard(client)
            raise StationError(f"{self.tool_id}: cannot connect to {self.mapping.endpoint}: "
                               f"{exc}") from exc
        self._client, self._ns = client, ns
        return client

    def close(self) -> None:
        client, self._client = self._client, None
        self._discard(client)

    @staticmethod
    def _discard(client) -> None:
        """Disconnect and stop the client's background thread, whatever state it is in.

        The OPC UA client runs its own event-loop thread; one left running keeps
        the process alive after everything else has finished."""
        if client is None:
            return
        try:
            client.disconnect()
        except Exception:                     # noqa: BLE001 - may not have connected
            pass
        stop = getattr(client, "_stop_own_tloop", None)
        if stop is not None:
            try:
                stop()
            except Exception:                 # noqa: BLE001
                pass

    def _node(self, identifier: str):
        return self._connect().get_node(f"ns={self._ns};{identifier}")

    def _read(self, identifier: str):
        return self._node(identifier).read_value()

    def _write(self, identifier: str, value) -> None:
        from asyncua import ua
        node = self._node(identifier)
        variant_type = node.read_data_type_as_variant_type()
        node.write_value(ua.DataValue(ua.Variant(value, variant_type)))

    def _guard(self, what: str, fn):
        try:
            return fn()
        except StationError:
            raise
        except Exception as exc:              # noqa: BLE001 - drop the link and report
            self.close()
            raise StationError(f"{self.tool_id}: {what} failed: {exc}") from exc

    # ----- equipment interface -----

    def next_lot(self):
        return None

    def process(self, dispatch) -> None:
        """Write the dispatched setpoints (and recipe name) if they changed."""
        def go():
            m = self.mapping
            for sp in m.setpoints:
                if sp.name in dispatch.setpoints:
                    value = float(dispatch.setpoints[sp.name])
                    if self._written.get(sp.node) != value:
                        self._write(sp.node, value)
                        self._written[sp.node] = value
            if m.program_node:
                program = f"{dispatch.recipe.recipe_id}@{dispatch.recipe.version}"
                if self._written.get(m.program_node) != program:
                    self._write(m.program_node, program)
                    self._written[m.program_node] = program
            self._dispatch = dispatch
        self._guard("writing the recipe", go)

    def set_hold(self, held: bool) -> None:
        """Tell the station to stop (True) or that it may run (False)."""
        if self.mapping.hold_node is None or self._hold == held:
            return
        self._guard("writing the hold", lambda: self._write(self.mapping.hold_node, bool(held)))
        self._hold = held

    def poll(self, now: datetime) -> list[Record]:
        return self._guard("reading the cycle", lambda: self._poll(now))

    def samples(self, ref):
        raise StationError(f"{self.tool_id} does not report sensor traces")

    # ----- cycles -----

    def _poll(self, now: datetime) -> list[Record]:
        counter = int(self._read(self.mapping.counter))
        if self._last_counter is None or counter < self._last_counter:
            # First contact, or the station's counter was reset: start from here.
            self._last_counter = counter
            return []
        if counter == self._last_counter:
            return []
        self.missed_cycles += counter - self._last_counter - 1
        self._last_counter = counter
        self.cycles += 1
        return self._cycle_records(counter, now)

    def _cycle_records(self, counter: int, now: datetime) -> list[Record]:
        m = self.mapping
        serial = str(self._read(m.serial)).strip()
        if not serial:
            raise StationError(f"{self.tool_id}: cycle {counter} finished without a serial number")
        ok = bool(self._read(m.result))
        fault = str(self._read(m.fault_code)).strip() if m.fault_code else ""
        work_order = (str(self._read(m.work_order_node)).strip() if m.work_order_node else "") \
            or m.default_work_order
        seconds = float(self._read(m.cycle_time)) if m.cycle_time else 0.0
        values = {mv.name: float(self._read(mv.node)) for mv in m.measurements}
        used = {sp.name: float(self._read(sp.node)) for sp in m.setpoints}

        d = self._dispatch
        if d is not None:
            recipe_id, version = d.recipe.recipe_id, d.recipe.version
            recommended = {k: float(d.setpoints.get(k, used[k])) for k in used}
            adjustment_id = d.adjustment.adjustment_id if d.adjustment is not None else None
            context = {}
        else:
            recipe_id, version, recommended, adjustment_id = m.default_recipe, 1, dict(used), None
            context = {"recipe_source": "station"}
        ended = now.astimezone(timezone.utc)
        started = ended - timedelta(seconds=max(seconds, 0.0))
        run_id = f"{m.tool_id}-{ended:%Y%m%dT%H%M%S%f}-{counter}"
        records: list[Record] = [
            Lot(lot_id=work_order, product_id=m.product_id, created_at=ended),
            Unit(unit_id=serial, product_id=m.product_id, lot_id=work_order, created_at=ended),
            Run(run_id=run_id, lot_id=work_order, tool_id=m.tool_id, recipe_id=recipe_id,
                recipe_version=version, adjustment_id=adjustment_id,
                setpoints_recommended=recommended, setpoints_used=used,
                started_at=started, ended_at=ended, unit_ids=(serial,), context=context),
        ]
        for i, mv in enumerate(m.measurements):
            value = values[mv.name]
            limited = mv.lsl is not None or mv.usl is not None
            passed = ((mv.lsl is None or value >= mv.lsl) and (mv.usl is None or value <= mv.usl)) \
                if limited else ok
            records.append(TestResult(
                result_id=f"{run_id}-T{i + 1}", unit_id=serial, tool_id=m.tool_id,
                test_name=mv.name, passed=passed, value=value, lsl=mv.lsl, usl=mv.usl,
                unit=mv.unit, tested_at=ended, run_id=run_id,
                attempt=self._attempt(serial, mv.name)))
        records.append(TestResult(
            result_id=f"{run_id}-T0", unit_id=serial, tool_id=m.tool_id, test_name="cycle_ok",
            passed=ok, tested_at=ended, run_id=run_id, attempt=self._attempt(serial, "cycle_ok")))
        if not ok:
            records.append(Defect(defect_id=f"{run_id}-D", unit_id=serial, tool_id=m.tool_id,
                                  code=fault or "NOK", found_at=ended, run_id=run_id))
        return records

    def _attempt(self, serial: str, test: str) -> int:
        """1 for a serial's first cycle at this station, counting up on rework.

        Counted since the adapter started; after a restart a reworked unit's
        next cycle counts as attempt 1 again."""
        key = (serial, test)
        self._attempts[key] = self._attempts.get(key, 0) + 1
        return self._attempts[key]
