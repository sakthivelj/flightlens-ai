import json
from pathlib import Path

import numpy as np
import pytest
from make_log import make

from app import incidents
from app.analysis import Flight, analyse
from app.parsers import parse

LOGS = Path(__file__).parent / "real_logs"


def investigate(log):
    result, _ = analyse(log)
    json.dumps(result["incidents"], allow_nan=False)
    return result["incidents"]


def log_with(tmp_path, change=None, fault=None, **kw):
    """The 60 s hover of make_log (times are 1 s later in the log): takeoff at 8 s, landing at 55 s. `change` edits its tables."""
    make(tmp_path / "log.bin", fault, **kw)
    log = parse(tmp_path / "log.bin")
    if change:
        change(log)
    return log


def kinds(found):
    return [i["kind"] for i in found]


def check_shape(found):
    for i in found:
        a, b = i["window"]
        assert i["t"] - 30.001 <= a <= i["t"] <= b <= i["t"] + 10.001
        assert i["evidence"] and i["summary"] and i["inspection"] and i["alternatives"] and len(i["before"]) <= 20
        assert all(a <= x["t"] <= i["t"] for x in i["before"]) and [x["t"] for x in i["before"]] == sorted(
            x["t"] for x in i["before"]
        )
        assert all(x["evidence"] for x in i["factors"])
        if not i["factors"]:
            assert "does not show why" in i["summary"]
    assert len({i["id"] for i in found}) == len(found)


def tumble(start, end=60.0, fall=8.0):
    """Roll swings far from its zero target and the vehicle falls, by both height sources."""

    def change(log):
        att, pos = log.tables["ATT"], log.tables["POS"]
        k = (att["t"] >= start) & (att["t"] <= end)
        att["Roll"][k] = 120
        height = np.where(
            pos["t"] >= start,
            np.maximum(0, pos["RelHomeAlt"][np.searchsorted(pos["t"], start)] - fall * (pos["t"] - start)),
            pos["RelHomeAlt"],
        )
        pos["RelHomeAlt"] = height
        log.tables["BARO"] = {"t": pos["t"].copy(), "I": np.zeros(len(height)), "Alt": height.copy()}

    return change


@pytest.mark.parametrize(
    "fault",
    [None, "clipping", "voltage_dip", "gps_jump", "gps_records_missing", "log_gap", "no_vibration", "no_battery", "no_current"],
)
def test_no_false_alarm(tmp_path, fault):
    assert investigate(log_with(tmp_path, fault=fault)) == []


@pytest.mark.parametrize(
    "fault, kind, confirmed",
    [
        ("severe_vibration", "vibration", False),
        ("gps_loss", "gps_loss", True),
        ("power_cut", "power_interruption", False),
        ("crash", "crash", True),
    ],
)
def test_one_fault_gives_one_incident(tmp_path, fault, kind, confirmed):
    found = investigate(log_with(tmp_path, fault=fault))
    check_shape(found)
    assert kinds(found) == [kind] and found[0]["confirmed"] is confirmed


def test_failsafe_and_its_return_are_linked_but_not_doubled(tmp_path):
    found = investigate(log_with(tmp_path, fault="radio_failsafe"))
    check_shape(found)
    assert kinds(found) == ["radio_failsafe", "unexpected_rtl"]
    assert found[0]["t"] == 31 and found[0]["t_end"] == 34
    assert any(x["text"].startswith("Radio failsafe") for x in found[1]["before"])
    assert "radio failsafe" in found[1]["summary"]


def test_return_asked_by_the_pilot_is_not_an_incident(tmp_path):
    def change(log):
        log.tables["MODE"]["Rsn"][:] = 1  # both mode changes made with the switch
        del log.tables["ERR"]

    assert investigate(log_with(tmp_path, change, "radio_failsafe")) == []


def test_tumble_gives_loss_of_control_altitude_loss_and_inferred_crash(tmp_path):
    found = investigate(log_with(tmp_path, tumble(45)))
    check_shape(found)
    assert kinds(found) == ["loss_of_control", "altitude_loss", "crash"]
    assert found[0]["t"] == pytest.approx(45, abs=0.2) and not found[0]["confirmed"]
    assert found[1]["factors"][0]["text"].startswith("Loss of control came first")
    assert not found[2]["confirmed"] and "did not record one" in found[2]["summary"]


@pytest.mark.parametrize("mode", [1, 14])  # Acro and Flip have no target attitude to compare with
def test_flips_are_not_loss_of_control(tmp_path, mode):
    def change(log):
        k = (log.tables["ATT"]["t"] > 30) & (log.tables["ATT"]["t"] < 34)
        log.tables["ATT"]["Roll"][k] = 170
        log.tables["MODE"]["Mode"][:] = mode

    assert investigate(log_with(tmp_path, change)) == []


def test_short_attitude_error_is_not_loss_of_control(tmp_path):
    def change(log):
        k = (log.tables["ATT"]["t"] > 30) & (log.tables["ATT"]["t"] < 30.7)
        log.tables["ATT"]["Roll"][k] = 45

    assert investigate(log_with(tmp_path, change)) == []


