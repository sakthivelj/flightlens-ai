"""The diagnostic rule engine.

A rule states what it needs, which vehicles it supports and where its thresholds come from.
Missing data gives "insufficient_data", never "normal". Bump a rule's version when its result can change.
"""
from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np

from .analysis import ENOUGH, NO_CHARGE, VIBE_VEHICLES, Flight, between, clock, covered, distance_m, inside, nearest, spans
from . import incidents
from .incidents import IDLE
from .ardupilot import FAILSAFE_REASONS, FAILSAFES, SEVERE, SUBSYSTEMS, error_text

WIKI = "https://ardupilot.org/copter/docs/"
VIBE_DOC = WIKI + "common-measuring-vibration.html"
LOG_DOC = WIKI + "common-diagnosing-problems-using-logs.html"
BATT_DOC = WIKI + "failsafe-battery.html"
OURS = "FlightLens choice, not an ArduPilot limit"
YOURS = "this vehicle's own parameter"
MIN_FLIGHT_S = 5  # shorter than this, "normal" would mean nothing
MIN_SCORE_S = 10
POINTS = {"critical": 30, "warning": 10}
ORDER = ["critical", "warning", "information", "insufficient_data", "normal", "unsupported"]


@dataclass
class Result:
    status: str
    simple: str
    technical: str
    confidence: str | None = "high"
    evidence: list[tuple[str, float | None, str]] = field(default_factory=list)
    thresholds: list[tuple[str, float, str, str, str | None]] = field(default_factory=list)
    intervals: list[tuple[float, float]] = field(default_factory=list)
    inspection: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Rule:
    id: str
    version: str
    name: str
    category: str
    requires: tuple[str, ...]  # telemetry, for the catalogue
    units: str
    min_duration_s: float
    doc: str
    chart: str | None
    check: Callable[[Flight], Result]
    vehicles: tuple[str, ...] | None = None  # None: any ArduPilot vehicle
    needs_flight: bool = True
    any_length: bool = False  # recorded events count however short the flight was
    firmware: tuple[str, ...] = ("ArduPilot",)  # autopilots whose limits were verified for this rule
    covers: tuple[str, ...] = ()  # channels that must span the flight before the result can be "normal"


RULES: list[Rule] = []


def rule(id, name, category, requires, units="", min_duration_s=0.0, doc=LOG_DOC, chart=None, version="1.0", **kw):
    def register(fn):
        RULES.append(Rule(id, version, name, category, requires, units, min_duration_s, doc, chart, fn, **kw))
        return fn
    return register


def insufficient(simple, *missing) -> Result:
    return Result("insufficient_data", simple, "Not evaluated: " + "; ".join(missing) + ".", None, missing=list(missing))


def evaluate(f: Flight) -> list[dict]:
    out = []
    for r in RULES:
        if r.id.startswith("PX4-") and f.log.autopilot != "PX4":
            continue
        if f.log.autopilot not in r.firmware:
            res = Result("unsupported", f"There is no verified limit for this check on {f.log.autopilot} vehicles.",
                         f"Supported autopilots: {', '.join(r.firmware)}.", None)
        elif r.vehicles and f.vehicle and f.vehicle not in r.vehicles:
            res = Result("unsupported", f"There is no verified limit for this check on a {f.vehicle.lower()}.",
                         f"Supported vehicles: {', '.join(r.vehicles)}.", None)
        elif r.vehicles and not f.vehicle:
            res = insufficient("The vehicle type is unknown, so no limit can be chosen safely.", "vehicle type")
        elif r.needs_flight and not f.window:
            res = insufficient("The vehicle was never armed in this log, so there is no flight to check." if f.armed is not None
                               else "The log does not record arming, so the flight cannot be separated from ground time.",
                               "armed period")
        elif r.needs_flight and not r.any_length and _total(f.window) < MIN_FLIGHT_S:
            res = insufficient(f"The flight lasted only {_total(f.window):.1f} s, which is too short to judge.",
                               f"at least {MIN_FLIGHT_S} s of flight")
        else:
            res = _with_enough_data(f, r, r.check(f))
        out.append({
            "rule_id": r.id, "rule_version": r.version, "name": r.name, "category": r.category, "status": res.status,
            "confidence": res.confidence, "simple": res.simple, "technical": res.technical,
            "evidence": [{"text": a, "t": None if b is None else round(float(b), 3), "source": c} for a, b, c in res.evidence],
            "thresholds": [dict(zip(("label", "value", "unit", "source", "url"), x)) for x in res.thresholds],
            "intervals": [[round(a, 3), round(b, 3)] for a, b in res.intervals],
            "inspection": res.inspection, "missing": res.missing, "chart": r.chart})
    return sorted(out, key=lambda x: ORDER.index(x["status"]))


def _with_enough_data(f: Flight, r: Rule, res: Result) -> Result:
    """Records that stop halfway cannot show that the whole flight was fine."""
    share, source = min(((covered(f.channels[c]["t"], f.window), f.channels[c]["source"]) for c in r.covers if c in f.channels),
                        default=(1.0, ""))
    if share >= ENOUGH or res.status == "insufficient_data":
        return res
    gap = f"{source} for the whole flight (recorded for {share:.0%} of it)"
    if res.status == "normal":
        return insufficient(f"Nothing wrong was found, but the records cover only {share:.0%} of the flight.", gap)
    res.missing.append(gap)
    return res


