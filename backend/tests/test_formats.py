"""PX4 ULog and MAVLink telemetry logs: real files against pyulog and pymavlink, and small made-up files with one fault each.

Run `python tests/fetch_real_logs.py` first for the real files. Without them those tests are skipped.
"""
import json
import lzma
import os
import struct
import time
import urllib.request
from pathlib import Path

import numpy as np
import pytest
from pymavlink import mavutil
from pymavlink.dialects.v20 import ardupilotmega as mav
from pymavlink.quaternion import QuaternionBase
from pyulog import ULog

from app import px4, rules  # noqa: F401  rules registers the checks
from app.analysis import analyse
from app.parsers import LogError, detect, parse
from app.parsers.tlog import _Packets

px4.register()
LOGS = Path(__file__).parent / "real_logs"
ULOGS = sorted(LOGS.glob("*.ulg"))


def real(name):
    if not (LOGS / name).exists():
        pytest.skip("real logs not downloaded")
    return LOGS / name


def study(path):
    log = parse(path)
    result, _ = analyse(log)
    json.dumps(result, allow_nan=False)
    return log, result, {f["rule_id"]: f for f in result["findings"]}


# --- made-up files ----------------------------------------------------------------------------

STATUS = "uint64_t timestamp;uint16_t failure_detector_status;uint8_t arming_state;uint8_t nav_state;uint8_t system_type;"
BATTERY = "uint64_t timestamp;float voltage_v;float current_a;float remaining;bool connected;float temperature;"
IMU = "uint64_t timestamp;uint32_t[3] accel_clipping;float accel_vibration_metric;"


def message(kind: str, data: bytes) -> bytes:
    return struct.pack("<HB", len(data), ord(kind)) + data


def info(key: str, data: bytes, kind="I") -> bytes:
    return message(kind, bytes([len(key)]) + key.encode() + data)


def make_ulog(path, seconds=40, failsafe=None, flight_flag=True, version=(1, 15), vibration=2.0, remaining=0.8, texts=(),
              extra=b"", tail=b"", detector=True, temperature=0.0):
    """Armed from 2 s to 5 s before the end. `failsafe` is the time it switches on, or None."""
    base = 1_000_000
    status = STATUS + ("bool failsafe;" if flight_flag else "")
    status = status if detector else status.replace("uint16_t failure_detector_status;", "")
    out = b"ULog\x01\x12\x35\x01" + struct.pack("<Q", base) + extra
    out += info("uint32_t ver_sw_release", struct.pack("<I",
                                                       version[0] << 24 | version[1] << 16 | 255)) + info("char[3] sys_name",
                                                                                                          b"PX4")
    for name, fields in (("vehicle_status", status), ("battery_status", BATTERY), ("vehicle_imu_status", IMU)):
        out += message("F", f"{name}:{fields}".encode())
    for name, value in (("BAT_LOW_THR", 0.15), ("BAT_CRIT_THR", 0.07), ("FD_FAIL_R", 60.0)):
        out += info(f"float {name}", struct.pack("<f", value), "P")
    for i, name in enumerate(("vehicle_status", "battery_status", "vehicle_imu_status")):
        out += message("A", struct.pack("<BH", 0, i) + name.encode())
    for k in range(seconds * 5):
        t, us = k / 5, base + k * 200_000
        armed = 2 <= t < seconds - 5
        row = struct.pack("<Q", us) + bytes(2 * detector) + bytes([2 if armed else 1, 4, 2])
        out += message("D", struct.pack("<H", 0) + row + (bytes([failsafe is not None and armed and t >= failsafe])
                                                          if flight_flag else b""))
        out += message("D", struct.pack("<H", 1) + struct.pack("<QfffBf", us, 15.0, -1.0, remaining, 1, temperature))
        out += message("D", struct.pack("<H", 2) + struct.pack("<QIIIf", us, 0, 0, 0, vibration))
    for t, level, text in texts:
        out += message("L", bytes([48 + level]) + struct.pack("<Q", base + int(t * 1e6)) + text.encode())
    Path(path).write_bytes(out + tail)
    return path


def topics(path, *wanted, **kw):
    """A log with more topics: (name, fields, values for a time in seconds, records per second)."""
    codes, extra, tail = {"uint64_t": "Q", "float": "f", "double": "d", "bool": "B", "uint8_t": "B", "uint32_t": "I"}, b"", b""
    for n, (name, fields, row, rate) in enumerate(wanted, 10):
        extra += message("F", f"{name}:uint64_t timestamp;{fields}".encode())
        tail += message("A", struct.pack("<BH", 0, n) + name.encode())
        kinds = [f.split()[0].split("[") for f in fields.strip(";").split(";")]
        form = "<HQ" + "".join(codes[k[0]] * (int(k[1][:-1]) if len(k) > 1 else 1) for k in kinds)
        for k in range(int(40 * rate)):
            tail += message("D", struct.pack(form, n, 1_000_000 + int(k / rate * 1e6), *row(k / rate)))
    return make_ulog(path, extra=extra, tail=tail, **kw)


