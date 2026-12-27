"""PX4: names from its source code, and the rules that apply only to PX4.

Mode, failure and flag names: msg/VehicleStatus.msg, msg/FailsafeFlags.msg and src/modules/commander/px4_custom_mode.h,
compared for versions 1.6, 1.9, 1.11, 1.13, 1.14 and 1.16.
"""
import re

import numpy as np

from . import analysis as A
from . import incidents

R = None  # the rules module, see register()
CHECKS: list[tuple] = []
CODE = "https://github.com/PX4/PX4-Autopilot/blob/v1.16.0/"
REVIEW = "https://github.com/PX4/flight_review/blob/main/app/plot_app/configured_plots.py"
VIBE_DOC = "https://docs.px4.io/main/en/assembly/vibration_isolation.html"
SAFETY_DOC = "https://docs.px4.io/main/en/config/safety.html"
LOGGING_DOC = "https://docs.px4.io/main/en/dev_log/logging.html"

NAV_STATES = {
    0: "Manual", 1: "Altitude", 2: "Position", 3: "Mission", 4: "Hold", 5: "Return", 10: "Acro", 12: "Descend",
    13: "Termination", 14: "Offboard", 15: "Stabilized", 17: "Takeoff", 18: "Land", 19: "Follow Me", 20: "Precision Land",
    21: "Orbit", 22: "VTOL Takeoff", **{23 + i: f"External {1 + i}" for i in range(8)},
}
OLD_NAV_STATES = {6: "RC Recovery", 7: "Return To Ground Station", 8: "Land, Engine Failure", 9: "Land, GPS Failure",
                  16: "Rattitude"}
MAIN_MODES = {1: "Manual", 2: "Altitude", 3: "Position", 4: "Auto", 5: "Acro", 6: "Offboard", 7: "Stabilized", 8: "Rattitude",
              10: "Termination"}
AUTO_MODES = {1: "Ready", 2: "Takeoff", 3: "Hold", 4: "Mission", 5: "Return", 6: "Land", 7: "Return To Ground Station",
              8: "Follow Me",
              9: "Precision Land", 10: "VTOL Takeoff", **{11 + i: f"External {1 + i}" for i in range(8)}}

# Bits of vehicle_status.failure_detector_status. PX4 1.14 renumbered them and made the field 16 bits wide.
FAILURES = {0: "roll angle limit exceeded", 1: "pitch angle limit exceeded", 2: "altitude limit exceeded",
            3: "external failure trigger", 4: "an ESC did not arm"}
FAILURES_8BIT = {**FAILURES, 5: "high wind", 6: "battery failure", 7: "propeller imbalance"}
FAILURES_16BIT = {**FAILURES, 5: "battery failure", 6: "propeller imbalance", 7: "motor failure"}
# Fields of the topic failure_detector_status, up to 1.17 and in newer versions.
FAILURE_FLAGS = {"fd_roll": FAILURES[0], "fd_pitch": FAILURES[1], "fd_alt": FAILURES[2], "fd_ext": FAILURES[3],
                 "fd_arm_escs": FAILURES[4], "fd_battery": "battery failure", "fd_imbalanced_prop": "propeller imbalance",
                 "fd_motor": "motor failure", "fd_tilt": "tilt angle limit exceeded", "fd_rate": "rotation rate limit exceeded"}

# Flags that say something about a failsafe. Others, such as "no mission loaded", are set in most healthy flights.
FLAGS = {
    "manual_control_signal_lost": "no manual control (RC) signal", "gcs_connection_lost": "no ground station link",
    "battery_low_remaining_time": "low remaining flight time", "battery_unhealthy": "battery unhealthy",
    "geofence_breached": "geofence breached", "primary_geofence_breached": "geofence breached",
    "mission_failure": "mission failure",
    "vtol_fixed_wing_system_failure": "fixed-wing system failure", "wind_limit_exceeded": "wind limit exceeded",
    "flight_time_limit_exceeded": "flight time limit exceeded", "local_position_accuracy_low": "low position accuracy",
    "navigator_failure": "navigator failure", "fd_critical_failure": "attitude or altitude limit exceeded",
    "fd_esc_arming_failure": "an ESC did not arm", "fd_imbalanced_prop": "propeller imbalance",
    "fd_motor_failure": "motor failure",
    # in vehicle_status before version 1.14
    "rc_signal_lost": "no manual control (RC) signal", "data_link_lost": "no ground station link",
    "engine_failure": "engine failure", "geofence_violated": "geofence breached",
}

