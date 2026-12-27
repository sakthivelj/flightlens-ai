"""Figures for comparing flights: they must cover the flight only, and be missing rather than guessed."""
from pathlib import Path

import numpy as np
import pytest
from make_log import make

from app import performance
from app.analysis import Flight, analyse
from app.parsers import parse

LOGS = Path(__file__).parent / "real_logs"


def figures(log) -> dict:
    p = analyse(log)[0]["performance"]
    return p, {m["key"]: m for m in p["metrics"]}


def made(tmp_path, change=None, fault=None, **kw):
    make(tmp_path / "f.bin", fault, **kw)
    log = parse(tmp_path / "f.bin")
    if change:
        change(log.tables)
        log.duration = max(x["t"][-1] for x in log.tables.values() if len(x["t"]))
    return figures(log)


def test_figures_of_a_known_flight(tmp_path):
    p, m = made(tmp_path)
    assert p["basis"] == "airborne" and p["missing"] == "" and p["airborne"] == [[8.0, 55.0]] and p["armed"] == [[6.0, 56.0]]  # the log starts at -1 s
    # The log draws 20 + 10 sin(t) A in flight and 0.5 A on the ground.
    t = np.arange(7, 54, 0.1)
    assert m["fly_current"]["value"] == pytest.approx((20 + 10 * np.sin(t)).mean(), abs=0.2)
    assert m["fly_mah"]["value"] == pytest.approx((20 + 10 * np.sin(t)).sum() * 0.1 / 3.6, rel=0.01)
    assert m["fly_power"]["value"] == pytest.approx(16.0 * m["fly_current"]["value"], rel=0.02)
    assert m["mah_per_min"]["value"] == pytest.approx(m["fly_mah"]["value"] / (47 / 60), abs=1)
    assert m["resistance"]["value"] == pytest.approx(20, abs=1)
    assert m["vibe_median"]["value"] == 8 and m["fly_sats"]["value"] == 16 and m["no_fix"]["value"] == 0
    assert m["track_roll"]["value"] == pytest.approx(1, abs=0.15)  # random error of 1 degree
    assert m["wh_per_km"]["value"] is None and "500 m" in m["wh_per_km"]["note"]


def test_time_on_the_ground_does_not_change_the_figures(tmp_path):
    def wait(tables):  # the same flight after ten minutes of idling with power on
        for x in tables.values():
            x["t"] = np.where(x["t"] < 7, x["t"], x["t"] + 600)

    _, a = made(tmp_path)
    _, b = made(tmp_path, wait)
    for key in ("fly_time", "fly_current", "fly_mah", "fly_power", "vibe_median", "track_roll", "fly_speed", "resistance"):
        assert a[key]["value"] == b[key]["value"], key


def test_energy_between_flights_is_left_out(tmp_path):
    def split(tables):  # land at 25 s and take off again at 35 s, while the battery keeps draining
        ev = tables["EV"]
        t, i = np.append(ev["t"], [25, 35]), np.append(ev["Id"], [18, 28])
        tables["EV"] = {"t": np.sort(t), "Id": i[np.argsort(t)]}

    p, m = made(tmp_path, split)
    t = np.arange(0, 60, 0.1)
    fly = ((t > 7) & (t < 25)) | ((t > 35) & (t < 54))
    assert m["flights"]["value"] == 2 and m["fly_time"]["value"] == 37
    assert m["fly_mah"]["value"] == pytest.approx(((20 + 10 * np.sin(t)) * 0.1 / 3.6)[fly].sum(), rel=0.02)


def test_energy_per_kilometre(tmp_path):
    def fast(tables):
        tables["GPS"]["Spd"] = np.where(tables["GPS"]["Spd"] > 0, 15.0, 0.0)

    _, m = made(tmp_path, fast)
    assert m["fly_distance"]["value"] == pytest.approx(15 * 47, rel=0.02)
    assert m["wh_per_km"]["value"] == pytest.approx(m["fly_power"]["value"] / 3.6 / 15, rel=0.03)


def test_log_without_a_flight_has_no_flight_figures(tmp_path):
    def grounded(tables):
        ev = tables["EV"]
        keep = np.isin(ev["Id"], (10, 11))
        tables["EV"] = {k: v[keep] for k, v in ev.items()}
        t = tables["ATT"]["t"]
        tables["STAT"] = {"t": t, "Armed": ((t > 5) & (t < 55)).astype(int), "isFlying": np.zeros(len(t), int)}

    p, m = made(tmp_path, grounded)
    assert p["airborne"] == [] and p["basis"] == "airborne" and "no takeoff" in p["missing"]
    assert m["fly_time"]["value"] is None and "fly_power" not in m and "vibe_median" not in m


