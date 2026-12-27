"""Figures that can be compared between flights: each one covers only the flight itself, or says why it is missing.

The other pages show peaks and totals of the whole log. Those depend on how long the vehicle stood on the ground.
"""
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


def periods(f) -> dict:
    """Armed and airborne times. null: the log does not say."""
    def rounded(r):
        return None if r is None else [[round(a, 3), round(b, 3)] for a, b in r]
    return {"armed": rounded(f.armed), "airborne": rounded(f.airborne)}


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


def _used(t, v, ranges) -> float | None:
    """Growth of a counter during the flights, without what was used between them."""
    parts = [v[k] for a, b in ranges if len(v[k := A.between(t, a, b)]) > 1]
    return float(sum(p[-1] - p[0] for p in parts)) if parts else None


def _runs(f, ranges, keep) -> list[tuple[float, float]]:
    return A.overlap([(m["t0"], m["t1"]) for m in f.modes if keep(m["name"])], ranges)


def _tracking(f, fly, words) -> list[dict]:
    out = []
    angle, height = _runs(f, fly, lambda n: n not in NO_ANGLE), _runs(f, fly, lambda n: n in HOLDS_ALTITUDE)
    for name, label, unit, ranges in (("roll", "Roll", "°", angle), ("pitch", "Pitch", "°", angle), ("yaw", "Yaw", "°", angle),
                                      ("alt", "Altitude", "m", height)):
        value, note, source = None, "", ""
        if f.vehicle not in A.VIBE_VEHICLES:
            note = "Not measured for this type of vehicle."
        elif f.log.lossy:
            note = "Telemetry stores the targets too rarely to measure this."
        elif not {name, f"{name}_target"} <= f.channels.keys():
            note = "The log has no target to compare with." if name in f.channels else "Not recorded in this log."
        else:
            (t, v), (tt, target) = f.value(name, ranges), f.value(f"{name}_target")
            error = v - A.nearest(tt, target, t, 0.25)
            if unit == "°":
                error = (error + 180) % 360 - 180
            ok = np.isfinite(error)
            seconds = A.covered(t[ok], ranges) * _total(ranges) if ok.any() else 0.0
            source = f"{f.channels[name]['source']}, {f.channels[f'{name}_target']['source']}"
            if seconds < MIN_FLIGHT:
                note = "Less than 10 s were flown in a mode that " + ("holds altitude." if name == "alt" else "follows an angle target.")
            else:
                value = float(np.sqrt(np.mean(error[ok] ** 2)))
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
    out = []
    if all(n in f.channels for n in names):
        t = f.value(names[0], fly)[0]
        v = np.fmax.reduce([A.nearest(*f.value(n), t, 0.05) for n in names])
        t, v = t[np.isfinite(v)], v[np.isfinite(v)]
        source = f.channels[names[0]]["source"].replace(".VibeX", "")
        if len(v):
            axis = " of the strongest axis" if len(names) > 1 else ""
            out = [M(f"{key}_median", f"{what}, median", np.median(v), "m/s²", source, f"Middle value{axis}, IMU 1, {words}.", 2),
                   M(f"{key}_p95", f"{what}, 95 % of the time below", np.percentile(v, 95), "m/s²", source, f"Value{axis}, IMU 1, {words}.", 2)]
    if not out:
        out = [M(f"{key}_median", f"{what}, median", None, "m/s²", "", "No vibration records during the flight.")]
    if clip in f.channels:
        t, v = f.value(clip)
        n = [float(np.maximum(np.diff(v[k]), 0).sum()) for a, b in fly if len(v[k := A.between(t, a, b)]) > 1]
        out.append(M(f"{key}_clip", "Accelerometer clipping", sum(n) if n else None, "", f.channels[clip]["source"],
                     f"Times IMU 1 hit its limit {words}." if n else "Not recorded during the flight.", 0))
    return out


def _battery(f, fly, words) -> tuple[list[dict], list[dict]]:
    M, whole = f.metric, {m["key"]: m for m in f.battery_metrics()}
    none = f.battery_note if "batt_volt" not in f.channels else "No current sensor data in this log."
    source = lambda n: f.channels[n]["source"] if n in f.channels else ""
    volts = f.value("batt_volt", fly)[1]
    battery = [whole["start_volt"],
               M("fly_min_volt", "Lowest voltage in flight", volts.min() if len(volts) else None, "V", source("batt_volt"),
                 words.capitalize() + "." if len(volts) else f.battery_note if "batt_volt" not in f.channels else "Not recorded during the flight.", 2)]
    fit = battery_resistance(f) if fly else "No flight was recorded."
    battery.append(M("resistance", "Battery and wiring resistance", None if isinstance(fit, str) else fit[0] * 1000, "mΩ",
                     f"{source('batt_volt')}, {source('batt_curr')}".strip(", "),
                     fit if isinstance(fit, str) else f"Estimated from how the voltage follows the load (fit R² {fit[1]:.2f}). It also rises in the cold.", 0))
    amps, _ = _mean(*f.value("batt_curr"), fly)
    watts, seconds = _mean(*f.value("batt_power"), fly)
    mah = _used(*f.value("batt_mah"), fly)
    rows = [M("fly_current", "Average current in flight", amps, "A", source("batt_curr"), words.capitalize() + "." if amps is not None else none),
            M("fly_mah", "Capacity used in flight", mah, "mAh", source("batt_mah"),
              words.capitalize() + "." if mah is not None else A.NO_CHARGE if "batt_curr" in f.channels else none, 0)]
    battery += [rows[0], rows[1], whole["cell_spread"]]

    efficient = [M("fly_power", "Average power in flight", watts, "W", source("batt_power"), words.capitalize() + "." if watts is not None else none, 0)]
    if f.motors["lift"] and f.vehicle != "VTOL":
        ht = motors._hover(f)[0]
        power = A.nearest(*f.value("batt_power"), ht) if len(ht) else ht
        power = power[np.isfinite(power)]
        enough = len(power) > 1 and motors._length(ht) >= MIN_FLIGHT
        efficient.append(M("hover_power", "Average power in hover", power.mean() if enough else None, "W", source("batt_power"),
                           f"From {motors._length(ht):.0f} s of steady, level flight." if enough else
                           none if watts is None else "Less than 10 s of steady, level hover with motor outputs was found.", 0))
    minutes = _total(fly) / 60
    efficient.append(M("mah_per_min", "Capacity used per minute", mah / minutes if mah is not None and minutes else None, "mAh/min",
                       source("batt_mah"), words.capitalize() + "." if mah is not None else rows[1]["note"], 0))
    t, v = f.value("gps_speed")
    speed, moving = _mean(t, v, fly)
    distance = speed * moving if speed is not None else None
    value = None
    if distance is None:
        why = "The log has no usable GPS speed in flight."
    elif watts is None:
        why = none
    elif distance < MIN_DISTANCE:
        why = "Less than 500 m were flown, so this would mostly describe hovering."
    elif min(moving, seconds) < A.ENOUGH * _total(fly):
        why = "Parts of the power or GPS records are missing."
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
    return out + ([got["esc_temp_max"]] if "esc_temp_max" in got else [])


