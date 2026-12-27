"""Position estimator and motor analysis: made-up logs with one known fault, damaged logs, and real flights."""
import json
import subprocess
import sys
import warnings
from pathlib import Path

import numpy as np
import pytest

from app import motors
from app.analysis import Flight, analyse
from app.parsers import dataflash, parse
from app.parsers.log import Log
from app.rules import RULES

LOGS = Path(__file__).parent / "real_logs"
T = np.arange(0, 60, 0.1)
PARAMS = {"AHRS_EKF_TYPE": 3, "FS_EKF_THRESH": 0.8, "FRAME_CLASS": 1, "FRAME_TYPE": 1, "MOT_PWM_MIN": 1000, "MOT_PWM_MAX": 2000,
          "MOT_SPIN_MAX": 0.95, "COMPASS_USE": 1, "COMPASS_USE2": 1, **{f"SERVO{i}_FUNCTION": 32 + i for i in range(1, 5)}}


def cores(t=T, n=2, **cols):
    """One record per core. A value of shape (n,) is per core, one of shape (time,) is the same for all cores."""
    tb = {"t": np.repeat(t, n), "C": np.tile(np.arange(n), len(t))}
    for c, v in cols.items():
        v = np.asarray(v, float)
        tb[c] = np.repeat(v, n) if v.shape == t.shape else v.ravel() if v.ndim == 2 else np.tile(np.broadcast_to(v, n), len(t))
    return tb


def instances(rows):
    """Tables of several instances, joined in time order."""
    tb = {c: np.concatenate([np.broadcast_to(r[c], r["t"].shape) for r in rows]) for c in rows[0]}
    order = np.argsort(tb["t"], kind="stable")
    return {c: v[order] for c, v in tb.items()}


def copter(**tables) -> Log:
    """A calm hover from 5 to 55 s with two EKF cores, two compasses, four motors and four ESCs."""
    zero = np.zeros(len(T))
    log = Log("test", {
        "ARM": {"t": np.array([5.0, 55.0]), "ArmState": np.array([1, 0])},
        "ATT": {"t": T, "Roll": zero, "Pitch": zero, "Yaw": zero, "DesRoll": zero, "DesPitch": zero, "DesYaw": zero},
        "XKF1": cores(PD=-10, VN=0, VE=0, VD=0), "BARO": {"t": T, "Alt": zero + 40, "CRt": zero},
        "XKF3": cores(IVN=0.1, IPN=0.1, IMX=2, IYAW=1, ErSc=0.1),
        "XKF4": cores(SV=0.2, SP=0.1, SH=0.1, SM=0.1, SVT=0, errRP=0.01, OFN=0, OFE=0, FS=0, TS=48, PI=0),
        "MAG": instances([{"t": T, "I": i, "MagX": 200.0 + 20 * i, "MagY": 0.0, "MagZ": 400.0, "Health": 1} for i in (0, 1)]),
        "RCOU": {"t": T, **{f"C{i}": zero + 1400 for i in range(1, 5)}},
        "MOTB": {"t": T, "FailFlags": zero + 2},
        "ESC": instances([{"t": T, "I": i, "RPM": 5000.0, "Temp": 40.0 + i, "Curr": 5.0, "Volt": 15.0, "Err": 0.0} for i in range(4)]),
    }, 60.0, dict(PARAMS), [(0.0, "ArduCopter V4.5.7 (abcdef12)")])
    log.tables.update(tables)
    return log


def run(log):
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        result, _ = analyse(log)
    json.dumps(result, allow_nan=False)
    return result, {f["rule_id"]: f for f in result["findings"] if f["category"] in ("ekf", "motors")}


def status(log, rule):
    return run(log)[1][rule]["status"]


def pulse(low, high, start, seconds):
    return np.where((T >= start) & (T < start + seconds), high, low)


# --- estimator --------------------------------------------------------------------------------


def test_healthy_flight():
    r, f = run(copter())
    assert {k: v["status"] for k, v in f.items()} == {
        **{f"EKF-00{i}": "normal" for i in range(1, 6)}, **{f"MOT-00{i}": "normal" for i in (1, 2, 3, 5)}, "MOT-004": "information"}
    m = {x["key"]: x["value"] for x in r["ekf"]}
    assert m["ekf"] == "EKF3" and m["ekf_cores"] == 2 and m["ekf_vel_max"] == 0.2 and m["ekf_tas_max"] is None
    assert m["ekf_baro_max"] == 0  # 10 m against 40 m is only a different zero height