class Tlog:
    """Writes telemetry with pymavlink's own encoder."""

    def __init__(self):
        self.out, self.senders = b"", {}

    def add(self, t, msg, who=(1, 1)):
        link = self.senders.setdefault(who, mav.MAVLink(None, *who))
        self.out += struct.pack(">Q", int((1_700_000_000 + t) * 1e6)) + msg.pack(link)

    def flight(self, seconds=40, kind=2, autopilot=12, mode=0x02_04_0000, critical=(), disarm=True):
        M = mav
        for t in range(seconds):
            armed = 2 <= t and (t < seconds - 5 or not disarm)
            state = 5 if armed and t in critical else 4 if armed else 3
            self.add(t, M.MAVLink_heartbeat_message(kind, autopilot, 128 if armed else 0, mode, state, 3))
            self.add(t + .1, M.MAVLink_heartbeat_message(6, 8, 0, 0, 4, 3), (255, 190))
            for k in range(4):
                at = t + .2 + k / 5
                self.add(at, M.MAVLink_attitude_message(t * 1000, .1, -.2, -1.0, 0, 0, 0))
                self.add(at, M.MAVLink_gps_raw_int_message(0, 3, 473977420, 85455940, 500000, 90, 65535, 65535, 0, 255))
                self.add(at, M.MAVLink_sys_status_message(0, 0, 0, 0, 15000, -1, -1, 0, 0, 0, 0, 0, 0))
        return self

    def save(self, path, tail=b""):
        Path(path).write_bytes(self.out + tail)
        return path


# --- ULog -------------------------------------------------------------------------------------


@pytest.mark.parametrize("path", ULOGS, ids=lambda p: p.name)
def test_values_match_pyulog(path):
    """Every value of the main columns, found again at the same time in an independent reading."""
    log, u = parse(path), ULog(str(path))
    assert not [w for w in log.warnings if "unknown layout" in w]
    begin = u.start_timestamp / 1e6
    pairs = [("BAT", "Volt", "battery_status", "voltage_v", 1), ("GPS", "Status", "vehicle_gps_position", "fix_type", 1),
             ("GPS", "Lat", "vehicle_gps_position", "latitude_deg", 1), ("GPS", "Lat", "vehicle_gps_position", "lat", 1e-7),
             ("IMU", "AccZ", "sensor_combined", "accelerometer_m_s2[2]", 1),
             ("XKF4", "SV", "estimator_status", "vel_test_ratio", 1),
             ("CTUN", "ThO", "vehicle_rates_setpoint", "thrust_body[2]", -1), ("POS", "Lat", "vehicle_global_position", "lat", 1)]
    compared = 0
    for table, col, topic, field, scale in pairs:
        d = next((d.data for d in u.data_list if d.name == topic and d.multi_id == 0 and field in d.data), None)
        x = log.get(table, col, inst=0)
        if d is None or x is None or table == "BAT" and "connected" in d and not d["connected"].any() \
                or table == "CTUN" and log.identity["vehicle"] != "Multicopter":
            continue
        t, v = d["timestamp"] / 1e6 - begin, d[field].astype(float) * scale
        i = np.searchsorted(t, x["t"] + 1e-6, "right") - 1  # the last source row at or before
        ok = np.isfinite(x[col])
        assert ok.any()
        np.testing.assert_allclose(x[col][ok], v[i][ok], rtol=1e-6, atol=1e-9, err_msg=f"{table}.{col}")
        if table != "CTUN":  # and no row was lost, except those from before the log and unknown values
            assert len(x["t"]) == (t >= 0).sum()
        compared += 1
    assert compared >= 1


def test_attitude_matches_pyulog():
    path = real("px4_wing_crash_v114.ulg")
    x = parse(path).get("ATT", "Roll")
    q = [d for d in ULog(str(path)).data_list if d.name == "vehicle_attitude"][0].data
    k = len(x["t"]) // 2
    w, a, b, c = (float(q[f"q[{i}]"][-len(x["t"]) + k]) for i in range(4))
    roll, pitch, yaw = np.degrees(QuaternionBase([w, a, b, c]).euler)
    assert (x["Roll"][k], x["Pitch"][k], x["Yaw"][k]) == pytest.approx((roll, pitch, yaw % 360), abs=1e-3)


