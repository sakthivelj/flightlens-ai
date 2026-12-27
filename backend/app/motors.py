"""Motor and ESC outputs: channels, charts, summary and rules.

An output is what the autopilot asked for, not what the motor did. A failed motor and a healthy one that has to work
harder can look the same here, so no rule names a failed motor from outputs alone.
"""
import re

import numpy as np

from . import analysis as A
from . import ekf

R = None  # the rules module, set by ekf.register()
CHECKS: list[tuple] = []
LOSS_DOC = "https://ardupilot.org/copter/docs/thrust_loss_yaw_imbalance.html"
ESC_DOC = "https://ardupilot.org/copter/docs/common-esc-telemetry.html"
RANGE_DOC = "https://ardupilot.org/copter/docs/set-motor-range.html"
MOTORS_MSG = "https://github.com/PX4/PX4-Autopilot/blob/v1.15.0/msg/ActuatorMotors.msg"
MATRIX = "https://github.com/ArduPilot/ardupilot/blob/master/libraries/AP_Motors/AP_MotorsMatrix.cpp"
FUNCTIONS = {33 + i: 1 + i for i in range(8)} | {82 + i: 9 + i for i in range(4)}  # SRV_Channel.h: output function -> motor
THROTTLES = {70: "Throttle", 73: "Left throttle", 74: "Right throttle"}
LIFT = ("Multicopter", "VTOL")
HOLD = 1.0  # seconds; ArduPilot's own thrust loss check also waits one second

# Copied from libraries/AP_Motors/AP_MotorsMatrix.cpp, in the order of the motor numbers. Spin is seen from above:
# AP_MOTORS_MATRIX_YAW_FACTOR_CCW is 1 and CW is -1. Two values: angle clockwise from the nose, spin.
# Three values: roll factor, pitch factor, spin; a negative roll factor is on the right.
CCW, CW = 1, -1
QUAD_X = [(45, CCW), (-135, CCW), (-45, CW), (135, CW)]
QUAD_PLUS = [(90, CCW), (-90, CCW), (0, CW), (180, CW)]
QUAD_BF = [(135, CW), (45, CCW), (-135, CCW), (-45, CW)]
OCTAQUAD_X = [(45, CCW), (-45, CW), (-135, CCW), (135, CW), (-45, CCW), (45, CW), (135, CCW), (-135, CW)]
OCTAQUAD_BF = [(135, CW), (45, CCW), (-135, CCW), (-45, CW), (135, CCW), (45, CW), (-135, CW), (-45, CCW)]
Y6 = [(-1, .666, CCW), (1, .666, CW), (1, .666, CCW), (0, -1.333, CW), (-1, .666, CW), (0, -1.333, CCW)]


def _reverse(motors):
    return [(*place, -spin) for *place, spin in motors]


def _ring(first, n):
    """The clockwise order of a flat frame: evenly spaced from the front right, spin alternates and starts with CCW."""
    return [((first + 360 / n * i + 180) % 360 - 180, CCW if i % 2 == 0 else CW) for i in range(n)]


def _dji(first, n):
    """The same places counted the other way round."""
    ring = _ring(first, n)
    return ring[:1] + ring[:0:-1]


# (FRAME_CLASS, FRAME_TYPE), numbered in AP_Motors_Class.h
LAYOUTS = {
    (1, 0): ("Quad plus", QUAD_PLUS), (1, 1): ("Quad X", QUAD_X), (1, 3): ("Quad H", _reverse(QUAD_X)),
    (1, 6): ("Quad plus, reversed", _reverse(QUAD_PLUS)), (1, 12): ("Quad X, Betaflight order", QUAD_BF),
    (1, 18): ("Quad X, Betaflight order, reversed", _reverse(QUAD_BF)),
    (1, 13): ("Quad X, DJI order", _dji(45, 4)), (1, 14): ("Quad X, clockwise order", _ring(45, 4)),
    (2, 0): ("Hexa plus", [(0, CW), (180, CCW), (-120, CW), (60, CCW), (-60, CCW), (120, CW)]),
    (2, 1): ("Hexa X", [(90, CW), (-90, CCW), (-30, CW), (150, CCW), (30, CCW), (-150, CW)]),
    (2, 3): ("Hexa H", [(-1, 0, CW), (1, 0, CCW), (1, 1, CW), (-1, -1, CCW), (-1, 1, CCW), (1, -1, CW)]),
    (2, 13): ("Hexa X, DJI order", _dji(30, 6)), (2, 14): ("Hexa X, clockwise order", _ring(30, 6)),
    (3, 0): ("Octa plus", [(0, CW), (180, CW), (45, CCW), (135, CCW), (-45, CCW), (-135, CCW), (-90, CW), (90, CW)]),
    (3, 1): ("Octa X", [(22.5, CW), (-157.5, CW), (67.5, CCW), (157.5, CCW), (-22.5, CCW), (-112.5, CCW), (-67.5, CW), (112.5, CW)]),
    (3, 3): ("Octa H", [(-1, 1, CW), (1, -1, CW), (-1, .333, CCW), (-1, -1, CCW), (1, 1, CCW), (1, -.333, CCW), (1, .333, CW),
                        (-1, -.333, CW)]),
    (3, 13): ("Octa X, DJI order", _dji(22.5, 8)), (3, 14): ("Octa X, clockwise order", _ring(22.5, 8)),
    (4, 0): ("Octaquad plus", [(0, CCW), (-90, CW), (180, CCW), (90, CW), (-90, CCW), (0, CW), (90, CCW), (180, CW)]),
    (4, 1): ("Octaquad X", OCTAQUAD_X), (4, 3): ("Octaquad H", _reverse(OCTAQUAD_X)),
    (4, 12): ("Octaquad X, Betaflight order", OCTAQUAD_BF),
    (4, 18): ("Octaquad X, Betaflight order, reversed", _reverse(OCTAQUAD_BF)),
    (4, 14): ("Octaquad X, clockwise order", [(45, CCW), (45, CW), (135, CW), (135, CCW), (-135, CCW), (-135, CW), (-45, CW),
                                              (-45, CCW)]),
    (5, 0): ("Y6", Y6), (5, 1): ("Y6", Y6),
    (5, 10): ("Y6B", [(-1, .5, CW), (-1, .5, CCW), (0, -1, CW), (0, -1, CCW), (1, .5, CW), (1, .5, CCW)]),
    (5, 11): ("Y6F", [(0, -1, CCW), (-1, .5, CCW), (1, .5, CCW), (0, -1, CW), (-1, .5, CW), (1, .5, CW)]),
}


