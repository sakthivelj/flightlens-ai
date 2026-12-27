"""Position estimator (EKF): channels, charts, metrics and rules.

Old firmware had other names for the same records: EKF1-4 (first estimator), NKF1-4 (EKF2), and NKF6-9 or XKF6-9 for
the second core. Everything is judged on the core that the autopilot was using at that moment (XKF4.PI).
"""
import re

import numpy as np

from . import analysis as A
from .parsers.log import ekf_family

R = None  # the rules module, see register()
CHECKS: list[tuple] = []
CODE = "https://github.com/ArduPilot/ardupilot/blob/master/"
FAILSAFE_DOC = "https://ardupilot.org/copter/docs/common-ekf-inav-failsafe.html"
LANE_DOC = "https://ardupilot.org/copter/docs/common-ek3-affinity-lane-switching.html"
MAG_DOC = "https://ardupilot.org/copter/docs/common-diagnosing-problems-using-logs.html"
OUTPUTS = CODE + "libraries/AP_NavEKF3/AP_NavEKF3_Outputs.cpp"
ARMING = CODE + "libraries/AP_Arming/AP_Arming.cpp"
COMPASS = CODE + "libraries/AP_Compass/AP_Compass.h"
# Column of XKF4 -> channel, name. The logged number is innovation / allowed innovation: getVariances() takes the
# square root of the test ratio, so a value above 1 means that the EKF refused the measurement.
RATIOS = {"SV": ("ekf_vel", "Velocity"), "SP": ("ekf_pos", "Position"), "SH": ("ekf_hgt", "Height"),
          "SM": ("ekf_mag", "Compass"), "SVT": ("ekf_tas", "Airspeed")}
INNOVATIONS = {"IVN": ("velocity north", "m/s"), "IVE": ("velocity east", "m/s"), "IVD": ("velocity down", "m/s"),
               "IPN": ("position north", "m"), "IPE": ("position east", "m"), "IPD": ("position down", "m"),
               "IMX": ("compass X", "mGauss"), "IMY": ("compass Y", "mGauss"), "IMZ": ("compass Z", "mGauss"),
               "IYAW": ("yaw", "°"), "IVT": ("airspeed", "m/s")}
FAULTS = ("attitude is not a number", "velocity is not a number", "bad compass X fusion", "bad compass Y fusion",
          "bad compass Z fusion", "bad airspeed fusion", "bad sideslip fusion", "not initialised")
TIMEOUTS = ("position", "velocity", "height", "compass")  # bits 4 and 5 are also set when no such sensor is fitted
MAX_CORES = 3
HOLD = 1.0  # seconds; ArduPilot's own EKF check also waits one second
TOP = 327.67  # the largest ratio that fits in ArduPilot's record


def rule(*args, **kw):
    """Like rules.rule, but registered later: rules.py imports analysis.py, which imports this module."""
    return lambda fn: CHECKS.append((args, kw, fn)) or fn


def register() -> None:
    """Hand the rules of this module and of motors.py to the rule engine. Safe to call again."""
    global R
    from . import motors, rules
    R = motors.R = rules
    for checks in (CHECKS, motors.CHECKS):
        for args, kw, fn in checks:
            rules.rule(*args, **kw)(fn)
        checks.clear()


def chart(f, id, title, group, unit, names, lines=()) -> list[dict]:
    """The chart, in a list, or nothing when none of its channels exist."""
    names = [n for n in names if n in f.channels]
    return [{"id": id, "title": title, "group": group, "unit": unit, "channels": names, "kind": "time",
             "lines": [{"value": v, "label": s, "status": st} for v, s, st in lines if v]}] if names else []


# --- reading the records ----------------------------------------------------------------------


def bits(v, unknown=0):
    """A bitmask column as integers. A damaged value counts as `unknown`."""
    v = np.asarray(v, float)
    return np.where((v >= 0) & (v < 65536), v, unknown).astype(int)


def _family(f) -> tuple[str | None, str]:
    """Prefix of the estimator records the vehicle flew on, or None and the reason."""
    kind = f.param("AHRS_EKF_TYPE")
    if kind in (0, 10, 11) or (kind is None and f.param("AHRS_EKF_USE") == 0):
        return None, "The settings say that this vehicle did not fly on its EKF."
    want = {1: "EKF", 2: "NKF", 3: "XKF"}.get(kind)
    found = [p for p in ((want,) if want else ("XKF", "NKF", "EKF")) if f.log.get(p + "4") or f.log.get(p + "1")]
    return (found[0], "") if found else (None, "This log has no EKF records.")


def _rows(f, number: int):
    """Record `number` of the estimator for all cores, with the core in "C" and the core in use in "P"."""
    p = f.ekf_family
    main = f.log.get(f"{p}{number}") if p else None
    if main is None:
        return None
    if "C" in main:
        tb = dict(main)
    else:
        n = len(main["t"])
        second = f.log.get(f"{p}{number + 5}") if p != "EKF" else None
        if second and "C" not in second:
            tb = {c: np.concatenate([main[c], second[c]]) for c in main if c in second}
            tb["C"] = np.repeat([0, 1], [n, len(second["t"])])
            order = np.argsort(tb["t"], kind="stable")
            tb = {c: v[order] for c, v in tb.items()}
        else:
            tb = {**main, "C": np.zeros(n)}
    x = f.log.get(p + "4", "PI")
    if x is None:
        tb["P"] = np.full(len(tb["t"]), tb["C"].min())  # only one core existed, or nothing says which was used
    else:
        tb["P"] = x["PI"][np.maximum(np.searchsorted(x["t"], tb["t"], "right") - 1, 0)]
    return tb


