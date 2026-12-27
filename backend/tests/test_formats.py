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
BATTERY = "uint64_t timestamp;float voltage_v;float current_a;float remaining;bool connected;"
IMU = "uint64_t timestamp;uint32_t[3] accel_clipping;float accel_vibration_metric;"


def message(kind: str, data: bytes) -> bytes:
    return struct.pack("<HB", len(data), ord(kind)) + data


def info(key: str, data: bytes, kind="I") -> bytes:
    return message(kind, bytes([len(key)]) + key.encode() + data)


def make_ulog(path, seconds=40, failsafe=None, flight_flag=True, version=(1, 15), vibration=2.0, remaining=0.8, texts=(),
              extra=b"", tail=b""):
    """Armed from 2 s to 5 s before the end. `failsafe` is the time it switches on, or None."""
    base = 1_000_000
    status = STATUS + ("bool failsafe;" if flight_flag else "")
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
        row = struct.pack("<QHBBB", us, 0, 2 if armed else 1, 4, 2)
        out += message("D", struct.pack("<H", 0) + row + (bytes([failsafe is not None and armed and t >= failsafe])
                                                          if flight_flag else b""))
        out += message("D", struct.pack("<H", 1) + struct.pack("<QfffB", us, 15.0, -1.0, remaining, 1))
        out += message("D", struct.pack("<H", 2) + struct.pack("<QIIIf", us, 0, 0, 0, vibration))
    for t, level, text in texts:
        out += message("L", bytes([48 + level]) + struct.pack("<Q", base + int(t * 1e6)) + text.encode())
    Path(path).write_bytes(out + tail)
    return path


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
            "EKF_STATUS_REPORT": ("XKF4", {"SV": ("velocity_variance", 1)}),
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