def rule(*args, **kw):
    """See ekf.rule."""
    return lambda fn: CHECKS.append((args, kw, fn)) or fn


def places(key) -> list[tuple[float, float, int]]:
    """(right, ahead, spin) of each motor in LAYOUTS[key], scaled so that the furthest motor is at 1."""
    out = [(np.sin(np.radians(m[0])), np.cos(np.radians(m[0])), m[1]) if len(m) == 2 else (-m[0], m[1], m[2]) for m in LAYOUTS[key][1]]
    far = max(max(abs(x), abs(y)) for x, y, _ in out)
    return [(round(float(x / far), 3) + 0.0, round(float(y / far), 3) + 0.0, spin) for x, y, spin in out]


# --- which output drives which motor ----------------------------------------------------------


def _output(f, n: int):
    """(source, t, microseconds) of servo output n. Zero means that no pulse was sent."""
    name = "RCOU" if n <= 14 else "RCO2" if n <= 18 else "RCO3"
    for c in (f"C{n}", f"Ch{n}", f"Chan{n}"):
        x = f.log.get(name, c)
        if x and np.any(x[c] > 0):
            v = np.asarray(x[c], float)
            return f"{name}.{c}", x["t"], np.where(v > 0, v, np.nan)
    return None


def _assigned(f) -> tuple[list[tuple], str]:
    """[(motor, output number, function, source, t, microseconds)] and a note."""
    if not f.vehicle:
        return [], "The vehicle type is unknown, so the motors cannot be identified."
    if f.vehicle not in (*LIFT, "Fixed-wing"):
        return [], f"Motor analysis covers multicopters, VTOLs and fixed-wing aircraft, not a {f.vehicle.lower()}."
    if f.log.autopilot == "PX4":
        x = f.log.get("MOTN")
        if not x:
            return [], ("PX4 logs motor commands by motor number since version 1.13, and this log has none. "
                        "It does not say which outputs drive the motors.")
        # On a VTOL a rotor that pulls forward does not carry the aircraft.
        used = [n for n in range(1, 13) if f"Mot{n}" in x
                and not (f.vehicle == "VTOL" and abs(f.param(f"CA_ROTOR{n - 1}_AX") or 0) > 0.5)]
        return [(n, n, "PX4", f"MOTN.Mot{n}", x["t"], np.asarray(x[f"Mot{n}"], float)) for n in used], \
            "PX4 logged these commands by motor number."
    functions = {n: int(v) for n in range(1, 33) if (v := f.param(f"SERVO{n}_FUNCTION")) is not None}
    if functions:
        wanted, seen, out = FUNCTIONS if f.vehicle in LIFT else {k: 0 for k in THROTTLES}, set(), []
        for n, fn in functions.items():
            motor = wanted.get(fn)
            if motor is None or motor in seen or (got := _output(f, n)) is None:
                continue
            motor = motor or len(out) + 1
            seen.add(motor)
            out.append((motor, n, fn, *got))
        return (sorted(out, key=lambda m: m[0]),
                "The motor outputs come from the SERVOn_FUNCTION settings." if out else "No recorded output is set up as a motor.")
    if f.firmware != "ArduCopter" or f.log.autopilot != "ArduPilot":
        return [], "The log does not say which outputs drive the motors."
    x = f.log.get("MOT", "Mot1")  # before version 3.2
    if x:
        return ([(i, i, None, f"MOT.Mot{i}", x["t"], np.asarray(x[f"Mot{i}"], float)) for i in range(1, 13) if f"Mot{i}" in x],
                "This old firmware logged the motor outputs by motor number.")
    got = [_output(f, n) for n in range(1, 9)]
    # An output with its own function, such as a camera mount, is not a motor.
    got = [None if f.param(f"RC{n}_FUNCTION") and n > 4 else g for n, g in enumerate(got, 1)]
    count = next((i for i, g in enumerate(got) if g is None), 8)
    # Without output functions a multicopter used outputs 1 to N. Do not guess when a camera or other servo could be one of them.
    if count in (4, 6, 8) and not any(got[count:]) and all(f.param(f"RC{n}_FUNCTION") == 0 for n in range(5, count + 1)):
        return ([(n, n, None, *got[n - 1]) for n in range(1, count + 1)],
                f"This old firmware used outputs 1 to {count} for the motors.")
    return [], "The log does not say which outputs drive the motors." if any(got) else "This log has no motor output records."


