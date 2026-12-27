"""Automatic incident investigation: what happened, what came before it, and what the evidence allows us to say.

Two kinds of incident, never mixed: records of the autopilot (confirmed) and patterns that this code finds in the data
(not confirmed). A factor is a possibility that the evidence in the window supports. It is never called the cause.
"""

import re
from bisect import bisect_left, bisect_right

import numpy as np

from . import analysis as an  # as a module: analysis imports this file first
from .ardupilot import FAILSAFE_REASONS

IDLE = "The throttle output was already zero"  # also written by rule PWR-002

BEFORE_S, AFTER_S = 30.0, 10.0
MAX_INCIDENTS, MAX_BEFORE, MAX_ITEMS = 50, 20, 2000
G = 9.80665

# ArduCopter/crash_check.cpp (Copter-4.5): control counts as lost when the thrust direction is more than 30 degrees from
# its target for one second (PARACHUTE_CHECK_*), and a crash check also needs at least 15 degrees of lean (CRASH_CHECK_*).
ERROR_DEG, LEAN_DEG, LOST_S = 30.0, 15.0, 1.0
FULL_THROTTLE = 90.0  # percent; THRUST_LOSS_CHECK_MINIMUM_THROTTLE in the same file
# crash_check.cpp skips Acro and Flip, and Autorotate on helicopters. Throw and Turtle start upside down on purpose.
NO_ANGLE_MODES = {"Acro", "Flip", "Autorotate", "Throw", "Turtle"}
MANUAL_THROTTLE = NO_ANGLE_MODES | {"Stabilize", "Stabilized", "Manual", "Drift", "Sport", "Rattitude", "Guided NoGPS"}
TECS_MODES = {"Circle", "FBWB", "Cruise", "Auto", "RTL", "Loiter", "Guided", "Takeoff", "Autoland"}
# Everything below is a FlightLens choice, not an ArduPilot limit.
SINK_FACTOR, MIN_DROP_M, IN_AIR_M = 2.0, 5.0, 2.0
IMPACT_MS2, IMPACT_SINK, IMPACT_LEAN = 5 * G, 5.0, 60.0
HEIGHT_CONFLICT_M = 10.0

ERRORS = {
    2: "radio_failsafe",
    5: "radio_failsafe",
    6: "battery_failsafe",
    7: "gps_loss",
    8: "gcs_failsafe",
    9: "fence_breach",
    16: "ekf_failure",
    17: "ekf_failure",
    25: "motor_abnormality",
    29: "vibration",
    20: "failsafe",
    23: "failsafe",
    26: "sensor_failure",
    27: "failsafe",
    28: "failsafe",
    31: "failsafe",
    3: "sensor_failure",
    4: "sensor_failure",
    11: "sensor_failure",
    18: "sensor_failure",
    1: "system_error",
    19: "system_error",
    30: "system_error",
}
WORDS = [
    ("battery_failsafe", r"batter|low.?volt"),
    ("radio_failsafe", r"radio|\brc\b|throttle|manual control|remote control"),
    ("gcs_failsafe", r"\bgcs\b|ground station|ground control|data.?link"),
    ("ekf_failure", r"\bekf\b|estimat|dead reckoning"),
    ("gps_loss", r"\bgps\b|\bgnss\b|global position|position lo"),
    ("fence_breach", r"fence"),
    ("motor_abnormality", r"motor|\besc\b|thrust"),
]
TEXTS = [
    ("motor_abnormality", r"^potential thrust loss|^motor \d+ (?:fail|lost)"),
    ("ekf_failure", r"^ekf variance|^ahrs: dcm active"),
    ("disarm_in_air", r"^motors emergency stopped$|^motor interlock disabled$|^parachute released$"
     r"|kill[- ]switch engaged|\bkill engaged|flight terminat(?:ed|ion active)"),
]
WARNING_TEXT = re.compile(
    r"fail|error|lost|unhealthy|glitch|variance|dcm active|imbalance|crash|brown|emergenc|stopped|inconsistent"
    r"|not healthy|bad |critical|terminat",
    re.I,
)
RTL = re.compile(r"^(?:smart |auto )?q?rtl\b|^return", re.I)
# Reasons for a return that somebody or the mission asked for: pilot, ground station, mission, script, switch.
ASKED = {1, 2, 8, 18, 32, 41, 42, 52, 53}

TITLES = {
    "crash": "Crash",
    "loss_of_control": "Loss of control",
    "altitude_loss": "Sudden loss of altitude",
    "battery_failsafe": "Battery failsafe",
    "gps_loss": "GPS position lost",
    "radio_failsafe": "Radio failsafe",
    "gcs_failsafe": "Ground station failsafe",
    "ekf_failure": "Position estimator (EKF) failure",
    "fence_breach": "Fence breach",
    "motor_abnormality": "Motor or thrust problem",
    "vibration": "Excessive vibration",
    "disarm_in_air": "Motors switched off in the air",
    "power_interruption": "The log ends in the air",
    "unexpected_rtl": "Unexpected return to home",
    "sensor_failure": "Sensor error",
    "system_error": "Flight controller error",
    "failsafe": "Failsafe",
}
MEASURED = {"vibration", "loss_of_control", "altitude_loss", "gps_loss"}  # their evidence gives the peak or length of a period
SEVERE = {
    "crash",
    "loss_of_control",
    "altitude_loss",
    "disarm_in_air",
    "power_interruption",
    "ekf_failure",
    "battery_failsafe",
    "motor_abnormality",
}
# For equal times: triggers before what they trigger.
RANK = [
    "gps_loss",
    "sensor_failure",
    "system_error",
    "ekf_failure",
    "vibration",
    "motor_abnormality",
    "battery_failsafe",
    "radio_failsafe",
    "gcs_failsafe",
    "fence_breach",
    "failsafe",
    "unexpected_rtl",
    "loss_of_control",
    "altitude_loss",
    "disarm_in_air",
    "crash",
    "power_interruption",
]


def num(x, digits=1):
    return round(float(x), digits)


def at(f, name, t, tolerance=2.0):
    """Recorded value nearest to `t`, or None."""
    tv = f.channels.get(name)
    if tv is None:
        return None
    x = float(an.nearest(tv["t"], tv["v"], np.array([t]), tolerance)[0])
    return x if np.isfinite(x) else None


def sink_rate(t, v, over=1.0):
    """Average descent rate over the last `over` seconds at each sample. NaN where the records do not allow it."""
    if len(t) < 2:
        return np.full(len(t), np.nan)
    i = np.maximum(np.searchsorted(t, t - over, "right") - 1, 0)
    dt = t - t[i]
    ok = (dt >= 0.5 * over) & (dt <= 2 * over)
    return np.where(ok, (v[i] - v) / np.where(ok, dt, 1), np.nan)


def lean_deg(roll, pitch):
    return np.degrees(np.arccos(np.clip(np.cos(np.radians(roll)) * np.cos(np.radians(pitch)), -1, 1)))


def joined(ranges, gap):
    out = []
    for a, b in ranges:
        if out and a - out[-1][1] <= gap:
            out[-1] = (out[-1][0], b)
        else:
            out.append((a, b))
    return out


def is_flying(f, t):
    """True, False, or None when the log does not say."""
    if f.airborne is not None:
        i = bisect_right(f.airborne, (t + 0.2, np.inf)) - 1
        return i >= 0 and t <= f.airborne[i][1] + 1.0
    h = at(f, "alt", t)
    return True if h is not None and h > IN_AIR_M else None


def mode_at(f, t):
    i = bisect_right([m["t0"] for m in f.modes], t) - 1
    return f.modes[i]["name"] if i >= 0 else None


def in_modes(f, t, names):
    """Which times fall in one of the modes `names`."""
    if not f.modes:
        return np.zeros(len(t), bool)
    i = np.searchsorted([m["t0"] for m in f.modes], t, "right") - 1
    return np.array([m["name"] in names for m in f.modes])[np.maximum(i, 0)] & (i >= 0)


def pair(f, a, b, ranges=None):
    """Two channels on the times of the first. Pairs without a close second value are left out."""
    t, x = f.value(a, ranges)
    y = an.nearest(*f.value(b), t, 0.5)
    ok = np.isfinite(y)
    return t[ok], x[ok], y[ok]


def attitude(f, ranges=None):
    """(t, lean, error from the target). Error is None without targets."""
    t, roll, pitch = pair(f, "roll", "pitch", ranges)
    if not len(t):
        return t, roll, None
    lean = lean_deg(roll, pitch)
    if "roll_target" not in f.channels or "pitch_target" not in f.channels:
        return t, lean, None
    tr, tp = (np.radians(an.nearest(*f.value(n), t, 0.5)) for n in ("roll_target", "pitch_target"))
    r, p = np.radians(roll), np.radians(pitch)
    # Angle between the actual and the wanted thrust direction, as get_att_error_angle_deg() in AC_AttitudeControl.
    dot = (
        np.sin(p) * np.cos(r) * np.sin(tp) * np.cos(tr) + np.sin(r) * np.sin(tr) + np.cos(p) * np.cos(r) * np.cos(tp) * np.cos(tr)
    )
    return t, lean, np.degrees(np.arccos(np.clip(dot, -1, 1)))


def acceleration(f):
    """(t, x, y, z) of the first IMU."""
    x = f.log.get("IMU", "AccX", "AccY", "AccZ", inst=0)
    if not x:
        return (np.array([]),) * 4
    a = np.stack([x[c].astype(float) for c in ("AccX", "AccY", "AccZ")])
    ok = (np.abs(a) < 1e4).all(0)  # also drops NaN
    return x["t"][ok], *a[:, ok]


