import json

import numpy as np
import pytest
from make_log import make

from app.analysis import analyse
from app.parsers import LogError, parse
from app.privacy import anonymise


def run(tmp_path, fault=None, **kw):
    path = tmp_path / "log.bin"
    make(path, fault, **kw)
    result, series = analyse(parse(path))
    json.dumps(result, allow_nan=False)  # the API cannot send NaN
    return result, series


def status(result, rule):
    return next(f for f in result["findings"] if f["rule_id"] == rule)["status"]


def value(result, key):
    return next(m for m in result["overview"] + result["battery"] if m["key"] == key)["value"]


def test_normal_flight(tmp_path):
    r, _ = run(tmp_path)
    assert {f["status"] for f in r["findings"] if f["category"] not in ("ekf", "motors")} <= {"normal", "information"}
    # This small log has no EKF or motor records, and that must not read as healthy.
    assert {f["status"] for f in r["findings"] if f["category"] in ("ekf", "motors")} == {"insufficient_data"}
    assert r["score"]["value"] == 100
    assert r["source"]["simulated"] and r["source"]["vehicle_type"] == "Multicopter"
    assert r["source"]["firmware_version"] == "V4.5.7"
    assert value(r, "armed") == pytest.approx(50, abs=0.2)
    assert value(r, "max_alt") == pytest.approx(20, abs=0.1)
    assert value(r, "distance") == pytest.approx(1.1 * 47, rel=0.02)
    assert len(r["track"]["segments"]) == 1 and r["track"]["outages"] == []
    ohm = next(f for f in r["findings"] if f["rule_id"] == "BAT-003")["evidence"][0]["text"]
    assert ohm.startswith("Estimated 20 m")  # the generator uses 0.02 ohm


@pytest.mark.parametrize("fault, rule, expected", [
    ("vibration", "VIB-001", "warning"), ("severe_vibration", "VIB-001", "critical"), ("clipping", "VIB-002", "critical"),
    ("low_battery", "BAT-001", "warning"), ("voltage_dip", "BAT-001", "information"), ("brownout", "PWR-001", "warning"),
    ("gps_loss", "GPS-001", "warning"), ("gps_jump", "GPS-003", "warning"), ("power_cut", "PWR-002", "critical"),
    ("crash", "EVT-001", "critical"), ("radio_failsafe", "EVT-002", "warning"), ("log_gap", "LOG-001", "warning"),
    ("no_vibration", "VIB-001", "insufficient_data"), ("no_battery", "BAT-001", "insufficient_data"),
    ("no_current", "BAT-002", "insufficient_data"),
])
def test_faults(tmp_path, fault, rule, expected):
    r, _ = run(tmp_path, fault)
    assert status(r, rule) == expected
    if expected == "insufficient_data":
        assert next(f for f in r["findings"] if f["rule_id"] == rule)["missing"]


def test_missing_gps_records_are_not_called_a_gps_fault(tmp_path):
    r, _ = run(tmp_path, "gps_records_missing")
    assert status(r, "GPS-001") == "information"
    assert len(r["track"]["segments"]) == 2  # and the path is not joined across the hole


def test_gps_loss_leaves_a_hole_in_the_path(tmp_path):
    r, _ = run(tmp_path, "gps_loss")
    assert len(r["track"]["segments"]) == 2
    a, b = r["track"]["outages"][0]
    assert not [p for s in r["track"]["segments"] for p in s if a < p["t"] < b]


def test_no_limit_configured_is_not_normal(tmp_path):
    r, _ = run(tmp_path, params={"BATT_LOW_VOLT": 0, "BATT_CRT_VOLT": 0})
    assert status(r, "BAT-001") == "insufficient_data"


def test_unverified_vehicle_is_unsupported(tmp_path):
    r, _ = run(tmp_path, "severe_vibration", vehicle="ArduRover V4.5.0 (abcdef12)")
    assert status(r, "VIB-001") == "unsupported"


def test_short_flight_gets_no_score(tmp_path):
    r, _ = run(tmp_path, seconds=13)
    assert r["score"]["value"] is None
    assert status(r, "VIB-001") == "insufficient_data"


