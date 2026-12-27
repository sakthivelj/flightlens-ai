"""Figures that can be compared between flights: each one covers only the flight itself, or says why it is missing.

The other pages show peaks and totals of the whole log. Those depend on how long the vehicle stood on the ground.
"""
from collections import Counter

import numpy as np

from . import analysis as A
from . import motors
from .rules import battery_resistance

MIN_FLIGHT = 10.0  # s; averages over less than this say little
MIN_DISTANCE = 500.0  # m; below this, energy per kilometre mostly describes hovering
MIN_RATE_TIME = 120.0  # s; below this, one event would look like a high rate

# Modes in which the pilot commands rates or outputs, or in which the autopilot shakes the vehicle on purpose.
NO_ANGLE = {"Manual", "Acro", "Training", "Flip", "AutoTune", "Throw", "SystemID", "Autorotate", "Turtle", "QAcro", "QAutoTune",
            "Rattitude", "Termination", "Initialising"}
HOLDS_ALTITUDE = {"AltHold", "Auto", "Guided", "Loiter", "RTL", "Circle", "OF Loiter", "PosHold", "Brake", "Smart RTL", "FlowHold",
                  "Follow", "ZigZag", "Auto RTL",  # ArduCopter
                  "Altitude", "Position", "Mission", "Hold", "Return", "Orbit", "Follow Me"}  # PX4


PARTS = "Parts of the {} are missing, so there is no figure for the whole flight."


def periods(f) -> dict:
    """Armed and airborne times. null: the log does not say. under_way: true when the log starts after the arming or takeoff."""
    def rounded(r):
        return None if r is None else [[round(a, 3), round(b, 3)] for a, b in r]
    return {"armed": rounded(f.armed), "airborne": rounded(f.airborne), "under_way": f.under_way}


def _window(f) -> tuple[list, str, str]:
    """(ranges, basis, words). An empty list of flights is a recorded fact, so it never falls back to the armed time."""
    if f.airborne is not None:
        return f.airborne, "airborne", "while airborne"
    if f.armed is not None:
        return f.armed, "armed", "while armed, because takeoff and landing were not recorded"
    return [], "unknown", ""


def _total(ranges) -> float:
    return float(sum(b - a for a, b in ranges))


def _mean(t, v, ranges) -> tuple[float | None, float]:
    """(average over time, seconds covered). Holes in the records are left out, not bridged."""
    area = seconds = 0.0
    gap = max(1.0, 5 * float(np.median(np.diff(t)))) if len(t) > 1 else 1.0
    for a, b in ranges:
        k = A.between(t, a, b)
        dt = np.diff(t[k])
        ok = dt <= gap
        area += float(((v[k][1:] + v[k][:-1]) / 2 * dt)[ok].sum())
        seconds += float(dt[ok].sum())
    return (area / seconds if seconds else None), seconds


def _whole(t, ranges) -> bool:
    """Whether records cover the flight, so that an average or a peak describes all of it."""
    return A.covered(t, ranges) >= A.ENOUGH


def _used(t, v, ranges) -> float | None:
    """Growth of a counter during the flights, without what was used between them. A counter that restarts goes on from zero.

    None when the records do not reach from the start to the end of the flights. A hole in the middle does no harm.
    """
    used = seconds = 0.0
    for a, b in ranges:
        k = A.between(t, a, b)
        if len(t[k]) > 1:
            used += float(np.maximum(np.diff(v[k]), 0).sum())
            seconds += float(t[k][-1] - t[k][0])
    return used if ranges and seconds >= A.ENOUGH * _total(ranges) else None


def errors(f, name, ranges, tolerance=0.25):
    """(t, actual minus target). Row by row when one record holds both, because times can repeat; otherwise the closest record."""
    if name == "alt":  # one record counts both from the same zero
        x = f.log.get("CTUN", "Alt", "DAlt")
        t, v, tt, target = x["t"], x["Alt"], x["t"], x["DAlt"]
    else:
        (t, v), (tt, target) = f.value(name), f.value(f"{name}_target")
    e = v - (target if np.array_equal(t, tt) else A.nearest(tt, target, t, tolerance))
    if f.channels[name]["unit"] == "°":
        e = (e + 180) % 360 - 180
    ok = np.isfinite(e) & A.inside(t, ranges)
    return t[ok], np.asarray(e, float)[ok]


def angle_runs(f, name, ranges):
    """Flight times in which the logged target of this axis was one that the autopilot followed."""
    # ArduPlane logs zero as the yaw target unless the lift motors fly the aircraft.
    lift_only = name == "yaw" and f.vehicle == "VTOL" and f.log.autopilot != "PX4"
    return _runs(f, ranges, lambda n: n not in NO_ANGLE and (n.startswith("Q") or not lift_only))


