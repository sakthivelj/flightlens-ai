"""Checks against real flights and an independent reader (pymavlink's message loop, which MAVExplorer uses).

Run `python tests/fetch_real_logs.py` first. The logs belong to their owners, so they are downloaded, not stored here.
"""
from pathlib import Path

import numpy as np
import pytest
from pymavlink import DFReader

from app.analysis import analyse
from app.parsers import parse

LOGS = Path(__file__).parent / "real_logs"
BINARY = sorted(p for p in LOGS.glob("*") if p.suffix.lower() == ".bin")


def findings(name):
    if not (LOGS / name).exists():
        pytest.skip("real logs not downloaded")
    r, _ = analyse(parse(LOGS / name))
    assert not r["source"]["simulated"]
    return r, {f["rule_id"]: f["status"] for f in r["findings"]}


@pytest.mark.parametrize("path", BINARY, ids=lambda p: p.name)
def test_values_match_pymavlink(path):
    log = parse(path)
    want = {"ATT": ("Roll", "Pitch"), "BAT": ("Volt", "Curr"), "GPS": ("Lat", "Lng", "Spd", "HDop"), "VIBE": ("VibeX", "VibeZ")}
    seen = {(m, c): [] for m, cs in want.items() for c in cs}
    reader = DFReader.DFReader_binary(str(path))
    while m := reader.recv_match(type=list(want)):
        for c in want[m.get_type()]:
            seen[m.get_type(), c].append(getattr(m, c))
    reader.close()
    for (m, c), values in seen.items():
        if values:
            # Both hold every sample. Order can differ only between records with equal timestamps.
            np.testing.assert_allclose(np.sort(log.tables[m][c]), np.sort(values), rtol=1e-6, err_msg=f"{m}.{c}")


def test_crash_after_radio_failsafe():
    r, s = findings("mechanical_fail.log")
    assert s["EVT-001"] == "critical" and s["EVT-002"] == "warning"
    assert s["PWR-001"] == "warning"  # one sample at 4.62 V in a 1 Hz record, just before the crash


def test_brownout_in_flight():
    r, s = findings("tradheli_brownout.log")
    assert s["PWR-002"] == "critical" and r["source"]["vehicle_type"] == "Helicopter"
    assert s["BAT-002"] == "insufficient_data"  # it had no current sensor


def test_healthy_copter_flight():
    r, s = findings("tarot_x4_2024-08-05.bin")
    assert not {"critical", "warning"} & set(s.values())
    assert r["source"]["firmware_version"] == "V4.5.5" and r["source"]["board"] == "Pixhawk6X"
