import json
from pathlib import Path

import numpy as np
import pytest
from make_log import make

from app import spectrum
from app.analysis import Flight
from app.parsers import Log, parse

LOGS = Path(__file__).parent / "real_logs"
RATE = 1000.0


def analyse(tables, params=None, armed=((0.5, 59.5),)):
    log = Log(
        "test",
        {"EV": {"t": np.array([x for a in armed for x in a]), "Id": np.array([10, 11] * len(armed))}, **tables},
        60.0,
        params or {},
    )
    r = spectrum.analyse(Flight(log))
    assert len(json.dumps(r, allow_nan=False)) < 400_000
    for s in r["sources"]:
        assert 0 < len(s["freqs"]) <= 512 and all(len(s["psd"][a]) == len(s["freqs"]) for a in "xyz")
        g = s["spectrogram"]
        assert (
            len(g["t"]) <= 160
            and len(g["f"]) <= 128
            and len(g["db"]) == len(g["t"])
            and {len(row) for row in g["db"]} == {len(g["f"])}
        )
    return r


def signal(t, sines=((123.0, 2.0),), noise=0.1, seed=0):
    rng = np.random.default_rng(seed)
    return sum((a * np.sin(2 * np.pi * hz * t) for hz, a in sines), np.zeros(len(t))) + rng.normal(0, noise, len(t))


def raw(t, x, table="ACC", prefix="Acc"):
    n = len(t)
    return {
        table: {
            "t": t,
            "TimeUS": t * 1e6,
            "SampleUS": t * 1e6,
            "I": np.zeros(n),
            f"{prefix}X": x,
            f"{prefix}Y": signal(t, (), 0.1, 1),
            f"{prefix}Z": signal(t, (), 0.1, 2) - 9.8,
        }
    }