def _range(f, n, fn) -> tuple[float, float, bool, float | None, str] | None:
    """(PWM at 0 %, PWM at 100 %, reversed, highest % that is ever sent, setting names) of an output."""
    if fn == "PX4":
        return 0, 100, False, 100.0, "PX4 ActuatorMotors.msg, where 1 is full thrust"
    if fn in THROTTLES:
        lo, hi = f.param(f"SERVO{n}_MIN"), f.param(f"SERVO{n}_MAX")
        if not lo or not hi or lo >= hi or (f.param("THR_MIN") or 0) < 0:  # with reverse thrust, zero is in the middle
            return None
        return lo, hi, bool(f.param(f"SERVO{n}_REVERSED")), f.param("THR_MAX"), f"SERVO{n}_MIN, SERVO{n}_MAX"
    p = "Q_M_" if f.vehicle == "VTOL" else "MOT_"
    lo, hi, names = f.param(p + "PWM_MIN") or 0, f.param(p + "PWM_MAX") or 0, f"{p}PWM_MIN, {p}PWM_MAX"
    if not 0 < lo < hi and p == "MOT_":  # then ArduPilot takes the range of the throttle stick
        ch = int(f.param("RCMAP_THROTTLE") or 3)
        lo, hi, names = f.param(f"RC{ch}_MIN") or 0, f.param(f"RC{ch}_MAX") or 0, f"RC{ch}_MIN, RC{ch}_MAX"
    if not 0 < lo < hi:
        return None
    top, curve = f.param(p + "SPIN_MAX"), f.param("MOT_TCRV_ENABLE")
    if top is not None:
        return lo, hi, False, top * 100, f"{names}, {p}SPIN_MAX"
    if curve is not None:  # the throttle curve of version 3.1 ended at this share of the range
        return lo, hi, False, (f.param("MOT_TCRV_MAXPCT") if curve else 100), f"{names}, MOT_TCRV_MAXPCT"
    return lo, hi, False, None, names


def _layout(f, numbers) -> tuple[str, list, str] | None:
    """(name, places, source), or None when the frame was not copied from the ArduPilot source."""
    if f.vehicle in LIFT and f.log.autopilot == "PX4":
        spots = [[f.param(f"CA_ROTOR{n - 1}_{k}") for k in ("PY", "PX", "KM")] for n in numbers]
        reach = max((abs(v) for s in spots for v in s[:2] if v is not None), default=0)
        if len(spots) < 3 or None in sum(spots, []) or not reach or len({tuple(s[:2]) for s in spots}) < len(spots) \
                or f.vehicle == "Multicopter" and f.param("CA_ROTOR_COUNT") != len(spots):
            return None
        return (f"{len(spots)} rotors, placed as in your settings", [(round(x / reach, 3), round(y / reach, 3), CCW if km > 0 else CW if km < 0 else None) for x, y, km in spots],
                "CA_ROTORn_PX, CA_ROTORn_PY and CA_ROTORn_KM")
    if f.vehicle not in LIFT or f.log.autopilot != "ArduPilot":
        return None
    p = "Q_" if f.vehicle == "VTOL" else ""
    key, source = (f.param(p + "FRAME_CLASS"), f.param(p + "FRAME_TYPE")), f"{p}FRAME_CLASS, {p}FRAME_TYPE and ArduPilot AP_MotorsMatrix.cpp"
    if not p and key[0] is None:
        # The old setting FRAME holds only the type. Six or eight motors fit several frames, four are a quad.
        key, source = (1, f.param("FRAME")), "FRAME, four motor outputs and ArduPilot AP_MotorsQuad.cpp of version 3.1"
        if key[1] not in (0, 1, 3):
            return None
    if key not in LAYOUTS or numbers != list(range(1, len(LAYOUTS[key][1]) + 1)):
        return None
    return LAYOUTS[key][0], places(key), source


def _escs(f, motors) -> tuple[dict[int, dict], dict[int, int]]:
    """ESC telemetry by ESC number, and motor number -> ESC number."""
    x = f.log.get("ESC", "I")
    if x is None:
        return {}, {}
    ids = [int(i) for i in np.unique(x["I"]) if 0 <= i < 32][:16]
    escs = {}
    for i in ids:
        tb = f.log.get("ESC", inst=i)
        escs[i] = {"t": tb["t"]}
        for c in ("RPM", "Temp", "Curr", "Err"):
            v = np.asarray(tb[c], float) if c in tb else np.array([])
            if np.any(np.isfinite(v) & (v != 0)):  # zero in the whole log is a value that the ESC does not measure
                escs[i][c] = v
    outputs = sorted((m["n"], m["number"]) for m in motors)
    if len(outputs) == len(ids):  # some boards count from the first motor output, others from output 1
        return escs, {number: i for (_, number), i in zip(outputs, ids)}
    return escs, {number: n - 1 for n, number in outputs} if {n - 1 for n, _ in outputs} <= set(ids) else {}