def test_wing_crash():
    log, r, f = study(real("px4_wing_crash_v114.ulg"))
    assert (r["source"]["firmware"], r["source"]["firmware_version"], r["source"]["vehicle_type"]) == ("PX4", "v1.14.0 (beta)",
                                                                                                       "Fixed-wing")
    assert r["source"]["started_at"].startswith("2023-08-19T08:14:45") and not r["source"]["simulated"]
    assert f["PX4-VIB-001"]["status"] == "critical" and f["PX4-FS-001"]["status"] == "warning"
    assert f["PX4-FLT-001"]["status"] == "critical" and "roll angle limit" in f["PX4-FLT-001"]["evidence"][0]["text"]
    # an event decoded from the log's own texts
    assert [e for e in r["events"] if e["title"] == "Accel 0 clipping, not safe to fly!"]
    assert "vehicle_imu_status.accel_vibration_metric" in f["PX4-VIB-001"]["evidence"][0]["source"]


def test_quad_with_low_battery_and_kill_switch():
    log, r, f = study(real("px4_quad_v19.ulg"))
    assert [m["name"] for m in r["modes"]] == ["Stabilized", "Return"]
    assert f["PX4-BAT-001"]["status"] == "critical" and "6.8 %" in f["PX4-BAT-001"]["evidence"][0]["text"]
    assert f["PX4-FS-001"]["status"] == "warning"  # only the message tells; the failsafe flag stayed off in this version
    assert "KILL SWITCH ENGAGED" in f["PX4-FLT-001"]["evidence"][0]["text"]
    assert f["PX4-VIB-001"]["status"] == "insufficient_data"  # version 1.9 has no vibration in m/s²
    assert log.get("PX4V") is None and log.get("VIBE") is None


def test_healthy_vtol_is_not_blamed():
    _, r, f = study(real("px4_vtol_v115.ulg"))
    assert r["source"]["vehicle_type"] == "VTOL"
    assert {i: f[i]["status"] for i in ("PX4-FS-001", "PX4-FLT-001", "PX4-BAT-001", "PX4-LOG-001")} == dict.fromkeys(
        ("PX4-FS-001", "PX4-FLT-001", "PX4-BAT-001", "PX4-LOG-001"), "normal")


def test_old_and_simulated_logs():
    log, r, f = study(real("pyulog_events.ulg"))
    assert r["source"]["simulated"] and {"Takeoff", "Return"} <= {m["name"] for m in r["modes"]}
    assert len(np.unique(log.tables["ESC"]["I"])) == 6
    log, r, _ = study(real("pyulog_small.ulg"))
    assert log.duration < 10  # one stray record at 1194 s must not stretch the flight
    assert log.get("BCL") is None  # the cells are the pack voltage divided by their number
    assert "SH" not in log.tables["XKF4"]
    log, _, f = study(real("pyulog_sample.ulg"))
    assert f["PX4-LOG-001"]["status"] == "information" and len(log.tables["DROP"]["t"]) == 4
    assert log.get("BAT") is None and log.get("GPS") is None


def test_failsafe_is_reported_and_missing_flag_is_not_normal(tmp_path):
    _, r, f = study(make_ulog(tmp_path / "a", failsafe=12))
    assert f["PX4-FS-001"]["status"] == "warning" and f["PX4-FS-001"]["evidence"][0]["t"] == pytest.approx(12, abs=.3)
    _, _, f = study(make_ulog(tmp_path / "b"))
    assert f["PX4-FS-001"]["status"] == "normal"
    _, _, f = study(make_ulog(tmp_path / "c", flight_flag=False))
    assert f["PX4-FS-001"]["status"] == "insufficient_data"
    _, _, f = study(make_ulog(tmp_path / "d", flight_flag=False, texts=[(20, 2, "[commander] Failsafe enabled: no RC")]))
    assert f["PX4-FS-001"]["status"] == "warning"
    _, _, f = study(make_ulog(tmp_path / "e", texts=[(15, 4, "[commander] LOW BATTERY, RETURN ADVISED")]))
    assert f["PX4-FS-001"]["status"] == "normal"  # advice is not a failsafe


def test_unknown_values_stay_unknown(tmp_path):
    log, _, f = study(make_ulog(tmp_path / "a", remaining=-1.0))
    assert "RemPct" not in log.tables["BAT"] and "Curr" not in log.tables["BAT"]  # both were -1
    assert f["PX4-BAT-001"]["status"] == "insufficient_data"
    log, _, f = study(make_ulog(tmp_path / "b", vibration=float("nan")))
    assert f["PX4-VIB-001"]["status"] == "insufficient_data"