# state_machine_helper.cpp and Commander.cpp up to 1.13, failsafe/framework.cpp from 1.14. "Return advised" is only advice.
FAILSAFE_TEXT = re.compile(r"failsafe (?:enabled|activated|warning|mode activated)|enforcing failsafe|manual control lost"
                           r"|: switching to .* in \d+ seconds"
                           r"|batt[^,]*, (?:returning|landing(?! advised| failed)|executing|can't execute)", re.I)
STOP_TEXT = re.compile(r"kill[- ]switch engaged|\bkill engaged|flight terminat(?:ed|ion active)|"
                       r"critical failure detected: |shutting system down", re.I)
ANSI = re.compile(r"\x1b\[[0-9;]*m")
LEVELS = ("emergency", "alert", "critical", "error", "warning", "notice", "information")
UNEXPLAINED = re.compile(r"Event \d+, level (\w+) \(no description in the log\)$")


def unexplained(number: int, level: int) -> str:
    return f"Event {number}, level {LEVELS[level]} (no description in the log)"


def nav_state(number: int, version: tuple[int, int]) -> str:
    if number in OLD_NAV_STATES and (0, 0) < version < (1, 14):
        return OLD_NAV_STATES[number]
    if number == 6 and version >= (1, 15):
        return "Position Slow"
    return NAV_STATES.get(number, f"Mode {number}")


def custom_mode(number: int) -> str:
    """HEARTBEAT.custom_mode: main mode in the third byte, sub mode in the fourth."""
    main, sub = number >> 16 & 0xff, number >> 24 & 0xff
    if main == 4 and sub:
        return AUTO_MODES.get(sub, f"Auto {sub}")
    if main == 3 and sub:
        return {1: "Orbit", 2: "Position Slow"}.get(sub, "Position")
    return MAIN_MODES.get(main, f"Mode {main}.{sub}")


def version_name(number: int) -> tuple[str, tuple[int, int]] | None:
    """Decode ver_sw_release or flight_sw_version: major, minor, patch and release type, one byte each."""
    a, b, c, kind = (number >> s & 0xff for s in (24, 16, 8, 0))
    if not (a or b or c):
        return None
    stage = "" if kind == 255 else " (release candidate)" if kind >= 192 else " (beta)" if kind >= 128 else \
        " (alpha)" if kind >= 64 else " (development)"
    return f"v{a}.{b}.{c}{stage}", (a, b)


def event(t, kind, status, title, detail, source) -> dict:
    return {"t": float(t), "kind": kind, "status": status, "title": title[:300], "detail": detail[:300], "source": source}


def text_event(t: float, level: int, text: str, armed: bool, source="MSG") -> dict | None:
    """A PX4 message that reports a failsafe, a stop or an error. `level` is the syslog number, 0 is worst."""
    if STOP_TEXT.search(text):
        return event(t, "event", "critical" if armed else "information", text,
                     "The motors were ordered to stop." if armed else "While disarmed", source)
    if FAILSAFE_TEXT.search(text):
        return event(t, "failsafe", "warning", text, "", source)
    if level <= 3:
        return event(t, "error", "warning" if level <= 2 else "information", text, "Error level message from PX4", source)
    return None


def arming_events(t, armed, source: str) -> list[dict]:
    """Arming and disarming. A log that starts disarmed needs no entry."""
    return [event(x, "arming", "information", "Armed" if on else "Disarmed",
                  "Already armed in the first record" if i == 0 else "", source)
            for i, (x, on) in enumerate(zip(t, armed)) if on or i]