def outputs(f):
    """({motor number: (t, 0..1 of the configured range)}, upper limit, opposite pairs or None)."""
    P = f.param
    low, high = (P("MOT_PWM_MIN") or P("RC3_MIN") or 0), (P("MOT_PWM_MAX") or P("RC3_MAX") or 0)
    if f.firmware != "ArduCopter" or f.vehicle != "Multicopter" or not 800 <= low < high <= 2200:
        return {}, 1.0, None
    tb, cols = f.log.get("MOT", "Mot1"), {}
    if tb:
        cols = {i: f"Mot{i}" for i in range(1, 9) if f"Mot{i}" in tb}
    elif tb := f.log.get("RCOU"):
        for n in range(1, 15):  # SERVOn_FUNCTION 33 to 40 is motor 1 to 8 (SRV_Channel.h)
            if 33 <= (P(f"SERVO{n}_FUNCTION") or 0) <= 40 and f"C{n}" in tb:
                cols[int(P(f"SERVO{n}_FUNCTION")) - 32] = f"C{n}"
    out = {i: (tb["t"], (tb[c].astype(float) - low) / (high - low)) for i, c in sorted(cols.items())}
    top = P("MOT_SPIN_MAX") or (P("MOT_TCRV_MAXPCT") or 95) / 100
    # AP_MotorsMatrix.cpp: in the Plus and X layouts of a quad and a hexa, motors 1-2, 3-4 and 5-6 face each other.
    frame = P("FRAME_CLASS") or {4: 1}.get(len(out))
    plain = P("FRAME_TYPE", "FRAME") in (0, 1)
    pairs = [(a, a + 1) for a in range(1, len(out), 2)] if plain and (frame, len(out)) in ((1, 4), (2, 6)) else None
    return out, float(top), pairs


# --- the timeline of notable things ---------------------------------------------------------


def wording(e):
    if e["source"] == "MODE" and e["title"].startswith("Mode: "):
        return f"Mode changed to {e['title'][6:]}" + (
            f" because of {e['detail'][8:]}" if e["detail"].startswith("Reason: ") else ""
        )
    return f"{e['title']}: {e['detail'][0].lower() + e['detail'][1:]}" if e["detail"] else e["title"]


def notable(f, events, moments) -> list[dict]:
    """Everything worth telling about the log, in order. `tag` links an item to a possible factor; `p` ranks it (0 first).

    `known` holds the text as it was at each of the `moments` (in order) that lie inside the item: a later peak can be a result."""
    out = []

    def add(t, text, source, confirmed=False, tag="", p=2, end=None, key=None, known=None):
        out.append(
            {
                "t": num(t, 3),
                "end": num(t if end is None else end, 3),
                "text": text[:240],
                "source": source,
                "confirmed": confirmed,
                "tag": tag,
                "p": p,
                "key": key,
                "known": known or {},
            }
        )

    def ranges(items, text, source, **kw):
        for a, b in items[:MAX_ITEMS]:
            inside = moments[bisect_left(moments, num(a, 3)) : bisect_left(moments, b)]
            add(a, text(a, b), source, end=b, known={t: text(a, max(a, t))[:240] for t in inside}, **kw)

    for e in f.events:
        text = wording(e)
        kind, bad = e["kind"], e["status"] in ("warning", "critical")
        tag = ""
        if "error" in e:
            tag = (
                {
                    "gps_loss": "gps",
                    "ekf_failure": "ekf",
                    "sensor_failure": "sensor",
                    "system_error": "system",
                    "vibration": "vib",
                    "battery_failsafe": "volt",
                    "motor_abnormality": "thrust",
                }.get(ERRORS.get(e["error"][0]), "")
                if bad
                else ""
            )
            tag = "gps" if e["error"][0] == 11 and bad else tag
        elif kind == "gps" and bad:
            tag = "gps"
        elif kind == "message":
            if not WARNING_TEXT.search(e["title"]):
                continue
            tag = "ekf" if re.search(r"ekf|ahrs", e["title"], re.I) else ""
        elif kind == "mode":
            tag = "mode"
        p = (
            0
            if kind in ("failsafe", "error", "crash") and bad
            else 1
            if bad or kind in ("mode", "arming", "message", "gps")
            else 3
        )
        add(e["t"], text, e["source"], e["confirmed"], tag, p, key=(e["t"], e["source"], e["title"]))

    ours = f.log.autopilot == "ArduPilot"
    low = max(f.param("BATT_LOW_VOLT", "FS_BATT_VOLTAGE") or 0, f.param("BATT_CRT_VOLT") or 0)
    t, v = f.value("batt_volt", f.window)
    if low > 0 and len(v):
        ranges(
            joined(an.spans(t, v < low), 2),
            lambda a, b: f"Battery voltage below your limit of {low:g} V, lowest {v[an.between(t, a, b)].min():.2f} V",
            f.channels["batt_volt"]["source"],
            tag="volt",
            p=1,
        )
    t, v = f.value("board_volt", f.window)
    if ours and len(v) > 4:
        mid = float(np.median(v))
        ranges(
            joined(an.spans(t, v < mid - 0.15), 2),
            lambda a, b: f"Board voltage fell to {v[an.between(t, a, b)].min():.2f} V, normally {mid:.2f} V",
            f.channels["board_volt"]["source"],
            tag="board",
            p=1,
        )
    if ours and f.vehicle in an.VIBE_VEHICLES:
        for i, name in ((i, f"vibe_{ax}{s}") for i, s in enumerate(("", "_2", "_3")) for ax in "xyz"):
            t, v = f.value(name, f.window)
            ranges(
                joined(an.spans(t, v > 30), 2),
                lambda a, b: (
                    f"Vibration above 30 m/s² on IMU {i + 1} {name[5].upper()}, highest {v[an.between(t, a, b)].max():.0f} m/s²"
                ),
                f"VIBE[{i}]",
                tag="vib",
                p=2,
            )
    for name in ("clip", "clip_2", "clip_3"):
        if name in f.channels:
            times = f.clips(name)[1]
            steps = joined([(x, x) for x in times.tolist()], 3)
            ranges(steps, lambda a, b: "The accelerometer hit its measuring limit", f.channels[name]["source"], tag="vib", p=2)
    t, v = f.value("gps_hdop", f.window)
    if len(v):
        ranges(
            joined(an.spans(t, v > 2.0, 1.0), 2),
            lambda a, b: f"Poor GPS accuracy, HDOP up to {v[an.between(t, a, b)].max():.1f}",
            "GPS.HDop",
            tag="gps",
            p=2,
        )
    t, v = f.value("throttle", f.window)
    if len(v) > 1:
        up = -sink_rate(t, v, 1.0)
        ranges(
            joined(an.spans(t, np.abs(up) >= 30), 1),
            lambda a, b: f"Throttle output changed quickly, to {at(f, 'throttle', b):.0f} %",
            f.channels["throttle"]["source"],
            p=3,
        )
        t2, cur, thr = pair(f, "batt_curr", "throttle", f.window)
        if len(cur) > 4:
            normal = np.median(np.lib.stride_tricks.sliding_window_view(np.pad(cur, (10, 0), mode="edge"), 11), axis=1)
            weak = (thr >= FULL_THROTTLE) & (cur < 0.6 * normal) & (normal > 2)
            ranges(
                joined(an.spans(t2, weak), 3),
                lambda a, b: (
                    f"Battery current fell to {cur[an.between(t2, a, b)].min():.0f} A although the throttle output "
                    f"was at least {FULL_THROTTLE:.0f} % (about {normal[np.searchsorted(t2, a) - 1]:.0f} A just before)"
                ),
                f.channels["batt_curr"]["source"],
                tag="thrust",
                p=1,
            )
    t, base, other = pair(f, "alt", "baro_alt", f.window)
    if len(t) > 10 and f.channels["alt"]["source"] != f.channels["baro_alt"]["source"]:
        diff = np.abs(base - other - np.median((base - other)[:10]))
        ranges(
            joined(an.spans(t, diff > HEIGHT_CONFLICT_M, 0.3), 3),
            lambda a, b: f"The altitude and the barometer moved apart by up to {diff[an.between(t, a, b)].max():.0f} m",
            f"{f.channels['alt']['source']}, {f.channels['baro_alt']['source']}",
            tag="height",
            p=1,
        )
    if f.firmware == "ArduCopter":
        t, _, err = attitude(f, f.window)
        if err is not None:
            ranges(
                joined(an.spans(t, (err > 15) & ~in_modes(f, t, NO_ANGLE_MODES), 0.3), 1),
                lambda a, b: f"Roll or pitch moved more than 15° from its target, up to {err[an.between(t, a, b)].max():.0f}°",
                "ATT",
                tag="att",
                p=2,
            )
    t, x, y, z = acceleration(f)
    fly = an.inside(t, f.window)
    size = np.sqrt(x**2 + y**2 + z**2)
    if fly.any():
        t, size = t[fly], size[fly]
        ranges(
            joined(an.spans(t, size > 3 * G), 1),
            lambda a, b: f"Strong shock of {size[an.between(t, a, b)].max() / G:.1f} g",
            "IMU[0]",
            tag="shock",
            p=1,
        )
    motors, top, _ = outputs(f)
    for i, (t, v) in motors.items():
        k = an.inside(t, f.window)
        ranges(
            joined(an.spans(t[k], v[k] >= top - 0.005, 0.5), 0.5),
            lambda a, b: f"Motor {i} output stayed at its upper limit for {b - a:.1f} s",
            "motor outputs",
            tag="motor",
            p=2,
        )
    for e in events:  # what the rules measured and nothing above covers
        if e["source"].startswith("rule ") and e["source"][5:] not in ("VIB-001", "BAT-001", "GPS-002", "PWR-002"):
            add(
                e["t"], e["title"], e["source"], tag="gps" if "GPS" in e["source"] else "ekf" if "EKF" in e["source"] else "", p=1
            )
    return sorted(out, key=lambda x: x["t"])