def test_several_flights_in_one_log(tmp_path):
    make(tmp_path / "a", seconds=60)
    from make_log import record
    data = (tmp_path / "a").read_bytes()
    data += b"".join(record("EV", int(1e6 + t * 1e6), i) for t, i in ((61, 10), (62, 28), (80, 18), (81, 11)))
    (tmp_path / "b").write_bytes(data)
    r, _ = analyse(parse(tmp_path / "b"))
    assert value(r, "armed") == pytest.approx(70, abs=0.3)


def test_truncated_log(tmp_path):
    make(tmp_path / "a")
    data = (tmp_path / "a").read_bytes()
    (tmp_path / "b").write_bytes(data[:len(data) * 2 // 3 + 7])
    log = parse(tmp_path / "b")
    r, _ = analyse(log)
    assert 30 < r["duration_s"] < 50
    assert status(r, "PWR-002") == "critical"


def test_corrupted_log(tmp_path):
    make(tmp_path / "a")
    data = bytearray((tmp_path / "a").read_bytes())
    rng = np.random.default_rng(0)
    for start in (60_000, 90_000, 120_000):
        data[start:start + 700] = rng.integers(0, 256, 700, np.uint8).tobytes()
    (tmp_path / "b").write_bytes(data)
    r, _ = analyse(parse(tmp_path / "b"))
    assert status(r, "LOG-001") == "warning"
    assert r["duration_s"] == pytest.approx(60, abs=1)  # damaged timestamps must not stretch the log
    assert value(r, "max_alt") == pytest.approx(20, abs=0.1)


@pytest.mark.parametrize("data", [b"", b"hello", b"\xa3\x95", b"\xa3\x95\x80" + b"\x00" * 200, b"ULog\x01\x12\x35" + b"\0" * 50,
                                  b"\xa3\x95" + bytes(range(256)) * 20])
def test_unusable_files_are_refused_politely(tmp_path, data):
    (tmp_path / "x").write_bytes(data)
    with pytest.raises(LogError):
        parse(tmp_path / "x")


def test_text_log_matches_binary(tmp_path):
    """The same records written as text must give the same answers."""
    from pymavlink import DFReader
    make(tmp_path / "a.bin", "vibration")
    reader = DFReader.DFReader_binary(str(tmp_path / "a.bin"))
    lines = [f"FMT, {f.type}, {f.len}, {f.name}, {f.format}, {','.join(f.columns)}" for f in reader.formats.values()]
    while m := reader.recv_msg():
        if m.get_type() != "FMT":
            lines.append(", ".join([m.get_type(), *(str(getattr(m, c)) for c in m.get_fieldnames())]))
    reader.close()
    (tmp_path / "a.log").write_text("\n".join(lines))
    a, _ = analyse(parse(tmp_path / "a.bin"))
    b, _ = analyse(parse(tmp_path / "a.log"))
    assert [f["status"] for f in a["findings"]] == [f["status"] for f in b["findings"]]
    for x, y in zip(a["overview"], b["overview"]):
        if isinstance(x["value"], float):
            assert x["value"] == pytest.approx(y["value"], rel=1e-3, abs=0.1), x["key"]


def test_anonymised_export_has_no_coordinates(tmp_path):
    r, _ = run(tmp_path, params={"SIM_OPOS_LAT": -35.363262})
    r["events"].append({"t": 1, "kind": "message", "status": "information", "title": "at -35.1234567 149.1234567", "detail": "",
                        "source": "MSG", "confirmed": True})
    text = json.dumps(anonymise(r))
    assert "149.0" not in text and "149.12" not in text and "-35.0" not in text and "35.36" not in text
    assert "east_m" in text


@pytest.mark.parametrize("name", ["Inst", "Instance"])
def test_two_batteries_stay_apart(tmp_path, monkeypatch, name):
    """Firmware 4.1 to 4.3 calls the field Instance."""
    import make_log
    monkeypatch.setitem(make_log.FORMATS, "BAT", (135, "QBfffff", f"TimeUS,{name},Volt,VoltR,Curr,CurrTot,Res"))
    make(tmp_path / "a")
    data = (tmp_path / "a").read_bytes()
    data += b"".join(make_log.record("BAT", int((1 + t) * 1e6), 1, 7.4, 7.4, 1.0, 1.0, 0.0) for t in range(10, 50))
    (tmp_path / "b").write_bytes(data)
    r, series = analyse(parse(tmp_path / "b"))
    assert series["batt_volt"][1].min() > 15 and series["batt2_volt"][1].max() < 8


def test_old_plane_mode_reasons_are_not_guessed(tmp_path):
    r, _ = run(tmp_path, vehicle="ArduPlane V3.9.11 (abcdef12)")
    assert all(m["reason"] is None for m in r["modes"])


# --- each of these once gave a false "normal", or a wrong statement ---------------------------


@pytest.fixture
def edited(tmp_path, monkeypatch):
    """Analyse a generated log after `change(name, t, values)`; return None from it to drop a record."""
    import make_log
    original = make_log.record

    def go(change=lambda name, t, v: v, extra=(), **kw):
        monkeypatch.setitem(make_log.FORMATS, "STAT", (141, "QBBB", "TimeUS,isFlying,Armed,Crash"))
        with monkeypatch.context() as m:
            m.setattr(make_log, "record", lambda name, *v: b"" if (v := change(name, v[0] / 1e6 - 1, list(v))) is None
                      else original(name, *v))
            make(tmp_path / "e", **kw)
        data = (tmp_path / "e").read_bytes() + b"".join(original(n, int(1e6 + t * 1e6), *v) for n, t, *v in extra)
        (tmp_path / "e").write_bytes(data)
        r, _ = analyse(parse(tmp_path / "e"))
        json.dumps(r, allow_nan=False)
        return r
    return go


def finding(r, rule):
    return next(f for f in r["findings"] if f["rule_id"] == rule)


def setting(column, new, when):
    """A change for `edited`: put `new` in one column while `when(t)`."""
    name, i = column
    return lambda n, t, v: [*v[:i], new, *v[i + 1:]] if n == name and when(t) else v


def drop(names, when):
    return lambda n, t, v: None if n in names and when(t) else v


def test_armed_without_gps_fix(edited):
    assert status(edited(setting(("GPS", 2), 1, lambda t: t < 30)), "GPS-001") == "warning"


def test_gps_records_that_stop(edited):
    r = edited(drop({"GPS"}, lambda t: t > 20))
    assert status(r, "GPS-001") == "information" and finding(r, "GPS-001")["missing"]
    assert status(r, "GPS-002") == status(r, "GPS-003") == "insufficient_data"


def test_records_that_stop_are_not_normal(edited):
    r = edited(drop({"BAT", "VIBE", "POWR"}, lambda t: t > 10))
    assert {status(r, x) for x in ("BAT-001", "VIB-001", "VIB-002", "PWR-001")} == {"insufficient_data"}


def test_vibration_only_recorded_on_the_ground(edited):
    assert status(edited(drop({"VIBE"}, lambda t: t > 6)), "VIB-002") == "insufficient_data"


def test_coverage_sees_holes(edited):
    r = edited(drop({"ATT"}, lambda t: 10 < t < 50))
    assert next(i for i in r["coverage"]["items"] if i["key"] == "attitude")["status"] == "partial"


def test_short_supply_dip_in_a_long_flight(edited):
    r = edited(setting(("POWR", 1), 4.0, lambda t: 300 < t < 302.8), seconds=600)
    assert status(r, "PWR-001") == "warning" and "1.00 V" in finding(r, "PWR-001")["technical"]


def test_strong_vibration_with_single_low_samples(edited):
    r = edited(setting(("VIBE", 4), 75.0, lambda t: 10 < t < 50 and round(t * 10) % 19))
    assert status(r, "VIB-001") == "critical"


def test_one_hard_knock_is_not_sustained_vibration(edited):
    assert status(edited(setting(("VIBE", 4), 90.0, lambda t: 30 < t < 31)), "VIB-001") == "information"


def test_plane_failsafes_and_crashes(edited):
    old, new = "ArduPlane V3.9.11 (abcdef12)", "ArduPlane V4.5.7 (abcdef12)"
    quiet = edited(vehicle=new)
    assert status(quiet, "EVT-001") == status(quiet, "EVT-003") == "insufficient_data"
    assert status(quiet, "EVT-002") == "normal"
    assert status(edited(vehicle=old), "EVT-002") == "insufficient_data"
    r = edited(vehicle=old, extra=[("MSG", 30, "Failsafe. Long event on, type=1")])
    assert status(r, "EVT-002") == "warning" and value(r, "failsafes") == 1
    assert status(edited(vehicle=new, extra=[("MSG", 30, "Crash detected. No disarm")]), "EVT-001") == "critical"
    assert status(edited(vehicle=new, extra=[("STAT", 30, 1, 1, 1)]), "EVT-001") == "critical"
    r = edited(vehicle=new, extra=[("MSG", 30, "RC Long Failsafe Cleared"), ("MSG", 31, "PreArm: RC failsafe on")])
    assert status(r, "EVT-002") == "normal"


def test_logging_gap_when_only_stat_shows_arming(edited):
    stat = [("STAT", t, int(7 <= t < 54), int(5 <= t < 55), 0) for t in np.arange(0, 60, 0.2) if not 25 < t < 45]
    r = edited(lambda n, t, v: None if n == "EV" or 25 < t < 45 else v, vehicle="ArduPlane V4.5.7 (abcdef12)", extra=stat)
    assert value(r, "armed") == pytest.approx(50, abs=0.5) and value(r, "airborne") == pytest.approx(47, abs=0.5)
    assert status(r, "LOG-001") == "warning" and status(r, "GPS-001") == "information"


def test_voltage_low_until_the_log_ends(edited):
    r = edited(setting(("BAT", 2), 11.0, lambda t: t > 52), fault="power_cut")
    assert status(r, "BAT-001") == "critical" and "no recovery" in finding(r, "BAT-001")["simple"]


def test_second_battery_is_judged_by_its_own_limits(edited):
    second = [("BAT", t, 1, 10.0 if t > 30 and t < 54 else 16.0, 16.0, 1.0, 1.0, 0.0) for t in np.arange(0, 60, 0.1)]
    r = edited(extra=second, params={"BATT2_LOW_VOLT": 14, "BATT2_CRT_VOLT": 13.2})
    assert status(r, "BAT-001") == "critical" and "Battery 2" in finding(r, "BAT-001")["simple"]
    r = edited(extra=second)
    assert "BATT2_LOW_VOLT" in finding(r, "BAT-001")["missing"][0]


def test_clips_between_flights_do_not_count(edited):
    extra = [("EV", t, i) for t, i in ((62, 10), (63, 28), (90, 18), (91, 11))]
    extra += [("VIBE", t, 0, 8.0, 8.0, 6.0, 500) for t in np.arange(60, 92, 0.1)]
    assert status(edited(extra=extra), "VIB-002") == "normal"


def test_landing_overrides_the_altitude_guess(edited):
    r = edited(lambda n, t, v: None if n == "EV" and v[1] == 11 else [*v[:4], 2.6] if n == "POS" else v)
    assert status(r, "PWR-002") == "warning"


def test_limits_changed_after_landing(edited):
    r = edited(fault="low_battery", extra=[("PARM", 58, "BATT_LOW_VOLT", 10.0), ("PARM", 58, "BATT_CRT_VOLT", 9.0)])
    assert status(r, "BAT-001") == "warning" and r["parameters"]["BATT_LOW_VOLT"] == 14
    assert any("BATT_LOW_VOLT" in w for w in r["source"]["warnings"])


def test_failsafe_count_with_an_unrelated_error(edited):
    r = edited(extra=[("MODE", 30, 6, 6, 3), ("ERR", 40, 24, 0)])
    assert status(r, "EVT-002") == "warning" and value(r, "failsafes") == 1
    assert next(e for e in r["events"] if e["source"] == "ERR")["detail"] == "Core 0"


# --- second review ----------------------------------------------------------------------------


def orgn(t, lat):
    return "ORGN", t, 1, lat, 149.0, 500.0


def test_distance_is_measured_from_the_home_of_the_flight(edited, monkeypatch):
    """PX4 moves home to the landing place after it disarms. Disarm is at 55 s, and the flight is 52 m long."""
    import make_log
    monkeypatch.setitem(make_log.FORMATS, "ORGN", (142, "QBLLf", "TimeUS,Type,Lat,Lng,Alt"))
    r = edited(extra=[orgn(5, -35.0), orgn(55.4, -35.01)])
    assert r["track"]["home"]["lat"] == -35.0 and value(r, "max_distance") == pytest.approx(52, abs=2)
    r = edited(extra=[orgn(55.4, -35.01)])  # no home from the flight itself
    assert "first 3D fix" in next(m for m in r["overview"] if m["key"] == "max_distance")["note"]
    assert value(r, "max_distance") == pytest.approx(52, abs=2)
    # A second flight from another place must not change the distance of the first.
    r = edited(extra=[orgn(5, -35.0), ("EV", 57, 10), orgn(57, -35.01), ("EV", 59, 11)])
    assert value(r, "max_distance") == pytest.approx(52, abs=2)


def test_current_without_a_charge_record(edited):
    r = edited(lambda n, t, v: [*v[:5], float("nan"), v[6]] if n == "BAT" else v)
    note = next(m for m in r["overview"] if m["key"] == "mah")["note"]
    assert value(r, "max_current") > 20 and status(r, "BAT-002") == "insufficient_data"
    assert finding(r, "BAT-002")["simple"] == note == "The log has the current but no record of the charge used."


def test_flight_data_that_stops_is_a_log_problem(edited):
    r = edited(drop({"ATT"}, lambda t: t > 12))  # everything else goes on
    assert status(r, "LOG-001") == "warning" and "attitude" in finding(r, "LOG-001")["evidence"][0]["text"]


def test_resistance_pairs_voltage_and_current_by_time(edited):
    r = edited(setting(("BAT", 4), float("nan"), lambda t: t < 12))
    assert finding(r, "BAT-003")["evidence"][0]["text"].startswith("Estimated 20 m")


def test_gps_quality_with_unknown_hdop(edited, monkeypatch):
    import make_log
    type_id, fmt, cols = make_log.FORMATS["GPS"]
    monkeypatch.setitem(make_log.FORMATS, "GPS", (type_id, fmt.replace("c", "f"), cols))
    r = edited(lambda n, t, v: [*v[:5], 4 if 50 < t < 51 else 16, float("nan") if t < 9 else 0.8, *v[7:]] if n == "GPS" else v)
    assert finding(r, "GPS-002")["evidence"][1]["t"] == pytest.approx(51.2, abs=0.2)  # when the satellites were few


def test_missing_data_note_names_the_channel_that_stops(edited):
    second = [("VIBE", t, 1, 8.0, 8.0, 6.0, 0) for t in np.arange(0, 20, 0.1)]
    assert "VIBE[1].VibeX" in finding(edited(extra=second), "VIB-001")["missing"][0]


def test_sources_are_named_as_in_the_uploaded_file():
    from app.analysis import relabel
    origin = {"IMU": "sensor_combined", "ATT": "vehicle_attitude", "GPS": "vehicle_gps_position", "MSG": "logged message",
              "BAT.Volt": "battery_status.voltage_v", "BAT": "battery_status"}
    for old, new in (("IMU[0]", "sensor_combined[0]"), ("IMU[0], ATT", "sensor_combined[0], vehicle_attitude"), ("MSG", "logged message"),
                     ("ERR, EV, GPS", "vehicle_gps_position"), ("BAT[0].Volt", "battery_status.voltage_v[0]"), ("BAT.CurrTot", ""),
                     ("rule GPS-002", "rule GPS-002"), ("limit", "limit")):
        assert relabel({"source": old}, origin) == {"source": new}
    assert relabel({"title": "GPS", "text": "No 3D GPS fix"}, origin) == {"title": "GPS", "text": "No 3D GPS fix"}


def test_px4_errors_and_dropouts_are_counted(tmp_path):
    import struct

    from test_formats import make_ulog, message
    path = make_ulog(tmp_path / "a", texts=[(10, 3, "an error"), (11, 4, "a warning")], tail=message("O", struct.pack("<H", 200)))
    r, _ = analyse(parse(path))
    m = next(m for m in r["overview"] if m["key"] == "warnings")
    assert m["value"] == 1 and "errors" in m["label"] and "not counted" in m["note"]
    f = finding(r, "LOG-001")
    assert f["status"] == "information" and "0.20 s" in f["evidence"][0]["text"] and f["evidence"][0]["source"] == "dropout.duration"