def flag_events(t, bits, armed, names: dict[int, str], source: str) -> list[dict]:
    """One event each time a failure detector bit comes on."""
    out = []
    for bit, name in names.items():
        on = (bits.astype(np.int64) >> bit & 1).astype(bool)
        for i in np.flatnonzero(on & ~np.concatenate([[False], on[:-1]]))[:50]:
            out.append(event(t[i], "error", "critical" if armed[i] else "information",
                             f"Failure detector: {name}", "While armed" if armed[i] else "While disarmed", source))
    return out


# --- channels and charts ----------------------------------------------------------------------


def channels(f) -> None:
    for i in range(3):
        sfx = "" if i == 0 else f"_{i + 1}"
        if (x := f.log.get("PX4V", "Acc", inst=i)):
            f.add(f"px4_vibe{sfx}", f"Vibration level, IMU {i + 1}", "m/s²", f"PX4V[{i}].Acc", x["t"], x["Acc"])
        if (x := f.log.get("PX4V", "Clip", inst=i)):
            f.add(f"px4_clip{sfx}", f"Clipping, IMU {i + 1}", "count", f"PX4V[{i}].Clip", x["t"], x["Clip"])
        if f.log.autopilot == "PX4" and (x := f.log.get("BAT", "RemPct", inst=i)):
            f.add(f"batt_rem{sfx}", f"Battery {i + 1} remaining (estimated)", "%", f"BAT[{i}].RemPct", x["t"], x["RemPct"])


def charts(f) -> list[dict]:
    out = []
    p = lambda n: 100 * (f.param(n) or 0)
    for id, title, group, unit, names, lines in (
            ("px4_vibration", "Vibration level (PX4 metric)", "vibration", "m/s²", "px4_vibe",
             [(4.905, "Flight Review: raised", "warning"), (9.81, "Flight Review: high", "critical")]),
            ("px4_clipping", "Accelerometer clipping", "vibration", "count", "px4_clip", []),
            ("px4_battery", "Battery remaining (estimated)", "battery", "%", "batt_rem",
             [(p("BAT_LOW_THR"), "Low (your setting)", "warning"), (p("BAT_CRIT_THR"), "Critical (your setting)", "critical")])):
        names = [n for n in (names, names + "_2", names + "_3") if n in f.channels]
        if names:
            out.append({"id": id, "title": title, "group": group, "unit": unit, "channels": names, "kind": "time",
                        "lines": [{"value": round(v, 3), "label": s, "status": st} for v, s, st in lines if v]})
    return out


# --- rules ------------------------------------------------------------------------------------


def rule(*args, **kw):
    """Like rules.rule, but registered later: rules.py imports analysis.py, which may import this module."""
    return lambda fn: CHECKS.append((args, kw, fn)) or fn


def register() -> None:
    """Hand these rules to the rule engine. Called at the end of rules.py. Safe to call again."""
    global R
    from . import rules
    R = rules
    if not any(r.id.startswith("PX4-") for r in rules.RULES):
        for args, kw, fn in CHECKS:
            rules.rule(*args, firmware=("PX4",), **kw)(fn)


def _partly(t, ranges, what) -> str | None:
    """Records that stop halfway cannot show that the whole flight was fine."""
    share = A.covered(t, ranges)
    return None if share >= A.ENOUGH else f"{what} for the whole flight (recorded for {share:.0%} of it)"


def _version(f) -> tuple[int, int]:
    m = re.match(r"v(\d+)\.(\d+)", f.version or "")
    return (int(m[1]), int(m[2])) if m else (0, 0)


@rule("PX4-VIB-001", "Vibration level (PX4 metric)", "vibration", ("PX4V.Acc",), "m/s²", 2.0, VIBE_DOC, "px4_vibration",
      vehicles=("Multicopter", "Helicopter", "VTOL", "Fixed-wing"))