def known_by(x, t):
    """The text of a notable item with only what was measured up to `t`, which is the time of an incident."""
    return x["known"].get(t, x["text"]) + x.get("since", "")


# --- detectors ------------------------------------------------------------------------------


def incident(kind, t, end, confirmed, confidence, summary, evidence, title=None, status=None, keys=(), **more):
    return {
        "kind": kind,
        "title": title or TITLES[kind],
        "t": num(t, 3),
        "t_end": num(max(t, end), 3),
        "confirmed": confirmed,
        "confidence": confidence,
        "status": status or ("critical" if kind in SEVERE else "warning"),
        "summary": summary,
        "evidence": evidence,
        "keys": set(keys),
        **more,
    }


def record_kind(e):
    """Which incident a recorded event stands for, or None."""
    text = f"{e['title']} {e['detail']}"
    if "error" in e:
        s, c = e["error"]
        return ("loss_of_control" if c == 2 else "crash") if s == 12 else "gps_loss" if (s, c) == (11, 2) else ERRORS.get(s)
    if e["source"] == "MODE" and "crash" in text:
        return "crash"
    if re.match(r"Failure detector: (roll|pitch) angle limit", text):  # PX4: lost control, which is not yet an impact
        return "loss_of_control"
    if e["kind"] == "crash":
        return "crash"
    if e["kind"] == "failsafe":
        return next((k for k, w in WORDS if re.search(w, text, re.I)), "failsafe")
    if e["kind"] == "error" and e["status"] in ("warning", "critical"):
        return next(
            (k for k, w in WORDS if k in ("ekf_failure", "motor_abnormality", "gps_loss") and re.search(w, text, re.I)),
            "sensor_failure" if re.search(r"sensor|gyro|accel|compass|magnet|baro|airspeed|\bimu\b", text, re.I) else None,
        )
    if e["kind"] in ("message", "event"):
        return next((k for k, w in TEXTS if re.search(w, e["title"], re.I)), None)
    return None


def heights(f, t):
    """(channel, height above the takeoff point) at `t`, for each height source that has both."""
    start = max((a for a, _ in f.airborne or [] if a <= t), default=0)
    return [
        (n, h - base)
        for n in ("alt", "baro_alt")
        if (h := at(f, n, t, 1.0)) is not None and (base := at(f, n, start, 1.0)) is not None
    ]


def stopped_in_air(f, e):
    """Whether a recorded motor stop is more than the end of a landing."""
    if f.airborne is not None:  # is_flying() still counts the second after a landing, but here the landing decides
        i = bisect_right(f.airborne, (e["t"] + 0.05, np.inf)) - 1
        if i < 0 or e["t"] > f.airborne[i][1] + 0.05:
            return False
    if e["title"] == "Motor interlock disabled":  # also written at every disarm; on a helicopter it starts an autorotation
        i = bisect_right(f.armed or [], (e["t"], np.inf)) - 1
        if f.vehicle != "Multicopter" or i < 0 or e["t"] > f.armed[i][1] - 0.5:
            return False
    return e["title"] == "Parachute released" or min((h for _, h in heights(f, e["t"])), default=np.inf) > IN_AIR_M


def stops_in_air(f):
    return [e for e in f.while_armed() if record_kind(e) == "disarm_in_air" and stopped_in_air(f, e)]


def recorded(f):
    """One incident for each thing the autopilot recorded while armed. Records of one thing within two seconds are joined."""
    out, last = [], {}
    cleared = {}
    for e in f.events:
        if "error" in e and e["error"][1] == 0:
            cleared.setdefault(e["error"][0], []).append(e["t"])
    for e in f.while_armed():
        kind = record_kind(e)
        if kind is None or (e["kind"] in ("message", "event") and is_flying(f, e["t"]) is False):
            continue
        if kind == "disarm_in_air" and not stopped_in_air(f, e):
            continue
        group = (
            (kind, e["title"])
            if kind in ("sensor_failure", "system_error") or e["source"] == "ERR" and kind == "failsafe"
            else kind
        )
        line, key = {"text": wording(e)[:300], "t": e["t"], "source": e["source"]}, (e["t"], e["source"], e["title"])
        ends = cleared.get(e["error"][0], []) if "error" in e else []
        k = bisect_left(ends, e["t"])
        end = ends[k] if k < len(ends) else e["t"]
        prev = last.get(group)
        if prev and e["t"] - prev["last"] <= (5 if kind == "crash" else 2):
            if len(prev["evidence"]) < 8:
                prev["evidence"].append(line)
            prev["keys"].add(key)
            prev.update(last=e["t"], t_end=max(prev["t_end"], num(end, 3)))
            continue
        title = TITLES[kind]
        if kind == "crash":
            title = "Hard landing" if e["title"].lower().startswith("hard landing") else "Crash detected by the autopilot"
        elif kind == "gps_loss" and "error" in e and e["error"][0] == 11:
            title = "GPS position glitch"
        elif kind == "disarm_in_air":
            chute = e["title"] == "Parachute released"
            title = "Parachute released" if chute else "Motor stop recorded" + (" in the air" if is_flying(f, e["t"]) else "")
        elif kind in ("sensor_failure", "system_error", "failsafe") and e["source"] == "ERR":
            title = f"{title}: {e['title']}" if kind != "failsafe" else e["title"]
        last[group] = incident(
            kind,
            e["t"],
            end,
            True,
            "high",
            "",
            [line],
            title,
            "warning" if e["title"].lower().startswith("ahrs: dcm") else None,
            keys=[key],
            last=e["t"],
            cleared=k < len(ends),
        )
        out.append(last[group])
    # "A failsafe is active" without a reason belongs to the named event recorded at the same moment.
    named = [i for i in out if i["title"] != TITLES["failsafe"]][:MAX_ITEMS]
    times, rest = [i["t"] for i in named], []
    for i in out:
        k = bisect_left(times, i["t"] - 2)
        if i["title"] != TITLES["failsafe"] or k == len(times) or times[k] > i["t"] + 2:
            rest.append(i)
            continue
        named[k]["evidence"] += i["evidence"][:2]
        named[k]["keys"] |= i["keys"]
    return rest


def gps_losses(f, found):
    """The receiver reported no fix in flight. Joined with the failsafe that it triggered."""
    for a, b in f.no_fix[:MAX_ITEMS]:
        if b - a < 1.0 or not (is_flying(f, a) or is_flying(f, b)):
            continue
        line = {"text": f"The receiver reported no 3D fix for {b - a:.1f} s", "t": num(a, 3), "source": "GPS.Status"}
        key = (num(a, 3), "GPS", "No 3D GPS fix")
        same = next((i for i in found if i["kind"] == "gps_loss" and a - 2 <= i["t"] <= b + 2), None)
        if same:
            same["evidence"].insert(0, line)
            same["keys"].add(key)
            same.update(t=min(same["t"], num(a, 3)), t_end=max(same["t_end"], num(b, 3)))
        else:
            never = not (f.fix & (f.gps["t"] < a)).any()
            title = "Flight without a GPS position" if never else None
            found.append(incident("gps_loss", a, b, True, "high", "", [line], title, keys=[key], cleared=b < f.duration - 1))


def control_losses(f, found):
    """ArduCopter: the thrust direction stays far from its target. PX4: beyond the vehicle's own failure limits."""
    if f.firmware == "ArduCopter":
        t, lean, err = attitude(f, f.window)
        if err is None:
            return
        bad, need = (err > ERROR_DEG) & (lean > LEAN_DEG) & ~in_modes(f, t, NO_ANGLE_MODES), LOST_S
        what, limit = err, f"ArduCopter treats more than {ERROR_DEG:.0f}° for {LOST_S:.0f} s as lost control (crash_check.cpp)"
        if re.match(r"V([0-2]\.|3\.[01]\b)", f.version or ""):  # crash_check.pde of 3.1 has another check, 3.2 has this one
            limit = f"FlightLens uses the limit of ArduCopter 3.2 and later, {ERROR_DEG:.0f}° for {LOST_S:.0f} s. "
            limit += "This version has no such check"
        say = "from the target"
    elif f.log.autopilot == "PX4" and f.vehicle == "Multicopter" and (f.param("FD_FAIL_R") or f.param("FD_FAIL_P")):
        t, roll, pitch = pair(f, "roll", "pitch", f.window)  # FailureDetector::updateAttitudeStatus
        r, p = (abs(f.param(n) or 0) or 999 for n in ("FD_FAIL_R", "FD_FAIL_P"))
        bad = ((np.abs(roll) > r) | (np.abs(pitch) > p)) & ~in_modes(f, t, NO_ANGLE_MODES)
        need, what = (
            max(f.param("FD_FAIL_R_TTRI") or 0.3, f.param("FD_FAIL_P_TTRI") or 0.3),
            np.maximum(np.abs(roll), np.abs(pitch)),
        )
        limit, say = f"This vehicle's own limits: roll {r:g}°, pitch {p:g}° (FD_FAIL_R, FD_FAIL_P)", "of roll or pitch"
    else:
        return
    parts = an.spans(t, bad)
    for a, b in joined(parts, 1.0)[:MAX_ITEMS]:
        inner = [(c, d) for c, d in parts[bisect_left(parts, (a, a)) : bisect_right(parts, (b, np.inf))]]
        k = an.between(t, a, b)
        if sum(d - c for c, d in inner) < need or bad[k].sum() < 3:
            continue
        peak = float(what[k].max())
        evidence = [
            {
                "text": f"Attitude up to {peak:.0f}° {say} between {an.clock(a)} and {an.clock(b)}",
                "t": num(a, 3),
                "source": "ATT",
            },
            {"text": limit, "t": None, "source": "limit"},
        ]
        same = next((i for i in found if i["kind"] == "loss_of_control" and a - 2 <= i["t"] <= b + 2), None)
        if same:
            same["evidence"] += evidence
            same.update(t=min(same["t"], num(a, 3)), t_end=max(same["t_end"], num(b, 3)), peak=peak)
        else:
            found.append(
                incident(
                    "loss_of_control", a, b, False, "high" if peak > 60 and b - a >= 2 else "medium", "", evidence, peak=peak
                )
            )