def score(findings: list[dict], f: Flight) -> dict:
    counted = [x for x in findings if x["status"] != "unsupported"]
    done = [x for x in counted if x["status"] != "insufficient_data"]
    cuts = [{"rule_id": x["rule_id"], "name": x["name"], "status": x["status"], "points": POINTS[x["status"]]}
            for x in done if x["status"] in POINTS]
    long_enough = _total(f.armed or []) >= MIN_SCORE_S
    enough = long_enough and len(done) * 2 >= len(counted)
    value = max(0, 100 - sum(c["points"] for c in cuts)) if enough else None
    text = (f"Starts at 100. Each critical finding takes away {POINTS['critical']} points and each warning "
            f"{POINTS['warning']}. {len(done)} of {len(counted)} checks had enough data; the rest are not counted as passed.")
    if not enough:
        text = ("No score: " + (f"the log has less than {MIN_SCORE_S} s of armed time." if not long_enough
                                else f"only {len(done)} of {len(counted)} checks had enough data."))
    return {"value": value, "checks_evaluated": len(done), "checks_total": len(counted), "deductions": cuts, "explanation": text,
            "disclaimer": "The score summarises this log only. It is not an airworthiness or safety certification."}


def catalogue() -> list[dict]:
    return [{k: getattr(r, k) for k in ("id", "version", "name", "category", "firmware", "requires", "units",
                                        "min_duration_s", "doc")}
            | {"vehicles": r.vehicles or ("All",), "limitations": (r.check.__doc__ or "").strip()} for r in RULES]


def _total(ranges):
    return sum(b - a for a, b in ranges)


def _merge(ranges):
    """Join overlapping ranges, so three axes shaking at once count as one period."""
    out = []
    for a, b in sorted(ranges):
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def _held(t, mask, need=2.0, within=4.0):
    """Periods where `mask` is true for `need` seconds out of `within`, so one low sample does not hide a long spell."""
    out = []
    for a, b in spans(t, np.ones(len(t), bool)):
        k = between(t, a, b)
        x, m = t[k], mask[k]
        if len(x) < 2 or not m.any():
            continue
        dt = max(float(np.median(np.diff(x))), 1e-3)
        n = np.ones(min(max(1, round(within / dt)), len(x)))
        near = np.convolve(np.convolve(m, n, "same") * dt >= need, n, "same") > 0.5
        for c, d in spans(x, near):
            hits = x[between(x, c, d)][m[between(x, c, d)]]
            out.append((float(hits[0]), float(hits[-1])))
    return out


# --- vibration ------------------------------------------------------------------------------


@rule("VIB-001", "Vibration level", "vibration", ("VIBE.VibeX", "VIBE.VibeY", "VIBE.VibeZ"), "m/s²", 2.0, VIBE_DOC,
      "vibration", version="1.1", vehicles=VIBE_VEHICLES, covers=("vibe_x", "vibe_x_2", "vibe_x_3"))
def vibration(f: Flight) -> Result:
    """Flags levels reached for two seconds out of four, so a single hard landing does not count as high vibration."""
    names = [(i, ax, f"vibe_{ax}" + ("" if i == 0 else f"_{i + 1}")) for i in range(3) for ax in "xyz"]
    names = [n for n in names if n[2] in f.channels]
    if not names:
        return insufficient("This log has no vibration records.", "VIBE")
    evidence, high, severe, peak = [], [], [], (0.0, 0.0, "")
    above = {}
    for i, ax, name in names:
        t, v = f.value(name, f.window)
        if len(v) < 2:
            continue
        k = v.argmax()
        peak = max(peak, (float(v[k]), float(t[k]), f"{ax.upper()} axis of IMU {i + 1}"))
        hi, sv = _held(t, v > 30), _held(t, v > 60)
        if hi:
            above[ax] = above.get(ax, 0) + 1
            evidence.append((f"IMU {i + 1} {ax.upper()}: mostly above 30 m/s² for {_total(hi):.0f} s in total, peak {v[k]:.1f}",
                             t[k], f"VIBE[{i}].Vibe{ax.upper()}"))
        high += hi
        severe += sv
    if not peak[2]:
        return insufficient("There are no vibration records during the flight.", "VIBE while flying")
    limits = [("May cause problems above", 30, "m/s²", "ArduPilot: Measuring Vibration", VIBE_DOC),
              ("Nearly always causes problems above", 60, "m/s²", "ArduPilot: Measuring Vibration", VIBE_DOC),
              ("Must be reached for at least, out of every 4 s", 2, "s", OURS, None)]
    if not high and peak[0] > 60:
        return Result("information", "Vibration had short, strong peaks, but did not stay high. A hard landing can cause this.",
                      f"Highest: {peak[0]:.1f} m/s² on the {peak[2]}, never above 30 m/s² for 2 s out of 4.", "medium",
                      [(f"Highest vibration {peak[0]:.1f} m/s², {peak[2]}", peak[1], "VIBE")], limits,
                      inspection=["Check whether the peak lines up with the landing. If not, treat it as a vibration problem."])
    if not high:
        return Result("normal", "Vibration stayed at a level that is normally acceptable.",
                      f"No axis was above 30 m/s² for 2 s out of 4. Highest: {peak[0]:.1f} m/s² on the {peak[2]}.", "high",
                      [(f"Highest vibration {peak[0]:.1f} m/s², {peak[2]}", peak[1], "VIBE")], limits)
    if {"x", "y"} <= above.keys():
        hint = "X and Y are both high, which can point to propeller balance, a motor bearing, or too little damping."
    elif "z" in above:
        hint = "Z is high, which can point to a bent propeller blade or vertical play in a motor."
    else:
        hint = "One sideways axis is high, which can point to the flight controller mounting or a cable touching it."
    status = "critical" if severe else "warning"
    return Result(
        status, ("Vibration was very high. At this level the autopilot often cannot hold position or altitude reliably."
                 if severe else "Vibration was higher than recommended for part of the flight. It may disturb altitude and position hold."),
        f"Peak {peak[0]:.1f} m/s² on the {peak[2]}. {hint}", "high", evidence, limits, _merge(severe or high),
        ["Check propellers for damage and balance them.", "Spin each motor by hand and feel for rough bearings or play.",
         "Check that the flight controller mount is secure and no cable pulls on it.", "Look for loose arms, screws and landing gear."])


