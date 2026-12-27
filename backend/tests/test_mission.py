"""Mission, GPS and control figures, checked against flights whose answer is known."""
from pathlib import Path

import numpy as np
import pytest
from make_log import make

from app import control, gps, mission
from app.analysis import Flight, analyse
from app.parsers import parse
from app.privacy import anonymise

LOGS = Path(__file__).parent / "real_logs"
K = 111_319.49  # metres per degree
LAT, LON = 50.0, 8.0


def flight(tmp_path, change=None, fault=None, **kw):
    make(tmp_path / "f.bin", fault, **kw)
    log = parse(tmp_path / "f.bin")
    if change:
        change(log.tables)
    return log


def cmd(rows):
    """rows of (t, number, command, north m, east m, altitude)"""
    t, n, c, north, east, alt = map(np.array, zip(*rows))
    place = (north != 0) | (east != 0) | (n == 0)
    return {"t": t.astype(float), "CNum": n, "CId": c, "Lat": np.where(place, LAT + north / K, 0.0),
            "Lng": np.where(place, LON + east / K / np.cos(np.radians(LAT)), 0.0), "Alt": alt.astype(float),
            "Prm1": np.zeros(len(t)), "Prm2": np.zeros(len(t)), "Frame": np.full(len(t), 3)}


OLD = [(1.0, 0, 16, 0, 0, 0), (1.1, 1, 22, 0, 0, 30), (1.2, 2, 16, 900, 900, 30), (1.3, 3, 16, 900, 0, 30), (1.4, 4, 20, 0, 0, 0)]
NEW = [(3.0, 0, 16, 0, 0, 0), (3.1, 1, 22, 0, 0, 30), (3.2, 2, 16, 100, 7, 30), (3.3, 3, 21, 200, 0, 0)]


def fly(tables, rows=OLD + NEW, mode=3):
    """In Auto from 10 s, due north at 10 m/s, past item 2 at a distance of 7 m."""
    g = tables["GPS"]
    g["Lat"], g["Lng"] = LAT + np.clip(g["t"] - 10, 0, 20) * 10 / K, np.full(len(g["t"]), LON)
    tables["CMD"] = cmd(rows)
    tables["MODE"] = {"t": np.array([0.1, 10.0]), "Mode": np.array([5, mode]), "ModeNum": np.array([5, mode]), "Rsn": np.array([1, 1])}


def test_flown_mission(tmp_path):
    log = flight(tmp_path, fly)
    log.messages += [(12.0, "Mission: 2 WP"), (20.5, "Mission: 3 Land")]
    result = analyse(log)[0]
    m = result["mission"]
    # The second mission is shorter: items 2 and 3 are the new ones and item 4 of the first mission is gone.
    assert [(x["seq"], x["name"], x["position"]) for x in m["items"]] == [(1, "Takeoff", False), (2, "Waypoint", True), (3, "Land", True)]
    assert m["note"] == "" and m["flown"][0][0] == 10
    two, three = m["items"][1:]
    assert two["closest"]["m"] == pytest.approx(7, abs=0.2) and two["closest"]["t"] == pytest.approx(20, abs=0.2)
    assert two["started"] == [12.0] and three["leg_m"] == pytest.approx(np.hypot(100, 7), abs=0.3) and two["alt_ref"] == "above home"
    by = {x["key"]: x["value"] for x in m["metrics"]}
    assert by["mission_items"] == 3 and by["mission_started"] == 2 and by["mission_height"] == 30
    assert [w["seq"] for w in result["track"]["waypoints"]] == [2, 3]
    assert "lat" not in str(m) and "50.0" not in str(anonymise(result)["mission"])