def descent_limit(f):
    """(fastest descent the vehicle would command in m/s, parameter names) from its own settings, or (None, "")."""
    P, speeds = f.param, {}
    if f.firmware == "ArduCopter":  # cm/s up to 4.6; other names in m/s from 4.7 on (Parameters.cpp, AC_WPNav.cpp, mode_land.cpp)
        for scale, pilot, others in (
            (0.01, ("PILOT_SPEED_DN", "PILOT_SPEED_UP", "PILOT_VELZ_MAX"), ("WPNAV_SPEED_DN", "LAND_SPEED_HIGH", "LAND_SPEED")),
            (1.0, ("PILOT_SPD_DN", "PILOT_SPD_UP"), ("WP_SPD_DN", "LAND_SPD_HIGH_MS", "LAND_SPD_MS")),
        ):
            names = [next((n for n in pilot if P(n)), None), *others]
            speeds |= {n: abs(P(n)) * scale for n in names if n and P(n)}
    elif f.log.autopilot == "PX4" and f.vehicle == "Multicopter":  # m/s (mc_pos_control parameters)
        speeds = {n: abs(P(n)) for n in ("MPC_Z_VEL_MAX_DN", "MPC_LAND_SPEED") if P(n)}
    elif f.vehicle == "Fixed-wing" and P("TECS_SINK_MAX"):
        speeds = {"TECS_SINK_MAX": abs(P("TECS_SINK_MAX"))}
    best = max(speeds, key=speeds.get, default=None)
    return (speeds[best], best) if best and speeds[best] > 0.1 else (None, "")


def ordered_descent(f, t):
    """Fastest descent in m/s that the mission or the ground station asked for (MAV_CMD_DO_CHANGE_SPEED, type 3), at each time."""
    out = np.zeros(len(t))
    for table, cmd, kind, speed, modes in (  # which modes obey: do_change_speed() and set_speed_down() in ArduCopter
        ("CMD", "CId", "Prm1", "Prm2", {"Auto", "Auto RTL"}),
        ("MAVC", "Cmd", "P1", "P2", {"Auto", "Auto RTL", "Guided", "RTL"}),
    ):
        x = f.log.get(table, cmd, kind, speed) if f.firmware == "ArduCopter" else None
        if x:
            v = x[speed][(x[cmd] == 178) & (x[kind] == 3)].astype(float)
            out = np.where(in_modes(f, t, modes), np.maximum(out, v[np.isfinite(v)].max(initial=0)), out)
    return out


def altitude_losses(f, found):
    limit, name = descent_limit(f)
    t, v = f.value("alt", f.window)
    lost = joined(sorted((i["t"], i["t_end"] + 5) for i in found if i["kind"] == "loss_of_control"), 0)
    if len(t) < 5 or (limit is None and not lost):
        return
    known, setting = limit is not None, limit or IMPACT_SINK / SINK_FACTOR
    limit = np.maximum(setting, ordered_descent(f, t))
    sink = np.nan_to_num(sink_rate(t, v), nan=0.0)
    has_baro = "baro_alt" in f.channels and f.channels["baro_alt"]["source"] != f.channels["alt"]["source"]
    if has_baro:  # both height sources must show the descent; one alone can be a sensor or estimate error
        tb, vb = f.value("baro_alt")
        other = an.nearest(tb, np.nan_to_num(sink_rate(tb, vb), nan=0.0), t, 0.5)
        sink = np.where(np.isfinite(other), np.minimum(sink, other), sink)
    if f.vehicle == "Fixed-wing":
        automatic = in_modes(f, t, TECS_MODES)
    else:
        automatic = ~in_modes(f, t, MANUAL_THROTTLE) & bool(f.modes)
    full = an.nearest(*f.value("throttle"), t, 0.5) >= FULL_THROTTLE
    # A pilot in a manual mode may descend as fast as he likes, so there the descent must happen against full throttle.
    allowed = an.inside(t, lost)
    if known:
        allowed |= automatic | (full & (f.vehicle != "Fixed-wing"))
    automatic &= known
    fast = (sink > SINK_FACTOR * limit) & allowed
    below = np.zeros(len(t), bool)
    if "alt_target" in f.channels:
        gap = an.nearest(*f.value("alt_target"), t, 0.5) - v
        below = (gap > MIN_DROP_M) & (sink > np.maximum(1.0, 0.5 * limit)) & automatic
    seeds = joined(an.spans(t, fast | below), 2.0)
    # The incident starts where the descent first passed the limit, not where it became extreme.
    whole = joined(an.spans(t, (sink > limit) & allowed | below), 2.0)
    for a, b in whole[:MAX_ITEMS]:
        if sum(d - c for c, d in seeds[bisect_left(seeds, (a, 0)) : bisect_right(seeds, (b, np.inf))]) < 1.0:
            continue
        k = an.between(t, a - 1.0, b)  # the rate looks one second back
        drop = float(v[k].max() - v[k][-1])
        if drop < MIN_DROP_M:
            continue
        rate, top = float(sink[an.between(t, a, b)].max()), float(limit[an.between(t, a, b)].max())
        evidence = [
            {
                "text": f"Altitude fell {drop:.0f} m, from {v[k].max():.0f} m to {v[k][-1]:.0f} m, at up to {rate:.1f} m/s",
                "t": num(a, 3),
                "source": f.channels["alt"]["source"],
            },
            {
                "text": f"The fastest descent set on this vehicle is {setting:.1f} m/s ({name})"
                + (f", and a speed command allowed {top:.1f} m/s" if top > setting else ""),
                "t": None,
                "source": "parameters",
            }
            if known
            else {
                "text": f"The log has no descent limit. FlightLens uses {IMPACT_SINK:g} m/s while control is lost",
                "t": None,
                "source": "limit",
            },
        ]
        if below[an.between(t, a, b)].any():
            evidence.append(
                {
                    "text": f"It was up to {np.nanmax(gap[an.between(t, a, b)]):.0f} m below its target altitude",
                    "t": num(a, 3),
                    "source": "CTUN.DAlt",
                }
            )
        if not has_baro:
            evidence.append({"text": "There is no second height source to compare with", "t": None, "source": "log"})
        found.append(
            incident(
                "altitude_loss",
                a,
                b,
                False,
                "high" if has_baro and drop > 10 else "medium",
                "",
                evidence,
                drop=drop,
                rate=rate,
                known=known,
            )
        )


def impacts(f, found):
    """A crash that the autopilot did not record. Needs two independent signs at the end of a flight."""
    ta, x, y, z = acceleration(f)
    size = np.sqrt(x**2 + y**2 + z**2)
    height = "baro_alt" if "baro_alt" in f.channels else "alt"
    tl, lean, _ = attitude(f)
    for start, end in f.armed or []:
        if any(i["kind"] == "crash" and start <= i["t"] <= end + 5 for i in found) or not any(
            start <= a <= end for a, _ in f.window
        ):
            continue
        t, v = f.value(height)
        k = an.between(t, start, end + 2)
        t, v = t[k], v[k]
        rate = np.nan_to_num(sink_rate(t, v), nan=0.0)
        # A wreck can stay armed for minutes, so look where the flight ended: at the recorded landing, else where the height
        # last changed, else at the disarm.
        moved = t[np.abs(rate) > 1]
        ends = {next((b for a, b in reversed(f.airborne or []) if a < end and b > start), end), end}
        if len(moved):
            ends.add(min(float(moved[-1]) + 5, end))
        for last in sorted(ends):
            since, until = max(start, last - 15), last + 2
            signs, times = [], []
            quick = np.flatnonzero((rate >= IMPACT_SINK) & (t >= since) & (t <= until))
            if len(quick):
                q = float(t[quick[-1]])
                soon, rest = rate[an.between(t, q, q + 2)], v[np.searchsorted(t, q + 2) :]
                if soon.min() < 0.3 * rate[quick[-1]] and (not len(rest) or rest[0] - rest.min() < IN_AIR_M):  # and it did not go on down
                    times.append(q)
                    since, until = max(since, q - 3), min(until, q + 3)
                    signs.append(
                        {
                            "text": f"A descent of {rate[quick[-1]]:.1f} m/s stopped within about two seconds",
                            "t": num(q, 3),
                            "source": f.channels[height]["source"],
                        }
                    )
            k = an.between(ta, since, until)
            if len(size[k]) and size[k].max() >= IMPACT_MS2:
                times.append(float(ta[k][size[k].argmax()]))
                signs.insert(
                    0, {"text": f"Acceleration reached {size[k].max() / G:.1f} g", "t": num(times[-1], 3), "source": "IMU[0]"}
                )
            k = an.between(tl, end - 1, end)
            if len(lean[k]) > 2 and np.median(lean[k]) >= IMPACT_LEAN and signs:
                signs.append({"text": f"The vehicle ended leaning {np.median(lean[k]):.0f}°", "t": num(end, 3), "source": "ATT"})
            lost = next(
                (
                    i
                    for i in found
                    if signs and i["kind"] == "loss_of_control" and i["t"] <= max(times) + 3 and min(times) <= i["t_end"] + 5
                ),
                None,
            )
            if lost:
                order = "already lost before" if lost["t"] <= min(times) else "lost right after"
                signs.append({"text": f"Control was {order} this", "t": lost["t"], "source": lost["evidence"][0]["source"]})
            if len(signs) >= 2:
                found.append(
                    incident(
                        "crash",
                        min(times),
                        max(times),
                        False,
                        "high" if len(signs) > 2 else "medium",
                        "",
                        signs,
                        "Possible crash or hard impact",
                    )
                )
                break