@rule("VIB-002", "Accelerometer clipping", "vibration", ("VIBE.Clip",), "count", 0.0, VIBE_DOC, "clipping", version="1.1", vehicles=VIBE_VEHICLES,
      covers=("clip", "clip_2", "clip_3"))
def clipping(f: Flight) -> Result:
    """Counts increases only. A counter that starts above zero is not blamed on this flight."""
    names = [n for n in ("clip", "clip_2", "clip_3") if n in f.channels]
    if not names:
        return insufficient("This log has no clipping counters.", "VIBE.Clip")
    counts = {n: c for n in names if (c := f.clips(n))[0] is not None}
    if not counts:
        return insufficient("There are no clipping records during the flight.", "VIBE.Clip while flying")
    names = list(counts)
    worst = max(names, key=lambda n: counts[n][0])
    total, times = counts[worst]
    label = f.channels[worst]["label"]
    limits = [("Low numbers are likely acceptable below", 100, "count", "ArduPilot: Measuring Vibration", VIBE_DOC),
              ("Regular: seen in more than this share of 10 s periods", 50, "%", OURS, None)]
    if total == 0:
        return Result("normal", "The motion sensors never hit their measuring limit.", "No clip counter increased in flight.",
                      "high", thresholds=limits)
    bins = max(1, int(np.ceil(_total(f.window) / 10)))
    share = len(np.unique((times // 10).astype(int))) / bins
    evidence = [(f"{label}: {counts[n][0]} clips" if n == worst else f"{f.channels[n]['label']}: {counts[n][0]} clips",
                 counts[n][1][0] if counts[n][0] else None, f.channels[n]["source"]) for n in names]
    if total < 100:
        return Result("information", "The motion sensors hit their limit a few times. This often happens on a hard landing.",
                      f"{total} clips on the worst IMU, first at {clock(times[0])}.", "medium", evidence, limits,
                      inspection=["Check whether the clips line up with the landing. If not, treat them as a vibration problem."])
    regular = share > 0.5 and bins >= 3
    return Result("critical" if regular else "warning",
                  "The motion sensors kept hitting their limit. The autopilot may misjudge its movement when this happens.",
                  f"{total} clips on the worst IMU, seen in {min(share, 1):.0%} of the 10-second periods of the flight.", "high", evidence, limits,
                  [(float(times[0]), float(times[-1]))],
                  ["Find and fix the source of vibration before the next flight.", "Check the flight controller mount for hard contact with the frame."])


# --- battery and power ----------------------------------------------------------------------


@rule("BAT-001", "Battery voltage against your limits", "battery", ("BAT.Volt", "BATT_LOW_VOLT", "BATT_CRT_VOLT"), "V", 10.0,
      BATT_DOC, "battery_voltage", version="1.2", covers=("batt_volt", "batt2_volt"))
def low_voltage(f: Flight) -> Result:
    """Uses the limits set on this vehicle, for up to two batteries. It cannot tell whether those limits suit the battery."""
    found = list(f.batt_no.values())
    if not found:
        return insufficient(f.battery_note, "BAT.Volt")
    results = [_low_voltage(f, key) for key in f.batt_no]
    if len(results) == 1:
        return results[0]
    for i, r in zip(found, results):
        r.simple, r.technical = f"Battery {i}: {r.simple}", f"Battery {i}: {r.technical}"
    judged = [r for r in results if r.status != "insufficient_data"] or results
    judged.sort(key=lambda r: ORDER.index(r.status))
    worst, others = judged[0], [r for r in results if r is not judged[0]]
    worst.simple = " ".join([worst.simple, *(r.simple for r in others)])
    worst.technical = " ".join([worst.technical, *(r.technical for r in others)])
    for r in others:
        worst.evidence += r.evidence
        worst.thresholds += r.thresholds
        worst.missing += r.missing
    return worst


def _low_voltage(f: Flight, key: str) -> Result:
    P, name, number = f.batt_prefix(key), f"{key}_volt", f.batt_no[key]
    low, crit = f.param(f"{P}_LOW_VOLT", *(["FS_BATT_VOLTAGE"] if number == 1 else [])) or 0, f.param(f"{P}_CRT_VOLT") or 0
    if low <= 0 and crit <= 0:
        return insufficient("No low-voltage limit is set on this vehicle, so the voltage cannot be judged. Consider setting one.",
                            f"{P}_LOW_VOLT and {P}_CRT_VOLT are zero or missing")
    hold = f.param(f"{P}_LOW_TIMER") or 10  # zero switches the vehicle's own check off; ours still runs
    src = f.channels[name]["source"]
    t_all, v_all = f.value(name)
    if f.param(f"{P}_FS_VOLTSRC") == 1 and len(r := f.value(f"{name}_rest")[1]) == len(v_all):
        v_all, src = np.maximum(v_all, r), f"{src} and VoltR, whichever is higher ({P}_FS_VOLTSRC = 1)"
    flying = inside(t_all, f.window)
    t, v = t_all[flying], v_all[flying]
    if len(v) < 2:
        return insufficient("There are no battery records during the flight.", "BAT while flying")
    k = v.argmin()
    evidence = [(f"Lowest voltage in flight {v[k]:.2f} V", t[k], src)]
    limits = [(n, x, "V", f"{p}, {YOURS}", BATT_DOC) for n, x, p in
              (("Low battery", low, f"{P}_LOW_VOLT"), ("Critical battery", crit, f"{P}_CRT_VOLT")) if x > 0]
    limits.append(("Must last at least", hold, "s", f"{P}_LOW_TIMER, {YOURS}" if f.param(f"{P}_LOW_TIMER") else f"ArduPilot default for {P}_LOW_TIMER", BATT_DOC))
    check = ["Charge the battery fully and check each cell with a battery checker.",
             "Check that the voltage reading matches a multimeter.", "Land earlier, or use a larger battery."]
    for limit, status, text in ((crit, "critical", "The battery went below your critical voltage and stayed there."),
                                (low, "warning", "The battery went below your low-voltage limit and stayed there.")):
        hit = spans(t, v < limit, hold) if limit > 0 else []
        if hit:
            return Result(status, text, f"{src} was below {limit:g} V for {_total(hit):.0f} s, first at {clock(hit[0][0])}.",
                          "high", evidence, limits, hit, check)
    dips = spans(t, v < max(low, crit))
    if dips and dips[-1][1] == t[-1] and not (v_all[t_all > t[-1]] >= max(low, crit)).any():
        return Result("critical" if v[-1] < crit else "warning",
                      "The voltage was below your limit when the records ended, and the log shows no recovery.",
                      f"Last voltage in flight {v[-1]:.2f} V, below {max(low, crit):g} V since {clock(dips[-1][0])}.",
                      "high", evidence, limits, dips, check)
    if dips:
        return Result("information", "The voltage dipped below your limit briefly, but recovered.",
                      f"{len(dips)} dips below {max(low, crit):g} V, each shorter than {hold:g} s. Short dips under load are voltage sag.",
                      "high", evidence, limits, dips, ["Compare the dips with throttle. Growing sag over several flights suggests an ageing battery."])
    return Result("normal", "The battery stayed above the limits set on this vehicle.",
                  f"Lowest {v[k]:.2f} V, which is {v[k] - max(low, crit):.2f} V above the highest limit.", "high", evidence, limits)


@rule("BAT-002", "Battery capacity used", "battery", ("BAT.CurrTot", "BATT_CAPACITY"), "mAh", 0.0, BATT_DOC, "battery_used",
      version="1.3", covers=("batt_mah",))
def capacity(f: Flight) -> Result:
    """Only as good as the current sensor calibration and the BATT_CAPACITY setting."""
    if "batt_mah" not in f.channels and "batt_curr" in f.channels:
        return insufficient(NO_CHARGE, "the charge used")
    if "batt_mah" not in f.channels:
        return insufficient("This log has no current sensor data, so the capacity used is unknown." if "batt_volt" in f.channels
                            else f.battery_note, "BAT.Curr / BAT.CurrTot")
    P, number = f.batt_prefix(), f.batt_no["batt"]
    cap = f.param(f"{P}_CAPACITY") or 0
    if cap <= 0:
        return insufficient("The battery capacity is not set on this vehicle.", f"{P}_CAPACITY")
    t, q = f.value("batt_mah")
    used, left = float(q.max()), cap - float(q.max())
    low, crit = f.param(f"{P}_LOW_MAH", *(["FS_BATT_MAH"] if number == 1 else [])) or 0, f.param(f"{P}_CRT_MAH") or 0
    evidence = [(f"{used:.0f} mAh used since power-up, {used / cap:.0%} of {cap:.0f} mAh", t[q.argmax()], f"BAT[{number - 1}].CurrTot")]
    limits = [("Battery capacity", cap, "mAh", f"{P}_CAPACITY, {YOURS}", BATT_DOC)]
    limits += [(n, x, "mAh left", f"{p}, {YOURS}", BATT_DOC) for n, x, p in
               (("Low battery", low, f"{P}_LOW_MAH"), ("Critical battery", crit, f"{P}_CRT_MAH")) if x > 0]
    check = [f"Check that {P}_CAPACITY matches the battery you flew.", "Compare the used mAh with what the charger puts back."]
    if used > cap:
        return Result("warning", "More charge was used than the battery is set to hold. The setting, the sensor or the battery needs checking.",
                      f"{used:.0f} mAh used against {cap:.0f} mAh configured.", "medium", evidence, limits, inspection=check)
    if crit > 0 and left < crit:
        return Result("critical", "The battery was used past your critical reserve.", f"{left:.0f} mAh left, limit {crit:.0f} mAh.",
                      "medium", evidence, limits, inspection=check)
    if low > 0 and left < low:
        return Result("warning", "The battery was used past your low reserve.", f"{left:.0f} mAh left, limit {low:.0f} mAh.",
                      "medium", evidence, limits, inspection=check)
    if low <= 0 and crit <= 0:
        return Result("information", f"About {used / cap:.0%} of the configured battery capacity was used. No reserve limit is set to compare with.",
                      f"{P}_LOW_MAH and {P}_CRT_MAH are zero.", "medium", evidence, limits)
    return Result("normal", "The battery kept more charge than your reserve limit.", f"{left:.0f} mAh left.", "medium", evidence, limits)


def battery_resistance(f: Flight) -> tuple[float, float, int] | str:
    """(ohm, R² of the fit, samples) of the battery with its wiring, or why it cannot be estimated."""
    if "batt_curr" not in f.channels:
        return "Resistance needs both voltage and current, and this log has no current data." if "batt_volt" in f.channels else f.battery_note
    number = f.batt_no["batt"] - 1
    x = f.log.get("BAT", "Volt", "Curr", inst=number)  # one record holds both values, and either can be unknown
    ok = inside(x["t"], f.window) & np.isfinite(x["Volt"]) & np.isfinite(x["Curr"])
    t, v, i, n = x["t"][ok], x["Volt"][ok].astype(float), x["Curr"][ok].astype(float), int(ok.sum())
    lo, hi = np.percentile(i, [5, 95]) if n else (0, 0)
    if n < 50 or hi - lo < max(3.0, 0.3 * float(i.mean())):
        return "The load did not change enough during this flight to estimate battery resistance."
    # Voltage falls with load (resistance) and with charge used. Fit both so discharge is not read as resistance.
    used = np.concatenate([[0], np.cumsum((i[1:] + i[:-1]) / 2 * np.diff(t))])
    A = np.column_stack([np.ones(n), -i, -used])
    fit, *_ = np.linalg.lstsq(A, v, rcond=None)
    r2 = 1 - float(((v - A @ fit) ** 2).sum()) / max(float(((v - v.mean()) ** 2).sum()), 1e-12)
    if fit[1] <= 0 or r2 < 0.5:
        return f"Voltage did not follow the load clearly enough to estimate battery resistance (fit R² {r2:.2f})."
    return float(fit[1]), r2, n


@rule("BAT-003", "Battery internal resistance", "battery", ("BAT.Volt", "BAT.Curr"), "mΩ", 0.0, BATT_DOC, "battery_voltage",
      version="1.2", firmware=("ArduPilot", "PX4"))
def resistance(f: Flight) -> Result:
    """Includes wiring and connectors. There is no universal limit, so the value is reported, not judged."""
    if "batt_curr" not in f.channels:
        return insufficient(battery_resistance(f), "BAT.Curr")
    fit = battery_resistance(f)
    if isinstance(fit, str):
        return insufficient(fit, "at least 50 samples with a clear change in current, and a clear voltage response to it")
    ohm, r2, n = fit
    number = f.batt_no["batt"] - 1
    evidence = [(f"Estimated {ohm * 1000:.0f} mΩ, fit R² {r2:.2f}, from {n} samples", None, f"BAT[{number}].Volt, BAT[{number}].Curr")]
    bat = f.log.get("BAT", "Res", inst=number)
    if bat is not None and np.any(bat["Res"] > 0):
        evidence.append((f"The autopilot's own estimate: {np.median(bat['Res'][bat['Res'] > 0]) * 1000:.0f} mΩ", None, f"BAT[{number}].Res"))
    return Result("information", f"The battery and its wiring have a resistance of about {ohm * 1000:.0f} mΩ. "
                  "Compare this between flights: a steady rise suggests an ageing battery.",
                  f"Voltage drops about {ohm * 10:.2f} V for every 10 A. No published limit applies to every battery, so this is not judged.",
                  "medium", evidence)


@rule("PWR-001", "Flight controller supply voltage", "power", ("POWR.Vcc",), "V", 0.0, LOG_DOC, "board_voltage", version="1.1",
      covers=("board_volt",))
def board_voltage(f: Flight) -> Result:
    """Checks variation, as the ArduPilot guide does. In logs faster than 4 Hz, single odd samples are ignored as noise."""
    if "board_volt" not in f.channels:
        return insufficient("The board did not log its own supply voltage.", "POWR.Vcc")
    t, v = f.value("board_volt", f.window)
    if len(v) < 10:
        return insufficient("There are too few supply voltage records during the flight.", "POWR.Vcc while flying")
    if np.median(np.diff(t)) < 0.25:  # in slow logs one sample stands for a second or more, so keep it
        t, v = t[1:-1], np.median(np.lib.stride_tricks.sliding_window_view(v, 3), axis=1)
    lo, hi, k = float(v.min()), float(v.max()), v.argmin()
    src = f.channels["board_volt"]["source"]
    evidence = [(f"Supply varied by {hi - lo:.2f} V, lowest {v[k]:.2f} V", t[k], src)]
    limits = [("Normal variation up to", 0.15, "V", "ArduPilot: Diagnosing problems using logs", LOG_DOC)]
    if hi - lo <= 0.15:
        return Result("normal", "The flight controller had a steady power supply.", f"Variation {hi - lo:.2f} V.", "high", evidence, limits)
    return Result("warning", "The flight controller's power supply varied more than normal. In bad cases this can restart it in flight.",
                  f"Variation {hi - lo:.2f} V, from {lo:.2f} to {hi:.2f} V.", "medium", evidence, limits, inspection=[
                      "Check the power module, its cable and connector.",
                      "Check whether servos or other devices share the flight controller's supply. Give them their own regulator."])


@rule("PWR-002", "How the log ends", "power", ("EV or ARM", "altitude"), "", 0.0, LOG_DOC, "altitude", version="1.2", any_length=True,
      firmware=("ArduPilot", "PX4"))
def log_end(f: Flight) -> Result:
    """A log that stops while armed is a fact. Why it stopped cannot be known from the log alone."""
    if not f.armed_at_end:
        return Result("normal", "The log continues until the vehicle was disarmed.",
                      f"Last disarm at {clock(f.armed[-1][1])}, log ends at {clock(f.duration)}.")
    if f.log.lossy:
        return insufficient("The telemetry stops while the vehicle was still armed. That only shows that the radio link or the "
                            "recording ended.", "the end of the flight")
    c = f.channels.get("alt")
    evidence = [("Last record in the log, still armed", f.duration, "EV / ARM")]
    height = None
    if c is not None and f.duration - c["t"][-1] < 2:
        height = float(c["v"][-1])
        evidence.append((f"Last recorded altitude {height:.1f} m above home", c["t"][-1], c["source"]))
    if f.log.truncated:
        evidence.append(("The last record is cut off", f.duration, "file"))
    landed = f.airborne is not None and (not f.airborne or f.airborne[-1][1] < f.duration - 1)
    throttle = f.value("throttle", [(max(0.0, f.duration - 1), f.duration)])[1]
    idle = len(throttle) > 0 and throttle.max() <= 1 and f.vehicle in ("Multicopter", "Helicopter")
    if idle:  # GPS height drifts by metres, so it cannot show on its own that the vehicle was still flying
        evidence.append((IDLE, f.duration, f.channels["throttle"]["source"]))
    flying = height is not None and height > 2 and not landed and not idle
    return Result(
        "critical" if flying else "warning",
        "The log stops in mid-air. A loss of power to the flight controller is one possible reason." if flying
        else "The log stops while the vehicle was still armed.",
        "ArduPilot describes logs that end in the air as the usual sign of a brown-out. Other explanations: the file was copied "
        "incompletely, the memory card stopped recording, or the vehicle hit the ground and lost power.",
        "medium" if flying else "low", evidence,
        [("Counted as in the air above", 2, "m", OURS, None)], [(max(0.0, f.duration - 10), f.duration)],
        ["Download the log again and check that it ends at the same point.", "Check the power module, battery connector and wiring.",
         "Check the memory card."], [] if height is not None else ["altitude at the end of the log"])


# --- GPS ------------------------------------------------------------------------------------


@rule("GPS-001", "GPS fix", "gps", ("GPS.Status",), "", 0.0, LOG_DOC, "gps_sats", version="1.1",
      firmware=("ArduPilot", "PX4"))
def gps_fix(f: Flight) -> Result:
    """Keeps "the receiver lost its fix" apart from "no records were logged"."""
    if f.gps is None:
        return insufficient("This log has no GPS records.", "GPS")
    if not f.fix.any():
        return Result("information", "The GPS never had a 3D fix in this log. That is expected indoors.",
                      f"GPS.Status never reached 3 (3D fix); highest {int(f.gps['Status'].max())}.", "high")
    armed = f.armed or f.window
    lost = [(max(a, c), min(b, d)) for a, b in f.no_fix for c, d in armed if min(b, d) >= max(a, c)]
    gaps = [(a, b) for a, b in f.gps_gaps if any(min(b, d) > max(a, c) for c, d in armed)]
    missing = [f"GPS records from {clock(a)} to {clock(b)} (not logged, so the fix is unknown)" for a, b in gaps[:5]]
    limits = [("3D fix", 3, "GPS.Status", "ArduPilot GPS status values", LOG_DOC)]
    if lost:
        return Result("warning", "The GPS had no position fix for part of the time the vehicle was armed.",
                      f"{len(lost)} periods without a 3D fix, {_total(lost):.1f} s in total.", "high",
                      [(f"No 3D fix until {clock(b)}", a, "GPS.Status") for a, b in lost[:10]], limits, lost,
                      ["Check the GPS cable and antenna.", "Check for obstructions and for transmitters or cameras close to the GPS."], missing)
    if gaps:
        return Result("information", "The GPS kept its fix wherever it was recorded, but some records are missing.",
                      f"{len(gaps)} gaps in the GPS records.", "medium", thresholds=limits, missing=missing)
    return Result("normal", "The GPS kept a 3D fix the whole time the vehicle was armed.", "GPS.Status stayed at 3 or higher.",
                  "high", thresholds=limits)


@rule("GPS-002", "GPS quality", "gps", ("GPS.HDop", "GPS.NSats"), "", 5.0, LOG_DOC, "gps_hdop", version="1.2", covers=("gps_hdop",))
def gps_quality(f: Flight) -> Result:
    """Poor geometry does not prove interference or spoofing, and this rule never claims either."""
    t, h = f.value("gps_hdop", f.window)
    tn, n = f.value("gps_sats", f.window)
    if not len(h) or not f.fix.any():
        return insufficient("There is no usable GPS quality data during the flight.", "GPS.HDop")
    poor = spans(t, h > 2.0, 5.0)
    k = h.argmax()
    evidence = [(f"HDOP median {np.median(h):.2f}, highest {h[k]:.2f}", t[k], "GPS.HDop")]
    if len(n):
        evidence.append((f"Satellites median {np.median(n):.0f}, lowest {n.min():.0f}", tn[n.argmin()], "GPS.NSats"))
    limits = [("HDOP: position may be poor above", 2.0, "", "ArduPilot: Diagnosing problems using logs", LOG_DOC),
              ("Satellites: low below", 12, "", "ArduPilot: Diagnosing problems using logs", LOG_DOC),
              ("Must last at least", 5, "s", OURS, None)]
    if poor:
        return Result("warning", "GPS accuracy was poor for part of the flight. Position hold and return-to-home may drift.",
                      f"HDOP was above 2.0 for {_total(poor):.0f} s.", "high", evidence, limits, poor,
                      ["Wait for more satellites before takeoff.", "Move the GPS away from video transmitters, cameras and USB 3 devices."])
    few = spans(tn, n < 12, 5.0)
    if few:
        return Result("information", "Fewer satellites were in use than recommended, but the reported accuracy stayed acceptable.",
                      f"Below 12 satellites for {_total(few):.0f} s with HDOP at or below 2.0.", "medium", evidence, limits)
    return Result("normal", "GPS signal quality was good.", f"Median HDOP {np.median(h):.2f}.", "high", evidence, limits)


@rule("GPS-003", "GPS position jumps", "gps", ("GPS.Lat", "GPS.Lng", "GPS.Spd", "EK3_GLITCH_RAD"), "m", 0.0,
      WIKI + "gps-failsafe-glitch-protection.html", "gps_accuracy", version="1.1", covers=("gps_speed",))
def gps_jumps(f: Flight) -> Result:
    """Compares each step in position with the speed the same receiver reported."""
    radius = f.param("EK3_GLITCH_RAD", "EK2_GLITCH_RAD", "EKF_GLITCH_RAD", "GPSGLITCH_RADIUS") or 0
    g = f.gps
    if g is None or not f.fix.any() or "Spd" not in g:
        return insufficient("There are no GPS positions to check.", "GPS position")
    if radius <= 0:
        return insufficient("The vehicle has no GPS glitch limit to compare with.", "EK3_GLITCH_RAD")
    if radius > 100:  # GPSGLITCH_RADIUS was stored in centimetres
        radius /= 100
    ok = f.fix & inside(g["t"], f.window)
    t, la, lo, sp = (g[c][ok] for c in ("t", "Lat", "Lng", "Spd"))
    if len(t) < 2:
        return insufficient("There are no GPS positions during the flight.", "GPS while flying")
    dt = np.diff(t)
    extra = distance_m(la[:-1], lo[:-1], la[1:], lo[1:]) - np.maximum(sp[1:], sp[:-1]) * dt
    near = dt <= max(1.0, 5 * float(np.median(dt)))  # a jump across missing records proves nothing
    bad = np.flatnonzero((extra > radius) & near)
    limits = [("Jump larger than", radius, "m", f"EKF glitch radius, {YOURS}", None)]
    if len(bad):
        return Result("warning", "The GPS position jumped further than the vehicle could have moved.",
                      f"{len(bad)} jumps beyond {radius:g} m more than the reported speed allows.", "high",
                      [(f"Jump of {extra[k]:.0f} m", t[k + 1], "GPS.Lat, GPS.Lng") for k in bad[:10]], limits,
                      [(float(t[k]), float(t[k + 1])) for k in bad],
                      ["Check for obstructions, reflections from buildings, and radio transmitters near the GPS."])
    return Result("normal", "The GPS position moved smoothly.", f"No step was more than {radius:g} m beyond the reported speed.",
                  "high", thresholds=limits)


# --- events the autopilot recorded ----------------------------------------------------------


def _errors(f: Flight, wanted) -> list[dict]:
    return [e for e in f.while_armed(source="ERR") if wanted(e["error"][0])]


def _records_events(f: Flight) -> bool:
    return any(f.log.get(n) for n in ("MODE", "EV", "ERR"))


@rule("EVT-001", "Crash or loss of control", "flight", ("ERR", "EV"), "", 0.0, "https://github.com/ArduPilot/ardupilot/blob/master/ArduCopter/crash_check.cpp", "altitude", version="1.3", any_length=True)
def crash(f: Flight) -> Result:
    """Reports what the autopilot detected. A crash that it did not detect will not appear here."""
    if not _records_events(f):
        return insufficient("This log has no event records.", "ERR, EV or MODE")
    hits = _errors(f, lambda s: s in (12, 25)) + f.while_armed("crash")
    stops = incidents.stops_in_air(f)
    if stops and not hits:
        return Result("critical", "The autopilot recorded that the motors were stopped or the parachute was released in the air.",
                      "This is a recorded order. The log does not show who or what gave it.", "high",
                      [(e["title"], e["t"], e["source"]) for e in stops[:10]],
                      intervals=[(max(0, e["t"] - 10), e["t"]) for e in stops[:5]],
                      inspection=["Do not fly again before a full inspection.", "Check propellers, motors, arms and all connectors."])
    if not hits and f.log.lossy:
        return insufficient("No crash message was found, but a telemetry log can miss one.", "the flight controller's own log")
    if not hits and f.firmware == "ArduPlane":
        return insufficient("ArduPlane looks for crashes only in Auto mode and only if CRASH_DETECT is on, so this log cannot rule one out. "
                            "No crash message was found.", "a crash check that covers the whole flight")
    if not hits:
        return Result("normal", "The autopilot did not record a crash.",
                      "No crash check or thrust loss error. This does not prove that there was no crash.", "medium")
    return Result("critical", "The autopilot recorded a possible crash or loss of thrust.",
                  "The autopilot's crash check triggered. It reports the result, not the cause.",
                  "high", [(": ".join(filter(None, (e["title"], e["detail"]))), e["t"], e["source"]) for e in hits[:10]],
                  intervals=[(max(0, e["t"] - 10), e["t"]) for e in hits[:5]],
                  inspection=["Do not fly again before a full inspection.", "Check propellers, motors, arms and all connectors.",
                              "Review the ten seconds before the event in the altitude, roll and pitch graphs."])


@rule("EVT-002", "Failsafes", "failsafe", ("ERR", "MODE.Rsn", "MSG"), "", 0.0, LOG_DOC, "altitude", version="1.2", any_length=True)
def failsafes(f: Flight) -> Result:
    """Counts failsafes recorded while armed. Bench tests while disarmed are left out."""
    if not _records_events(f):
        return insufficient("This log has no event records.", "ERR, EV or MODE")
    hits = _errors(f, lambda s: s in FAILSAFES)
    modes = [m for m in f.modes if m["code"] in FAILSAFE_REASONS and inside(np.array([m["t0"]]), f.armed or f.window)[0]]
    texts = [] if hits or modes else f.while_armed("failsafe")
    if texts:
        return Result("warning", "The autopilot reported a failsafe.", f"{len(texts)} failsafe messages.", "high",
                      [(e["title"], e["t"], e["source"]) for e in texts[:12]],
                      inspection=["Find out why the failsafe triggered before the next flight."])
    if not hits and not modes and f.log.lossy:
        return insufficient("No failsafe was seen, but a telemetry log can miss one.", "the flight controller's own log")
    if not hits and not modes and f.firmware in ("ArduPlane", "Rover") and all(m["code"] is None for m in f.modes):
        return insufficient(f"This {f.firmware} version does not record failsafes in a form that can be read reliably. "
                            "No failsafe message was found.", "the reason for each mode change")
    if not hits and not modes:
        return Result("normal", "No failsafe was recorded while the vehicle was armed.", "No failsafe entry in ERR or MODE.", "high")
    severe = any(e["error"][0] in SEVERE for e in hits) or any(m["code"] in (4, 6, 19, 29, 50) for m in modes)
    names = list(dict.fromkeys([e["title"] for e in hits] + [(m["reason"] or "failsafe").capitalize() for m in modes]))
    advice = {5: "Check the RC receiver, its antennas and range.", 6: "Check the battery and its limits.",
              7: "Check the GPS and its view of the sky.", 8: "Check the ground station link and antennas.",
              9: "Check the fence settings and the planned route.", 17: "Check compass, GPS and vibration."}
    evidence = [(f"{e['title']}: {e['detail']}", e["t"], "ERR") for e in hits[:12]]
    evidence += [(f"Mode changed to {m['name']} because of {m['reason']}", m["t0"], "MODE") for m in modes[:8]]
    return Result("critical" if severe else "warning", f"The autopilot's safety system stepped in: {', '.join(names)}.",
                  f"{len(hits)} failsafe errors and {len(modes)} mode changes caused by a failsafe.", "high", evidence,
                  inspection=[v for k, v in advice.items() if any(e["error"][0] == k for e in hits)]
                  or ["Find out why the failsafe triggered before the next flight."])


@rule("EVT-003", "Errors recorded by the autopilot", "sensors", ("ERR",), "", 0.0, LOG_DOC, None, version="1.2", any_length=True)
def errors(f: Flight) -> Result:
    """Sensor, estimator and system errors other than failsafes and crashes."""
    if not _records_events(f):
        return insufficient("This log has no event records.", "ERR, EV or MODE")
    if f.log.lossy:
        return insufficient("Telemetry logs do not contain the autopilot's error records.", "ERR")
    if f.firmware == "ArduPlane" and not f.log.get("ERR"):
        return insufficient("ArduPlane records only some errors, and this log has no error records at all, so nothing can be concluded.", "ERR")
    hits = _errors(f, lambda s: s not in FAILSAFES and s not in (10, 12, 13, 14, 25))
    if not hits:
        return Result("normal", "The autopilot recorded no sensor or system errors while armed.", "No matching ERR record.", "high")
    severe = any(e["error"][0] in SEVERE for e in hits)
    names = list(dict.fromkeys(SUBSYSTEMS.get(e["error"][0], "unknown") for e in hits))
    return Result("critical" if severe else "warning", f"The autopilot reported errors from: {', '.join(names)}.",
                  f"{len(hits)} ERR records: " + ", ".join(dict.fromkeys(f"{SUBSYSTEMS.get(s, s)} ({error_text(s, c)})"
                                                                        for s, c in (e["error"] for e in hits))) + ".",
                  "high", [(f"{e['title']}: {e['detail']}", e["t"], "ERR") for e in hits[:12]],
                  inspection=[f"Check the {n.lower()} and what happened just before the error." for n in names[:4]])


@rule("LOG-001", "Log quality", "log", ("file",), "", 0.0, WIKI + "common-logs.html", None, needs_flight=False, version="1.1",
      firmware=("ArduPilot", "PX4", "other"))
def log_quality(f: Flight) -> Result:
    """Damaged parts are skipped, so results cover only the readable part."""
    log, evidence = f.log, []
    if log.bad_bytes:
        evidence.append((f"{log.bad_bytes:,} unreadable bytes between records were skipped", None, "file"))
    if log.dropped_rows:
        evidence.append((f"{log.dropped_rows:,} records with impossible timestamps were ignored", None, "file"))
    every = np.unique(np.concatenate([tb["t"] for tb in log.tables.values()]))
    gaps = np.flatnonzero(np.diff(every) > 2)
    armed_gaps = [(float(every[k]), float(every[k + 1])) for k in gaps
                  if any(every[k] < b and every[k + 1] > a for a, b in f.armed or [])]
    evidence += [(f"Nothing was logged for {b - a:.1f} s", a, "all records") for a, b in armed_gaps[:10]]
    drops = log.get("DSF", "Dp")
    if drops is not None and drops["Dp"].max() > 0:
        evidence.append((f"The autopilot dropped {int(drops['Dp'].max()):,} records because the card was too slow", None, "DSF.Dp"))
    if lost := log.get("DROP", "Ms"):
        evidence.append((f"PX4 could not write part of the log. Dropouts: {len(lost['t']):,}, {lost['Ms'].sum() / 1000:.2f} s in total",
                         None, "DROP.Ms"))
    # Battery or status records can go on after the flight data has stopped, so look at that on its own.
    stopped = [(f"The {what} records cover only {share:.0%} of the armed time", None, n) for n, what in
               (("ATT", "attitude"), ("IMU", "accelerometer and gyro"))
               if f.armed and (tb := log.get(n)) and (share := covered(tb["t"], f.armed)) < ENOUGH]
    evidence += stopped
    if log.lossy and (evidence or log.bad_bytes):
        return Result("information", "Parts of the telemetry are missing. Results cover only what the ground station received.",
                      "Gaps in telemetry usually mean a weak radio link. They are not a fault of the vehicle.", "high", evidence,
                      [("Gap longer than", 2, "s", OURS, None)], armed_gaps,
                      ["Use the log from the flight controller for a full check."])
    if log.bad_bytes or log.dropped_rows or armed_gaps or stopped:
        return Result("warning", "Parts of this log are damaged or missing. Results cover only what could be read.",
                      f"{len(evidence)} data quality problems found.", "high", evidence, [("Gap longer than", 2, "s", OURS, None)],
                      armed_gaps, ["Download the log again. If the problem remains, check or replace the memory card."])
    if evidence:
        return Result("information", "The log is readable, but some records were lost.",
                      "There is no gap longer than 2 s while armed.", "high", evidence)
    return Result("normal", "The telemetry has no gaps longer than 2 s while armed." if log.lossy
                  else "The log file is readable, with no gaps longer than 2 s while armed.",
                  "No unreadable bytes, long gaps or dropped records were found."
                  + (" The last record is cut off, which is common when power is removed." if log.truncated else ""), "high")


from . import ekf, px4  # noqa: E402

ekf.register()  # the rules of ekf.py and motors.py
px4.register()