def _version(f) -> tuple[int, int]:
    m = re.match(r"[vV](\d+)\.(\d+)", f.version or "")
    return (int(m[1]), int(m[2])) if m else (0, 0)


def _smoothed(f, c) -> bool:
    """PX4 1.16 and newer log a smoothed ratio that stops at 2, so it does not show each refusal."""
    return f.log.origin.get(f"{f.ekf_family}4.{c}", "").endswith("smoothed)")


def _why_absent(f, c) -> str:
    """What is known about a ratio that is zero or missing in the whole log."""
    if f.log.autopilot != "PX4":
        return "zero or missing, so not used or not recorded"
    if c == "SH" and _version(f) == (1, 11):
        return "PX4 1.11 logs a wrong value here"
    if c == "SM" and _flying(f, "MagF").any():
        return "used only to estimate the magnetic field, not directly for the heading"
    return "not used, always refused, or not recorded"


def _flying(f, col):
    """True where a flag of the core in use is set in flight. Without records it is empty."""
    x = _in_use(f.ekf_status)
    return x[col][A.inside(x["t"], f.window)] > 0 if x and col in x else np.zeros(0, bool)


def _number(v) -> str:
    return "above 327, too large for the record" if v == TOP else f"{v:.2f}"


def _in_use(tb):
    return {c: v[tb["C"] == tb["P"]] for c, v in tb.items()} if tb else None


def _ratios(f, ranges=None):
    """(t, {column: ratio}) of the core in use. A sensor that is zero in the whole log was never used by the EKF."""
    x = _in_use(f.ekf_status)
    if not x or not len(x["t"]):
        return np.array([]), {}
    # ArduPilot writes 100 times the ratio as 16 bits. Above 327 most values turn negative, some come back as a small number.
    x |= {c: np.where(x[c] < 0, TOP, np.asarray(x[c], float)) for c in (*RATIOS, "SMX", "SMY", "SMZ") if c in x}
    if "SM" not in x and "SMX" in x:
        x["SM"] = np.max([x[c] for c in ("SMX", "SMY", "SMZ") if c in x], axis=0)
    keep = A.inside(x["t"], ranges) if ranges else np.ones(len(x["t"]), bool)
    out = {}
    for c in RATIOS:
        if c in x and np.any(x[c] > 0):
            out[c] = x[c][keep]
    return x["t"][keep], out


def _compasses(f) -> dict[int, dict]:
    """Compass records by number, for the compasses that the settings allow the vehicle to use."""
    m = f.log.get("MAG", "MagX", "MagY", "MagZ")
    if m is None or f.param("COMPASS_ENABLE") == 0:
        return {}
    ids = [int(i) for i in np.unique(m["I"])[:MAX_CORES] if 0 <= i < MAX_CORES] if "I" in m else [0]
    used = [i for i in ids if f.param("COMPASS_USE" + ("" if i == 0 else str(i + 1))) != 0]
    return {i: tb for i in used if (tb := f.log.get("MAG", inst=i))}


def _field_unit(f) -> str:
    """Before version 3.3, which added Health, ArduPilot logged the field in units that differ between compasses."""
    return "mGauss" if f.log.autopilot != "ArduPilot" or f.log.get("MAG", "Health") else ""


def _length(m):
    return np.sqrt(sum(np.asarray(m["Mag" + a], float) ** 2 for a in "XYZ"))


def _apart(f):
    """Distance between the first two GPS receivers while both have a 3D fix."""
    g = f.log.get("GPS", "Status", "Lat", "Lng", "I")
    if g is None:
        return None
    ok = (g["Status"] >= 3) & (np.abs(g["Lat"]) + np.abs(g["Lng"]) > 1e-6)
    ids = np.unique(g["I"][ok])[:2]
    if len(ids) < 2:
        return None
    a, b = ({c: g[c][ok & (g["I"] == i)] for c in ("t", "Lat", "Lng")} for i in ids)
    lat, lon = (A.nearest(b["t"], b[c], a["t"], 0.15) for c in ("Lat", "Lng"))
    return a["t"], A.distance_m(a["Lat"], a["Lng"], lat, lon), [int(i) for i in ids]


# --- channels, charts, metrics ----------------------------------------------------------------


