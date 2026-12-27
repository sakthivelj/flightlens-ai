"""The mission stored in the autopilot and, when it was flown, how close the vehicle came to each item.

The result holds no coordinates: positions stay in `track`, which the export makes anonymous.
"""
import re

import numpy as np

from . import analysis as A

# MAV_CMD, https://mavlink.io/en/messages/common.html#mav_commands
COMMANDS = {16: "Waypoint", 17: "Loiter", 18: "Loiter turns", 19: "Loiter time", 20: "Return to launch", 21: "Land", 22: "Takeoff",
            31: "Loiter to altitude", 82: "Spline waypoint", 83: "Wait for altitude", 84: "VTOL takeoff", 85: "VTOL land", 92: "Guided control",
            93: "Delay", 94: "Place payload", 112: "Wait", 114: "Wait for distance", 115: "Turn to heading", 177: "Jump to item",
            178: "Change speed", 179: "Set home", 181: "Set relay", 183: "Set servo", 184: "Repeat servo", 189: "Start of landing sequence",
            195: "Region of interest", 197: "End region of interest", 201: "Region of interest", 203: "Camera control", 205: "Gimbal control",
            206: "Camera trigger distance", 207: "Geofence", 208: "Parachute", 211: "Gripper", 530: "Set camera mode",
            2000: "Start taking photos", 2001: "Stop taking photos", 2500: "Start video", 2501: "Stop video", 3000: "VTOL transition"}
LOOK_AT = (195, 201)  # a place to look at, not to fly to
MODES = {"Auto", "Mission"}
STARTED = re.compile(r"^Mission: (\d{1,4}) ")  # ArduPilot, AP_Mission.cpp
FRAMES = {0: "above sea level", 5: "above sea level", 3: "above home", 6: "above home", 10: "above terrain", 11: "above terrain"}
FAR = 50_000  # m; a stored mission from another place


def name(command: int) -> str:
    return COMMANDS.get(command, f"Command {command}")


def items(f) -> tuple[list[dict], float]:
    """The last mission that was written to the log, one entry for each item, with the times when it was logged again.

    Also the time from which this mission counts: 0, or later when another one was stored before it."""
    c = f.log.get("CMD", "CNum", "CId", "Lat", "Lng")
    if not c:
        return [], 0.0
    t, seq = c["t"], c["CNum"].astype(float)
    get = lambda k, i: float(c[k][i]) if k in c and np.isfinite(c[k][i]) else None
    cut = f.armed[-1][1] if f.armed else np.inf  # a mission stored after the last flight was not flown in it

    def entry(i, n):
        lat, lon = float(c["Lat"][i]), float(c["Lng"][i])
        there = abs(lat) + abs(lon) > 1e-6 and abs(lat) <= 90 and abs(lon) <= 180
        frame = get("Frame", i)
        return {"seq": n, "command": int(c["CId"][i]), "lat": lat if there else None, "lon": lon if there else None, "alt": get("Alt", i),
                "frame": int(frame) if frame is not None else None, "p1": get("Prm1", i), "p2": get("Prm2", i)}

    def read(a, b):
        """The newest record of each item wins. It keeps the times of the older ones."""
        out: dict[int, dict] = {}
        for i in range(a, b):
            n = int(seq[i]) if np.isfinite(seq[i]) else 0
            if not 0 < n <= 1000 or not np.isfinite(c["CId"][i]):
                continue
            old = out.get(n)
            out[n] = {**entry(i, n), "t": old["t"] if old else float(t[i]), "again": old["again"] + [float(t[i])] if old else []}
        return out

    # Where a mission begins. ArduPilot writes all items from item 0 (home). PX4 counts its missions, and writes an item when it starts.
    if "Plan" in c:
        begin = np.flatnonzero(np.append(True, np.diff(c["Plan"].astype(float)) != 0))
    else:
        begin = np.flatnonzero(seq == 0)
        if len(begin) and begin[0] > 0:
            begin = np.append(0, begin)
    if not len(begin):
        begin = np.array([0])
    ends = np.append(begin[1:], len(seq))
    k = max(np.flatnonzero(t[begin] <= cut), default=len(begin) - 1)
    plan = read(begin[k], ends[k])
    since = 0.0
    if not f.log.lossy:  # telemetry shows when a mission was sent, not when it was stored
        same = lambda p: {n: {x: y for x, y in m.items() if x not in ("t", "again")} for n, m in p.items()}
        while k and (before := read(begin[k - 1], ends[k - 1])) and same(before) == same(plan):
            for n, m in before.items():  # the same mission, written again
                m["again"] += plan[n]["again"]
            plan, k = before, k - 1
        since = float(t[begin[k]]) if any(read(begin[j], ends[j]) for j in range(k)) else 0.0
    return [plan[n] for n in sorted(plan)], since


def _detail(m) -> str:
    p1, p2 = m["p1"], m["p2"]
    match m["command"]:
        case 16 | 82 if p1:
            return f"Wait {p1:g} s"
        case 18 if p1:
            return f"{p1:g} turns"
        case 19 | 93 | 112 if p1:
            return f"{p1:g} s"
        case 114 if p1:
            return f"{p1:g} m"
        case 178 if p2 is not None and p2 > 0:
            return f"{p2:g} m/s"
        case 177 if p1 is not None and p2 is not None:
            return f"To item {p1:.0f}, " + ("without end" if p2 < 0 else "once" if p2 == 1 else f"{p2:.0f} times")
    return ""