def channels(f) -> None:
    ekf.register()
    found, note = _assigned(f)
    motors, limits = [], []
    for number, n, fn, source, t, us in found:
        m = {"number": number, "n": n, "output": source, "t": t, "pct": None, "top": None, "name": THROTTLES.get(fn, f"Motor {number}")}
        if (r := _range(f, n, fn)):
            lo, hi, back, top, names = r
            pct = (us - lo) / (hi - lo) * 100
            pct = 100 - pct if back else pct
            if np.mean((pct < -5) | (pct > 105)) > 0.01:
                note += f" The records of {source} lie outside the configured range, so it has no percentages."
            else:
                m["pct"], m["top"] = np.clip(pct, 0, 100), top
                limits.append(names)
                f.add(f"motor_{number}_pct", f"{m['name']} output", "%", f"{source}, scaled with {names}", t, m["pct"])
        if m["pct"] is None:
            f.add(f"motor_{number}_pwm", f"{m['name']} output", "µs", source, t, us)
        motors.append(m)
    if not motors:
        for n in range(1, 17):
            got = _output(f, n)
            if got and np.nanmin(got[2]) < np.nanmax(got[2]):  # an output that never moves shows nothing
                f.add(f"output_{n}", f"Output {n}", "µs", *got)
        if any(n.startswith("output_") for n in f.channels):
            note += " The raw outputs are in the graph below."
    if motors and not limits and "outside" not in note:
        note += " The output range is not known, so no percentages are given."
    f.motors = {"list": motors, "note": note, "lift": f.vehicle in LIFT, "range": limits[0] if limits else "", "active": list(f.window),
                "layout": _layout(f, [m["number"] for m in motors])}
    f.motors["t"], f.motors["P"] = _together(motors)
    if f.vehicle == "VTOL":
        f.motors["active"] = _lift_periods(f)
    if f.motors["lift"] and len(motors) > 1 and len(f.motors["t"]):
        f.add("motor_spread", "Highest minus lowest motor output", "%", "motor outputs", f.motors["t"], np.ptp(f.motors["P"], axis=1))

    f.motors["escs"], f.motors["esc_of"] = _escs(f, motors)
    names = {i: f" (motor {m})" for m, i in f.motors["esc_of"].items()}
    for i, x in f.motors["escs"].items():
        for c, key, label, unit in (("RPM", "rpm", "speed", "rpm"), ("Temp", "temp", "temperature", "°C"), ("Curr", "curr", "current", "A"),
                                    ("Err", "err", "telemetry errors", "%")):
            if c in x:
                f.add(f"esc_{i + 1}_{key}", f"ESC {i + 1} {label}{names.get(i, '')}", unit, f"ESC[{i}].{c}", x["t"], x[c])
    for k in (1, 2):
        if (x := f.log.get("RPM", f"rpm{k}")):
            source, t, v = f"RPM.rpm{k}", x["t"], x[f"rpm{k}"]
        elif f.log.get("RPM", "RPM", "I") and (x := f.log.get("RPM", inst=k - 1)):
            source, t, v = f"RPM[{k - 1}].RPM", x["t"], x["RPM"]
        else:
            continue
        if np.any(v > 0):
            f.add(f"rpm_{k}", f"RPM sensor {k}", "rpm", source, t, v)


def _together(motors):
    """(t, percent of every motor) on one time base, without samples where any motor has no value."""
    if not motors or any(m["pct"] is None for m in motors):
        return np.array([]), np.zeros((0, 0))
    t = motors[0]["t"]
    P = np.column_stack([m["pct"] if np.array_equal(m["t"], t) else A.nearest(m["t"], m["pct"], t) for m in motors])
    ok = np.isfinite(P).all(axis=1)
    return t[ok], P[ok]


def _lift_periods(f) -> list[tuple[float, float]]:
    """When the lift motors of a VTOL carried it: the autopilot logged QTUN, and every lift motor was running."""
    if f.log.autopilot == "PX4":  # PX4 stops the lift motors in forward flight
        return A.spans(f.motors["t"], (f.motors["P"] > 0).all(axis=1) & A.inside(f.motors["t"], f.window), HOLD) if len(f.motors["t"]) else []
    q, t = f.log.get("QTUN"), f.motors["t"]
    if q is None or not len(t):
        return []
    idle = (f.param("Q_M_SPIN_MIN") or 0.15) * 100 - 1
    vtol = A.spans(q["t"], np.ones(len(q["t"]), bool))
    return A.spans(t, (f.motors["P"] >= idle).all(axis=1) & A.inside(t, vtol) & A.inside(t, f.window), HOLD)


def charts(f) -> list[dict]:
    motors, chart = f.motors["list"], ekf.chart
    tops = {round(m["top"], 1) for m in motors if m["top"] and m["top"] < 100}
    line = [(tops.pop(), "Highest output allowed by your settings", "warning")] if len(tops) == 1 else []
    escs = [i + 1 for i in f.motors["escs"]]
    return [
        *chart(f, "motor_outputs", "Motor outputs", "motors", "%", [f"motor_{m['number']}_pct" for m in motors], line),
        *chart(f, "motor_pwm", "Motor outputs, raw", "motors", "µs", [f"motor_{m['number']}_pwm" for m in motors]),
        *chart(f, "raw_outputs", "Motor and servo outputs, raw", "motors", "µs", [f"output_{n}" for n in range(1, 17)]),
        *chart(f, "motor_spread", "Difference between motors", "motors", "%", ["motor_spread"]),
        *chart(f, "esc_rpm", "Motor speed", "motors", "rpm", [f"esc_{i}_rpm" for i in escs] + ["rpm_1", "rpm_2"]),
        *chart(f, "esc_temp", "ESC temperature", "motors", "°C", [f"esc_{i}_temp" for i in escs]),
        *chart(f, "esc_current", "ESC current", "motors", "A", [f"esc_{i}_curr" for i in escs]),
        *chart(f, "esc_errors", "ESC telemetry errors", "motors", "%", [f"esc_{i}_err" for i in escs])]


# --- summary ----------------------------------------------------------------------------------


def _total(ranges) -> float:
    return sum(b - a for a, b in ranges)


def _length(t) -> float:
    return len(t) * float(np.median(np.diff(t))) if len(t) > 1 else 0.0