def _runs(f, ranges, keep) -> list[tuple[float, float]]:
    return A.overlap([(m["t0"], m["t1"]) for m in f.modes if keep(m["name"])], ranges)


def _tracking(f, fly, words) -> list[dict]:
    out = []
    for name, label, unit in (("roll", "Roll", "°"), ("pitch", "Pitch", "°"), ("yaw", "Yaw", "°"), ("alt", "Altitude", "m")):
        ranges = _runs(f, fly, lambda n: n in HOLDS_ALTITUDE) if name == "alt" else angle_runs(f, name, fly)
        value, note, source = None, "", ""
        if f.vehicle not in A.VIBE_VEHICLES:
            note = "Not measured for this type of vehicle."
        elif f.log.lossy:
            note = "Telemetry stores the targets too rarely to measure this."
        elif not {name, f"{name}_target"} <= f.channels.keys():
            note = "The log has no target to compare with." if name in f.channels else "Not recorded in this log."
        elif name == "alt" and not f.log.get("CTUN", "Alt", "DAlt"):
            note = "The log has no altitude with the same zero point as the target."
        else:
            t, error = errors(f, name, ranges)
            seconds = A.covered(t, ranges) * _total(ranges) if len(t) else 0.0
            source = "CTUN.Alt, CTUN.DAlt" if name == "alt" else f"{f.channels[name]['source']}, {f.channels[f'{name}_target']['source']}"
            if seconds < MIN_FLIGHT:
                note = "Less than 10 s were flown in a mode that " + ("holds altitude." if name == "alt" else "follows an angle target.")
            else:
                value = float(np.sqrt(np.mean(error ** 2)))
                note = f"Typical distance from the target (RMS) over {seconds:.0f} s in modes that " + \
                       ("hold altitude." if name == "alt" else "follow an angle target.")
        out.append(f.metric(f"track_{name}", f"{label} error", value, unit, source, note, 2))
    return out


def _vibration(f, fly, words) -> list[dict]:
    """The autopilots measure vibration in different ways, so their figures have different keys and are never set side by side."""
    M = f.metric
    if f.log.autopilot == "PX4":
        key, names, clip = "px4_vibe", ["px4_vibe"], "px4_clip"
        what = "Vibration level (PX4 metric)"
    else:
        key, names, clip = "vibe", ["vibe_x", "vibe_y", "vibe_z"], "clip"
        what = "Vibration"
    out, why = [], "No vibration records during the flight."
    if all(n in f.channels for n in names):
        t = f.value(names[0], fly)[0]
        v = np.fmax.reduce([A.nearest(*f.value(n), t, 0.05) for n in names])
        t, v = t[np.isfinite(v)], v[np.isfinite(v)]
        source = f.channels[names[0]]["source"].replace(".VibeX", "")
        if len(v) and _whole(t, fly):
            axis = " of the strongest axis" if len(names) > 1 else ""
            out = [M(f"{key}_median", f"{what}, median", np.median(v), "m/s²", source, f"Middle value{axis}, IMU 1, {words}.", 2),
                   M(f"{key}_p95", f"{what}, 95 % of the time below", np.percentile(v, 95), "m/s²", source, f"Value{axis}, IMU 1, {words}.", 2)]
        elif len(v):
            why = PARTS.format("vibration records")
    if not out:
        out = [M(f"{key}_median", f"{what}, median", None, "m/s²", "", why)]
    if clip in f.channels:
        t, v = f.value(clip)
        n = [float(np.maximum(np.diff(v[k]), 0).sum()) for a, b in fly if len(v[k := A.between(t, a, b)]) > 1] if _whole(t, fly) else []
        out.append(M(f"{key}_clip", "Accelerometer clipping", sum(n) if n else None, "", f.channels[clip]["source"],
                     f"Times IMU 1 hit its limit {words}." if n else "Not recorded for the whole flight.", 0))
    return out