@pytest.mark.parametrize("version, level, want", [((1, 15), 2.0, "normal"), ((1, 15), 6.0, "warning"),
                                                  ((1, 15), 12.0, "critical"),
                                                  ((1, 12), 12.0, "insufficient_data"), ((0, 0), 12.0, "insufficient_data")])
def test_vibration_limits_depend_on_version(tmp_path, version, level, want):
    assert study(make_ulog(tmp_path / "a", version=version, vibration=level))[2]["PX4-VIB-001"]["status"] == want


@pytest.mark.parametrize("remaining, want", [(0.5, "normal"), (0.12, "warning"), (0.05, "critical")])
def test_battery_uses_the_vehicles_own_limits(tmp_path, remaining, want):
    assert study(make_ulog(tmp_path / "a", remaining=remaining))[2]["PX4-BAT-001"]["status"] == want


def test_damaged_ulog(tmp_path):
    path = make_ulog(tmp_path / "a")
    whole = path.read_bytes()
    path.write_bytes(whole[:-7])
    log = parse(path)
    assert log.truncated and log.bad_bytes == 0 and 39 < log.duration < 40
    whole = make_ulog(path, seconds=900).read_bytes()
    middle = len(whole) // 2
    path.write_bytes(whole[:middle] + b"\x00" * 500 + whole[middle:])
    log = parse(path)
    assert log.bad_bytes > 100 and log.duration == pytest.approx(899.8, abs=.01)
    path.write_bytes(whole[:200])
    with pytest.raises(LogError):
        parse(path)


def test_hostile_ulog(tmp_path):
    """Records that describe themselves as billions of columns, and compressed texts that unpack to gigabytes."""
    nested = b"".join(message("F", f"n{i}:n{i + 1}[60000] a;n{i + 1}[60000] b;".encode()) for i in range(9))
    nested += message("F", b"n9:uint8_t x;")
    start = time.time()
    with pytest.raises(LogError):
        parse(make_ulog(tmp_path / "a", extra=nested + message("F", b"home_position:uint64_t timestamp;n0 a;"),
                        tail=message("A", b"\0\x09\0home_position")))
    looped = message("F", b"home_position:uint64_t timestamp;home_position a;")
    with pytest.raises(LogError):
        parse(make_ulog(tmp_path / "b", extra=looped, tail=message("A", b"\0\x09\0home_position")))
    bomb = lzma.compress(b"[" + b" " * 200_000_000)
    key = b"uint8_t[%d] metadata_events" % len(bomb)
    texts = message("F", b"event:uint64_t timestamp;uint32_t id;uint8_t log_levels;uint8_t[2] arguments;")
    texts += message("M", b"\0" + bytes([len(key)]) + key + bomb)
    log = parse(make_ulog(tmp_path / "c", extra=texts, tail=message("A", b"\0\x09\0event") + message("D",
                                                                                                     struct.pack("<HQIBH", 9,
                                                                                                                 2_000_000, 1,
                                                                                                                 0x44, 0))))
    assert log.duration > 30
    assert time.time() - start < 20


def test_event_texts_are_never_downloaded(monkeypatch):
    path = real("pyulog_events.ulg")
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: pytest.fail("network access"))
    assert any(t == "Takeoff detected" for _, t in parse(path).messages)


NAN = float("nan")
RATIOS = "float hdg_test_ratio;float vel_test_ratio;float pos_test_ratio;float hgt_test_ratio;"  # PX4 1.16 and newer
AID = "float[2] test_ratio;bool innovation_rejected;bool fused;"


def test_measurements_that_px4_keeps_refusing(tmp_path):
    status = lambda *v: ("estimator_status", RATIOS, lambda t: v, 5)
    aid = lambda name, *v: (f"estimator_aid_src_{name}", AID, lambda t: v, 10)
    off = status(NAN, NAN, NAN, .1)
    f = study(topics(tmp_path / "a", off, aid("gnss_pos", 2, 100, 1, 0), aid("mag", 4, 1, 1, 0)))[2]["EKF-001"]
    assert f["status"] == "warning" and "position, compass" in f["simple"]
    assert f["evidence"][0]["text"].endswith("highest 10.00") and "estimator_aid_src_gnss_pos" in f["evidence"][0]["source"]
    f = study(topics(tmp_path / "a", off))[2]["EKF-001"]
    assert f["status"] == "insufficient_data" and "velocity, position, compass" in f["simple"]
    f = study(topics(tmp_path / "a", off, aid("gnss_pos", .1, .1, 0, 0)))[2]["EKF-001"]
    assert f["status"] == "insufficient_data"  # good values that the EKF did not use
    f = study(topics(tmp_path / "a", status(.1, .1, .1, .1), aid("gnss_pos", .04, .01, 0, 1)))[2]["EKF-001"]
    assert f["status"] == "normal" and "smooth" in f["technical"] and "position" not in f["technical"].split("hidden:")[1]
    f = study(topics(tmp_path / "a", status(.1, .8, .1, .1), aid("gnss_vel", 1.7, 0, 1, 0)))[2]["EKF-001"]
    assert f["status"] == "warning" and "highest 1.30" in f["evidence"][0]["text"]  # the smoothed value hides it