def _hover(f):
    """(t, outputs, exact) in steady hover: level, slow and not climbing. `exact` is false when speed or climb is unknown."""
    t, P = f.motors["t"], f.motors["P"]
    if not f.motors["lift"] or not len(t) or not {"roll", "pitch"} <= f.channels.keys():
        return t[:0], P[:0], False
    ok, exact = A.inside(t, [(a + 3, b - 3) for a, b in f.motors["active"] if b - a > 6]), True  # leave takeoff and landing out
    for name, limit in (("roll", 10), ("pitch", 10), ("gps_speed", 2), ("climb", 0.5)):
        if name in f.channels:
            ok &= np.abs(A.nearest(*f.value(name), t)) < limit
        else:
            exact = False
    return t[ok], P[ok], exact


def _pattern(f, means) -> dict[str, float]:
    """How the average outputs differ from side to side, front to rear and between the two directions of rotation."""
    if not f.motors["layout"]:
        return {}
    axes = zip(("Right motors above left motors", "Front motors above rear motors", "CCW motors above CW motors"), np.array(f.motors["layout"][1]).T)
    return {label: float(means[v > 0.01].mean() - means[v < -0.01].mean()) for label, v in axes}


def summary(f) -> dict:
    d, out, layout = f.motors, [], f.motors["layout"]
    active = d["active"]

    def num(values, how, digits=1):
        values = values[np.isfinite(values)]
        return round(float(how(values)), digits) if len(values) else None

    for k, m in enumerate(d["list"]):
        v = m["pct"][A.inside(m["t"], active)] if m["pct"] is not None else np.array([])
        esc = d["escs"].get(d["esc_of"].get(m["number"], -1), {})
        during = {c: esc[c][A.inside(esc["t"], active)] for c in esc}
        x, y, spin = layout[1][k] if layout else (None, None, None)
        none = np.array([])
        out.append({
            "number": m["number"], "output": m["output"], "x": x, "y": y, "spin": {CW: "cw", CCW: "ccw"}.get(spin),
            "mean_pct": num(v, np.mean), "max_pct": num(v, np.max),
            "saturated_pct": num(v, lambda v: np.mean(v >= m["top"] - 0.5) * 100) if m["top"] else None,
            "rpm": num(during.get("RPM", none), np.median, 0), "temp_max": num(during.get("Temp", none), np.max),
            "current": num(during.get("Curr", none), np.mean)})
    note = d["note"]
    if out and f.vehicle == "VTOL":
        note += (f" Only the {_total(active):.0f} s when the lift motors carried the aircraft are counted." if active
                 else " No period was found in which the lift motors carried the aircraft.")
    if d["escs"]:
        note += " ESCs are matched to motors by their output order." if d["esc_of"] else " The ESCs could not be matched to the motors."
    if out and d["lift"] and not layout:
        note += " The positions of the motors on this frame are not verified, so no drawing is shown."
    return {"note": note.strip(), "layout": {"name": layout[0], "source": layout[2]} if layout else None, "motors": out, "metrics": _metrics(f)}


def _metrics(f) -> list[dict]:
    d, M = f.motors, f.metric
    fly = A.inside(d["t"], d["active"])
    t, P = d["t"][fly], d["P"][fly]
    src = d["list"][0]["output"].split(".")[0] if d["list"] else ""
    if len(t) < 2:
        out = [M("motor_mean", "Average motor output", None, "%", src, "No motor outputs in percent during the flight.")]
    else:
        mean = P.mean(axis=1)
        parts = np.histogram(mean, [0, 25, 50, 75, 100.001])[0] / len(mean) * 100
        out = [M("motor_mean", "Average motor output", mean.mean(), "%", src, f"The scale comes from {d['range']}. The value is not thrust."),
               M("motor_distribution", "Time at each output level",
                 ", ".join(f"{a} %: {p:.0f} %" for a, p in zip(("0-25", "25-50", "50-75", "75-100"), parts)), "", src,
                 "Share of the flight, using the average of all motors.")]
        tops = [m["top"] for m in d["list"]]
        if all(tops):
            out.append(M("motor_saturation", "Time with a motor at its limit", A.held(d["t"], (d["P"] >= np.array(tops) - 0.5).any(axis=1), d["active"]), "s", src,
                         f"At least one motor at the highest output that the settings allow ({min(tops):.0f} %)."))
        # What is left after a one second average: fast corrections, as far as the log stored them.
        dt = float(np.median(np.diff(t)))
        n = min(round(1 / dt), len(t)) if dt > 0 else 1
        if n >= 4:
            weight = np.convolve(np.ones(len(t)), np.ones(n), "same")
            fast = np.column_stack([p - np.convolve(p, np.ones(n), "same") / weight for p in P.T])
            out.append(M("motor_activity", "Fast output changes", np.sqrt(np.mean(fast ** 2)), "%", src,
                         f"Typical size of changes faster than one second. The log stored {1 / dt:.0f} outputs per second, so faster changes are not seen.", 2))
    if d["lift"] and d["list"]:
        ht, H, _ = _hover(f)
        few = _length(ht) < 5
        means = np.array([]) if few else H.mean(axis=0)
        why = "Less than 5 s of steady, level hover was found." if few else f"From {_length(ht):.0f} s of steady, level flight."
        out += [M("hover_output", "Average output in hover", None if few else means.mean(), "%", src, why),
                M("hover_spread", "Difference between motors in hover", None if few else np.ptp(means), "%", src, why)]
        out += [M("hover_" + label.split()[0].lower(), label, value, "%", src, "Average difference in hover.")
                for label, value in ({} if few else _pattern(f, means)).items()]
    temps = [(float(np.nanmax(x["Temp"][k])), i) for i, x in d["escs"].items()
             if "Temp" in x and (k := A.inside(x["t"], f.window) & np.isfinite(x["Temp"])).any()]
    if temps:
        out.append(M("esc_temp_max", "Highest ESC temperature", max(temps)[0], "°C", f"ESC[{max(temps)[1]}].Temp",
                     "Compare with the limit in the ESC's own data sheet.", 0))
    return out