@pytest.mark.parametrize("cols, expected", [
    ({"SM": pulse(0.1, 1.5, 20, 5)}, "warning"),  # one sensor refused for 5 s
    ({"SM": pulse(0.1, 1.5, 20, 0.3)}, "information"),  # a short peak
    ({"SM": pulse(0.1, 1.5, 20, 5), "SP": pulse(0.1, 1.5, 20, 5)}, "critical"),  # two at once: the failsafe combination
    ({"SM": np.stack([T * 0 + 0.1, T * 0 + 5], 1)}, "normal"),  # only the core that is not in use
    ({"SM": pulse(0.1, 1.5, 0, 4)}, "normal"),  # before arming
])
def test_ratios(cols, expected):
    base = dict(SV=0.2, SP=0.1, SH=0.1, SM=0.1, PI=0)
    assert status(copter(XKF4=cores(**{**base, **cols})), "EKF-001") == expected


def test_ratio_too_large_for_the_record():
    base = dict(SP=0.1, SH=0.1, SM=0.1, PI=0)
    r, f = run(copter(XKF4=cores(SV=pulse(0.1, -250, 20, 4), **base)))
    assert f["EKF-001"]["status"] == "critical" and "above 327" in f["EKF-001"]["evidence"][0]["text"]
    assert "too large for the record" in next(m["note"] for m in r["ekf"] if m["key"] == "ekf_vel_max")


@pytest.mark.parametrize("version, cols, expected, words", [
    ("V4.5.7", "V", "critical", "velocity ratio alone was at least twice"), ("V3.6.12", "V", "warning", ""),
    ("V3.5.7", "V", "warning", ""), ("V3.6.12", "VP", "critical", "In Copter 3.6 this triggers"), ("V3.5.7", "VP", "warning", ""),
    ("V3.5.7", "VM", "critical", "In Copter 3.5 this triggers"), ("", "V", "warning", ""), ("", "VM", "critical", "version is unknown")])
def test_failsafe_rule_of_each_version(version, cols, expected, words):
    ratios = {f"S{c}": pulse(0.1, 1.8, 20, 6) if c in cols else 0.1 for c in "VPM"}
    log = copter(XKF4=cores(SH=0.1, PI=0, **ratios))
    log.messages = [(0.0, f"ArduCopter {version} (abcdef12)")]
    if not version:
        log.messages, log.identity = [], {"firmware": "ArduCopter", "vehicle": "Multicopter"}
    f = run(log)[1]["EKF-001"]
    assert f["status"] == expected and words in f["technical"]
    assert version or "triggers" not in f["technical"]
    log.params["FLOW_TYPE"] = 1  # with optical flow, a high velocity ratio alone does not trigger it
    assert status(log, "EKF-001") == ("warning" if cols == "V" else expected)


def test_no_position_or_velocity_is_not_normal():
    assert status(copter(XKF4=cores(SV=0, SP=0, SH=0.1, SM=0.1, PI=0)), "EKF-001") == "insufficient_data"


def test_only_a_copter_gets_the_copter_failsafe_rule():
    log = copter(XKF4=cores(SM=pulse(0.1, 1.5, 20, 5), SP=pulse(0.1, 1.5, 20, 5), PI=0))
    log.messages = [(0.0, "ArduPlane V4.5.7 (abcdef12)")]
    assert status(log, "EKF-001") == "warning"


def test_core_change_and_the_ratio_of_the_new_core():
    pi = np.where(T < 30, 0, 1)
    f = run(copter(XKF4=cores(SV=np.stack([T * 0 + 0.1, T * 0 + 1.2], 1), SM=0.1, PI=pi)))[1]
    assert f["EKF-002"]["status"] == "warning" and f["EKF-002"]["evidence"][0]["t"] == pytest.approx(30)
    assert f["EKF-001"]["status"] == "warning"  # the second core was bad, and was in use from 30 s
    assert status(copter(XKF4=cores(SV=0.1, PI=np.where(T < 3, 0, 1))), "EKF-002") == "normal"  # before arming


@pytest.mark.parametrize("size, expected", [(20, "warning"), (1, "information")])
def test_position_reset(size, expected):
    f = run(copter(XKF4=cores(SV=0.1, PI=0, OFN=np.where(T < 25, 0, size), OFE=0)))[1]["EKF-003"]
    assert f["status"] == expected and f["evidence"][0]["t"] == pytest.approx(25)