def test_time_without_any_position_aid(tmp_path):
    flags = ("estimator_status_flags", "bool cs_inertial_dead_reckoning;", lambda t: (10 <= t < 15,), 2)
    f = study(topics(tmp_path / "a", ("estimator_status", RATIOS, lambda t: (.1, .1, .1, .1), 5), flags))[2]["EKF-001"]
    assert f["status"] == "information" and f["evidence"][0]["t"] == pytest.approx(10)


@pytest.mark.parametrize("version, logged", [((1, 10), True), ((1, 11), False), ((1, 12), True)])
def test_height_ratio_is_wrong_only_in_px4_1_11(tmp_path, version, logged):
    old = RATIOS.replace("hdg", "mag")
    log, r, _ = study(topics(tmp_path / "a", ("estimator_status", old, lambda t: (.1, .1, .1, .1), 5), version=version))
    note = next(m["note"] for m in r["ekf"] if m["key"] == "ekf_hgt_max")
    assert ("SH" in log.tables["XKF4"]) == logged and ("1.11 logs a wrong value" in note) != logged
    tl = Tlog().flight()
    tl.add(3, mav.MAVLink_autopilot_version_message(0, version[0] << 24 | version[1] << 16 | 255, 0, 0, 0, [0] * 8, [0] * 8, [0] * 8, 0, 0, 0))
    for t in range(40):
        tl.add(t + .5, mav.MAVLink_estimator_status_message(0, 0, .1, .1, .9, .1, 0, 0, 1, 1))
    log = parse(tl.save(tmp_path / "b"))
    assert ("SH" in log.tables["XKF4"]) == logged and "smoothed" not in log.origin["XKF4.SV"]


def test_telemetry_of_an_unknown_px4_version_may_be_smoothed(tmp_path):
    tl = Tlog().flight()
    for t in range(40):
        tl.add(t + .5, mav.MAVLink_estimator_status_message(0, 0, .1, .1, .1, .1, 0, 0, 1, 1))
    f = study(tl.save(tmp_path / "a"))[2]["EKF-001"]
    assert f["status"] == "normal" and "smooth" in f["technical"] and "may be smoothed" in f["evidence"][0]["source"]


def test_failure_detector_in_its_own_topic(tmp_path):
    flags = lambda first: ("failure_detector_status", f"bool {first};bool fd_alt;", lambda t: (20 <= t < 25, 0), 5)
    for name, text in (("fd_roll", "roll angle"), ("fd_tilt", "tilt angle"), ("fd_rate", "rotation rate")):
        f = study(topics(tmp_path / "a", flags(name), detector=False))[2]["PX4-FLT-001"]
        assert f["status"] == "critical" and text in f["evidence"][0]["text"] and f["evidence"][0]["t"] == pytest.approx(20)
    assert study(topics(tmp_path / "a", detector=False))[2]["PX4-FLT-001"]["status"] == "insufficient_data"


def test_events_without_a_description(tmp_path):
    event = lambda levels: ("event", "uint32_t id;uint8_t log_levels;uint8_t[2] arguments;", lambda t: (77, levels, 0, 0), .1)
    text = [(10, 2, "Something broke\t"), (12, 6, "hello")]
    log, r, f = study(topics(tmp_path / "a", event(0x22), texts=text))
    assert f["PX4-ERR-001"]["status"] == "warning" and f["PX4-FS-001"]["status"] == "insufficient_data"
    assert any("no usable description of 4" in w for w in log.warnings)
    assert {"Something broke", "Event 77, level critical (no description in the log)"} <= {e["title"] for e in r["events"]}
    log, _, f = study(topics(tmp_path / "a", event(0x66), texts=text[1:]))
    assert f["PX4-ERR-001"]["status"] == f["PX4-FS-001"]["status"] == "normal" and len(log.warnings) == 1
    assert study(topics(tmp_path / "a", event(0x60)))[2]["PX4-FS-001"]["status"] == "insufficient_data"  # severe for the ground station