def channels(f) -> None:
    register()
    f.ekf_family, f.ekf_note = _family(f)
    p = f.ekf_family
    f.ekf_status = _rows(f, 4)
    t, ratios = _ratios(f)
    for c, v in ratios.items():
        name, label = RATIOS[c]
        f.add(name, f"{label} test ratio", "", f"{p}4.{c}, core in use", t, v)
    x = _in_use(_rows(f, 3))
    if x:
        for c, (label, unit) in INNOVATIONS.items():
            if c in x and np.any(x[c]):
                f.add(f"ekf_{c.lower()}", f"Innovation, {label}", unit, f"{p}3.{c}, core in use", x["t"], x[c])
    if (raw := _rows(f, 3)) and "ErSc" in raw:
        for core in range(MAX_CORES):
            k = raw["C"] == core
            f.add(f"ekf_score_{core + 1}", f"Error score, core {core + 1}", "", f"{p}3[{core}].ErSc", raw["t"][k], raw["ErSc"][k])
    x = _in_use(f.ekf_status)
    if x:
        if "errRP" in x and np.any(x["errRP"]) and p != "EKF":
            # From 4.1, which added the core column, EKF3 logs a one sigma angle in radians. Before that, and in EKF2,
            # it is a filtered figure without a clear unit.
            deg = p == "XKF" and f.log.autopilot == "ArduPilot" and "C" in f.log.tables["XKF4"]
            f.add("ekf_tilt", "Roll and pitch uncertainty" if deg else "Tilt error figure", "°" if deg else "", f"{p}4.errRP, core in use",
                  x["t"], np.degrees(np.asarray(x["errRP"], float)) if deg else x["errRP"])
        if "PI" in x:
            f.add("ekf_core", "Core in use, counted from 1", "", f"{p}4.PI", x["t"], np.asarray(x["PI"], float) + 1)
    x, baro = _in_use(_rows(f, 1)), f.log.get("BARO", "Alt", inst=0)
    if x and "PD" in x and baro and len(x["t"]):
        d = -np.asarray(x["PD"], float) - A.nearest(baro["t"], baro["Alt"], x["t"])
        start = f.window[0][0] if f.window else x["t"][0]
        near = d[(x["t"] >= start) & (x["t"] <= start + 2) & np.isfinite(d)]
        if len(near):  # the two start from different zero heights
            f.add("ekf_baro", "EKF height minus barometer height", "m", f"-{p}1.PD - BARO.Alt, zero at takeoff", x["t"], d - np.median(near))
    for i, m in _compasses(f).items():
        f.add(f"mag_field_{i + 1}", f"Magnetic field, compass {i + 1}", _field_unit(f), f"length of MAG[{i}].MagX, MagY, MagZ", m["t"], _length(m))
    if (gps := _apart(f)):
        f.add("gps_apart", "Distance between two GPS receivers", "m", "GPS[{}] and GPS[{}] position".format(*gps[2]), gps[0], gps[1])


def charts(f) -> list[dict]:
    limits = [(1.0, "Too large above" if any(_smoothed(f, c) for c in RATIOS) else "Measurement refused above", "warning")]
    if f.firmware == "ArduCopter" or f.vehicle == "VTOL":
        limits.append((f.param("FS_EKF_THRESH"), "Your EKF failsafe level", "information"))
    field = [(185, "Lowest value allowed for arming", "warning"), (875, "Highest value allowed for arming", "warning")]
    e = "ekf_"
    return [
        *chart(f, "ekf_ratios", "EKF test ratios", "ekf", "", [n for n, _ in RATIOS.values()], limits),
        *chart(f, "ekf_velocity", "EKF velocity innovations", "ekf", "m/s", [e + "ivn", e + "ive", e + "ivd", e + "ivt"]),
        *chart(f, "ekf_position", "EKF position innovations", "ekf", "m", [e + "ipn", e + "ipe", e + "ipd"]),
        *chart(f, "ekf_compass", "EKF compass innovations", "ekf", "mGauss", [e + "imx", e + "imy", e + "imz"]),
        *chart(f, "ekf_yaw", "EKF yaw innovation", "ekf", "°", [e + "iyaw"]),
        *chart(f, "ekf_tilt", f.channels.get(e + "tilt", {}).get("label", ""), "ekf", f.channels.get(e + "tilt", {}).get("unit", ""), [e + "tilt"]),
        *chart(f, "ekf_core", "EKF core in use", "ekf", "", [e + "core"]),
        *chart(f, "ekf_scores", "EKF error score of each core", "ekf", "", [f"{e}score_{i + 1}" for i in range(MAX_CORES)]),
        *chart(f, "ekf_baro", "EKF height against barometer", "ekf", "m", [e + "baro"]),
        *chart(f, "mag_field", "Magnetic field strength", "ekf", _field_unit(f), [f"mag_field_{i + 1}" for i in range(MAX_CORES)],
               field if f.log.autopilot == "ArduPilot" and _field_unit(f) else ()),
        *chart(f, "gps_apart", "Distance between GPS receivers", "gps", "m", ["gps_apart"])]