@pytest.mark.parametrize("fs, ts, expected", [
    (0, 48, "normal"), (np.where(T < 20, 0, 2), 48, "critical"), (np.where(T < 20, 0, 4), 48, "warning"),
    (0, np.where(T < 20, 48, 48 + 1), "warning"), (0, 48 + 8, "information")])
def test_faults_and_timeouts(fs, ts, expected):
    assert status(copter(XKF4=cores(SV=0.1, PI=0, FS=fs, TS=ts)), "EKF-004") == expected


def test_compass():
    def mags(second, **first):
        a = {"t": T, "I": 0, "MagX": 200.0, "MagY": 0.0, "MagZ": 400.0, "Health": 1, **first}
        return copter(MAG=instances([a, {**a, "I": 1, **second}]))
    assert status(mags({"MagX": -200.0}), "EKF-005") == "warning"  # points the other way
    off = mags({"MagX": -200.0})
    off.params["COMPASS_USE2"] = 0
    assert status(off, "EKF-005") == "normal"  # not used by the autopilot
    assert status(mags({}, MagZ=1000.0), "EKF-005") == "warning"
    old = mags({})
    del old.tables["MAG"]["Health"]
    assert status(old, "EKF-005") == "insufficient_data"


def test_old_second_core_is_read():
    x = cores(n=1, SV=0.1, SM=0.1, PI=np.where(T < 30, 0, 1))
    del x["C"]
    log = copter(NKF4=x, NKF9={**x, "SV": x["SV"] * 12})
    log.params["AHRS_EKF_TYPE"] = 2
    r, f = run(log)
    assert next(m["value"] for m in r["ekf"] if m["key"] == "ekf_cores") == 2
    assert f["EKF-001"]["status"] == "warning" and f["EKF-001"]["evidence"][0]["source"] == "NKF4.SV"


# --- motors -----------------------------------------------------------------------------------


def test_layouts():
    # ArduPilot documentation, quad X: 1 front right CCW, 2 rear left CCW, 3 front left CW, 4 rear right CW.
    assert motors.places((1, 1)) == [(1, 1, 1), (-1, -1, 1), (-1, 1, -1), (1, -1, -1)]
    # Hexa X: 1 right CW, 2 left CCW, 3 front left CW, 4 rear right CCW, 5 front right CCW, 6 rear left CW.
    assert [(np.sign(x), np.sign(y), s) for x, y, s in motors.places((2, 1))] == [
        (1, 0, -1), (-1, 0, 1), (-1, 1, -1), (1, -1, 1), (1, 1, 1), (-1, -1, -1)]
    for key, (name, rows) in motors.LAYOUTS.items():
        x, y, spin = np.array(motors.places(key)).T
        assert len(rows) == {1: 4, 2: 6, 3: 8, 4: 8, 5: 6}[key[0]] and spin.sum() == 0, name
        assert abs(x.sum()) < 0.01 and abs(y.sum()) < 0.01 and abs(np.sum(x * spin) * np.sum(y * spin)) < 0.01, name


def test_unknown_frame_has_no_drawing():
    log = copter()
    log.params["FRAME_TYPE"] = 4  # V-tail, not copied
    m = run(log)[0]["motors"]
    assert m["layout"] is None and m["motors"][0]["x"] is None and m["motors"][0]["mean_pct"] == 40


def rcou(**cols):
    return {"t": T, **{f"C{i}": np.full(len(T), 1400.0) for i in range(1, 5)}, **cols}


@pytest.mark.parametrize("seconds, expected", [(3, "warning"), (0.4, "information"), (0, "normal")])
def test_saturation(seconds, expected):
    r, f = run(copter(RCOU=rcou(C3=pulse(1400, 1950, 20, seconds))))
    assert f["MOT-001"]["status"] == expected
    if expected == "warning":
        assert "Motor 3" in f["MOT-001"]["evidence"][0]["text"] and f["MOT-001"]["evidence"][0]["t"] == pytest.approx(20)
        assert r["motors"]["motors"][2]["saturated_pct"] == pytest.approx(6, abs=0.3)


def test_limit_unknown_without_the_range():
    log = copter()
    del log.params["MOT_PWM_MIN"]
    r, f = run(log)
    assert f["MOT-001"]["status"] == f["MOT-002"]["status"] == "insufficient_data"
    assert r["motors"]["motors"][0]["mean_pct"] is None