def test_damaged_event_descriptions(tmp_path):
    data = bytearray(real("px4_wing_crash_v114.ulg").read_bytes())
    data[data.index(b"\xfd7zXZ") + 5000] ^= 0xFF
    (tmp_path / "a").write_bytes(data)
    log, _, f = study(tmp_path / "a")
    assert f["PX4-ERR-001"]["status"] == "warning" and any("no usable description" in w for w in log.warnings)


def test_impossible_battery_temperature_is_unknown(tmp_path):
    log = parse(make_ulog(tmp_path / "a", temperature=1850.0))
    assert "Temp" not in log.tables["BAT"] and any("temperatures that are impossible" in w for w in log.warnings)
    log = parse(make_ulog(tmp_path / "a", temperature=35.0))
    assert log.tables["BAT"]["Temp"][0] == 35 and not log.warnings


def test_invalid_global_position_is_unknown(tmp_path):
    fields = "double lat;double lon;float alt;bool lat_lon_valid;bool alt_valid;"
    log = parse(topics(tmp_path / "a", ("vehicle_global_position", fields, lambda t: (47, 8, 500, t < 30, t < 20), 5)))
    x = log.tables["POS"]
    assert np.isfinite(x["Lat"]).sum() == 150 and np.isfinite(x["Alt"]).sum() == 100


def test_px4_names():
    assert [px4.custom_mode(n) for n in (0x00_03_0000, 0x04_04_0000, 0x05_04_0000, 0x00_06_0000)] == ["Position", "Mission",
                                                                                                      "Return", "Offboard"]
    assert px4.nav_state(6, (1, 9)) == "RC Recovery" and px4.nav_state(6, (1, 15)) == "Position Slow"
    assert px4.nav_state(6, (0, 0)) == "Mode 6"  # the version is unknown
    assert px4.version_name(0x010E0380) == ("v1.14.3 (beta)", (1, 14)) and px4.version_name(0) is None


# --- telemetry --------------------------------------------------------------------------------


def test_values_match_pymavlink():
    path = real("copter_v34.tlog")
    log = parse(path)
    want = {"ATTITUDE": ("ATT", {"Roll": ("roll", 57.29577951308232), "Pitch": ("pitch", 57.29577951308232)}),
            "GPS_RAW_INT": ("GPS", {"Status": ("fix_type", 1), "Lat": ("lat", 1e-7), "Lng": ("lon", 1e-7), "HDop": ("eph", .01),
                                    "Spd": ("vel", .01)}),
            "SYS_STATUS": ("BAT", {"Volt": ("voltage_battery", .001)}),
            "EKF_STATUS_REPORT": ("EKF4", {"SV": ("velocity_variance", 1)}),
            "VIBRATION": ("VIBE", {"VibeZ": ("vibration_z", 1), "Clip1": ("clipping_1", 1)}),
            "SERVO_OUTPUT_RAW": ("RCOU", {"C1": ("servo1_raw", 1)}), "GLOBAL_POSITION_INT": ("POS",
                                                                                             {"RelHomeAlt": ("relative_alt",
                                                                                                             .001)})}
    seen, times = {}, {}
    m = mavutil.mavlink_connection(str(path))
    while msg := m.recv_match(type=list(want)):
        if msg.get_srcSystem() == 1:
            seen.setdefault(msg.get_type(), []).append(msg.to_dict())
            times.setdefault(msg.get_type(), []).append(msg._timestamp)
    m.close()
    for name, (table, cols) in want.items():
        x = log.tables[table]
        assert len(x["t"]) == len(seen[name]), name
        for col, (field, scale) in cols.items():
            values = np.array([d[field] for d in seen[name]], float) * scale
            ok = np.isfinite(x[col])
            np.testing.assert_allclose(x[col][ok], values[ok], rtol=1e-5, atol=1e-6, err_msg=f"{name}.{field}")
            assert ok.mean() > .5 and not values[~ok].any()  # only zeros were read as unknown
        np.testing.assert_allclose(np.diff(x["t"]), np.diff(times[name]), atol=1e-5)


def test_real_copter_telemetry():
    log, r, f = study(real("copter_v34.tlog"))
    assert (log.lossy, log.autopilot, r["source"]["firmware"], r["source"]["firmware_version"]) == (True, "ArduPilot",
                                                                                                    "ArduCopter", "V3.4-dev")
    assert "telemetry log" in log.warnings[0]
    assert f["EVT-002"]["status"] == "warning" and f["BAT-001"]["status"] == "warning"
    assert {"Auto", "RTL", "Loiter"} <= {m["name"] for m in r["modes"]}
    assert [e["t"] for e in r["events"] if e["source"] == "HEARTBEAT.system_status"] == pytest.approx([1161.3, 2141.1, 2198.2],
                                                                                                      abs=.1)