def _battery(f, fly, words) -> tuple[list[dict], list[dict]]:
    M, whole = f.metric, {m["key"]: m for m in f.battery_metrics()}
    none = f.battery_note if "batt_volt" not in f.channels else "No current sensor data in this log."
    source = lambda n: f.channels[n]["source"] if n in f.channels else ""
    vt, volts = f.value("batt_volt", fly)
    whole_volts = _whole(vt, fly)
    parts = PARTS.format("battery records")
    # Two monitors can measure the same current or two separate packs. The log does not say which.
    number = f.batt_no.get("batt", 1)
    only = f" Battery {number} only: the log has another battery monitor, which is not counted." if "batt2_curr" in f.channels else ""
    battery = [whole["start_volt"],
               M("fly_min_volt", "Lowest voltage in flight", volts.min() if whole_volts else None, "V", source("batt_volt"),
                 words.capitalize() + "." + only if whole_volts else parts if len(volts) else f.battery_note if "batt_volt" not in f.channels else "Not recorded during the flight.", 2)]
    fit = battery_resistance(f) if fly else "No flight was recorded."
    battery.append(M("resistance", "Battery and wiring resistance", None if isinstance(fit, str) else fit[0] * 1000, "mΩ",
                     f"{source('batt_volt')}, {source('batt_curr')}".strip(", "),
                     fit if isinstance(fit, str) else f"Estimated from how the voltage follows the load (fit R² {fit[1]:.2f}). It also rises in the cold.", 0))
    enough = A.ENOUGH * _total(fly)
    amps, seconds = _mean(*f.value("batt_curr"), fly)
    if amps is not None and seconds < enough:
        amps, none = None, parts
    watts, seconds = _mean(*f.value("batt_power"), fly)
    if watts is not None and seconds < enough:
        watts, none = None, parts
    mah = _used(*f.value("batt_mah"), fly)
    rows = [M("fly_current", "Average current in flight", amps, "A", source("batt_curr"), words.capitalize() + "." + only if amps is not None else none),
            M("fly_mah", "Capacity used in flight", mah, "mAh", source("batt_mah"),
              words.capitalize() + "." + only if mah is not None else parts if "batt_mah" in f.channels else
              A.NO_CHARGE if "batt_curr" in f.channels else none, 0)]
    battery += [rows[0], rows[1], whole["cell_spread"]]

    efficient = [M("fly_power", "Average power in flight", watts, "W", source("batt_power"), words.capitalize() + "." + only if watts is not None else none, 0)]
    if f.motors["lift"] and f.vehicle != "VTOL":
        ht = motors._hover(f)[0]
        power = A.nearest(*f.value("batt_power"), ht) if len(ht) else ht
        hover = motors._length(ht) * float(np.isfinite(power).mean()) if len(ht) else 0.0
        power = power[np.isfinite(power)]
        steady = len(power) > 1 and hover >= MIN_FLIGHT
        efficient.append(M("hover_power", "Average power in hover", power.mean() if steady else None, "W", source("batt_power"),
                           f"From {hover:.0f} s of steady, level flight.{only}" if steady else
                           none if watts is None else "Less than 10 s of steady, level hover with motor and battery records was found.", 0))
    minutes = _total(fly) / 60
    efficient.append(M("mah_per_min", "Capacity used per minute", mah / minutes if mah is not None and minutes else None, "mAh/min",
                       source("batt_mah"), words.capitalize() + "." + only if mah is not None else rows[1]["note"], 0))
    t, v = f.value("gps_speed")
    speed, moving = _mean(t, v, fly)
    distance = speed * moving if speed is not None else None
    value = None
    if distance is None:
        why = "The log has no usable GPS speed in flight."
    elif watts is None:
        why = none
    elif only:
        why = "The log has two battery monitors, and does not say whether they measure separate batteries."
    elif distance < MIN_DISTANCE:
        why = "Less than 500 m were flown, so this would mostly describe hovering."
    elif moving < enough:
        why = PARTS.format("GPS records")
    else:
        value, why = watts / 3.6 / speed, "Average power divided by average ground speed. Wind changes it."
    efficient.append(M("wh_per_km", "Energy per kilometre", value, "Wh/km", ", ".join(filter(None, (source("batt_power"), source("gps_speed")))), why))
    return battery, efficient


def _motors(f) -> list[dict]:
    got = {m["key"]: m for m in motors._metrics(f)}
    out = [got[k] for k in ("motor_mean", "hover_output", "hover_spread") if k in got]
    active = _total(f.motors["active"])
    if "motor_saturation" in got and active:
        m = got["motor_saturation"]
        out.append(f.metric("motor_limit", "Time with a motor at its limit", 100 * m["value"] / active, "% of flight", m["source"], m["note"]))
    if f.log.autopilot == "PX4":  # percent of full thrust, where ArduPilot gives percent of the output range
        out = [{**m, "key": f"px4_{m['key']}"} for m in out]
    return out + ([got["esc_temp_max"]] if "esc_temp_max" in got else [])


def _gps(f, fly, words) -> list[dict]:
    M, out = f.metric, []
    for name, key, label, digits in (("gps_sats", "fly_sats", "Satellites, median", 0), ("gps_hdop", "fly_hdop", "HDOP, median", 2),
                                     ("gps_hacc", "fly_hacc", "Horizontal accuracy, median", 2)):
        t, v = f.value(name, fly)
        c, whole = f.channels.get(name, {"unit": "", "source": ""}), _whole(t, fly)
        out.append(M(key, label, np.median(v) if whole else None, c["unit"], c["source"],
                     words.capitalize() + "." if whole else PARTS.format("GPS records") if len(v) else "Not recorded during the flight." if c["source"] else "Not recorded in this log.", digits))
    share = None
    if f.gps is not None and A.covered(f.gps["t"], fly) >= A.ENOUGH:
        share = 100 * A.held(f.gps["t"], ~f.fix, fly) / _total(fly)
    out.append(M("no_fix", "Time without a 3D fix", share, "% of flight", "GPS.Status",
                 words.capitalize() + "." if share is not None else "The log does not have GPS records for the whole flight."))
    return out