def vibration(f):
    """Uses the bands that Flight Review, PX4's log viewer, draws. They apply from PX4 1.13, when the unit changed."""
    if (0, 0) < _version(f) < (1, 13):
        return R.insufficient("PX4 before 1.13 measured vibration in another unit, so no limit applies.",
                              "vibration in m/s² (PX4 1.13 or newer)")
    found = [(i, x) for i in range(4) if (x := f.log.get("PX4V", "Acc", inst=i))]
    if not found:
        return R.insufficient("This log has no vibration level that can be judged. The PX4 version may be unknown or too old."
                              if f.log.get("PX4V")
                              else "This log has no vibration records.", "PX4V.Acc")
    evidence, raised, high, peak, partly = [], [], [], None, None
    for i, x in found:
        k = A.inside(x["t"], f.window) & np.isfinite(x["Acc"])
        t, v = x["t"][k], x["Acc"][k].astype(float)
        if len(v) < 2:
            continue
        partly = partly or _partly(t, f.window, "PX4V.Acc")
        top = int(v.argmax())
        evidence.append((f"IMU {i + 1}: highest {v[top]:.1f} m/s², median {np.median(v):.1f} m/s²", t[top], f"PX4V[{i}].Acc"))
        peak = max(peak or 0.0, float(v[top]))
        raised += R._held(t, v >= 4.905)
        high += R._held(t, v >= 9.81)
        c = f.log.get("PX4V", "Clip", inst=i)
        if c and (n := int(np.maximum(np.diff(c["Clip"][A.inside(c["t"], f.window)]), 0).sum())):
            evidence.append((f"IMU {i + 1}: hit its measuring limit {n} times", None, f"PX4V[{i}].Clip"))
    if peak is None:
        return R.insufficient("There are no vibration records during the flight.", "PX4V.Acc while flying")
    limits = [("Raised from", 4.905, "m/s²", "PX4 Flight Review, orange band", REVIEW),
              ("High from", 9.81, "m/s²", "PX4 Flight Review, red band", REVIEW),
              ("Must be reached for at least, out of every 4 s", 2, "s", R.OURS, None)]
    check = ["Check propellers for damage and balance them.",
             "Check that the flight controller mount is secure and no cable pulls on it.",
             "Look for loose arms, screws and landing gear."]
    if raised or high:
        return R.Result("critical" if high else "warning",
                        "Vibration was high. The autopilot may misjudge its position and height when this happens." if high
                        else "Vibration was raised for part of the flight.",
                        f"Highest {peak:.1f} m/s². The metric is the filtered change between accelerometer samples.", "high",
                        evidence, limits,
                        R._merge(high or raised), check, [partly] if partly else [])
    if partly:
        return R.insufficient("Nothing wrong was found, but the records cover only part of the flight.", partly)
    if peak >= 4.905:
        return R.Result("information", "Vibration had short peaks, but did not stay high. A hard landing can cause this.",
                        f"Highest {peak:.1f} m/s², never raised for 2 s out of 4.", "medium", evidence, limits,
                        inspection=check[:1])
    return R.Result("normal", "Vibration stayed in the range that Flight Review shows as good.", f"Highest {peak:.1f} m/s².",
                    "high", evidence, limits)


@rule("PX4-BAT-001", "Battery level against your limits", "battery", ("BAT.RemPct", "BAT_LOW_THR", "BAT_CRIT_THR"), "%", 0.0,
      SAFETY_DOC, "px4_battery")