def test_px4_telemetry(tmp_path):
    tl = Tlog().flight(critical=range(10, 14))
    tl.add(20, mav.MAVLink_param_value_message(b"SYS_AUTOSTART", struct.unpack("<f", struct.pack("<i", 4001))[0], 6, 1, 0))
    tl.add(20.1, mav.MAVLink_statustext_message(4, b"x" * 50, 7, 0))
    tl.add(20.2, mav.MAVLink_statustext_message(4, b"end", 7, 1))
    log, r, f = study(tl.save(tmp_path / "a"))
    assert r["source"]["firmware"] == "PX4" and [m["name"] for m in r["modes"]] == ["Takeoff"]
    assert log.params["SYS_AUTOSTART"] == 4001 and "x" * 50 + "end" in [s for _, s in log.messages]
    assert f["PX4-FS-001"]["status"] == "warning"
    x = log.tables["GPS"]
    assert x["Lat"][0] == pytest.approx(47.397742) and x["HDop"][0] == pytest.approx(.9)
    assert not {"Spd", "NSats"} & set(x) and "GPA" not in log.tables  # sent as "unknown"
    assert set(log.tables["BAT"]) == {"t", "I", "Volt"}
    assert log.tables["ATT"]["Yaw"][0] == pytest.approx(360 - 57.2958, abs=1e-3)


def test_telemetry_without_a_failsafe_is_not_called_normal(tmp_path):
    f = study(Tlog().flight().save(tmp_path / "a"))[2]
    assert {f[i]["status"] for i in ("PX4-FS-001", "PX4-FLT-001", "PX4-VIB-001", "PX4-BAT-001", "PX4-ERR-001",
                                     "PX4-LOG-001")} == {"insufficient_data"}


@pytest.mark.parametrize("names, want", [(["EKF_VEL_GATE"], "EKF1"), (["EK2_ENABLE"], "EKF2"), (["EK3_ENABLE"], "EKF3"),
                                         (["EK2_ENABLE", "EK3_ENABLE"], "EKF"), ([], "EKF")])
def test_estimator_is_named_only_when_the_log_tells(tmp_path, names, want):
    tl = Tlog().flight(autopilot=3, mode=0)
    for t in range(40):
        tl.add(t + .5, mav.MAVLink_ekf_status_report_message(831, .1, .1, .1, .1, 0))
    for n in names:
        tl.add(20, mav.MAVLink_param_value_message(n.encode(), 1, 9, 1, 0))
    m = study(tl.save(tmp_path / "a"))[1]["ekf"]
    assert m[0]["value"] == want and "EKF_STATUS_REPORT" in m[0]["source"] and m[1]["value"] is None


def test_missions_are_not_mixed(tmp_path):
    def upload(tl, t, count, lat, sent=None):
        tl.add(t, mav.MAVLink_mission_count_message(1, 1, count), (255, 190))
        for i in range(count if sent is None else sent):
            tl.add(t + .01 + i / 100, mav.MAVLink_mission_item_int_message(1, 1, i, 3, 16, 0, 1, 0, 0, 0, 0, int(lat * 1e7) + i, 85000000, 9),
                   (255, 190))
    def route(tl):
        log, r, _ = study(tl.save(tmp_path / "a"))
        return [(w["seq"], int(w["lat"])) for w in r["track"]["waypoints"]], log.warnings
    tl = Tlog()
    upload(tl, -4, 7, 47)
    upload(tl, -2, 3, 46)
    tl.flight(autopilot=3, mode=3)
    tl.add(41, mav.MAVLink_mission_count_message(255, 190, 3))  # the vehicle tells the number, but no items follow
    assert route(tl)[0] == [(1, 46), (2, 46)]
    upload(tl, 42, 4, 45)  # after landing, for the next flight
    tl.add(43, mav.MAVLink_mission_clear_all_message(1, 1), (255, 190))
    assert route(tl)[0] == [(1, 46), (2, 46)]
    tl = Tlog()
    upload(tl, -4, 7, 47)
    tl.flight(autopilot=3, mode=3)
    tl.add(20, mav.MAVLink_mission_count_message(255, 190, 7))  # a read-back that breaks off
    tl.add(20.1, mav.MAVLink_mission_item_int_message(255, 190, 0, 3, 16, 0, 1, 0, 0, 0, 0, 470000000, 85000000, 9))
    points, warnings = route(tl)
    assert len(points) == 6 and not any("mission items were received" in w for w in warnings)
    tl = Tlog()
    upload(tl, -4, 7, 47, sent=4)
    points, warnings = route(tl.flight(autopilot=3, mode=3))
    assert len(points) == 3 and any("Only 4 of 7 mission items" in w for w in warnings)