@pytest.mark.parametrize("cols, expected, words", [
    ({"C1": T * 0 + 1550, "C4": T * 0 + 1550}, "information", "side to side"),  # both right motors
    ({"C1": T * 0 + 1650, "C2": T * 0 + 1650}, "warning", "directions of rotation"),  # both CCW motors
])
def test_imbalance(cols, expected, words):
    f = run(copter(RCOU=rcou(**cols)))[1]["MOT-002"]
    assert f["status"] == expected and words in f["technical"]
    log = copter(RCOU=rcou(**cols))
    log.tables["ATT"]["Roll"] = T * 0 + 25  # not a hover
    assert status(log, "MOT-002") == "insufficient_data"


def test_thrust_loss():
    log = copter()
    log.messages.append((30.0, "Potential Thrust Loss (2)"))
    assert status(log, "MOT-003") == "critical"
    log = copter()
    del log.tables["MOTB"]
    assert status(log, "MOT-003") == "insufficient_data"
    log = copter()
    log.params["FLIGHT_OPTIONS"] = 1
    assert status(log, "MOT-003") == "insufficient_data"


def test_esc():
    esc = copter().tables["ESC"]
    def change(col, value, when=True):
        return copter(ESC={**esc, col: np.where((esc["I"] == 1) & when, value, esc[col])})
    f = run(change("RPM", 0, (esc["t"] > 20) & (esc["t"] < 23)))[1]["MOT-005"]
    assert f["status"] == "warning" and f["evidence"][0]["text"].startswith("Motor 2: speed reported as zero")
    f = run(change("RPM", 3500))[1]["MOT-005"]
    assert f["status"] == "warning" and f["simple"].startswith("Motor 2 turned slower")
    assert status(change("Temp", 150), "MOT-004") == "information"  # reported, never judged
    log = copter(EDT2={"t": T, "I": T * 0 + 3, "Status": np.where(T == 20, 2 + 16, 2)})
    assert status(log, "MOT-004") == "warning"
    log = copter()
    del log.tables["ESC"]
    f = run(log)[1]
    assert f["MOT-004"]["status"] == f["MOT-005"]["status"] == "insufficient_data"


def test_quadplane_counts_only_time_on_its_lift_motors():
    log = copter(QTUN={"t": T[(T > 10) & (T < 30)]}, RCOU=rcou(C1=pulse(1400, 2000, 40, 5)))
    log.messages = [(0.0, "ArduPlane V4.5.7 (abcdef12)")]
    log.params = {**{("Q_M" + k[3:] if k.startswith("MOT_") else k): v for k, v in log.params.items() if not k.startswith("FRAME")},
                  "Q_ENABLE": 1, "Q_FRAME_CLASS": 1, "Q_FRAME_TYPE": 1}
    r, f = run(log)
    assert r["source"]["vehicle_type"] == "VTOL" and f["MOT-001"]["status"] == "normal"
    assert r["motors"]["layout"]["name"] == "Quad X" and "20 s" in r["motors"]["note"]


# --- missing and damaged data -----------------------------------------------------------------


def test_nothing_recorded_is_never_normal():
    log = copter()
    for name in ("XKF1", "XKF3", "XKF4", "MAG", "RCOU", "MOTB", "ESC"):
        del log.tables[name]
    r, f = run(log)
    assert {x["status"] for x in f.values()} == {"insufficient_data"} and all(x["missing"] for x in f.values())
    assert r["motors"]["motors"] == [] and r["ekf"][0]["value"] is None


@pytest.mark.parametrize("name", ["XKF1", "XKF3", "XKF4", "MAG", "RCOU", "MOTB", "ESC", "ATT"])
def test_damaged_records(name):
    rng = np.random.default_rng(1)
    good = copter().tables[name]
    n = len(good["t"])
    for col in good.keys() - {"t"}:
        v = good[col].astype(float)
        for bad in (np.full(n, np.nan), np.full(n, np.inf), np.where(rng.random(n) < 0.5, np.nan, v), rng.uniform(-1e30, 1e30, n), -v - 1):
            run(copter(**{name: {**good, col: bad}}))
        run(copter(**{name: {c: x for c, x in good.items() if c != col}}))
    run(copter(**{name: {c: x[:0] for c, x in good.items()}}))
    run(copter(**{name: {c: x[:1] for c, x in good.items()}}))
    run(copter(**{name: {**good, "t": np.full(n, 20.0)}}))


def test_bad_settings():
    for bad in (-1e30, 1e30, 0, 0.5):
        log = copter()
        log.params = {k: bad for k in PARAMS} | {"RCMAP_THROTTLE": bad, "FLIGHT_OPTIONS": bad}
        run(log)