def battery(f):
    """PX4 estimates the remaining charge. The estimate is only as good as the cell count, voltage and capacity settings."""
    limits = [(n, v * 100, "%", f"{p}, {R.YOURS}", SAFETY_DOC) for n, p in
              (("Low battery", "BAT_LOW_THR"), ("Critical battery", "BAT_CRIT_THR"), ("Emergency", "BAT_EMERGEN_THR"))
              if 0 < (v := f.param(p) or 0) < 1]
    found = [(i, x) for i in range(4) if (x := f.log.get("BAT", "RemPct", inst=i))]
    if not found:
        return R.insufficient("This log has no estimate of the remaining battery charge.", "BAT.RemPct")
    if not limits:
        return R.insufficient("The battery limits of this vehicle are not in the log, so the charge cannot be judged.",
                              "BAT_LOW_THR and BAT_CRIT_THR")
    low, crit = f.param("BAT_LOW_THR") or 0, f.param("BAT_CRIT_THR") or 0
    evidence, lowest, under, partly = [], None, [], None
    for i, x in found:
        k = A.inside(x["t"], f.window) & np.isfinite(x["RemPct"])
        t, v = x["t"][k], x["RemPct"][k].astype(float)
        if len(v) < 2:
            continue
        partly = partly or _partly(t, f.window, "BAT.RemPct")
        top = int(v.argmin())
        evidence.append((f"Battery {i + 1}: lowest {v[top]:.1f} % remaining", t[top], f"BAT[{i}].RemPct"))
        lowest = min(v[top], 100.0 if lowest is None else lowest)
        under += incidents.joined(A.spans(t, v < 100 * max(low, crit)), 10.0)  # the estimate moves with the load
    if lowest is None:
        return R.insufficient("There are no battery records during the flight.", "BAT.RemPct while flying")
    check = ["Charge the battery fully and check each cell.",
             "Check the battery settings: number of cells, voltages and capacity.",
             "Land earlier, or use a larger battery."]
    technical = f"Lowest estimate {lowest:.1f} %. PX4 compares the same estimate with these limits."
    for limit, status, text in ((crit, "critical", "The battery charge went below your critical limit."),
                                (low, "warning", "The battery charge went below your low limit.")):
        if lowest < 100 * limit:
            return R.Result(status, text, technical, "medium", evidence, limits, R._merge(under), check, [partly] if partly
                            else [])
    if partly:
        return R.insufficient("The battery stayed above your limits where it was recorded, but part of the flight is missing.",
                              partly)
    return R.Result("normal", "The battery charge stayed above the limits set on this vehicle.", technical, "medium", evidence,
                    limits)


def _lossy(f) -> bool:
    return f.log.lossy


@rule("PX4-FS-001", "Failsafes (PX4)", "failsafe", ("FSAF.On", "MSG"), "", 0.0, SAFETY_DOC, "altitude",
      version="1.1", any_length=True)
def failsafes(f):
    """Counts failsafes recorded while armed. The conditions listed were set at that moment; they are not a proven cause."""
    hits = f.while_armed("failsafe")
    if hits:
        severe = any(e["status"] == "critical" for e in hits)
        return R.Result("critical" if severe else "warning",
                        "The autopilot reported a failsafe.", f"{len(hits)} failsafe records.", "high",
                        [(": ".join(filter(None, (e["title"], e["detail"]))), e["t"], e["source"]) for e in hits[:12]],
                        inspection=["Find out why the failsafe triggered before the next flight."])
    if (n := sum(bool(m) and m[1] in LEVELS[:5] for e in f.while_armed() if (m := UNEXPLAINED.match(e["title"])))):
        return R.insufficient(f"This log has no description of {n} of its PX4 events of warning level or worse. One may be a failsafe.",
                              "the descriptions of the PX4 events")
    x = f.log.get("FSAF", "On")
    if not x:
        return R.insufficient("This log does not record the failsafe state. No failsafe message was found.", "FSAF.On")
    if _lossy(f):
        return R.insufficient("No failsafe was seen, but a telemetry log can miss one.", "the flight controller's own log")
    if (partly := _partly(x["t"], f.armed or f.window, "FSAF.On")):
        return R.insufficient("No failsafe was found, but the records cover only part of the flight.", partly)
    old = _version(f) < (1, 14)
    return R.Result("normal", "No failsafe was recorded while the vehicle was armed.",
                    "The failsafe flag stayed off and no failsafe message was logged."
                    + (" In PX4 before 1.14 the flag does not cover battery actions; those were only looked for in the messages."
                       if old else ""),
                    "medium" if old else "high")


@rule("PX4-FLT-001", "Loss of control, kill switch and termination", "flight", ("FDET.Bits", "MSG"), "", 0.0,
      CODE + "src/modules/commander/failure_detector/FailureDetector.cpp", "altitude", version="1.1", any_length=True)