def test_one_height_source_alone_does_not_prove_a_fall(tmp_path):
    def change(log):
        pos = log.tables["POS"]
        log.tables["BARO"] = {"t": pos["t"].copy(), "I": np.zeros(len(pos["t"])), "Alt": pos["RelHomeAlt"].copy()}
        k = (pos["t"] > 30) & (pos["t"] < 33)
        pos["RelHomeAlt"][k] -= 8 * (pos["t"][k] - 30)

    assert investigate(log_with(tmp_path, change)) == []

    def both(log):
        change(log)
        log.tables["BARO"]["Alt"] = log.tables["POS"]["RelHomeAlt"].copy()

    assert kinds(investigate(log_with(tmp_path, both, params={"WPNAV_SPEED_DN": 150}))) == ["altitude_loss"]
    assert investigate(log_with(tmp_path, both, params={"WPNAV_SPEED_DN": 500})) == []  # the vehicle is set to descend that fast
    assert investigate(log_with(tmp_path, both)) == []  # no descent limit in the log: not judged


def test_disarm_in_the_air(tmp_path):
    def change(log):
        ev = log.tables["EV"]
        keep = ev["Id"] != 18
        log.tables["EV"] = {c: v[keep] for c, v in ev.items()}
        k = log.tables["EV"]["Id"] == 11
        log.tables["EV"]["TimeUS"][k], log.tables["EV"]["t"][k] = 31_000_000, 31.0

    found = investigate(log_with(tmp_path, change))
    check_shape(found)
    assert kinds(found) == ["disarm_in_air"] and found[0]["confirmed"]


def test_failsafe_on_the_ground_is_information(tmp_path):
    def change(log):
        err = log.tables["ERR"]
        err["t"][:] = [6.5, 7.0]
        log.tables["MODE"]["t"][1] = 6.51

    found = investigate(log_with(tmp_path, change, "radio_failsafe"))
    assert kinds(found) == ["radio_failsafe"] and found[0]["status"] == "information" and "not flying" in found[0]["summary"]


def test_battery_failsafe_names_the_evidence(tmp_path):
    def change(log):
        log.tables["ERR"]["Subsys"][:] = 6
        log.tables["MODE"]["Rsn"][1] = 4
        log.tables["BAT"]["CurrTot"][:] = 4500

    found = investigate(log_with(tmp_path, change, "radio_failsafe"))
    assert kinds(found) == ["battery_failsafe", "unexpected_rtl"] and found[0]["status"] == "critical"
    assert found[0]["factors"][0]["evidence"][0]["text"] == "4500 mAh of 5000 mAh had been used"


def test_other_autopilots_use_events_and_their_own_limits(tmp_path):
    """PX4 has no ERR records and other failure limits. Its events carry the failsafe."""

    def change(log):
        log.autopilot, log.identity = "PX4", {"firmware": "PX4", "vehicle": "Multicopter"}
        log.events = [
            {
                "t": 20.0,
                "kind": "failsafe",
                "status": "warning",
                "title": "Manual control signal lost",
                "detail": "",
                "source": "vehicle_status",
            }
        ]
        log.tables["ATT"]["Roll"][(log.tables["ATT"]["t"] > 30) & (log.tables["ATT"]["t"] < 34)] = 80

    found = investigate(log_with(tmp_path, change, params={"FD_FAIL_R": 60, "FD_FAIL_P": 60}))
    assert kinds(found) == ["radio_failsafe", "loss_of_control"]
    assert "FD_FAIL_R" in found[1]["evidence"][1]["text"]
    assert kinds(investigate(log_with(tmp_path, change))) == ["radio_failsafe"]  # no limits in the log: not judged


def test_px4_attitude_limit_is_not_called_a_crash(tmp_path):
    """The failure detector, the failsafe state and a message report one thing. No impact is recorded."""

    def change(log):
        def event(t, kind, title):
            return {
                "t": t,
                "kind": kind,
                "status": "critical",
                "title": title,
                "detail": "While armed",
                "source": "vehicle_status",
            }

        log.autopilot = "PX4"
        log.events = [
            event(30.0, "crash", "Failure detector: roll angle limit exceeded"),
            event(30.1, "failsafe", "Failsafe active"),
            event(30.2, "failsafe", "Failsafe warning triggered"),
            event(45.0, "failsafe", "Failsafe active"),
        ]

    found = investigate(log_with(tmp_path, change))
    check_shape(found)
    assert kinds(found) == ["loss_of_control", "failsafe"] and found[0]["confirmed"] and "rash" not in found[0]["title"]
    assert [e["t"] for e in found[0]["evidence"]] == [30.0, 30.1, 30.2] and found[1]["t"] == 45