def disarms(f, found):
    """The motors were switched off while the vehicle still flew."""
    for _, end in (f.armed or [])[:MAX_ITEMS]:
        if end >= f.duration - 0.05 or f.airborne is None or not any(abs(b - end) < 0.2 for _, b in f.airborne):
            continue
        if any(
            i["kind"] == "crash" and abs(i["t"] - end) < 3 or i["kind"] == "disarm_in_air" and -3 < end - i["t"] < 15 for i in found
        ):
            continue
        high = heights(f, end)
        if not high or min(h for _, h in high) <= IN_AIR_M:
            continue
        t, v = f.value(high[0][0])
        after = v[an.between(t, end, end + 3)]
        fell = len(after) > 2 and after[0] - after.min() > 2
        moving = (at(f, "gps_speed", end, 1.0) or 0) > 3 or abs(at(f, "climb", end, 1.0) or 0) > 1
        # ArduCopter marks the vehicle as landed while it disarms, so only an earlier landing record is an observation.
        landed = next((end - b for _, b in f.airborne if 0.01 < end - b < 0.2), None)
        # Only a multicopter's land detector can be trusted in a still hover. A plane may have landed on higher ground.
        if not (fell or moving or landed is None and f.vehicle in ("Multicopter", "Helicopter")):
            continue
        evidence = [
            {"text": "The autopilot recorded the disarm", "t": num(end, 3), "source": "EV / ARM"},
            {
                "text": f"Height above the takeoff point {high[0][1]:.1f} m, and "
                + (f"a landing was recorded only {landed:.2f} s before" if landed else "no landing was recorded before"),
                "t": num(end, 3),
                "source": f.channels[high[0][0]]["source"],
            },
        ]
        if fell:
            evidence.append(
                {
                    "text": f"Altitude then fell by {after[0] - after.min():.0f} m within 3 s",
                    "t": num(end, 3),
                    "source": f.channels[high[0][0]]["source"],
                }
            )
        found.append(incident("disarm_in_air", end, end, True, "high" if fell or moving else "medium", "", evidence))


def log_end(f, found, findings):
    rule = next((x for x in findings if x["rule_id"] == "PWR-002" and x["status"] in ("critical", "warning")), None)
    idle = bool(rule) and any(e["text"] == IDLE for e in rule["evidence"])
    if not rule or rule["status"] == "warning" and not (idle and (at(f, "alt", f.duration) or 0) > 2):
        return
    end, evidence, against = f.duration, [dict(e) for e in rule["evidence"] if e["text"] != IDLE], []
    t, v = f.value("alt")
    k = an.between(t, end - 10, end)
    if len(v[k]) > 2:
        evidence.append(
            {
                "text": f"In the last 10 s the altitude went from {v[k][0]:.0f} m to {v[k][-1]:.0f} m",
                "t": num(t[k][0], 3),
                "source": f.channels["alt"]["source"],
            }
        )
    for name, label in (("batt_volt", "battery voltage"), ("board_volt", "supply voltage of the flight controller")):
        if (x := at(f, name, end)) is not None:
            evidence.append(
                {
                    "text": f"Last recorded {label} {x:.2f} V, median {np.median(f.value(name, f.window)[1]):.2f} V",
                    "t": num(end, 3),
                    "source": f.channels[name]["source"],
                }
            )
    if idle:
        against.append(
            {"text": IDLE, "t": num(end, 3), "source": f.channels["throttle"]["source"]}
        )
    t, v = f.value("baro_alt")
    if (
        len(v) > 20
        and end - t[-1] < 2
        and v[-1] - np.median(v[:10]) < 1
        and f.channels["alt"]["source"] != f.channels["baro_alt"]["source"]
    ):
        against.append(
            {
                "text": f"The barometer showed {v[-1] - np.median(v[:10]):.1f} m compared with the start",
                "t": num(end, 3),
                "source": f.channels["baro_alt"]["source"],
            }
        )
    extra = {"title": "The log ends while armed, perhaps in the air", "status": "warning"} if against else {}
    found.append(
        incident(
            "power_interruption",
            end,
            end,
            False,
            "low" if against else rule["confidence"] or "medium",
            "",
            evidence + against,
            against=bool(against),
            **extra,
        )
    )


def shaking(f, found, findings):
    rule = next((x for x in findings if x["rule_id"] in ("VIB-001", "PX4-VIB-001") and x["status"] in ("warning", "critical")), None)
    px4 = bool(rule) and rule["rule_id"] == "PX4-VIB-001"
    for a, b in joined([tuple(x) for x in rule["intervals"]], 10.0)[:20] if rule else []:
        same = next((i for i in found if i["kind"] == "vibration" and a - 2 <= i["t"] <= b + 2), None)
        names = [n + i for i in ("", "_2", "_3") for n in (("px4_vibe",) if px4 else ("vibe_x", "vibe_y", "vibe_z"))]
        peaks = [(float(v.max()), n) for n in names if len(v := f.value(n, [(a, b)])[1])]
        evidence = (
            [
                {
                    "text": f"Vibration up to {max(peaks)[0]:.0f} m/s² for {b - a:.0f} s",
                    "t": num(a, 3),
                    "source": f.channels[max(peaks)[1]]["source"],
                }
            ]
            if peaks
            else []
        )
        evidence.append(
            {
                "text": "PX4 Flight Review marks 4.9 m/s² as raised and 9.8 m/s² as high" if px4
                else "ArduPilot: above 30 m/s² may cause problems, above 60 m/s² nearly always does",
                "t": None,
                "source": "limit",
            }
        )
        if same:
            same["evidence"] += evidence
            same.update(t=min(same["t"], num(a, 3)), t_end=max(same["t_end"], num(b, 3)))
        else:
            found.append(incident("vibration", a, b, False, "high", "", evidence, status=rule["status"]))


def returns(f, found):
    """A return to home that neither the pilot, the ground station nor the mission asked for."""
    last = -99.0
    for m in [m for m in f.modes if RTL.search(m["name"]) and m["code"] not in ASKED][:200]:
        t = m["t0"]
        if t - last < 2 or not is_flying(f, t):
            continue
        used = [i for i in found if (num(t, 3), "MODE", f"Mode: {m['name']}") in i["keys"]]
        near = [
            i
            for i in found
            if i["confirmed"]
            and i["t"] - 0.2 <= t <= max(i["t"], i.get("last", 0)) + 2
            and i["kind"] not in ("crash", "loss_of_control")
        ]
        near = [i for i in near if {(k[1]) for k in i["keys"]} != {"MODE"}]
        by_reason = m["code"] in FAILSAFE_REASONS or m["code"] in (7, 23, 24)
        failsafe = m["reason"] and re.search(
            r"failsafe|lost|loss|low battery|breach", m["reason"], re.I
        )  # other autopilots give text only
        if not (by_reason or failsafe or (m["code"] is None and near)):
            continue
        last = t
        if used and not near:
            continue  # this mode change is the only record of the failsafe, which already has its incident
        for i in used:  # the mode change belongs to the return; the failsafe keeps its own record
            i["evidence"] = [e for e in i["evidence"] if e["source"] != "MODE" or e["t"] != num(t, 3)] or i["evidence"]
        evidence = [
            {
                "text": f"Mode changed to {m['name']}" + (f" because of {m['reason']}" if m["reason"] else ""),
                "t": num(t, 3),
                "source": "MODE",
            }
        ]
        if not m["reason"]:
            evidence.append(
                {
                    "text": f"No reason was recorded, but there was a {near[-1]['title'].lower()} "
                    f"{abs(t - near[-1]['t']):.1f} s from it",
                    "t": near[-1]["t"],
                    "source": near[-1]["evidence"][0]["source"],
                }
            )
        t2, v = f.value("alt", [(t, t + 10)])
        if len(v) > 2:
            evidence.append(
                {
                    "text": f"In the next {t2[-1] - t:.0f} s the altitude went from {v[0]:.0f} m to {v[-1]:.0f} m",
                    "t": num(t, 3),
                    "source": f.channels["alt"]["source"],
                }
            )
        found.append(
            incident(
                "unexpected_rtl",
                t,
                m["t1"],
                True,
                "high" if m["reason"] else "medium",
                "",
                evidence,
                reason=m["reason"],
                trigger=near[-1]["title"] if near else None,
                keys=[(num(t, 3), "MODE", f"Mode: {m['name']}")],
            )
        )