def _warnings(f, findings) -> list[dict]:
    M = f.metric
    hits = [r for r in findings if r["status"] in ("warning", "critical")]
    undecided = sum(r["status"] == "insufficient_data" for r in findings)
    out = [M("bad_checks", "Checks with a warning", len(hits), f"of {len(findings) - undecided}", "rules",
             f"{sum(r['status'] == 'critical' for r in hits)} of them critical. "
             f"{sum(r['status'] in ('normal', 'information') for r in findings)} other checks found none, and "
             f"{undecided} had too little data to decide.", 0)]
    armed = _total(f.armed or [])
    none = "Arming was not recorded in this log." if f.armed is None else "The vehicle was not armed." if not f.armed else \
           "" if f.log.get("MODE") or f.log.get("EV") or f.log.get("ERR") else "This log has no event records."
    # One failsafe can be recorded in several places, so the sources are not added up.
    by = Counter(e["source"] for e in f.while_armed("failsafe"))
    fails = None if none else next((by[s] for s in ("ERR", "MODE", "MSG") if by[s]), max(by.values(), default=0))
    silent = f.log.lossy and f.log.autopilot != "PX4"
    count = None if none or silent else sum(e["kind"] == "error" and e["status"] in ("warning", "critical") for e in f.while_armed())
    out += [M("fly_failsafes", "Failsafes while armed", fails, "", "ERR, MODE, MSG, HEARTBEAT", none, 0),
            M("fly_errors", "Recorded errors while armed", count, "", "ERR", none or ("Telemetry does not carry error records." if silent else ""), 0)]
    rate = 600 * (fails + count) / armed if None not in (fails, count) and armed >= MIN_RATE_TIME else None
    out.append(M("event_rate", "Failsafes and errors per 10 minutes", rate, "", "ERR, MODE, MSG", "While armed." if rate is not None else
                 "Needs event records and at least 2 minutes of armed time."))
    return out


def measure(f, findings) -> dict:
    fly, basis, words = _window(f)
    seconds = _total(fly)
    M = f.metric
    if not fly:
        why = "The autopilot recorded no takeoff." if basis == "airborne" else "The vehicle was not armed." if basis == "armed" else \
              "The log does not say when the vehicle was armed or flying."
    else:
        why = "The flight lasted less than 10 seconds." if seconds < MIN_FLIGHT else ""
    out = {"flight": [M("fly_time" if basis == "airborne" else "armed_time", "Flight time" if basis == "airborne" else "Armed time", seconds if fly else None, "s",
                        "STAT / EV" if basis == "airborne" else "ARM / EV", why or words.capitalize() + "." + (" The log starts after the takeoff, so the beginning is missing." if f.under_way[basis] else "")),
                      M("flights", "Flights in this log", len(fly) if basis == "airborne" else None, "", "STAT / EV",
                        "" if basis == "airborne" else "Takeoff and landing were not recorded.", 0)]}
    if not why:
        (ht, height), (speed, moving) = f.value("alt", fly), _mean(*f.value("gps_speed"), fly)
        none = "No usable GPS speed in flight."
        out["flight"] += [
            M("fly_max_alt", "Highest altitude", height.max() if (high := _whole(ht, fly)) else None, "m", f.channels["alt"]["source"] if len(height) else "",
              "Above home." if high else PARTS.format("altitude records") if len(height) else "Not recorded during the flight."),
            M("fly_distance", "Distance flown", speed * moving if speed is not None else None, "m", "integral of GPS.Spd",
              ("" if moving >= A.ENOUGH * seconds else f"Only {moving:.0f} s of the {seconds:.0f} s have GPS records. The rest is left out.") if speed is not None else none, 0),
            M("fly_speed", "Average ground speed", speed if (whole := moving >= A.ENOUGH * seconds) else None, "m/s", "GPS.Spd",
              words.capitalize() + "." if whole else none if speed is None else PARTS.format("GPS records"))]
        out["battery"], out["efficiency"] = _battery(f, fly, words)
        out |= {"vibration": _vibration(f, fly, words), "motors": _motors(f), "gps": _gps(f, fly, words), "tracking": _tracking(f, fly, words)}
    out["warnings"] = _warnings(f, findings)
    return {"basis": basis, "missing": why, "metrics": [{"group": g, **m} for g, items in out.items() for m in items]}