def test_opposite_motors(tmp_path):
    def change(log):
        t = log.tables["ATT"]["t"]
        hit = (t > 30) & (t < 32)
        log.tables["ATT"]["Roll"][hit] = 25
        log.tables["RCOU"] = {
            "t": t.copy(),
            "C1": np.where(hit, 1950.0, 1500),
            "C2": np.where(hit, 1150.0, 1500),
            "C3": np.full(len(t), 1500.0),
            "C4": np.full(len(t), 1500.0),
        }

    params = {
        "MOT_PWM_MIN": 1000,
        "MOT_PWM_MAX": 2000,
        "MOT_SPIN_MAX": 0.95,
        "FRAME_CLASS": 1,
        "FRAME_TYPE": 1,
        **{f"SERVO{i}_FUNCTION": 32 + i for i in range(1, 5)},
    }
    found = investigate(log_with(tmp_path, change, params=params))
    assert kinds(found) == ["motor_abnormality"] and "motor 2" in found[0]["evidence"][0]["text"] and not found[0]["confirmed"]
    assert investigate(log_with(tmp_path, change, params={**params, "FRAME_TYPE": 18})) == []  # unknown layout: no opposite motor


def test_missing_data_is_named_not_judged(tmp_path):
    def change(log):
        for name in ("ATT", "POS", "CTUN", "VIBE", "BAT", "GPS"):
            log.tables.pop(name)

    found = investigate(log_with(tmp_path, change, "crash"))
    check_shape(found)
    assert kinds(found) == ["crash"] and found[0]["factors"] == []
    assert {"Vibration levels", "Battery current"} <= set(found[0]["missing"])


def test_damaged_and_hostile_records(tmp_path):
    def change(log):
        tumble(40)(log)
        rng = np.random.default_rng(0)
        for name in ("ATT", "POS", "BAT", "VIBE", "CTUN", "BARO"):
            for c, v in log.tables[name].items():
                if v.dtype.kind == "f" and c != "t":
                    v[rng.integers(0, len(v), 40)] = np.nan
                    v[rng.integers(0, len(v), 10)] = np.inf
        n = 60_000  # a flapping failsafe
        t = np.linspace(9, 54, n)
        log.tables["ERR"] = {"t": t, "Subsys": np.where(np.arange(n) % 4 < 2, 5, 17), "ECode": np.arange(n) % 2}
        log.tables["MODE"] = {"t": t.copy(), "Mode": np.where(np.arange(n) % 2, 6, 5), "Rsn": np.full(n, 3)}

    found = investigate(log_with(tmp_path, change))
    check_shape(found)
    assert 1 < len(found) <= incidents.MAX_INCIDENTS and len(json.dumps(found)) < 1_000_000


def real(name):
    if not (LOGS / name).exists():
        pytest.skip("real logs not downloaded")
    found = investigate(parse(LOGS / name))
    check_shape(found)
    return found


def test_mechanical_failure_story():
    found = real("mechanical_fail.log")
    assert kinds(found) == ["fence_breach", "radio_failsafe", "unexpected_rtl", "loss_of_control", "altitude_loss", "crash"]
    lost, crash = found[3], found[5]
    assert 91 <= lost["t"] <= 94 and not lost["confirmed"] and crash["t"] == pytest.approx(110.1, abs=0.1) and crash["confirmed"]
    before = " ".join(x["text"] for x in crash["before"])
    assert "Radio failsafe" in before and "Loss of control" in before and "RTL" in before


def test_crash_check_that_may_be_false():
    found = real("nan.log")
    assert kinds(found) == ["gps_loss", "loss_of_control", "crash"] and found[0]["status"] == "information"
    assert "may be a false detection" in found[2]["summary"] and found[2]["confidence"] == "medium"
    assert any("accelerometer felt gravity" in e["text"] for x in found[2]["factors"] for e in x["evidence"])


def test_logs_that_end_in_the_air():
    found = real("tradheli_brownout.log")
    assert kinds(found)[-1] == "power_interruption" and found[-1]["status"] == "critical" and not found[-1]["confirmed"]
    found = real("robert_lefebvre_octo_PM.log")
    assert kinds(found) == ["gps_loss", "power_interruption"] and found[1]["confidence"] == "low"  # throttle was zero


@pytest.mark.parametrize(
    "name, expected",
    [
        ("tarot_x4_2024-08-05.bin", []),
        ("skyhunter_00000008.BIN", []),
        ("pymavlink_test.BIN", []),
        ("skyhunter_00000007.BIN", ["radio_failsafe"] * 2),
        ("quadplane_matekf405te_plane462.bin", ["ekf_failure", "power_interruption"]),
    ],
)
def test_other_real_logs(name, expected):
    found = real(name)
    assert kinds(found) == expected
    if name == "skyhunter_00000007.BIN":
        assert {i["status"] for i in found} == {"information"}


def test_height_of_records_is_not_joined_across_gaps():
    t = np.array([0, 0.5, 1.0, 10.0, 10.5, 11.0])
    rate = incidents.sink_rate(t, np.array([50.0, 50, 50, 0, 0, 0]))
    assert np.isnan(rate[3]) and rate[5] == 0


def test_flight_without_window(tmp_path):
    log = log_with(tmp_path)
    log.tables.pop("EV")
    f = Flight(log)
    assert incidents.investigate(f, [], []) == []