def batches(sines, count=24, size=1024, mul=100):
    """ISBH and ISBD tables as dataflash.py returns them, one accelerometer batch every two seconds."""
    head, rows = {k: [] for k in ("t", "N")}, {k: [] for k in ("t", "N", "seqno", "x", "y", "z")}
    for n in range(count):
        t0 = 2.0 + 2 * n
        t = t0 + np.arange(size) / RATE
        x = [np.round(signal(t, s, 0.05, 3 * n + i) * mul).astype("<i2") for i, s in enumerate((sines, (), ()))]
        head["t"].append(t0 + 1.1), head["N"].append(65530 + n if n < 6 else n - 6)  # the counter wraps
        for k in range(size // 32):
            rows["t"].append(t0 + 1.1 + k * 0.02), rows["N"].append(head["N"][-1]), rows["seqno"].append(k)
            for c, v in zip("xyz", x):
                rows[c].append(np.void(v[k * 32 : k * 32 + 32].tobytes()))
    h = {k: np.array(v) for k, v in head.items()}
    ones = np.ones(count)
    h |= {
        "type": 0 * ones,
        "instance": 0 * ones,
        "mul": mul * ones,
        "smp_cnt": size * ones,
        "smp_rate": RATE * ones,
        "TimeUS": h["t"] * 1e6,
        "SampleUS": (h["t"] - 1.1) * 1e6,
    }
    return {"ISBH": h, "ISBD": {k: np.array(v) for k, v in rows.items()}}


def test_power_equals_variance():
    rng = np.random.default_rng(1)
    x = rng.normal(5, 3, (400, 1024))
    p = spectrum.psd(x, RATE)
    assert p.mean(0).sum() * RATE / 1024 == pytest.approx(9, rel=0.02)
    t = np.arange(1024) / RATE
    p = spectrum.psd(2 * np.sin(2 * np.pi * 123 * t)[None], RATE)[0]
    assert p.sum() * RATE / 1024 == pytest.approx(2, rel=0.01)  # amplitude 2: variance 2
    assert p.argmax() * RATE / 1024 == pytest.approx(123, abs=1)


@pytest.mark.parametrize(
    "make_tables, source",
    [(lambda s: raw(np.arange(0, 60, 1 / RATE), signal(np.arange(0, 60, 1 / RATE), s)), "ACC[0]"), (batches, "ISBD")],
)
def test_finds_the_sines_and_nothing_else(make_tables, source):
    s = analyse(make_tables(((123.0, 2.0), (246.0, 0.5))))["sources"][0]
    assert s["source"] == source
    assert [(p["axis"], round(p["hz"])) for p in s["peaks"]] == [("x", 123), ("x", 246)]
    assert "not recorded" in s["peaks"][0]["note"] and "matches" not in s["peaks"][0]["note"]
    assert analyse(make_tables(()))["sources"][0]["peaks"] == []  # noise only


def test_scaling_of_batches():
    s = analyse(batches(((125.0, 2.0),)))["sources"][0]
    power = sum(10 ** (v / 10) for v in s["psd"]["x"]) * s["sample_hz"] / 1024
    assert power == pytest.approx(2 + 0.05**2, rel=0.03) and s["windows"] == 24


def test_motor_speed_is_only_named_when_it_was_measured():
    t = np.arange(0, 60, 1 / RATE)
    tables = raw(t, signal(t, ((100.0, 2.0), (200.0, 1.0), (330.0, 1.0))))
    te = np.arange(0, 60, 0.1)
    esc = {"ESC": {"t": te, "I": np.zeros(len(te)), "RPM": np.full(len(te), 6000.0)}}
    s = analyse(tables | esc)["sources"][0]
    notes = {round(p["hz"]): p["note"] for p in s["peaks"]}
    assert (
        notes[100] == "matches motor speed"
        and notes[200] == "matches 2 times motor speed"
        and "does not match" in notes[330].lower()
    )
    assert s["markers"] == [{"hz": 100.0, "label": "ESC 1 speed (ESC, median)"}]  # no outputs, so the motor is unknown


def test_markers_name_the_motor_not_the_esc():
    t = np.arange(0, 60, 1 / 200)
    te = np.tile(np.arange(0, 60, 0.1), 4)
    esc = np.repeat(np.arange(4), 600)
    k = np.argsort(te, kind="stable")
    tables = raw(t, signal(t, ()), "IMU") | {"ESC": {"t": te[k], "I": esc[k], "RPM": (3600.0 + 600 * esc)[k]}}
    tables["RCOU"] = {"t": t, **{f"C{i}": np.full(len(t), 1500.0) for i in range(1, 5)}}
    log = Log("test", {"EV": {"t": np.array([0.5, 59.5]), "Id": np.array([10, 11])}, **tables}, 60.0,
              {f"SERVO{i + 1}_FUNCTION": n for i, n in enumerate((36, 33, 34, 35))}, messages=[(0.0, "ArduCopter V4.5.7 (abcdef12)")])
    markers = spectrum.analyse(Flight(log))["sources"][0]["markers"]
    assert [(m["hz"], m["label"][:7]) for m in markers] == [(60, "Motor 4"), (70, "Motor 1"), (80, "Motor 2"), (90, "Motor 3")]


def test_alias_and_wide_speed_are_not_judged():
    note = lambda hz, rate, *speeds: spectrum._peak_note(hz, 0.4, rate, speeds, None)
    fast = (80.0, 80.0, 80.0)
    assert "could be motor speed, seen at a wrong" in note(20.0, 50.0, fast).lower()
    assert "above what these records can show" in note(12.0, 50.0, fast) and "loose part" not in note(12.0, 50.0, fast)
    for hz in (75, 100, 150, 190, 260, 333):
        assert "matches" not in note(hz, 1000.0, (60.0, 90.0, 120.0))
    assert "changed too much" in note(100.0, 1000.0, (60.0, 90.0, 120.0))
    assert note(100.0, 1000.0, (95.0, 100.0, 105.0)) == "matches motor speed"


@pytest.mark.parametrize(
    "option, imu, labels",
    [
        (4, True, ["IMU 1, before the filters", "IMU 1, after the autopilot's filters"]),
        (4, False, ["IMU 1, before the filters", "sensor set 2, filter state unknown"]),
        (3, True, ["IMU 1, before the filters", "IMU 1, after the autopilot's filters"]),
        (3, False, ["sensor set 1, filter state unknown", "sensor set 2, filter state unknown"]),
        (2, False, ["IMU 1, after the autopilot's filters", "IMU 2, after the autopilot's filters"]),
    ],
)
def test_batches_are_named_by_what_is_known(option, imu, labels):
    tables = batches(((123.0, 2.0),))
    tables["ISBH"]["instance"] = np.arange(24) % 2
    if imu:
        tables["IMU"] = {"t": np.array([1.0]), "I": np.array([0])}
    found = analyse(tables, {"INS_LOG_BAT_OPT": option})["sources"]
    assert [s["label"] for s in found] == [f"Accelerometer, {x}" for x in labels]


def test_gap_is_null_not_filled():
    t = np.arange(0, 60, 1 / RATE)
    keep = (t < 20) | (t > 35)
    g = analyse(raw(t[keep], signal(t)[keep]))["sources"][0]["spectrogram"]
    empty = [a for a, row in zip(g["t"], g["db"]) if row[0] is None]
    assert empty and all(19 < a < 36 for a in empty) and max(empty) - min(empty) > 12


def test_uneven_slow_or_short_data_is_refused():
    t = np.arange(0, 60, 1 / 100)
    uneven = np.sort(t + np.random.default_rng(0).uniform(-0.005, 0.005, len(t)))
    for times in (uneven, np.arange(0, 60, 1 / 25), np.arange(0, 60, 1 / RATE)[:3000]):
        r = analyse(raw(times, signal(times, ())))
        assert r["sources"] == [] and "not possible" in r["note"]
    assert analyse({})["sources"] == [] and "no batch sampler" in analyse({})["note"]
    assert "no flight" in analyse(raw(t, signal(t, ())), armed=())["note"]


def test_filtered_records_say_so():
    t = np.arange(0, 60, 1 / 200)
    x = raw(t, signal(t, ((30.0, 1.0),)), "IMU")
    del x["IMU"]["SampleUS"]
    r = analyse(x, {"INS_ACCEL_FILTER": 20.0})
    assert r["sources"][0]["source"] == "IMU[0]" and round(r["sources"][0]["peaks"][0]["hz"]) == 30
    assert "at most 100 Hz" in r["note"] and "20 Hz (INS_ACCEL_FILTER)" in r["note"]


def test_damaged_batches_are_left_out():
    tables = batches(((123.0, 2.0),))
    d, h = tables["ISBD"], tables["ISBH"]
    drop = np.ones(len(d["t"]), bool)
    drop[[5, 40]] = False  # two batches lose one record each
    tables["ISBD"] = {k: v[drop] for k, v in d.items()}
    h["mul"][4], h["smp_rate"][5] = 0, np.nan
    r = analyse(tables)
    assert r["sources"][0]["windows"] == 20 and "4 incomplete" in r["note"]
    tables["ISBD"]["seqno"][:] = 7
    assert analyse(tables)["sources"] == []
    t = np.arange(0, 60, 1 / RATE)
    x = signal(t)
    x[::5000], x[1::7000] = np.nan, np.inf
    assert round(analyse(raw(t, x))["sources"][0]["peaks"][0]["hz"]) == 123


def test_log_without_fast_data(tmp_path):
    make(tmp_path / "log.bin")
    assert spectrum.analyse(Flight(parse(tmp_path / "log.bin")))["sources"] == []


def test_real_batches():
    """This quad shakes most near 67 Hz, with a related peak near 34 Hz. What causes it was not measured."""
    path = LOGS / "tarot_x4_2024-08-05.bin"
    if not path.exists():
        pytest.skip("real logs not downloaded")
    f = Flight(parse(path))
    r = spectrum.analyse(f)
    assert len(json.dumps(r, allow_nan=False)) < 300_000
    assert [s["label"] for s in r["sources"]] == [
        f"{k}, IMU 1, {w}" for k in ("Accelerometer", "Gyro") for w in ("before the filters", "after the autopilot's filters")
    ]
    before, after = r["sources"][:2]
    assert before["sample_hz"] == 2025.1 and before["peaks"][0]["hz"] == pytest.approx(67, abs=1)
    assert after["peaks"][0]["level"] < before["peaks"][0]["level"] - 20  # the 10 Hz filter works
    assert not any("matches" in p["note"] for s in r["sources"] for p in s["peaks"])  # no RPM in this log
    # The autopilot's own FFT never left the lower end of its range, so it must not be drawn as a measurement.
    assert "FFT_MINHZ" in r["note"] and not any("FTN1" in m["label"] for m in before["markers"])
    windows = spectrum._from_batches(f)[0][0][5]
    assert np.linalg.norm(windows.mean((0, 2))) == pytest.approx(9.8, abs=0.3)  # gravity: the scaling is right