def metrics(f) -> list[dict]:
    M, p = f.metric, f.ekf_family
    where = f.window or None
    if p is None:
        out = [M("ekf", "Position estimator", None, note=f.ekf_note)]
    else:
        cores = np.unique(f.ekf_status["C"]) if f.ekf_status else []
        name = {"XKF": "EKF3", "NKF": "EKF2", "EKF": "EKF1"}[p] if f.log.autopilot == "ArduPilot" else "EKF"
        if f.log.lossy and ekf_family(f.params) is None:  # a telemetry log has the same record for every EKF
            name = "EKF"
        out = [M("ekf", "Position estimator", name, source=f"{p}1 to {p}4"),
               M("ekf_cores", "Cores running", None if f.log.lossy else len(cores) or None, "", f"{p}4.C",
                 "A telemetry log does not say this." if f.log.lossy
                 else "Each core is a separate estimate, so one can replace another.", 0)]
        for c, (channel, label) in RATIOS.items():
            m = f._peak(f"{channel}_max", f"Highest {label.lower()} test ratio", channel, np.argmax, 2)
            if channel not in f.channels:
                m["note"] = f"No value: {_why_absent(f, c)}."
            else:
                t, v = f.value(channel, where)
                if len(v) > 1:
                    m["note"] += f" Median {np.median(v):.2f}. Above 1.0 for {_total(A.spans(t, v > 1)):.1f} s. "
                    m["note"] += ("PX4 1.16 and newer smooth this value and stop at 2.0, so short refusals can be hidden." if _smoothed(f, c)
                                  else "Above 1.0 the EKF refuses the measurement.")
                    if v.max() == TOP:
                        m["note"] += " The real peak was higher, too large for the record."
            out.append(m)
        switches, resets = _switches(f), _resets(f)
        out += [M("ekf_switches", "Core changes in flight", None if switches is None else len(switches), "", f"{p}4.PI",
                  "The log does not say which core was in use." if switches is None else "", 0),
                M("ekf_resets", "Position resets in flight", None if resets is None else len(resets), "", f"{p}4.OFN, {p}4.OFE",
                  "The log has no reset records." if resets is None else "", 0)]
        if "ekf_tilt" in f.channels and f.channels["ekf_tilt"]["unit"]:
            out.append(f._peak("ekf_tilt_max", "Highest roll and pitch uncertainty", "ekf_tilt", np.argmax, note="One sigma, as estimated by the EKF."))
        out.append(f._peak("ekf_baro_max", "Largest height difference to the barometer", "ekf_baro", lambda v: np.abs(v).argmax(),
                           note="Air pressure changes and airflow over the barometer also cause a difference."))
    if (d := _disagreement(f)):
        _, length, angle, (a, b) = d
        out.append(M("mag_apart", "Difference between two compasses, median", np.nanmedian(length), _field_unit(f), "MAG",
                     f"Horizontal, compass {a + 1} against {b + 1}. Angle {np.nanmedian(angle):.0f}°."
                     + ("" if b in _compasses(f) else f" Your settings do not use compass {b + 1}."), 0))
    for i in _compasses(f):
        if (x := _interference(f, i)):
            out.append(M(f"mag_throttle_{i + 1}", f"Field change with throttle, compass {i + 1}", x[0], "%", f"MAG[{i}], throttle",
                         f"Between low and high throttle, from a straight line fit with R² {x[1]:.2f}. "
                         + ("" if x[1] >= 0.3 else "The field did not follow the throttle clearly. ") + "ArduPilot accepts below 30 %.", 0))
    if "gps_apart" in f.channels:
        t, v = f.value("gps_apart", where)
        if len(v):
            out.append(M("gps_apart", "Distance between two GPS receivers, median", np.median(v), "m", "GPS",
                         f"Highest {v.max():.1f} m. This includes the distance between the antennas. It does not show which receiver is right."))
    return out


def _total(ranges) -> float:
    return sum(b - a for a, b in ranges)


# --- what happened in flight ------------------------------------------------------------------


def _switches(f) -> list[tuple[float, int, int]] | None:
    """(t, old, new) for each change of the core in use while flying. None when no record says which was used."""
    x = f.log.get(f"{f.ekf_family}4", "PI") if f.ekf_family else None
    if x is None:
        return None
    ok = A.inside(x["t"], f.window) & (x["PI"] >= 0) & (x["PI"] < 16)
    if not ok.any():
        return None
    t, core = x["t"][ok], x["PI"][ok].astype(int)
    k = np.flatnonzero(np.diff(core))
    near = [i for i in k[:1000].tolist() if any(a <= t[i] and t[i + 1] <= b for a, b in f.window)]  # not between two flights
    return [(float(t[i + 1]), int(core[i]), int(core[i + 1])) for i in near]


def _resets(f) -> list[tuple[float, float, int]] | None:
    """(t, size in metres, core) for each new position reset of the core in use while flying."""
    x = f.ekf_status
    if not x or "OFN" not in x or "OFE" not in x or not (A.inside(x["t"], f.window) & np.isfinite(x["OFN"] + x["OFE"])).any():
        return None
    out = []
    for core in np.unique(x["C"])[:MAX_CORES]:
        k = (x["C"] == core) & np.isfinite(x["OFN"].astype(float)) & np.isfinite(x["OFE"].astype(float))
        t, n, e, used = x["t"][k], x["OFN"][k].astype(float), x["OFE"][k].astype(float), x["P"][k] == core
        hit = np.flatnonzero((np.diff(n) != 0) | (np.diff(e) != 0)) + 1
        hit = hit[A.inside(t[hit], f.window) & used[hit]]
        out += [(float(t[i]), float(np.hypot(n[i], e[i])), int(core)) for i in hit[:1000]]
    return sorted(out)