def test_second_battery_keeps_its_number(tmp_path):
    tl = Tlog().flight(autopilot=3, mode=0)
    for t in range(40):
        tl.add(t + .5, mav.MAVLink_battery_status_message(1, 0, 0, 30000, [11000] + [65535] * 9, 500, 10, -1, 50))
    for n, v in ((b"BATT_LOW_VOLT", 14), (b"BATT2_LOW_VOLT", 10)):
        tl.add(20, mav.MAVLink_param_value_message(n, v, 9, 1, 0))
    log, r, f = study(tl.save(tmp_path / "a"))
    assert f["BAT-001"]["status"] == "normal" and set(log.tables["BAT"]["I"]) == {1}
    battery = {m["key"]: m for m in r["battery"]}
    assert battery["min_volt"]["value"] == 11 and "No battery" not in str(battery)  # the only battery is the main one
    assert "Temp" not in log.tables["BAT"] and any("temperatures that are impossible" in w for w in log.warnings)  # 300 °C


def test_picks_the_vehicle_and_ignores_the_rest(tmp_path):
    tl = Tlog().flight(kind=1, autopilot=3, mode=10)
    for t in range(10):
        tl.add(41 + t, mav.MAVLink_heartbeat_message(2, 3, 128, 0, 4, 3), (2, 1))
        tl.add(41 + t, mav.MAVLink_attitude_message(0, 1.5, 0, 0, 0, 0, 0), (2, 1))
    log, r, _ = study(tl.save(tmp_path / "a"))
    assert r["source"]["firmware"] == "ArduPlane" and r["source"]["vehicle_type"] == "Fixed-wing"
    assert [m["name"] for m in r["modes"]] == ["Auto"]
    assert any("2 autopilots" in w for w in log.warnings) and log.tables["ATT"]["Roll"].max() < 10 and log.duration < 41
    only_gcs = Tlog()
    for t in range(9):
        only_gcs.add(t, mav.MAVLink_heartbeat_message(6, 8, 0, 0, 4, 3), (255, 190))
    with pytest.raises(LogError, match="heartbeat"):
        parse(only_gcs.save(tmp_path / "b"))


def test_copter_crash_text(tmp_path):
    tl = Tlog().flight(kind=2, autopilot=3, mode=0)
    tl.add(30, mav.MAVLink_statustext_message(0, b"Crash: Disarming: AngErr=60>30, Accel=1.0<3.0"))
    tl.add(31, mav.MAVLink_statustext_message(4, b"Radio Failsafe Cleared"))
    _, r, f = study(tl.save(tmp_path / "a"))
    assert f["EVT-001"]["status"] == "critical"
    assert not [e for e in r["events"] if e["kind"] == "failsafe"]


def test_damaged_telemetry(tmp_path):
    good = Tlog().flight()
    whole = good.out
    start = _Packets(whole).start
    b = bytearray(whole)
    b[start[100] + 12] ^= 0xFF  # one wrong byte in a packet: the checksum must reject it
    cut = start[200] - 8
    (tmp_path / "a").write_bytes(bytes(b[:cut]) + b"\xfe\xfd\x00\x03" * 100 + bytes(b[cut:-5]))
    log = parse(tmp_path / "a")
    assert log.truncated and 400 < log.bad_bytes < 700
    whole_log = parse(good.save(tmp_path / "b"))
    assert whole_log.bad_bytes == 0 and not whole_log.truncated
    rows = lambda x: sum(len(tb["t"]) for n, tb in x.tables.items() if n not in ("ARM", "MODE", "STAT"))
    assert rows(whole_log) - 10 < rows(log) < rows(whole_log)
    assert (np.abs(log.tables["ATT"]["Roll"] - np.degrees(.1)) < 1e-3).all()


def test_only_real_telemetry_is_recognised():
    good = Tlog().flight(5).out
    assert detect(good[:65536]) == "tlog" and detect(b"ULog\x01\x12\x35\x01" + bytes(9)) == "ulog"
    one = good[:_Packets(good).start[1] - 8]
    for junk in (one, b"\x00" * 8 + b"\xfe" + b"\x00" * 200, b"\x00\x05" + b"a" * 6 + b"\xfd" * 300, os.urandom(4096), b"ULog",
                 b"", b"\xfe" * 500):
        with pytest.raises(LogError, match="not an ArduPilot"):
            detect(junk)