# --- rules ------------------------------------------------------------------------------------


@rule("MOT-001", "Motor output at its limit", "motors", ("RCOU", "MOT_PWM_MIN", "MOT_PWM_MAX", "MOT_SPIN_MAX"), "%", HOLD, LOSS_DOC, "motor_outputs",
      vehicles=LIFT, covers=("motor_1_pct",), firmware=("ArduPilot", "PX4"))
def saturation(f):
    """An output at its limit shows a demand, not a fault. It cannot tell a weak motor from wind, weight or a hard manoeuvre."""
    d = f.motors
    if not d["list"]:
        return R.insufficient(d["note"], "motor outputs (RCOU or MOT)")
    if not len(d["t"]) or not all(m["top"] for m in d["list"]):
        return R.insufficient("The output range of the motors is not known, so it cannot be said when they reached their limit.",
                              "MOT_PWM_MIN, MOT_PWM_MAX and MOT_SPIN_MAX")
    k = A.inside(d["t"], d["active"])
    if k.sum() < 2:
        return R.insufficient("There are no motor outputs from the time when the motors carried the vehicle.", "motor outputs in flight")
    t, P = d["t"][k], d["P"][k]
    full = P >= np.array([m["top"] for m in d["list"]]) - 0.5
    limits = [("Highest output", round(d["list"][0]["top"], 1), "%", *((d["range"], MOTORS_MSG) if f.log.autopilot == "PX4" else (f"{d['range']}, {R.YOURS}", RANGE_DOC))),
              ("Must last at least", HOLD, "s", R.OURS + "; ArduPilot's thrust loss check also waits 1 s", LOSS_DOC)]
    held, evidence = [], []
    for m, on in zip(d["list"], full.T):
        hit = A.spans(t, on, HOLD)
        if hit:
            held += hit
            a, b = max(hit, key=lambda x: x[1] - x[0])
            evidence.append((f"{m['name']}: at its limit for {_total(hit):.1f} s in spells of a second or more, longest {b - a:.1f} s", a, m["output"]))
    if held:
        every, first = A.spans(t, full.all(axis=1), HOLD), min(held)[0]
        off = []
        for ax in ("roll", "pitch"):
            is_, want = (float(A.nearest(*f.value(n), np.array([first]))[0]) for n in (ax, ax + "_target"))
            if abs(is_ - want) > 30:
                off.append((f"At that moment {ax} was {abs(is_ - want):.0f}° away from its target", first, f"ATT.{ax.capitalize()}"))
        why = ("The vehicle was already far from the angle it was asked for, so the high outputs may be its attempt to recover and not the start "
               "of the problem." if off else
               "Too much weight, strong wind, a low battery, a weak motor or propeller, or a hard manoeuvre can each cause this.")
        return R.Result(
            "warning", "All motors were at full output together, so there was no power left to climb or to correct." if every
            else "One or more motors stayed at full output. The vehicle had no reserve left to correct in that direction.",
            f"At the limit for {_total(R._merge(held)):.1f} s, counting only spells of {HOLD:g} s or more. {why}", "high", evidence + off, limits,
            R._merge(held)[:200], ["Check every motor and propeller, not only the one at its limit.",
                                   "Check the takeoff weight and the battery voltage under load."])
    if full.any():
        m = d["list"][int(full.sum(axis=0).argmax())]
        return R.Result("information", "Motors reached full output only for moments. This is common in wind and quick manoeuvres.",
                        f"At least one motor was at its limit for {full.any(axis=1).mean():.1%} of the flight, never for {HOLD:g} s at a time.", "high",
                        [(f"{m['name']} reached its limit most often", t[full.any(axis=1)][0], m["output"])], limits)
    i, j = np.unravel_index(P.argmax(), P.shape)
    return R.Result("normal", "No motor reached the highest output that the settings allow.", f"Highest output {P[i, j]:.0f} %.", "high",
                    [(f"Highest: {d['list'][j]['name'].lower()} at {P[i, j]:.0f} %", t[i], d["list"][j]["output"])], limits)


@rule("MOT-002", "Balance between motors in hover", "motors", ("RCOU", "ATT", "GPS.Spd"), "%", 5.0, LOSS_DOC, "motor_outputs", vehicles=LIFT,
      covers=("motor_1_pct",))