def test_mission_that_was_not_flown_or_does_not_exist(tmp_path):
    m = mission.summary(Flight(flight(tmp_path, lambda t: fly(t, mode=5))))
    assert "did not fly it" in m["note"] and all(x["closest"] is None and not x["started"] for x in m["items"])
    assert {x["key"]: x["value"] for x in m["metrics"]}["mission_started"] == 0
    m = mission.summary(Flight(flight(tmp_path)))
    assert m["items"] == [] and m["metrics"] == [] and "no mission items" in m["note"]


def test_a_gap_in_the_path_is_not_a_close_pass(tmp_path):
    def hole(tables):
        fly(tables)
        g = tables["GPS"]
        keep = (g["t"] < 15) | (g["t"] > 27)
        tables["GPS"] = {k: v[keep] for k, v in g.items()}

    m = mission.summary(Flight(flight(tmp_path, hole)))
    assert m["items"][1]["closest"]["m"] > 40  # 50 m before it and 70 m after it, and nothing in between


def test_delay_and_offset(tmp_path):
    def late(tables):
        a = tables["ATT"]
        wave = lambda t: 15 * np.sin(t * 1.3) + 8 * np.sin(t * 2.9)
        a["DesRoll"], a["Roll"] = wave(a["t"]), wave(a["t"] - 0.3) + 2
        a["DesPitch"] = np.zeros(len(a["t"])) + 0.1

    m = {x["key"]: x for x in control.metrics(Flight(flight(tmp_path, late)))}
    assert m["roll_offset"]["value"] == pytest.approx(2, abs=0.3)  # the flight does not hold whole periods
    assert m["pitch_delay"]["value"] is None and "hardly moved" in m["pitch_delay"]["note"]
    assert m["roll_delay"]["value"] == pytest.approx(300, abs=100)


def test_gps_figures(tmp_path):
    m = {x["key"]: x for x in gps.metrics(Flight(flight(tmp_path, fault="gps_loss")))}
    assert m["gps_lost"]["value"] == pytest.approx(10, abs=0.5) and m["gps_missing"]["value"] == 0 and m["gps_apart"]["value"] is None
    m = {x["key"]: x for x in gps.metrics(Flight(flight(tmp_path, fault="gps_records_missing")))}
    assert m["gps_lost"]["value"] == 0 and m["gps_missing"]["value"] == pytest.approx(10, abs=0.5)
    m = gps.metrics(Flight(flight(tmp_path, lambda t: t.pop("GPS"))))
    assert [x["value"] for x in m] == [None]


@pytest.mark.parametrize("name, items, flown", [("skyhunter_00000008.BIN", 10, False), ("px4_wing_crash_v114.ulg", 3, True), ("mechanical_fail.log", 0, False)])
def test_real_missions(name, items, flown):
    if not (LOGS / name).exists():
        pytest.skip("run fetch_real_logs.py first")
    m = mission.summary(Flight(parse(LOGS / name)))
    assert len(m["items"]) == items and bool(m["flown"]) == flown


def test_px4_vibration_figures_are_shown():
    """The page once said that a PX4 log has no vibration records, next to its vibration graph."""
    path = LOGS / "px4_wing_crash_v114.ulg"
    if not path.exists():
        pytest.skip("run tests/fetch_real_logs.py first")
    got = {m["key"]: m["value"] for m in analyse(parse(path))[0]["vibration"]}
    assert got["px4_vibe"] == pytest.approx(38.7, abs=0.1) and got["px4_clip"] == 1026


def figures(m):
    return {x["key"]: x for x in m["metrics"]}


def test_a_mission_stored_after_the_flight_part_is_not_credited_with_it(tmp_path):
    log = flight(tmp_path, lambda t: fly(t, rows=OLD + [(r[0] + 22, *r[1:]) for r in NEW]))  # Auto from 10 s, new mission at 25 s
    log.messages.append((12.0, "Mission: 2 WP"))
    m = mission.summary(Flight(log))
    assert len(m["items"]) == 3 and m["items"][1]["started"] == [] and m["flown"][0][0] == 25 and "Another mission was flown earlier" in m["note"]
    # The same mission written again is still the same mission.
    m = mission.summary(Flight(flight(tmp_path, lambda t: fly(t, rows=NEW + [(r[0] + 22, *r[1:]) for r in NEW]))))
    assert m["flown"][0][0] == 10 and m["note"] == ""