def _closest(f, m, flown) -> dict | None:
    """The smallest horizontal distance between the recorded path in mission mode and an item."""
    t, lat, lon = f.gps["t"][f.fix], f.gps["Lat"][f.fix].astype(float), f.gps["Lng"][f.fix].astype(float)
    k = 111_319.49
    x = ((lon - m["lon"] + 540) % 360 - 180) * k * np.cos(np.radians(m["lat"]))
    y = (lat - m["lat"]) * k
    gap = max(1.0, 5 * float(np.median(np.diff(t)))) if len(t) > 1 else 1.0
    best = None
    for a, b in flown:
        s = A.between(t, a, b)
        px, py, pt = x[s], y[s], t[s]
        if len(px) < 2:
            continue
        dx, dy, dt = np.diff(px), np.diff(py), np.diff(pt)
        length = dx * dx + dy * dy
        with np.errstate(all="ignore"):
            u = np.where((length > 0) & (dt <= gap), np.clip(-(px[:-1] * dx + py[:-1] * dy) / length, 0, 1), 0)  # never between two far samples
        d = np.hypot(px[:-1] + u * dx, py[:-1] + u * dy)
        d, at = np.append(d, np.hypot(px[-1], py[-1])), np.append(pt[:-1] + u * dt, pt[-1])
        i = d.argmin()
        if best is None or d[i] < best["m"]:
            best = {"t": round(float(at[i]), 3), "m": round(float(d[i]), 1)}
    return best if best and best["m"] < FAR else None


def summary(f) -> dict:
    M, (plan, since) = f.metric, items(f)
    periods = f.airborne if f.airborne is not None else f.armed
    auto = [(m["t0"], m["t1"]) for m in f.modes if m["name"] in MODES]
    earlier = bool(A.overlap(auto, A.overlap(periods or [], [(0.0, since)])))
    auto = [(max(a, since), b) for a, b in auto if b > since]
    flown = A.overlap(auto, periods or [])
    active = A.overlap(auto, f.armed or periods or [])  # the takeoff item starts on the ground
    px4_log = f.log.autopilot == "PX4" and not f.log.lossy  # it logs an item when the vehicle starts it
    started: dict[int, list[float]] = {m["seq"]: ([m["t"]] if px4_log else []) + [
        t for t in m["again"] if px4_log or not f.log.lossy and A.inside(np.array([t]), active)[0]] for m in plan}  # in telemetry, it was only sent again
    for t, text in f.log.messages:
        if t >= since and (hit := STARTED.match(text)) and (n := int(hit[1])) in started and not any(abs(t - s) < 2 for s in started[n]):
            started[n].append(t)

    missed = f.log.lossy and not flown  # a mode that telemetry did not receive proves nothing
    known = bool(f.modes) and periods is not None and not missed
    if not plan:
        note = "This log contains no mission items." + (" The vehicle did fly in mission mode, so the plan itself is missing from the log." if flown else "")
    elif flown:
        note = ""
    elif known:
        note = "A mission was stored in the autopilot, but the vehicle did not fly it: no mission mode was recorded in flight."
    elif missed and f.modes:
        note = "A mission was stored in the autopilot. No mission mode was received. Telemetry can miss it, so this does not show that the mission was not flown."
    else:
        note = "A mission was stored in the autopilot. The log does not say whether the vehicle flew it."
    if plan and earlier:
        note = f"{note} Another mission was flown earlier in this log. It is not shown here.".strip()

    out, before, length = [], None, 0.0
    for m in plan:
        there = m["lat"] is not None and m["command"] not in LOOK_AT
        leg = None
        if there:
            if before:
                leg = float(A.distance_m(before["lat"], before["lon"], m["lat"], m["lon"]))
                length += leg
            before = m
        ref = "above home" if px4_log and m["alt"] is not None else FRAMES.get(m["frame"], "")
        out.append({"seq": m["seq"], "command": m["command"], "name": name(m["command"]), "detail": _detail(m), "position": m["lat"] is not None,
                    # Commands without a place store zero, which is not an altitude.
                    "alt": round(m["alt"], 1) if m["alt"] is not None and (m["lat"] is not None or m["command"] in (22, 84)) else None, "alt_ref": ref,
                    "leg_m": round(leg, 1) if leg is not None else None, "started": [round(t, 3) for t in sorted(started[m["seq"]])[:50]],
                    "closest": _closest(f, m, flown) if there and flown and f.gps is not None and f.fix.any() else None})

    metrics = []
    if plan:
        places = sum(m["lat"] is not None and m["command"] not in LOOK_AT for m in plan)
        heights = [m for m in out if m["alt"] is not None]
        refs = {m["alt_ref"] for m in heights}
        one = len(refs) == 1 and refs != {""}
        n = sum(bool(v) for v in started.values())
        metrics = [M("mission_items", "Mission items", len(plan), "", "CMD", f"Items with a position: {places}.", 0),
                   M("mission_length", "Planned route", length if places > 1 else None, "m", "CMD.Lat, CMD.Lng",
                     "Straight lines between the items, without jumps or the way from home." if places > 1 else "Fewer than two items have a position.", 0),
                   M("mission_height", "Highest planned altitude", max(m["alt"] for m in heights) if one else None, "m", "CMD.Alt",
                     f"{min(refs).capitalize()}." if one else "No item has an altitude." if not refs else
                     "The log does not say what the altitudes refer to." if refs == {""} else "The items use different altitude references. See the list of items.", 0),
                   M("mission_time", "Time in mission mode", sum(b - a for a, b in flown) if known else None, "s", "MODE",
                     "In flight." if known else "No mission mode was received. Telemetry can miss it." if missed and f.modes else "Modes or flight times were not recorded."),
                   M("mission_started", "Items started", n if n or (known and not flown) else None, "", "CMD, MSG",
                     "As recorded by the autopilot." if n else "The mission was not flown." if known and not flown else
                     "The log does not say when each item started.", 0)]
    return {"note": note, "known": known, "flown": [[round(a, 3), round(b, 3)] for a, b in flown], "items": out, "metrics": metrics}