def fighting_motors(f, found):
    """One motor at its limit while the opposite one is low, before control is lost. After it, this is only a consequence."""
    motors, top, pairs = outputs(f)
    if not pairs or any(i["kind"] == "motor_abnormality" for i in found):
        return
    ta, _, err = attitude(f, f.window)
    first = min((i["t"] for i in found if i["kind"] in ("loss_of_control", "crash")), default=f.duration)
    if err is None:
        return
    for a, b in [p for x, y in pairs for p in ((x, y), (y, x))]:
        t, hi = motors[a]
        lo = motors[b][1]
        bad = (hi >= top - 0.005) & (lo <= 0.3) & (an.nearest(ta, err, t, 0.5) > 15) & an.inside(t, f.window)
        for c, d in an.spans(t, bad, 0.5)[:1]:
            if c <= first + 0.2:
                found.append(
                    incident(
                        "motor_abnormality",
                        c,
                        d,
                        False,
                        "medium",
                        "",
                        [
                            {
                                "text": f"Motor {a} was at its upper limit for {d - c:.1f} s, its opposite motor {b} below 30 %",
                                "t": num(c, 3),
                                "source": "motor outputs",
                            },
                            {
                                "text": "The vehicle was more than 15° from its target attitude at the same time",
                                "t": num(c, 3),
                                "source": "ATT",
                            },
                        ],
                        "One motor working against its opposite",
                        "warning",
                        weak=a,
                    )
                )
                return


# --- investigation --------------------------------------------------------------------------


def false_attitude(f, a, b):
    """The recorded lean contradicts gravity while the motors were off and the vehicle was at rest. Returns evidence or None."""
    t, x, y, z = acceleration(f)
    k = an.between(t, a, b)
    t, x, y, z = t[k], x[k], y[k], z[k]
    off = an.nearest(*f.value("throttle"), t, 1.5) <= 1  # in flight, thrust hides gravity from the accelerometer
    if off.sum() < 10 or np.ptp(t[off]) < 1:
        return None
    m = np.array([x[off].mean(), y[off].mean(), z[off].mean()])
    size = float(np.linalg.norm(m))
    tl, lean, _ = attitude(f, [(float(t[off][0]), float(t[off][-1]))])
    if abs(size - G) > 1 or len(lean) < 3:
        return None
    real = float(np.degrees(np.arccos(np.clip(-m[2] / size, -1, 1))))
    shown = float(np.median(lean))
    if abs(shown - real) < 30:
        return None
    return {
        "text": f"With the throttle at zero, the accelerometer felt gravity at a lean of about {real:.0f}°, "
        f"but the recorded attitude was {shown:.0f}°",
        "t": num(t[off][0], 3),
        "source": "IMU[0], ATT",
    }


def on_ground(f, t):
    """Evidence that the vehicle had not left the ground since takeoff was declared, or None."""
    start = max((a for a, b in f.window if a <= t), default=None)
    x, v = f.value("baro_alt")
    k = an.between(x, start, t) if start is not None else slice(0, 0)
    if len(v[k]) < 5 or f.channels["baro_alt"]["source"] == f.channels["alt"]["source"]:
        return None
    rise = float(v[k].max() - np.median(v[k][:3]))
    return (
        {
            "text": f"The barometer rose no more than {max(rise, 0):.1f} m after the recorded takeoff",
            "t": num(start, 3),
            "source": f.channels["baro_alt"]["source"],
        }
        if rise < 1
        else None
    )


# tag: (wording, confidence). `power` and `sensor` variants are chosen by the kind of incident.
FACTORS = {
    "volt": ("Low battery voltage may have reduced the thrust that was available.", "medium"),
    "board": ("An unsteady supply may have disturbed the flight controller or its sensors.", "medium"),
    "vib": ("Strong vibration may have disturbed the attitude, height and position estimates.", "medium"),
    "gps": ("Poor or missing GPS data may have misled the position control.", "low"),
    "ekf": ("A wrong estimate of attitude or position may have misled the autopilot.", "medium"),
    "sensor": ("Wrong or missing sensor data may have misled the autopilot.", "medium"),
    "system": ("A fault inside the flight controller may have played a part.", "low"),
    "thrust": ("A motor, ESC, propeller or power connection may not have delivered its thrust.", "medium"),
    "motor": ("The motors were at their limit, so there may have been too little thrust left to correct the attitude.", "low"),
    "height": ("The height estimate may have been wrong, because the two height sources did not agree.", "medium"),
}
RELEVANT = {
    "crash": ("volt", "board", "vib", "ekf", "sensor", "system", "thrust", "motor", "height"),
    "loss_of_control": ("volt", "board", "vib", "ekf", "sensor", "system", "thrust", "motor"),
    "altitude_loss": ("volt", "board", "vib", "ekf", "sensor", "thrust", "motor", "height"),
    "ekf_failure": ("vib", "gps", "sensor", "board", "height"),
    "gps_loss": ("board",),
    "power_interruption": ("volt", "board", "system"),
    "motor_abnormality": ("volt", "vib", "motor"),
    "sensor_failure": ("vib", "board"),
    "system_error": ("board",),
    "radio_failsafe": ("board",),
    "disarm_in_air": ("ekf", "system"),
    "battery_failsafe": (),
    "vibration": ("motor",),
}
ALTERNATIVES = {
    "crash": ["A hard landing or a tip-over on the ground can trigger the same check."],
    "loss_of_control": [
        "A wrong attitude estimate looks the same in the log as a real loss of control.",
        "A pilot input or a contact with an object cannot be ruled out.",
    ],
    "altitude_loss": [
        "Sinking in its own downwash, or a strong downdraft, can look the same.",
        "The pilot may have commanded the descent in a way that the log does not show.",
    ],
    "battery_failsafe": ["The voltage or current sensor may be calibrated wrongly.", "The limits may not suit this battery."],
    "gps_loss": [
        "Obstructions, a loose antenna cable, or radio noise near the receiver can all cause this.",
        "The log alone cannot tell which one it was.",
    ],
    "radio_failsafe": [
        "The transmitter may have been switched off on purpose, for example for a test.",
        "Range, antenna position, or a receiver fault can look the same.",
    ],
    "gcs_failsafe": ["The ground station may have been closed or disconnected on purpose."],
    "ekf_failure": ["Vibration, compass error and GPS error can all produce this."],
    "fence_breach": ["The fence may be set too tight for this flight.", "A wrong height or position can trigger it."],
    "motor_abnormality": [
        "Strong wind, too much weight, or a centre of gravity off the middle can load the motors in the same way."
    ],
    "vibration": ["A loose flight controller mount can shake even if the propellers and motors are fine."],
    "disarm_in_air": [
        "The land detector may have been late, so the vehicle may already have been down.",
        "A switch or stick position may have disarmed it.",
    ],
    "power_interruption": [
        "The file may have been copied incompletely.",
        "The memory card may have stopped recording.",
        "An impact may have cut the power.",
    ],
    "unexpected_rtl": ["Older firmware does not record why it changed the mode, so a pilot switch cannot always be ruled out."],
    "sensor_failure": ["A short dropout and a permanent fault can give the same record."],
    "system_error": ["A software fault and a hardware fault can give the same record."],
    "failsafe": ["It may have been triggered on purpose as a test."],
}
INSPECT = {
    "crash": [
        "Do not fly again before a full inspection.",
        "Check propellers, motors, arms, frame and all connectors.",
        "Keep the original log and the broken parts until the cause is known.",
    ],
    "loss_of_control": [
        "Check every propeller for cracks, slip and the right direction.",
        "Spin each motor by hand, and test each ESC and its solder joints.",
        "Check the flight controller mount and orientation.",
    ],
    "altitude_loss": [
        "Check the battery under load.",
        "Check motors, ESCs and propellers for lost thrust.",
        "Compare the weight with the thrust that the motors can deliver.",
    ],
    "battery_failsafe": [
        "Charge the battery and check each cell.",
        "Compare the logged voltage with a multimeter.",
        "Check the connector for heat marks.",
    ],
    "gps_loss": [
        "Check the GPS cable, connector and antenna.",
        "Keep video transmitters, cameras and USB 3 devices away from the GPS.",
    ],
    "radio_failsafe": [
        "Check the receiver, its antennas and its power supply.",
        "Do a range check.",
        "Check that the failsafe action suits your flying site.",
    ],
    "gcs_failsafe": ["Check the telemetry radio, its antennas and its range."],
    "ekf_failure": [
        "Check the compass calibration and its distance from power wires.",
        "Check vibration and the GPS.",
        "Look at the estimator graphs before and during the event.",
    ],
    "fence_breach": ["Compare the fence settings with the planned flight.", "Check the height and position data at that time."],
    "motor_abnormality": [
        "Check the named motor, its ESC, propeller and solder joints first.",
        "Check the centre of gravity and the total weight.",
    ],
    "vibration": [
        "Balance or replace the propellers.",
        "Check motor bearings.",
        "Check that the flight controller mount is firm and that no cable pulls on it.",
    ],
    "disarm_in_air": [
        "Check the arm switch, stick disarm and emergency stop settings.",
        "Look at the pilot inputs just before the disarm.",
    ],
    "power_interruption": [
        "Check the power module, battery connector and wiring by moving them while powered.",
        "Download the log again and compare the end.",
        "Check the memory card.",
    ],
    "unexpected_rtl": [
        "Find and fix what triggered it before the next flight.",
        "Check that the return altitude clears all obstacles.",
    ],
    "sensor_failure": ["Check the named sensor, its cable and its connector.", "Calibrate it again and watch it on the ground."],
    "system_error": [
        "Note the exact error and check the ArduPilot documentation for it.",
        "Update the firmware or replace the flight controller if it returns.",
    ],
    "failsafe": ["Find out why it triggered before the next flight."],
}
CHARTS = {
    "crash": ("altitude", "roll", "pitch", "throttle", "battery_voltage", "motors*", "accel"),
    "loss_of_control": ("roll", "pitch", "yaw", "throttle", "motors*", "battery_current", "vibration"),
    "altitude_loss": ("altitude", "climb", "throttle", "battery_voltage", "motors*", "pitch"),
    "battery_failsafe": ("battery_voltage", "battery_current", "battery_used", "cells"),
    "gps_loss": ("gps_sats", "gps_hdop", "gps_accuracy", "ekf*"),
    "radio_failsafe": ("altitude", "speed", "roll"),
    "gcs_failsafe": ("altitude", "speed"),
    "ekf_failure": ("ekf*", "vibration", "gps_hdop", "altitude"),
    "fence_breach": ("altitude", "speed"),
    "motor_abnormality": ("motors*", "throttle", "roll", "pitch", "battery_current"),
    "vibration": ("vibration", "vibration_2", "clipping", "accel", "throttle"),
    "disarm_in_air": ("altitude", "throttle", "roll", "pitch"),
    "power_interruption": ("board_voltage", "battery_voltage", "battery_current", "altitude"),
    "unexpected_rtl": ("altitude", "speed", "battery_voltage"),
    "sensor_failure": ("vibration", "altitude", "gps_sats", "ekf*"),
    "system_error": ("board_voltage",),
    "failsafe": ("altitude", "speed"),
}