def test_takeoff_item_starts_on_the_ground(tmp_path):
    def early(tables):
        fly(tables, rows=NEW + [(f_armed + 0.2, 1, 22, 0, 0, 30)])
        tables["MODE"]["t"] = np.array([0.1, f_armed + 0.1])

    f_armed = Flight(flight(tmp_path)).armed[0][0]
    f = Flight(flight(tmp_path, early))
    assert f.airborne and f.airborne[0][0] > f_armed + 0.2
    assert mission.summary(f)["items"][0]["started"] == [pytest.approx(f_armed + 0.2)]


def test_telemetry_without_mission_mode_is_not_a_no(tmp_path):
    log = flight(tmp_path, lambda t: fly(t, mode=5))
    log.lossy = True
    m = mission.summary(Flight(log))
    assert not m["known"] and "does not show" in m["note"] and figures(m)["mission_started"]["value"] is None and figures(m)["mission_time"]["value"] is None


def test_px4_newer_mission_replaces_the_older_one(tmp_path):
    log = flight(tmp_path, lambda t: fly(t, rows=[(12, 1, 16, 50, 0, 20), (15, 2, 16, 90, 0, 20), (16, 3, 16, 95, 0, 20),
                                                  (24, 1, 22, 150, 0, 60), (25, 1, 16, 150, 0, 60), (27, 2, 16, 180, 0, 60)]))
    log.autopilot, log.tables["CMD"]["Plan"] = "PX4", np.array([1, 1, 1, 2, 2, 2])
    m = mission.summary(Flight(log))
    assert [(x["name"], x["alt"], x["started"]) for x in m["items"]] == [("Waypoint", 60, [24, 25]), ("Waypoint", 60, [27])]


def test_highest_altitude_names_its_reference(tmp_path):
    def frames(values):
        def change(tables):
            fly(tables, rows=NEW)
            tables["CMD"]["Frame"] = np.array(values)
        return figures(mission.summary(Flight(flight(tmp_path, change))))["mission_height"]

    assert frames([0, 0, 0, 0])["value"] == 30 and "Above sea level" in frames([0, 0, 0, 0])["note"]
    assert frames([3, 3, 10, 3])["value"] is None and "different" in frames([3, 3, 10, 3])["note"]


def test_no_delay_is_claimed_for_a_vehicle_that_does_not_follow(tmp_path):
    wave = lambda t: 5 * np.sin(t * 1.3) + 3 * np.sin(t * 2.9)

    def stuck(tables):
        a = tables["ATT"]
        a["DesRoll"], a["Roll"] = wave(a["t"]), np.zeros(len(a["t"]))
        a["DesPitch"], a["Pitch"] = wave(a["t"]), wave(a["t"] - 0.3) + 8

    m = {x["key"]: x for x in control.metrics(Flight(flight(tmp_path, stuck)))}
    assert m["roll_delay"]["value"] is None and "do not match" in m["roll_delay"]["note"]
    assert m["pitch_delay"]["value"] == pytest.approx(300, abs=100)  # a steady offset does not hide the delay


def test_wait_for_a_fix_counts_without_arming_records(tmp_path):
    def wait(tables):
        tables["GPS"]["Status"] = np.where(tables["GPS"]["t"] < 8, 1, 3)

    f = Flight(flight(tmp_path, wait))
    f.armed = []
    m = {x["key"]: x for x in gps.metrics(f)}
    assert m["gps_lost"]["value"] == pytest.approx(8 - f.gps["t"][0], abs=0.3)
    f.fix[:] = False
    assert "never had" in {x["key"]: x for x in gps.metrics(f)}["gps_missing"]["note"]