def test_unusable_estimates_are_not_normal():
    nan = T * np.nan
    f = run(copter(XKF4=cores(SV=nan, SP=nan, SH=nan, SM=nan, FS=nan, TS=nan, OFN=nan, OFE=nan, PI=nan)))[1]
    assert "normal" not in {f[f"EKF-00{i}"]["status"] for i in range(1, 5)}


def test_modules_load_in_any_order():
    for name in ("ekf", "motors", "rules", "analysis"):
        subprocess.run([sys.executable, "-c", f"import app.{name}"], check=True, cwd=Path(__file__).parents[1])


def test_other_autopilots():
    log = copter()
    log.autopilot, log.identity, log.params = "PX4", {"vehicle": "Multicopter"}, {}
    f = run(log)[1]
    assert f["EKF-001"]["status"] == "normal" and "docs.px4.io" in f["EKF-001"]["thresholds"][0]["url"]
    assert {f[r.id]["status"] for r in RULES if r.category in ("ekf", "motors") and r.id not in ("EKF-001", "MOT-001")} == {"unsupported"}
    assert f["MOT-001"]["status"] == "insufficient_data"


# --- real flights -----------------------------------------------------------------------------


def real(name):
    if not (LOGS / name).exists():
        pytest.skip("real logs not downloaded")
    parse = dataflash.parse_text if name.endswith(".log") else dataflash.parse_binary
    return run(parse(LOGS / name))


def test_real_healthy_copter():
    r, f = real("tarot_x4_2024-08-05.bin")
    assert not {"critical", "warning"} & {x["status"] for x in f.values()}
    assert r["motors"]["layout"]["name"] == "Quad X"
    assert [m["mean_pct"] for m in r["motors"]["motors"]] == pytest.approx([40.3, 41.4, 40.4, 40.6], abs=0.1)


def test_real_quadplane_refused_its_gps():
    r, f = real("quadplane_matekf405te_plane462.bin")
    assert f["EKF-001"]["status"] == "warning"
    assert {"Velocity", "Position", "Compass"} == {e["text"].split(":")[0] for e in f["EKF-001"]["evidence"]}
    assert [m["number"] for m in r["motors"]["motors"]] == [1, 2, 4] and r["motors"]["layout"] is None  # a tricopter


def test_real_crash_names_no_failed_motor():
    _, f = real("mechanical_fail.log")
    assert f["MOT-001"]["status"] == "warning" and "attempt to recover" in f["MOT-001"]["technical"]
    assert f["EKF-001"]["status"] == "insufficient_data"


@pytest.mark.skipif(not (LOGS / "px4_vtol_v115.ulg").exists(), reason="run fetch_real_logs.py first")
def test_px4_motors_by_number():
    """PX4 1.13 and newer log commands by motor number and hold the rotor positions, so nothing is guessed."""
    r = analyse(parse(LOGS / "px4_vtol_v115.ulg"))[0]
    m = {x["number"]: x for x in r["motors"]["motors"]}
    assert sorted(m) == [1, 2, 3, 4]  # motor 5 pulls forward
    assert m[1]["output"] == "actuator_motors.control[0]" and m[1]["max_pct"] == 100
    assert (m[1]["x"], m[1]["y"], m[1]["spin"]) == (1, 1, "ccw") and (m[3]["x"], m[3]["y"], m[3]["spin"]) == (-1, 1, "cw")


@pytest.mark.skipif(not (LOGS / "px4_quad_v19.ulg").exists(), reason="run fetch_real_logs.py first")
def test_older_px4_shows_raw_outputs_only():
    r = analyse(parse(LOGS / "px4_quad_v19.ulg"))[0]
    assert r["motors"]["motors"] == [] and "output_4" in r["channels"] and "output_5" not in r["channels"]  # 5 never moved


@pytest.mark.skipif(not (LOGS / "copter_v34.tlog").exists(), reason="run fetch_real_logs.py first")
def test_camera_outputs_are_not_motors():
    r = analyse(parse(LOGS / "copter_v34.tlog"))[0]
    assert [x["number"] for x in r["motors"]["motors"]] == [1, 2, 3, 4]  # outputs 7 and 8 move a camera


@pytest.mark.skipif(not (LOGS / "pyulog_small.ulg").exists(), reason="run fetch_real_logs.py first")
def test_second_battery_keeps_its_number_in_the_source():
    c = analyse(parse(LOGS / "pyulog_small.ulg"))[0]["channels"]
    assert c["batt_volt"]["source"] == "battery_status.voltage_v" and c["batt2_volt"]["source"] == "battery_status.voltage_v[1]"
