from datetime import datetime, timezone

import numpy as np
import pytest

from mfg_contracts import TraceRef
from mfg_traces import TraceError, TraceStore

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
REF = TraceRef(trace_id="R1-T", run_id="R1", tool_id="T/1", sensors=("a", "b"), n_samples=5,
               sample_period_s=1.0, started_at=T0, uri="sim://T/1/traces/R1")


@pytest.mark.parametrize("on_disk", [False, True])
def test_put_get_and_refusals(tmp_path, on_disk):
    store = TraceStore(tmp_path if on_disk else None)
    data = np.arange(10.0).reshape(2, 5)
    assert not store.has(REF)
    with pytest.raises(TraceError, match="no samples"):
        store.get(REF)
    store.put(REF, data)
    store.put(REF, data)                       # same samples again is fine
    assert np.array_equal(store.get(REF), data)
    assert np.array_equal(store.sensor(REF, "b"), data[1])
    with pytest.raises(TraceError, match="different samples"):
        store.put(REF, data + 1)
    with pytest.raises(TraceError, match="shape"):
        store.put(REF, data[:, :4])
    with pytest.raises(TraceError, match="no sensor"):
        store.sensor(REF, "c")
    got = store.get(REF)
    got[0, 0] = 99
    assert store.get(REF)[0, 0] == 0, "readers get a copy"


def test_traces_on_disk_survive_a_new_store(tmp_path):
    TraceStore(tmp_path).put(REF, np.ones((2, 5)))
    assert np.array_equal(TraceStore(tmp_path).get(REF), np.ones((2, 5)))
    assert not list(tmp_path.rglob("*.tmp.npy"))