def _disagreement(f):
    """Horizontal difference in length and angle between the first compass in use and the next one that is logged."""
    m = f.log.get("MAG", "MagX", "MagY", "I")
    if m is None:
        return None
    first = next(iter(_compasses(f)), None)
    others = [i for i in range(MAX_CORES) if i != first and np.any(m["I"] == i)]
    if first is None or not others:
        return None
    used = [i for i in _compasses(f) if i != first]
    return _pair(f, first, (used or others)[0])


def _pair(f, a, b):
    x, y = f.log.get("MAG", inst=a), f.log.get("MAG", inst=b)
    k = A.inside(x["t"], f.window)
    t, ax, ay = x["t"][k], x["MagX"][k].astype(float), x["MagY"][k].astype(float)
    bx, by = (A.nearest(y["t"], y[c], t, 0.15) for c in ("MagX", "MagY"))
    if not np.isfinite(bx + by).any():
        return None
    angle = np.degrees(np.abs(np.angle(np.exp(1j * (np.arctan2(ay, ax) - np.arctan2(by, bx))))))
    return t, np.hypot(ax - bx, ay - by), np.where(np.isfinite(bx), angle, np.nan), (a, b)


def _interference(f, i) -> tuple[float, float] | None:
    """(change of field length in % between low and high throttle, R²), or None without enough change in throttle."""
    t, v = f.value(f"mag_field_{i + 1}", f.armed or None)
    if "throttle" not in f.channels or len(v) < 50:
        return None
    th = A.nearest(*f.value("throttle"), t)
    ok = np.isfinite(th)
    if ok.sum() < 50:
        return None
    th, v = th[ok], v[ok]
    lo, hi = np.percentile(th, [5, 95])
    if hi - lo < 15 or np.ptp(v) == 0:
        return None
    slope, _ = np.polyfit(th, v, 1)
    return abs(float(slope)) * (hi - lo) / float(np.median(v)) * 100, float(np.corrcoef(th, v)[0, 1] ** 2)


# --- rules ------------------------------------------------------------------------------------


@rule("EKF-001", "EKF test ratios", "ekf", ("XKF4.SV", "XKF4.SP", "XKF4.SH", "XKF4.SM"), "", HOLD, FAILSAFE_DOC, "ekf_ratios",
      covers=("ekf_vel", "ekf_pos", "ekf_hgt", "ekf_mag"), version="1.1", firmware=("ArduPilot", "PX4"))