def test_unknown_takeoff_uses_the_armed_time_and_says_so(tmp_path):
    def no_takeoff(tables):
        ev = tables["EV"]
        keep = np.isin(ev["Id"], (10, 11))
        tables["EV"] = {k: v[keep] for k, v in ev.items()}

    p, m = made(tmp_path, no_takeoff)
    assert p["airborne"] is None and p["basis"] == "armed"
    assert "fly_time" not in m and m["armed_time"]["value"] == 50 and "not recorded" in m["fly_power"]["note"]


def test_missing_sensors_stay_missing(tmp_path):
    _, m = made(tmp_path, fault="no_current")
    for key in ("fly_current", "fly_mah", "fly_power", "mah_per_min", "wh_per_km", "resistance"):
        assert m[key]["value"] is None and "current" in m[key]["note"], key
    _, m = made(tmp_path, fault="no_vibration")
    assert m["vibe_median"]["value"] is None and "vibe_clip" not in m
    _, m = made(tmp_path, fault="gps_records_missing")
    assert m["no_fix"]["value"] is None  # no records is not the same as a good fix


def test_time_without_a_fix(tmp_path):
    _, m = made(tmp_path, fault="gps_loss")
    assert m["no_fix"]["value"] == pytest.approx(100 * 10 / 47, abs=1)


def test_tracking_only_counts_modes_with_a_target(tmp_path):
    def acro(tables):  # the first half in Acro, with a target that means nothing there
        tables["MODE"] = {"t": np.array([0.1, 30.0]), "Mode": np.array([1, 5]), "ModeNum": np.array([1, 5]), "Rsn": np.array([1, 1])}
        a = tables["ATT"]
        a["Roll"] = np.where(a["t"] < 30, 80.0, a["Roll"])

    _, m = made(tmp_path, acro)
    assert m["track_roll"]["value"] == pytest.approx(1, abs=0.2) and "25 s" in m["track_roll"]["note"]

    def across_north(tables):
        a = tables["ATT"]
        a["DesYaw"], a["Yaw"] = np.full(len(a["t"]), 359.0), np.full(len(a["t"]), 1.0)

    _, m = made(tmp_path, across_north)
    assert m["track_yaw"]["value"] == pytest.approx(2, abs=0.01)


def test_mode_names_exist():
    """A renamed mode would silently count as one that follows an angle."""
    from app import ardupilot, px4
    known = {n for v in ("ArduCopter", "ArduPlane") for n in ardupilot.MODES[v].values()} | set(px4.NAV_STATES.values()) | \
        set(px4.OLD_NAV_STATES.values())
    assert performance.NO_ANGLE | performance.HOLDS_ALTITUDE <= known


def keep_rows(table, keep):
    return {k: v[keep] for k, v in table.items()}


def test_altitude_error_does_not_depend_on_home(tmp_path):
    def higher(tables):  # home lies 15 m above the origin that CTUN counts from; the tracking is perfect
        t = tables["ATT"]["t"]
        up = np.interp(t, [8, 18, 55], [0, 20, 20])
        tables["CTUN"] = {"t": t, "Alt": up, "DAlt": up.copy()}
        tables["POS"] = {"t": t, "RelHomeAlt": up - 15}
        tables["MODE"] = {"t": np.array([0.1]), "Mode": np.array([5]), "ModeNum": np.array([5]), "Rsn": np.array([1])}

    make(tmp_path / "f.bin")
    log = parse(tmp_path / "f.bin")
    higher(log.tables)
    assert figures(log)[1]["track_alt"]["value"] == 0
    f = Flight(log)
    assert f.value("alt_target")[1] == pytest.approx(f.value("alt")[1])  # the graph shows both from home


def test_error_pairs_values_of_one_record(tmp_path):
    def twice(tables):  # two records with every time stamp; the target jumps with each record
        a = tables["ATT"]
        a["t"] = a["t"] // 0.2 * 0.2
        a["DesYaw"] = np.where(np.arange(len(a["t"])) % 2, 100.0, 0.0)
        a["Yaw"] = a["DesYaw"] + 4

    _, m = made(tmp_path, twice)
    assert m["track_yaw"]["value"] == pytest.approx(4, abs=0.01)


def test_battery_figures_need_the_whole_flight(tmp_path):
    def late(tables):
        tables["BAT"] = keep_rows(tables["BAT"], tables["BAT"]["t"] > 31)

    _, m = made(tmp_path, late)
    for key in ("fly_mah", "mah_per_min", "fly_current", "fly_power", "fly_min_volt"):
        assert m[key]["value"] is None and "missing" in m[key]["note"], key

    def short(tables):
        k = (tables["VIBE"]["t"] > 30) & (tables["VIBE"]["t"] < 30.4)
        tables["VIBE"] = keep_rows(tables["VIBE"], k)

    _, m = made(tmp_path, short)
    assert m["vibe_median"]["value"] is None and m["vibe_clip"]["value"] is None