def loss_of_control(f):
    """PX4 has no crash check. Its failure detector watches the roll and pitch angle, so other crashes do not appear here."""
    hits = [e for e in f.while_armed() if e["kind"] == "crash" or e["title"].startswith("Failure detector: ")
            or e["kind"] in ("event", "message") and STOP_TEXT.search(e["title"])]
    if hits:
        return R.Result("critical",
                        "The autopilot recorded a loss of control, a detected failure or an order to stop the motors while armed.",
                        "This is what PX4 recorded. It is the result, not the cause. "
                        "A pilot can also use the kill switch after a normal landing.",
                        "high", [(e["title"], e["t"], e["source"]) for e in hits[:10]],
                        intervals=[(max(0, e["t"] - 10), e["t"]) for e in hits[:5]],
                        inspection=["Do not fly again before a full inspection.",
                                    "Check propellers, motors, arms and all connectors.",
                                    "Review the ten seconds before the event in the altitude, roll and pitch graphs."])
    x = f.log.get("FDET", "Bits")
    if not x:
        return R.insufficient("This log does not record PX4's failure detector, so a loss of control cannot be ruled out.",
                              "FDET.Bits")
    if (partly := _partly(x["t"], f.armed or f.window, "FDET.Bits")):
        return R.insufficient("No loss of control was recorded, but the records cover only part of the flight.", partly)
    if not any((f.param(n) or 0) > 0 for n in ("FD_FAIL_R", "FD_FAIL_P", "FD_TILT_ERROR")):  # the last one from version 1.18
        return R.insufficient("The angle limits of PX4's failure detector are off or not in the log, "
                              "so a loss of control cannot be ruled out.",
                              "FD_FAIL_R and FD_FAIL_P, or FD_TILT_ERROR")
    return R.Result("normal", "The autopilot did not record a loss of control.",
                    "The failure detector stayed clear. This does not prove that there was no crash.",
                    "medium")


@rule("PX4-ERR-001", "Errors reported by PX4", "sensors", ("MSG",), "", 0.0, LOGGING_DOC, None, version="1.1",
      any_length=True)
def errors(f):
    """Uses the level that PX4 gave each message. Some error level messages have no effect on the flight."""
    hits = f.while_armed("error")
    hits = [e for e in hits if not e["title"].startswith("Failure detector: ")]
    evidence = [(e["title"], e["t"], e["source"]) for e in hits[:12]]
    if any(e["status"] == "warning" for e in hits):
        return R.Result("warning",
                        "PX4 reported a critical problem while armed. Read the messages below.",
                        f"{len(hits)} messages of error level or worse.",
                        "high", evidence, inspection=["Look up each message and resolve it before the next flight."])
    if hits:
        return R.Result("information", "PX4 logged error messages while armed. Not all of them matter for the flight.",
                        f"{len(hits)} messages of error level.", "medium", evidence)
    if _lossy(f) or not f.log.messages:
        return R.insufficient("No error message was found, but this log may not contain all messages.", "a complete message log")
    return R.Result("normal", "PX4 logged no error messages while armed.", "No message of error level or worse.", "high")


@rule("PX4-LOG-001", "Logging dropouts", "log", ("DROP.Ms",), "ms", 0.0, LOGGING_DOC, None, needs_flight=False)
def dropouts(f):
    """PX4 notes how long it could not write. Very short dropouts are common and have little effect on the results."""
    if _lossy(f):
        return R.insufficient("A telemetry log does not record write dropouts.", "the flight controller's own log")
    x = f.log.get("DROP", "Ms")
    if not x:
        return R.Result("normal", "PX4 did not lose any records while writing the log.", "The log has no dropout marks.", "high")
    ms = x["Ms"]
    k, total = int(ms.argmax()), float(ms.sum()) / 1000
    share = total / max(f.duration, 1e-3)
    evidence = [(f"{len(ms):,} dropouts, {total:.2f} s in total ({share:.1%} of the log)", None, "DROP.Ms"),
                (f"Longest dropout {ms[k]:.0f} ms", x["t"][k], "DROP.Ms")]
    limits = [("Longest dropout", 1000, "ms", R.OURS, None), ("Share of the log", 1, "%", R.OURS, None)]
    bad = ms[k] >= 1000 or share >= 0.01
    return R.Result("warning" if bad else "information",
                    "PX4 could not write part of the log. Short events may be missing." if bad
                    else "PX4 lost a few records while writing the log.",
                    "A slow memory card or a high logging rate can cause this.",
                    "high", evidence, limits, inspection=["Use a faster memory card, or log fewer topics."] if bad else [])