def absent(f, kind):
    """Telemetry that would help with this kind of incident and is not in this log."""
    has, ch = f.log.get, f.channels
    unread = bool(f.log.origin)  # the PX4 and telemetry parsers do not read these, so nothing is known about them
    lists = {
        "motors": ("Motor outputs", has("RCOU") or has("MOT")),
        "esc": ("ESC telemetry: speed, current and temperature of each motor", has("ESC")),
        "vibe": ("Vibration levels", "vibe_x" in ch or "px4_vibe" in ch),
        "imu": ("Accelerometer records", "acc_x" in ch),
        "current": ("Battery current", "batt_curr" in ch),
        "volt": ("Battery voltage", "batt_volt" in ch),
        "board": ("Supply voltage of the flight controller", "board_volt" in ch),
        "target": ("Target roll and pitch", "roll_target" in ch),
        "rc": ("Pilot stick inputs", has("RCIN") or unread),
        "rssi": ("Radio signal strength", has("RSSI") or has("RAD") or unread),
        "alt": ("Altitude", "alt" in ch),
        "baro": ("Barometer altitude", "baro_alt" in ch),
        "ekf": ("Estimator (EKF) records", any(has(n) for n in ("XKF1", "XKF4", "NKF1", "NKF4", "EKF1"))),
        "air": ("Takeoff and landing detection", f.airborne is not None),
        "gps": ("GPS records", f.gps is not None),
        "cells": ("Voltage of each cell", "cell_1" in ch),
        "reason": ("The reason for each mode change", any(m["code"] is not None or m["reason"] for m in f.modes)),
    }
    want = {
        "crash": "motors esc vibe imu current board",
        "loss_of_control": "motors esc vibe imu target rc current",
        "altitude_loss": "motors esc baro current rc",
        "battery_failsafe": "volt current cells",
        "gps_loss": "ekf vibe",
        "radio_failsafe": "rssi rc gps",
        "gcs_failsafe": "rssi",
        "ekf_failure": "ekf vibe gps",
        "motor_abnormality": "esc motors current vibe",
        "vibration": "imu motors esc",
        "disarm_in_air": "rc baro motors",
        "power_interruption": "board volt current air",
        "unexpected_rtl": "reason",
        "sensor_failure": "vibe board",
        "system_error": "board",
        "fence_breach": "gps alt",
        "failsafe": "reason",
    }[kind]
    return [lists[k][0] for k in want.split() if not lists[k][1]]


# Incidents that can explain a later one. An impact can explain anything that starts within seconds of it.
LEADS = {
    "crash": ("loss_of_control", "altitude_loss", "disarm_in_air"),
    "altitude_loss": ("loss_of_control", "altitude_loss", "disarm_in_air"),
    "power_interruption": ("loss_of_control", "altitude_loss", "disarm_in_air"),
    "loss_of_control": ("disarm_in_air",),
}


def factors(f, i, items, found):
    """Possible contributing factors, each tied to records in the window. `items` are the notable things of the window."""
    kind, t = i["kind"], i["t"]
    start = max(0.0, t - BEFORE_S)
    # A crash is explained by what came before control was lost, not by the tumbling after it.
    first = next(
        (
            x
            for x in found
            if start <= x["t"] < t
            and (x["kind"] in LEADS.get(kind, ()) or x["kind"] == "crash" and kind != "crash" and x["t"] >= t - 5)
        ),
        None,
    )
    origin = first["t"] if first else t
    out = []

    def add(text, confidence, evidence):
        out.append({"text": text, "confidence": confidence, "evidence": evidence[:4]})

    if first:
        add(
            f"{first['title']} came first, {t - origin:.1f} s earlier, and may have led to this.",
            "high" if kind == "crash" else "medium",
            first["evidence"][:1],
        )
    if kind in ("crash", "loss_of_control"):
        wrong = false_attitude(f, origin, max(i["t_end"], t))
        if wrong:
            i.update(doubt=True, confidence="medium")
            add(
                "The attitude estimate may have been wrong, so the vehicle may not have leaned as far as the log shows.",
                "high",
                [wrong],
            )
        turn = next((m for m in reversed(f.modes) if origin - 3 <= m["t0"] <= origin and m["t0"] > 0.5), None)
        if turn:
            jumps = []
            for ax in ("roll", "pitch"):
                v = f.value(f"{ax}_target", [(turn["t0"] - 0.3, turn["t0"] + 1.0)])[1]
                if len(v) > 1 and np.ptp(v) >= 20:
                    jumps.append(
                        {
                            "text": f"Target {ax} moved by {np.ptp(v):.0f}° within about a second",
                            "t": num(turn["t0"], 3),
                            "source": f.channels[f"{ax}_target"]["source"],
                        }
                    )
            add(
                f"The change to {turn['name']} {origin - turn['t0']:.1f} s earlier may have loaded a weak part "
                "or upset the control.",
                "medium" if jumps else "low",
                [{"text": f"Mode changed to {turn['name']}", "t": num(turn["t0"], 3), "source": "MODE"}, *jumps],
            )
    for tag in RELEVANT.get(kind, ()):
        # What an impact or a tumble also produces must have lasted a second before it to count as coming first.
        late = lambda x: tag in ("vib", "height", "motor") and x["end"] > origin > x["t"] - 1e-9 and origin - x["t"] < 1
        before = [x for x in items if x["tag"] == tag and x["t"] <= origin and not late(x)]
        during = (
            [x for x in items if x["tag"] == tag and origin < x["t"] <= origin + 3]
            if tag in ("thrust", "board", "volt") and kind in ("crash", "loss_of_control", "altitude_loss")
            else []
        )
        if kind == "motor_abnormality" and tag == "motor":
            continue  # this is the incident itself
        text, confidence = FACTORS[tag]
        if kind == "power_interruption" and tag == "volt":
            text = "A battery at its limit, or a poor connection to it, may have cut the supply."
        if kind == "power_interruption" and tag == "board":
            text = "The supply of the flight controller was unsteady before, so it may have failed."
        if before or during:
            if not before:
                text += " This appeared just after the start, so it may also be a result."
            lines = [
                {"text": known_by(x, origin), "t": x["t"], "source": x["source"]}
                for x in sorted(before or during, key=lambda x: (x["p"], abs(origin - x["t"])))
            ]
            add(text, confidence if before else "low", lines)
    if kind == "battery_failsafe":
        low = [x for x in items if x["tag"] == "volt" and x["t"] < t and x["key"] not in i["keys"]]
        if low:
            add(
                "The battery was already low before this.",
                "high",
                [{"text": known_by(x, t), "t": x["t"], "source": x["source"]} for x in low[-2:]],
            )
        cap, used = f.param("BATT_CAPACITY") or 0, at(f, "batt_mah", t)
        if cap > 0 and used and used > 0.7 * cap:
            add(
                "The battery may simply have been used up.",
                "high",
                [{"text": f"{used:.0f} mAh of {cap:.0f} mAh had been used", "t": num(t, 3), "source": "BAT.CurrTot"}],
            )
        now, usual = at(f, "batt_curr", t), f.value("batt_curr", f.window)[1]
        if now and len(usual) and now > 1.3 * np.median(usual):
            add(
                "A high load at that moment may have pulled the voltage down.",
                "medium",
                [
                    {
                        "text": f"Current {now:.0f} A, median of the flight {np.median(usual):.0f} A",
                        "t": num(t, 3),
                        "source": "BAT.Curr",
                    }
                ],
            )
    if kind == "unexpected_rtl" and (i["trigger"] or i["reason"]):
        add(
            f"{i['trigger'] or i['reason'].capitalize()} may have triggered it."
            if not i["reason"]
            else f"The autopilot recorded this reason: {i['reason']}.",
            "high" if i["reason"] else "medium",
            i["evidence"][: 1 if i["reason"] else 2],
        )
    if kind == "fence_breach" and (h := at(f, "alt", t)) is not None and 0 < (top := f.param("FENCE_ALT_MAX") or 0) <= h + 2:
        add(
            "The vehicle may have climbed past the height limit of the fence.",
            "high",
            [
                {
                    "text": f"Altitude {h:.0f} m, FENCE_ALT_MAX is {top:.0f} m",
                    "t": num(t, 3),
                    "source": f.channels["alt"]["source"],
                }
            ],
        )
    if kind == "gps_loss":
        n = f.value("gps_sats", [(start, t - 0.01)])[1]
        if len(n) > 4 and n[0] - n[-3:].min() >= 4:
            add(
                "Reception may have worsened gradually, for example through obstruction or interference.",
                "low",
                [
                    {
                        "text": f"Satellites went from {n[0]:.0f} to {n[-3:].min():.0f} before it",
                        "t": num(t, 3),
                        "source": "GPS.NSats",
                    }
                ],
            )
    return sorted(out, key=lambda x: ("high", "medium", "low").index(x["confidence"]))[:8]