def test_a_restarted_charge_counter_goes_on(tmp_path):
    def restart(tables):
        b = tables["BAT"]
        k = b["t"] >= 40
        b["CurrTot"] = b["CurrTot"] - np.where(k, b["CurrTot"][k][0], 0)

    assert made(tmp_path, restart)[1]["fly_mah"]["value"] == pytest.approx(made(tmp_path)[1]["fly_mah"]["value"], rel=0.01)


def test_flickering_conditions_are_counted(tmp_path):
    def flicker(tables):
        g = tables["GPS"]
        g["Status"] = np.where((g["t"] > 10) & (np.arange(len(g["t"])) % 2 == 1), 1, g["Status"])

    assert 40 < made(tmp_path, flicker)[1]["no_fix"]["value"] < 55


def test_never_armed_has_no_counts_of_armed_time(tmp_path):
    def off(tables):
        tables["EV"] = keep_rows(tables["EV"], np.zeros(len(tables["EV"]["t"]), bool))
        tables["ARM"] = {"t": np.array([0.0]), "ArmState": np.array([0])}

    _, m = made(tmp_path, off, "radio_failsafe")
    assert m["fly_failsafes"]["value"] is None and m["fly_errors"]["value"] is None and "not armed" in m["fly_errors"]["note"]


def test_quadplane_yaw_target_counts_in_lift_modes_only(tmp_path):
    def cruise(tables):  # ArduPlane logs zero as the yaw target in forward flight
        a = tables["ATT"]
        a["Yaw"], a["DesYaw"] = np.full(len(a["t"]), 90.0), np.where(a["t"] < 30, 90.0, 0.0)
        tables["MODE"] = {"t": np.array([0.1, 29.95]), "Mode": np.array([18, 5]), "ModeNum": np.array([18, 5]), "Rsn": np.array([1, 1])}

    _, m = made(tmp_path, cruise, vehicle="ArduPlane V4.5.7 (abcdef12)", params={"Q_ENABLE": 1})
    assert m["track_yaw"]["value"] == pytest.approx(0, abs=0.01)


def test_log_that_starts_in_the_air_has_no_takeoff(tmp_path):
    def cut(tables):
        t = tables["ATT"]["t"]
        del tables["EV"]
        tables["STAT"] = {"t": t, "Armed": np.ones(len(t), int), "isFlying": (t < 50).astype(int)}

    p, m = made(tmp_path, cut)
    assert p["under_way"] == {"armed": True, "airborne": True} and "starts after the takeoff" in m["fly_time"]["note"]
    assert made(tmp_path)[0]["under_way"] == {"armed": False, "airborne": False}


def test_rate_needs_time(tmp_path):
    _, m = made(tmp_path, fault="radio_failsafe")
    assert m["fly_failsafes"]["value"] == 1 and m["event_rate"]["value"] is None
    _, m = made(tmp_path, fault="radio_failsafe", seconds=310)
    assert m["event_rate"]["value"] == pytest.approx(600 / 300, abs=0.1)


@pytest.mark.skipif(not (LOGS / "mechanical_fail.log").exists(), reason="run fetch_real_logs.py first")
def test_old_firmware_yaw_target_is_not_the_stick():
    log = parse(LOGS / "robert_lefebvre_octo_PM.log")
    f = Flight(log)
    assert f.channels["yaw_target"]["source"] == "ATT.NavYaw"
    assert figures(log)[1]["track_yaw"]["value"] < 10


@pytest.mark.skipif(not (LOGS / "skyhunter_00000008.BIN").exists(), reason="run fetch_real_logs.py first")
def test_real_flight_agrees_with_the_records():
    """Recomputed straight from the records, without the helpers under test."""
    log = parse(LOGS / "skyhunter_00000008.BIN")
    p, m = figures(log)
    bat, gps = log.get("BAT", "Volt", "Curr", inst=0), log.get("GPS", inst=0)
    joule = metres = 0.0
    for a, b in p["airborne"]:
        k = (bat["t"] >= a) & (bat["t"] <= b)
        joule += np.trapezoid(bat["Volt"][k].astype(float) * bat["Curr"][k], bat["t"][k])
        k = (gps["t"] >= a) & (gps["t"] <= b)
        metres += np.trapezoid(gps["Spd"][k].astype(float), gps["t"][k])
    assert m["fly_power"]["value"] == pytest.approx(joule / m["fly_time"]["value"], rel=0.01)
    assert m["wh_per_km"]["value"] == pytest.approx(joule / 3600 / (metres / 1000), rel=0.02)