def balance(f):
    """Needs five seconds of level, slow flight. The limits are a choice of this program, because ArduPilot gives none for the outputs."""
    d = f.motors
    if not d["list"]:
        return R.insufficient(d["note"], "motor outputs (RCOU or MOT)")
    if not len(d["t"]) or len(d["list"]) < 3:
        return R.insufficient("The motor outputs cannot be compared in percent.", "the output range of at least three motors")
    t, P, exact = _hover(f)
    if _length(t) < 5:
        return R.insufficient("The flight had less than 5 s of steady, level hover, so the motors cannot be compared fairly.",
                              "5 s of hover with roll and pitch below 10°")
    means = P.mean(axis=0)
    spread, pattern = float(np.ptp(means)), _pattern(f, means)
    evidence = [(f"{m['name']}: {v:.0f} % on average", None, m["output"]) for m, v in zip(d["list"], means)]
    limits = [("Difference worth knowing above", 10, "% of range", R.OURS, None), ("Difference worth checking above", 20, "% of range", R.OURS, None),
              ("Hover: roll and pitch below", 10, "°", R.OURS, None), ("Hover: speed below", 2, "m/s", R.OURS, None),
              ("Hover: climb rate below", 0.5, "m/s", R.OURS, None)]
    text = f"Highest minus lowest average is {spread:.0f} % of the range, in {_length(t):.0f} s of hover."
    text += "".join(f" {k}: {v:+.0f} %." for k, v in pattern.items())
    missing = [] if exact else ["ground speed or climb rate, so slow movement may be counted as hover"]
    if spread <= 10:
        return R.Result("normal", "The motors shared the work evenly in hover.", text, "high" if exact else "medium", evidence, limits, missing=missing)
    main = max(pattern, key=lambda k: abs(pattern[k])) if pattern else ""
    if main.startswith("CCW"):
        text += (" The largest difference is between the two directions of rotation. The vehicle held a yaw correction, for example against a "
                 "motor that is not upright.")
    elif main:
        text += " The largest difference is from side to side or front to rear. Weight that is not centred, or steady wind, fits this."
    return R.Result("warning" if spread > 20 else "information", "Some motors worked harder than others in hover.",
                    text + " Outputs alone cannot show whether a motor is weak. An uneven load, wind, a bent arm, and a weak motor or propeller all fit.",
                    "medium" if exact else "low", evidence, limits,
                    inspection=["Check that the battery and payload sit at the centre of the frame.",
                                "Check that every motor stands upright and no arm is bent.",
                                "Check the propellers for damage, and spin each motor by hand to feel for rough bearings."], missing=missing)


@rule("MOT-003", "Thrust loss and yaw imbalance warnings", "motors", ("ERR", "MSG", "MOTB.FailFlags"), "", 0.0, LOSS_DOC, "motor_outputs",
      vehicles=LIFT, any_length=True)
def thrust_loss(f):
    """Reports what the autopilot detected. The motor number in its message is the one that worked hardest, not a proven failure."""
    flying = lambda t: any(a - 1 <= t <= b + 1 for a, b in f.window)
    hits = [("Thrust loss check triggered", e["t"], "ERR") for e in f.events if e.get("error", (0, 0))[0] == 25 and e["error"][1] and flying(e["t"])]
    said = [(s[:100], t, "MSG") for t, s in f.log.messages if re.search(r"potential (?:vtol )?thrust loss|yaw imbalance", s, re.I) and flying(t)]
    boost, uneven, seen = [], [], False
    if (x := f.log.get("MOTB", "FailFlags")):
        k = A.inside(x["t"], f.motors["active"] or f.window)
        t, flags = x["t"][k], ekf.bits(x["FailFlags"][k], 2)  # 2 is the normal value: balanced, no motor lost
        seen, boost = len(t) > 1, A.spans(t, flags & 1)
        if len(f.motors["list"]) >= 6:  # ArduPilot never sets this below six motors
            uneven = A.spans(t, (flags & 2) == 0)
    evidence = hits[:10] + said[:10]
    if boost:
        evidence.append((f"The autopilot treated a motor as lost for {_total(boost):.1f} s", boost[0][0], "MOTB.FailFlags"))
    if uneven:
        evidence.append((f"One motor was asked for at least 1.5 times the average thrust, {_total(uneven):.1f} s in total", uneven[0][0], "MOTB.FailFlags"))
    if evidence:
        lost = bool(hits or boost or any("loss" in s.lower() for s, *_ in said))
        return R.Result(
            "critical" if lost else "warning",
            "The autopilot warned that the vehicle may not get the thrust it asked for." if lost else "The autopilot warned that the motors were not in balance.",
            "ArduPilot says that wrong hardware choice or setup is the usual reason, and that weight and wind make these warnings more likely. "
            "If the vehicle flew without them before, check the motors, ESCs and propellers.", "high", evidence,
            [("Unbalanced from, times the average", 1.5, "", "ArduPilot source: check_for_failed_motor", MATRIX)] if uneven else [],
            R._merge(boost + uneven)[:200],
            ["Check every motor, ESC and propeller before the next flight.", "Check the takeoff weight and that all motors stand upright."])
    if not seen or f.firmware != "ArduCopter":
        return R.insufficient("No thrust warning was found, but this log cannot show that the autopilot was checking for one.",
                              "MOTB.FailFlags from ArduCopter")
    if int(f.param("FLIGHT_OPTIONS") or 0) & 3:
        return R.insufficient("No thrust warning was found, but the settings switch part of this check off.", "FLIGHT_OPTIONS without bits 0 and 1")
    return R.Result("normal", "The autopilot did not report a loss of thrust or a yaw imbalance.",
                    "No matching ERR, MSG or MOTB.FailFlags record. This does not prove that every motor was healthy.", "medium")