def tell(f, i, earlier, has_factors):
    """The summary: plain sentences, facts first."""
    kind, t = i["kind"], i["t"]
    length, records = i["t_end"] - t, i["evidence"][0]["source"]
    text = {
        "crash": "The autopilot recorded a crash or a hard landing."
        if i["confirmed"]
        else "The flight ended in a way that looks like a crash. The autopilot did not record one.",
        "loss_of_control": f"The recorded attitude was up to {i.get('peak', 0):.0f}° away from its target, over {length:.0f} s."
        if i.get("peak")
        else "The autopilot recorded a loss of control.",
        "altitude_loss": f"The vehicle sank {i.get('drop', 0):.0f} m at up to {i.get('rate', 0):.1f} m/s, "
        + ("much faster than its settings allow." if i.get("known", True) else "while control was lost."),
        "battery_failsafe": "The autopilot reacted to a low battery.",
        "gps_loss": "The GPS receiver had no usable position in flight."
        if records == "GPS.Status"
        else "The autopilot reported a problem with the GPS position.",
        "radio_failsafe": "The autopilot lost the signal from the pilot's radio.",
        "gcs_failsafe": "The autopilot lost the link to the ground station.",
        "ekf_failure": "The autopilot stopped trusting its position estimator.",
        "fence_breach": "The vehicle crossed the fence that was set for it.",
        "motor_abnormality": "The autopilot recorded a possible loss of thrust."
        if i["confirmed"]
        else "One motor worked at its limit while the opposite one was low, and the vehicle still did not follow its target.",
        "vibration": f"Vibration was high for {length:.0f} s." if length >= 1 else "The autopilot reacted to high vibration.",
        "disarm_in_air": "The motors were switched off although the vehicle was still in the air."
        if "last" not in i
        else "The autopilot recorded a parachute release."
        if i["title"].startswith("Parachute")
        else "The autopilot recorded an order that stops the motors"
        + (" while the vehicle was in the air." if i["title"].endswith("air") else ". The log does not show if it was flying."),
        "power_interruption": "The records stop while the vehicle is still armed. "
        + (
            "Some data suggests that it was already on the ground."
            if i.get("against")
            else "The last records show it in the air. A power loss is one possible reason."
        ),
        "unexpected_rtl": "The vehicle turned back for home. No command from the pilot, ground station or mission was recorded.",
        "sensor_failure": "The autopilot recorded a sensor error.",
        "system_error": "The autopilot recorded an error in the flight controller.",
        "failsafe": "The autopilot recorded a failsafe.",
    }[kind]
    parts = [text]
    if kind == "unexpected_rtl" and i["reason"]:
        parts.append(f"The recorded reason is {i['reason']}.")
    if "last" in i and i.get("cleared") and i["t_end"] >= t:
        parts.append(f"It was cleared after {i['t_end'] - t:.1f} s." if i["t_end"] - t >= 0.1 else "It was cleared at once.")
    where = [
        f"mode {m}" if (m := mode_at(f, t - 0.05)) else "",
        f"altitude {h:.0f} m"
        if (h := at(f, "alt", t)) is not None and kind != "crash" and not i.get("ground") and not i.get("low")
        else "",
    ]
    if any(where):
        parts.append(f"At that moment: {', '.join(filter(None, where))}.")
    if i.get("ground"):
        parts.append("The vehicle was not flying at the time.")
    if i.get("low"):
        parts.append("The barometer shows almost no climb, so it was probably still on or near the ground.")
    if i.get("doubt"):
        parts.append("The accelerometer does not agree with the recorded attitude, so this may be a false detection.")
    if earlier:
        parts.append(
            "In the 30 s before: "
            + ", ".join(
                f"{x['title'] if x['title'][:3] == 'GPS' else x['title'][0].lower() + x['title'][1:]} "
                f"({t - x['t']:.1f} s earlier)"
                for x in earlier[-4:]
            )
            + "."
        )
    parts.append("The possible factors listed for this incident are not proven." if has_factors else "The log does not show why.")
    return " ".join(parts)


def investigate(f, findings: list[dict], events: list[dict]) -> list[dict]:
    found = sorted(recorded(f), key=lambda i: i["status"] == "information")[:MAX_ITEMS]
    gps_losses(f, found)
    shaking(f, found, findings)
    control_losses(f, found)
    altitude_losses(f, found)
    impacts(f, found)
    disarms(f, found)
    returns(f, found)
    fighting_motors(f, found)
    log_end(f, found, findings)
    if not found:
        return []
    for i in found:
        if (
            i["confirmed"]
            and i["kind"] not in ("crash", "disarm_in_air", "loss_of_control")
            and is_flying(f, i["t"]) is False
            and is_flying(f, i["t_end"]) is False
        ):
            i.update(status="information", ground=True)
    if len(found) > MAX_INCIDENTS:  # the worst first, then the earliest
        found = sorted(found, key=lambda i: (("critical", "warning", "information").index(i["status"]), i["t"]))[:MAX_INCIDENTS]
    found.sort(key=lambda i: (i["t"], RANK.index(i["kind"])))
    items = notable(f, events, sorted({i["t"] for i in found}))
    times, count = [x["t"] for x in items], {}
    # Long conditions can start before the window, so look at these separately.
    longer = [x for x in items if x["end"] - x["t"] > 1]
    charts = [(c["id"], c["group"]) for c in f.charts()]
    out = []
    for n, i in enumerate(found):
        kind, t = i["kind"], i["t"]
        a, b = max(0.0, t - BEFORE_S), min(f.duration, t + AFTER_S)
        count[kind] = count.get(kind, 0) + 1
        if kind in ("crash", "loss_of_control") and (low := on_ground(f, t)):
            i["evidence"].append(low)
            i["low"] = True
            if not i["confirmed"]:
                i["confidence"] = "medium"
                if kind == "loss_of_control":
                    i["title"] = "Attitude far from its target, probably on the ground"
        if i.get("ground"):
            i["evidence"].append(
                {"text": "The vehicle was not flying at this time", "t": None, "source": "takeoff and landing records"}
            )
        after = [
            m
            for m in f.modes[bisect_left([m["t0"] for m in f.modes], t - 0.1) :][:1]
            if m["t0"] <= i.get("last", t) + 2 and "failsafe" in kind
        ]
        if after and not any(e["source"] == "MODE" for e in i["evidence"]):
            i["evidence"].append(
                {"text": f"The mode then changed to {after[0]['name']}", "t": num(after[0]["t0"], 3), "source": "MODE"}
            )
        window = items[bisect_left(times, a) : bisect_right(times, b)]
        window += [x | {"since": f" (already since {an.clock(x['t'])})"} for x in longer if x["t"] < a <= x["end"]][:20]
        earlier = [x for x in found[:n] if x["t"] >= a]
        why = factors(f, i, window, found)
        covered = i["keys"].union(*(x["keys"] for x in earlier)) if earlier else i["keys"]
        lead = [
            {
                "t": x["t"],
                # The evidence of a condition that was still going on also covers what came later.
                "text": f"{x['title']}, which was still going on"
                if x["t_end"] > t and x["kind"] in MEASURED
                else first
                if (first := x["evidence"][0]["text"]).startswith(x["title"])
                else f"{x['title']}. {first}",
                "source": x["evidence"][0]["source"],
                "confirmed": x["confirmed"],
                "p": -1,
            }
            for x in earlier
        ]
        seen = {}
        for x in window:
            if (
                x["t"] < t
                and x["key"] not in covered
                and not (kind == "crash" and x["tag"] == "shock" and x["end"] >= t)  # this is the impact itself
                and not (x["tag"] == "att" and any(y["kind"] == "loss_of_control" and x["t"] >= y["t"] for y in earlier))
            ):
                text = known_by(x, t)
                same = seen.setdefault((text, x["source"]), x | {"text": text, "t": max(x["t"], num(a, 3)), "n": 0})
                same["n"] += 1
        rest = [x | {"text": f"{x['text']} ({x['n']} times)" if x["n"] > 1 else x["text"]} for x in seen.values()]
        chosen = sorted(lead + rest, key=lambda x: (x["p"], t - x["t"]))[:MAX_BEFORE]
        ids = []
        for want in CHARTS[kind]:
            ids += (
                [c for c, group in charts if group == want[:-1]][:2]
                if want.endswith("*")
                else [c for c, _ in charts if c == want]
            )
        out.append(
            {
                "id": f"{kind}-{count[kind]}",
                "kind": kind,
                "title": i["title"],
                "t": t,
                "t_end": min(i["t_end"], num(f.duration, 3)),
                "status": i["status"],
                "confirmed": i["confirmed"],
                "confidence": i["confidence"],
                "summary": tell(f, i, earlier, bool(why)),
                "window": [num(a, 3), num(b, 3)],
                "evidence": i["evidence"][:12],
                "before": [{k: x[k] for k in ("t", "text", "source", "confirmed")} for x in sorted(chosen, key=lambda x: x["t"])],
                "factors": why,
                "alternatives": ALTERNATIVES[kind],
                "missing": absent(f, kind),
                "inspection": INSPECT[kind],
                "charts": ids,
            }
        )
    return out