def _gps(f, fly, words) -> list[dict]:
    M, out = f.metric, []
    for name, key, label, digits in (("gps_sats", "fly_sats", "Satellites, median", 0), ("gps_hdop", "fly_hdop", "HDOP, median", 2),
                                     ("gps_hacc", "fly_hacc", "Horizontal accuracy, median", 2)):
        v = f.value(name, fly)[1]
        c = f.channels.get(name, {"unit": "", "source": ""})
        out.append(M(key, label, np.median(v) if len(v) else None, c["unit"], c["source"],
                     words.capitalize() + "." if len(v) else "Not recorded during the flight." if c["source"] else "Not recorded in this log.", digits))
    share = None
    if f.gps is not None and A.covered(f.gps["t"], fly) >= A.ENOUGH:
        lost = f.no_fix if f.fix.any() else fly
        share = 100 * _total(A.overlap(lost, fly)) / _total(fly)
    out.append(M("no_fix", "Time without a 3D fix", share, "% of flight", "GPS.Status",
                 words.capitalize() + "." if share is not None else "The log does not have GPS records for the whole flight."))
    return out


def _warnings(f, findings) -> list[dict]:
    M = f.metric
    hits = [r for r in findings if r["status"] in ("warning", "critical")]
    out = [M("bad_checks", "Checks with a warning", len(hits), "", "rules",
             f"{sum(r['status'] == 'critical' for r in hits)} of them critical. "
             f"{sum(r['status'] in ('normal', 'information') for r in findings)} other checks found none, and "
             f"{sum(r['status'] == 'insufficient_data' for r in findings)} had too little data to decide.", 0)]
    known, armed = bool(f.log.get("MODE") or f.log.get("EV") or f.log.get("ERR")), _total(f.armed or [])
    fails = next((n for s in ("ERR", "MODE", "MSG") if (n := len(f.while_armed("failsafe", s)))), 0) if known else None
    errors = sum(e["kind"] == "error" and e["status"] in ("warning", "critical") for e in f.while_armed()) if known else None
    none = "This log has no event records."
    out += [M("fly_failsafes", "Failsafes while armed", fails, "", "ERR, MODE, MSG", "" if known else none, 0),
            M("fly_errors", "Recorded errors while armed", errors, "", "ERR", "" if known else none, 0)]
    rate = 600 * (fails + errors) / armed if known and armed >= MIN_RATE_TIME else None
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
    out = {"flight": [M("fly_time", "Flight time" if basis == "airborne" else "Armed time", seconds if fly else None, "s",
                        "STAT / EV" if basis == "airborne" else "ARM / EV", why or words.capitalize() + "."),
                      M("flights", "Flights in this log", len(fly) if basis == "airborne" else None, "", "STAT / EV",
                        "" if basis == "airborne" else "Takeoff and landing were not recorded.", 0)]}
    if not why:
        height, (speed, moving) = f.value("alt", fly)[1], _mean(*f.value("gps_speed"), fly)
        none = "No usable GPS speed in flight."
        out["flight"] += [
            M("fly_max_alt", "Highest altitude", height.max() if len(height) else None, "m", f.channels["alt"]["source"] if len(height) else "",
              "Above home." if len(height) else "Not recorded during the flight."),
            M("fly_distance", "Distance flown", speed * moving if speed is not None else None, "m", "integral of GPS.Spd",
              "Periods without GPS are left out." if speed is not None else none, 0),
            M("fly_speed", "Average ground speed", speed, "m/s", "GPS.Spd", words.capitalize() + "." if speed is not None else none)]
        out["battery"], out["efficiency"] = _battery(f, fly, words)
        out |= {"vibration": _vibration(f, fly, words), "motors": _motors(f), "gps": _gps(f, fly, words), "tracking": _tracking(f, fly, words)}
    out["warnings"] = _warnings(f, findings)
    return {"basis": basis, "missing": why, "metrics": [{"group": g, **m} for g, items in out.items() for m in items]}