def test_ratios(f):
    """Judges the core in use. Above 1, sensors and motion estimate disagree; it does not show which of them is wrong."""
    if f.ekf_family is None:
        return R.insufficient(f.ekf_note, "XKF4, NKF4 or EKF4")
    t, ratios = _ratios(f, f.window)
    ratios = {c: v for c, v in ratios.items() if np.isfinite(v).any()}
    if len(t) < 2 or not ratios:
        return R.insufficient("There are no EKF test ratios during the flight.", "XKF4 while flying")
    px4, p = f.log.autopilot == "PX4", f.ekf_family
    smoothed = [RATIOS[c][1].lower() for c in ratios if _smoothed(f, c)]
    note = (f" PX4 1.16 and newer smooth these values and stop at 2.0, so short refusals can be hidden: {', '.join(smoothed)}."
            if smoothed else "")
    limits = [("Too large above" if smoothed else "Measurement refused above", 1.0, "",
               "PX4: Using the ECL EKF, test ratios" if px4 else "ArduPilot source: getVariances",
               "https://docs.px4.io/main/en/advanced_config/tuning_the_ecl_ekf" if px4 else OUTPUTS),
              ("Must last at least, out of every 2 s", HOLD, "s", R.OURS + "; ArduPilot's EKF failsafe also waits 1 s", None if px4 else FAILSAFE_DOC)]
    evidence, held, names, brief = [], [], [], []
    for c, v in ratios.items():
        label, k = RATIOS[c][1], int(np.nanargmax(v))
        bad = R._held(t, v > 1, HOLD, 2 * HOLD)
        if bad:
            names.append(label.lower())
            held += bad
            evidence.append((f"{label}: mostly above 1.0 for {_total(bad):.1f} s in total, highest {_number(v[k])}", t[k], f"{p}4.{c}"))
        elif v[k] > 1:
            brief.append((f"{label}: short peak of {_number(v[k])}", t[k], f"{p}4.{c}"))
    unused = {RATIOS[c][1].lower(): _why_absent(f, c) for c in ("SV", "SP", "SH", "SM") if c not in ratios}
    missing = [f"{n} test ratio ({why})" for n, why in unused.items()]
    check = {"velocity": "Check GPS quality and vibration at the times shown.", "position": "Check GPS quality and vibration at the times shown.",
             "height": "Check the barometer for airflow and sunlight, and check vibration.",
             "compass": "Calibrate the compass away from metal, and move it away from power wires.",
             "airspeed": "Check the airspeed tube for blockage and calibrate the sensor."}
    level = f.param("FS_EKF_THRESH") or 0
    if f.firmware == "ArduCopter" and level > 0:
        at = lambda c, x: ratios[c] >= x if c in ratios else np.zeros(len(t), bool)
        # ekf_check.cpp: compass and velocity up to 3.5, any two of three from 3.6. From 4.0 also velocity alone at twice the
        # level, unless a healthy optical flow sensor is fitted. For an unknown version take what all of them have in common.
        version = _version(f)
        pair = at("SM", level) & at("SV", level)
        if version >= (3, 6):
            pair |= at("SP", level) & (at("SM", level) | at("SV", level))
        alone = at("SV", 2 * level) if version >= (4, 0) and not (f.param("FLOW_TYPE", "FLOW_ENABLE") or 0) else pair
        both = A.spans(t, pair | alone, HOLD)
        if both:
            during = A.inside(t, both)
            over = [c for c in ("SV", "SP", "SM") if (at(c, level) & during).any()]
            told = {e[2] for e in evidence + brief}
            evidence += [(f"{RATIOS[c][1]}: highest {_number(np.nanmax(ratios[c][during]))}, above your failsafe level",
                          t[during][np.nanargmax(ratios[c][during])], f"{p}4.{c}") for c in over if f"{p}4.{c}" not in told]
            what = (f"At least two of position, velocity and compass were above your failsafe level of {level:g}" if (pair & during).any()
                    else f"The velocity ratio alone was at least twice your failsafe level of {level:g}")
            if (pair & during).any() and (alone & ~pair & during).any():
                what += ", or velocity alone was at least twice that level,"
            return R.Result(
                "critical", "The position estimate was not trustworthy for part of the flight. The vehicle could have drifted or flown away.",
                f"{what} for {_total(both):.1f} s. "
                + (f"In Copter {version[0]}.{version[1]} this triggers the EKF failsafe. The autopilot may filter the values first, "
                   "so its own timing can differ." if version > (0, 0)
                   else "The firmware version is unknown, so it is not known how its EKF failsafe reacts."),
                "high", evidence + brief,
                limits + [("EKF failsafe level", level, "", f"FS_EKF_THRESH, {R.YOURS}", FAILSAFE_DOC)], R._merge(held + both)[:200],
                list(dict.fromkeys(check[n] for n in names)) or [check["position"], check["compass"]], missing)
    dead = _flying(f, "Dead")
    drift = A.spans(t, dead, HOLD) if len(dead) else []
    drifting = [(f"PX4 estimated its position without any accepted aid for {_total(drift):.1f} s", a, f"{p}4.Dead") for a, _ in drift[:1]]
    if held:
        return R.Result(
            "warning", f"The autopilot did not trust these measurements for part of the flight: {', '.join(names)}. Its position or heading may have been wrong.",
            "Test ratio above 1.0 on the core in use: " + ", ".join(names) + ". The difference between measured and predicted value was larger than the "
            "gate allows. The sensor, the prediction (for example from vibration) or a wrong heading can each be the reason." + note,
            "high", evidence + brief + drifting, limits, R._merge(held)[:200], list(dict.fromkeys(check[n] for n in names)), missing)
    # PX4 leaves out a ratio while it does not use the measurement, also when it keeps refusing it.
    lost = [n for n in ("velocity", "position") if n in unused]
    lost = lost if len(lost) == 2 else []
    if f.log.autopilot == "PX4" and "compass" in unused and f.param("SYS_HAS_MAG") != 0 and f.param("EKF2_MAG_TYPE") != 5 \
            and not _flying(f, "MagF").any():
        lost.append("compass")
    if lost:
        res = R.insufficient(f"Nothing in this log shows whether the estimator could use: {', '.join(lost)}.", *missing)
        res.evidence = drifting + brief
        return res
    if drift:
        return R.Result("information", "For part of the flight the estimator had no measurement of position or speed that it accepted.",
                        "It then relies on the motion sensors alone, and the position can drift." + note, "high", drifting + brief, limits,
                        drift[:200], missing=missing)
    if brief:
        return R.Result("information", "The sensors disagreed for a moment, but not for long. The estimator is built to ride through this.",
                        f"Test ratios that peaked above 1.0: {len(brief)}. None stayed there for {HOLD:g} s out of 2 s.{note}", "high",
                        brief, limits, missing=missing)
    top = max(ratios, key=lambda c: np.nanmax(ratios[c]))
    k = int(np.nanargmax(ratios[top]))
    note = "".join(f" No {n} ratio: {why}." for n, why in unused.items()) + note
    return R.Result("normal", "The position estimator agreed with the sensors it used.",
                    f"Highest test ratio {ratios[top][k]:.2f} ({RATIOS[top][1].lower()}), limit 1.0.{note}", "high",
                    [(f"Highest: {RATIOS[top][1].lower()} {ratios[top][k]:.2f}", t[k], f"{p}4.{top}")], limits, missing=missing)