@rule("MOT-004", "ESC telemetry", "motors", ("ESC.Temp", "ESC.Err", "EDT2.Status"), "°C", 0.0, ESC_DOC, "esc_temp")
def esc_health(f):
    """Temperatures are reported, not judged: each ESC type has its own limit, and the log does not say which type it is."""
    escs, e = f.motors["escs"], f.log.get("EDT2", "Status", "I")
    if not escs and not e:
        return R.insufficient("This log has no telemetry from the ESCs, so their temperature and speed are unknown.", "ESC")
    evidence, sick, errors = [], [], False
    for i, x in escs.items():
        k = A.inside(x["t"], f.window)
        if "Temp" in x and (ok := k & np.isfinite(x["Temp"])).any():
            j = int(np.where(ok, x["Temp"], -np.inf).argmax())
            evidence.append((f"ESC {i + 1}: highest temperature {x['Temp'][j]:.0f} °C", x["t"][j], f"ESC[{i}].Temp"))
        if "Err" in x and (ok := k & np.isfinite(x["Err"])).any() and (share := np.median(x["Err"][ok])) > 10:
            errors = True
            evidence.append((f"ESC {i + 1}: {share:.0f} % of its speed reports had errors", None, f"ESC[{i}].Err"))
    if e:
        k = A.inside(e["t"], f.window)
        flags = ekf.bits(e["Status"])
        for i in range(32):
            for bit, text in ((16, "error, for example a stall"), (8, "warning, for example lost sync")):
                hit = k & (e["I"] == i) & (flags & 2 > 0) & (flags & bit > 0)  # bit 1: the status is fresh
                if hit.any():
                    sick.append((f"ESC {i + 1} reported: {text} ({int(hit.sum())} records)", e["t"][hit][0], f"EDT2[{i}].Status"))
    limits = [("Telemetry errors listed above", 10, "%", R.OURS, None)]
    if sick:
        return R.Result("warning", "An ESC itself reported a problem in flight.",
                        "The reports come from extended DShot telemetry. The meaning of a warning or an error depends on the ESC firmware.", "high", sick + evidence, limits,
                        inspection=["Check that ESC, its motor and the wires between them.", "Check the timing and protocol settings of the ESCs."])
    if not evidence:
        return R.insufficient("The ESCs sent no temperature and reported no problem during the flight.", "ESC.Temp while flying")
    return R.Result("information", "The ESCs reported their state. Compare the temperatures with the limit in the ESC's data sheet."
                    + (" Many speed reports were lost, so treat the speeds with care." if errors else ""),
                    "ArduPilot gives no temperature limit that fits every ESC, so the values are not judged.", "high", evidence, limits,
                    inspection=["Check the telemetry wire and its connector."] if errors else [])


@rule("MOT-005", "Motor speed against motor output", "motors", ("ESC.RPM", "RCOU"), "rpm", 5.0, ESC_DOC, "esc_rpm", vehicles=LIFT)
def speeds(f):
    """Assumes that all motors and propellers are the same type. Compares each motor with the others, never with a fixed value."""
    d = f.motors
    esc = {m["number"]: (m, d["esc_of"][m["number"]]) for m in d["list"] if m["number"] in d["esc_of"] and m["pct"] is not None}
    esc = {n: (m, i) for n, (m, i) in esc.items() if "RPM" in d["escs"][i]}
    if len(esc) < 3:
        return R.insufficient("The log has no speed reports from the ESCs that can be matched to the motors.", "ESC.RPM of at least three motors")
    data, stopped, evidence = {}, [], []
    for n, (m, i) in esc.items():
        x = d["escs"][i]
        k = A.inside(x["t"], d["active"])
        t, rpm = x["t"][k], x["RPM"][k]
        pct = A.nearest(m["t"], m["pct"], t, 0.25)
        ok = np.isfinite(pct) & np.isfinite(rpm)
        t, rpm, pct = t[ok], rpm[ok], pct[ok]
        hit = A.spans(t, (rpm <= 0) & (pct > 20), HOLD)
        if hit:
            stopped += hit
            evidence.append((f"{m['name']}: speed reported as zero for {_total(hit):.1f} s while its output was above 20 %", hit[0][0], f"ESC[{i}].RPM"))
        step = max(1, int((rpm > 0).sum()) // 5000)
        data[n] = pct[rpm > 0][::step], rpm[rpm > 0][::step]
    limits = [("Zero speed counts above an output of", 20, "%", R.OURS, None), ("Zero speed must last at least", HOLD, "s", R.OURS, None),
              ("Speed difference at the same output above", 15, "%", R.OURS, None)]
    check = ["Check that motor, its propeller, its ESC and the wires between them.",
             "Check the telemetry connection, because lost reports can look like a stopped motor."]
    if stopped:
        return R.Result("warning", "An ESC reported no motor speed while the autopilot was asking for power.",
                        "A stopped motor, lost synchronisation and lost telemetry all look like this. Compare with roll, pitch and yaw at the same time.",
                        "medium", evidence, limits, R._merge(stopped)[:200], check)
    data = {n: v for n, v in data.items() if len(v[0]) >= 20}
    if len(data) < 3:
        return R.insufficient("There are too few ESC speed reports during the flight.", "ESC.RPM while flying")
    odd = {}
    for n, (pct, rpm) in data.items():  # against what the other motors did at the same output
        px, ry = (np.concatenate([v[i] for k, v in data.items() if k != n]) for i in (0, 1))
        line = np.polyfit(px, ry, 1) if np.ptp(px) > 5 else [0.0, float(np.median(ry))]
        expected = float(np.median(np.polyval(line, np.clip(pct, px.min(), px.max()))))
        odd[n] = (float(np.median(rpm)) / expected - 1) * 100 if expected > 0 else 0.0
        evidence.append((f"Motor {n}: median {np.median(rpm):.0f} rpm, {odd[n]:+.0f} % against the others at the same output", None, f"ESC[{esc[n][1]}].RPM"))
    worst = max(odd, key=lambda n: abs(odd[n]))
    if abs(odd[worst]) > 15:
        return R.Result("warning", f"Motor {worst} turned {'slower' if odd[worst] < 0 else 'faster'} than the others at the same output.",
                        f"{odd[worst]:+.0f} % against the other motors. A different or damaged propeller, a worn motor, ESC settings, or the airflow "
                        "of a motor above it all fit.", "low", evidence, limits, inspection=check)
    return R.Result("normal", "All motors turned at a similar speed for the same output.", f"Largest difference {odd[worst]:+.0f} % (motor {worst}).",
                    "medium", evidence, limits)