@rule("EKF-002", "EKF core changes", "ekf", ("XKF4.PI",), "", 0.0, LANE_DOC, "ekf_core", covers=("ekf_core",))
def lane_switches(f):
    """A change shows that the autopilot found another core healthier. It does not show which sensor caused it."""
    if f.ekf_family is None:
        return R.insufficient(f.ekf_note, "XKF4.PI")
    p, changes = f.ekf_family, _switches(f)
    texts = [(s[:100], t, "MSG") for t, s in f.log.messages if re.search(r"lane switch", s, re.I) and A.inside(np.array([t]), f.window)[0]]
    if changes is None and not texts:
        return R.insufficient("The log does not say which EKF core was in use.", "XKF4.PI while flying")
    if changes or texts:
        evidence = [(f"Core {a + 1} to core {b + 1}", t, f"{p}4.PI") for t, a, b in (changes or [])[:10]] + texts[:10]
        return R.Result("warning", "The autopilot changed to a backup position estimate in flight. This is a safety feature, but something made the first one look worse.",
                        f"Changes of the primary core while flying: {len(changes or texts)}. The altitude or position can step slightly at each change.",
                        "high", evidence, intervals=[(max(0.0, e[1] - 2), e[1]) for e in evidence[:10]],
                        inspection=["Compare the test ratios and error scores just before the change.",
                                    "Check vibration, and compare the sensors that belong to each core."])
    cores = len(np.unique(f.ekf_status["C"])) if f.ekf_status else 1
    if cores < 2:
        return R.Result("information", "Only one position estimate was running, so there was no backup to change to.",
                        f"One core in {p}4.", "high")
    return R.Result("normal", "The autopilot used the same position estimate for the whole flight.", f"{cores} cores, no change of {p}4.PI.", "high")


@rule("EKF-003", "EKF position resets", "ekf", ("XKF4.OFN", "XKF4.OFE"), "m", 0.0, FAILSAFE_DOC, "ekf_position", covers=("ekf_pos",))
def resets(f):
    """The size is the one the EKF logged. Height and yaw resets are listed when the log has them as events."""
    if f.ekf_family is None:
        return R.insufficient(f.ekf_note, "XKF4.OFN")
    p, found = f.ekf_family, _resets(f)
    if found is None:
        return R.insufficient("The log has no record of position resets during the flight.", "XKF4.OFN and OFE while flying")
    other = [(e["title"], e["t"], e["source"]) for e in f.events
             if e["source"] == "EV" and e["title"] in ("EKF altitude reset", "EKF yaw reset") and A.inside(np.array([e["t"]]), f.window)[0]]
    limits = [("Counted as large above", 5, "m", R.OURS, None)]
    evidence = [(f"Position moved by {size:.1f} m, core {core + 1}", t, f"{p}4.OFN, {p}4.OFE") for t, size, core in found[:10]]
    if found and max(size for _, size, _ in found) > 5:
        return R.Result("warning", "The position estimate jumped in flight. The vehicle may have moved suddenly to follow it.",
                        f"Position resets: {len(found)}, largest {max(s for _, s, _ in found):.1f} m. The EKF resets to the GPS when it has refused the GPS "
                        "for several seconds, or when it starts using it again.", "high", evidence + other[:5], limits,
                        [(t, t) for t, *_ in found[:20]], ["Check GPS quality before each reset.", "Check the compass and vibration in the ten seconds before each reset."])
    if found or other:
        return R.Result("information", "The estimator corrected its position, height or heading in flight. A heading correction soon after takeoff is routine.",
                        f"Position resets: {len(found)}, none above 5 m. Height or yaw resets: {len(other)}.", "high", evidence + other[:10], limits)
    return R.Result("normal", "The position estimate did not jump in flight.", f"{p}4.OFN and OFE did not change.", "high", thresholds=limits)


@rule("EKF-004", "EKF faults and sensor timeouts", "ekf", ("XKF4.FS", "XKF4.TS"), "", HOLD, OUTPUTS, "ekf_ratios", covers=("ekf_vel", "ekf_pos"))
def faults(f):
    """Airspeed and drag timeouts are left out, because they are also set on vehicles without such a sensor."""
    if f.ekf_family is None:
        return R.insufficient(f.ekf_note, "XKF4.FS")
    p, x = f.ekf_family, _in_use(f.ekf_status)
    k = A.inside(x["t"], f.window) if x and "FS" in x and "TS" in x else np.array([], bool)
    k = k & np.isfinite(x["FS"] + x["TS"]) if len(k) else k
    if k.sum() < 2:
        return R.insufficient("There are no EKF fault records during the flight.", "XKF4.FS and TS while flying")
    t, fs, ts = x["t"][k], bits(x["FS"][k]), bits(x["TS"][k])
    evidence, bad, unused, serious = [], [], [], False
    for bit, text in enumerate(FAULTS):
        hit = A.spans(t, fs >> bit & 1)
        if hit:
            serious |= bit < 2
            bad += hit
            evidence.append((f"Fault: {text}, {_total(hit):.1f} s in total", hit[0][0], f"{p}4.FS"))
    for bit, text in enumerate(TIMEOUTS):
        flag = (ts >> bit & 1).astype(bool)
        if len(flag) and flag.all():
            unused.append(text)
        elif (hit := A.spans(t, flag, HOLD)):
            bad += hit
            evidence.append((f"No {text} measurement was accepted for a while, {_total(hit):.1f} s in total", hit[0][0], f"{p}4.TS"))
    missing = [f"accepted {n} measurements (timed out for the whole flight, so not used or always refused)" for n in unused]
    if bad:
        return R.Result("critical" if serious else "warning", "The position estimator reported a fault, or went without a sensor it had been using.",
                        "Listed below, on the core in use.", "high", evidence,
                        [("Timeout must last at least", HOLD, "s", R.OURS, None)], R._merge(bad)[:200],
                        ["Look at the test ratios at the times shown.", "Check the sensor that is named, its cable and its mounting."], missing)
    if unused:
        return R.Result("information", f"The estimator reported no fault, but it flew without using: {', '.join(unused)}.",
                        "The timeout bit was set for the whole flight. This is expected indoors or if the sensor is switched off.", "medium", missing=missing)
    return R.Result("normal", "The position estimator reported no fault and lost no sensor.", f"{p}4.FS and TS stayed clear on the core in use.", "high")


@rule("EKF-005", "Compass consistency", "ekf", ("MAG", "COMPASS_USE"), "mGauss", 2.0, MAG_DOC, "mag_field", covers=("mag_field_1", "mag_field_2", "mag_field_3"))
def compass(f):
    """Looks only at compasses that the settings allow. The arming limits are applied to the flight; they are not flight limits."""
    if not f.log.get("MAG", "MagX", "MagY", "MagZ"):
        return R.insufficient("This log has no compass records.", "MAG")
    used = _compasses(f)
    if not used:
        return R.insufficient("The settings say that no recorded compass was in use.", "a compass that is in use")
    if not _field_unit(f):
        return R.insufficient("This old firmware logged the compass in units that differ between boards, so no limit applies.", "MAG in milligauss")
    evidence, bad, advice, worst, lengths = [], [], [], "normal", []
    for i in used:
        t, v = f.value(f"mag_field_{i + 1}", f.window)
        if len(v) < 2:
            continue
        lengths.append((i, float(np.median(v))))
        hit = R._held(t, (v < 185) | (v > 875))
        if hit:
            worst = "warning"
            bad += hit
            evidence.append((f"Compass {i + 1}: field between {v.min():.0f} and {v.max():.0f} mGauss, outside the limits for {_total(hit):.0f} s", hit[0][0], f"MAG[{i}]"))
        x = _interference(f, i)
        if x and x[1] >= 0.3 and x[0] >= 30:
            worst = "warning" if x[0] > 60 or worst == "warning" else "information"
            evidence.append((f"Compass {i + 1}: field changes by {x[0]:.0f} % between low and high throttle, R² {x[1]:.2f}", None, f"MAG[{i}], throttle"))
            advice.append("Move the compass away from power wires, or use one on a mast.")
    if not lengths:
        return R.insufficient("There are no compass records during the flight.", "MAG while flying")
    first = next(iter(used))
    for other in list(used)[1:]:
        pair = _pair(f, first, other)
        if pair is None:
            continue
        t, length, angle, _ = pair
        hit = R._held(t, (length > 200) | (angle > 60))
        if hit:
            worst = "warning"
            bad += hit
            evidence.append((f"Compass {first + 1} and {other + 1} disagree for {_total(hit):.0f} s, up to {np.nanmax(length):.0f} mGauss and {np.nanmax(angle):.0f}°",
                             hit[0][0], f"MAG[{first}], MAG[{other}]"))
            advice.append("Calibrate all compasses together, outdoors and away from metal. Check the orientation setting of each one.")
    limits = [("Field strength at least", 185, "mGauss", "ArduPilot arming check", ARMING), ("Field strength at most", 875, "mGauss", "ArduPilot arming check", ARMING),
              ("Horizontal difference between compasses at most", 200, "mGauss", "ArduPilot arming check", COMPASS),
              ("Horizontal angle between compasses at most", 60, "°", "ArduPilot arming check", COMPASS),
              ("Change with throttle: acceptable below", 30, "%", "ArduPilot: Diagnosing problems using logs", MAG_DOC),
              ("Change with throttle: really bad above", 60, "%", "ArduPilot: Diagnosing problems using logs", MAG_DOC),
              ("Field and difference must be outside for, out of every 4 s", 2, "s", R.OURS, None)]
    if worst != "normal":
        return R.Result(worst, "The compass readings were not consistent. The vehicle may misjudge its heading, which can cause circling or drifting.",
                        "Metal near the flight path, magnetic fields from power wires, or calibration can each cause this.",
                        "medium", evidence, limits, R._merge(bad)[:200], list(dict.fromkeys(advice)) or ["Calibrate the compass outdoors, away from metal."])
    text = ", ".join(f"compass {i + 1} median {v:.0f} mGauss" for i, v in lengths)
    alone = " Only one compass was in use, so there was nothing to compare it with." if len(lengths) == 1 else ""
    return R.Result("normal", "The compass readings stayed within the limits that ArduPilot uses before arming." + alone, text[0].upper() + text[1:] + ".", "high",
                    thresholds=limits)
