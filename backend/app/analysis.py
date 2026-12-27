"""Deterministic analysis of one log: what was recorded, before any diagnosis (see rules.py)."""
import re
from datetime import UTC, datetime, timedelta

import numpy as np

from . import __version__, control, ekf, gps, incidents, mission, motors, px4, spectrum
from .ardupilot import (EVENT_WARNINGS, EVENTS, FAILSAFE_REASONS, FAILSAFES, MODES, REASONS, SEVERE, SUBSYSTEMS,
                        error_text, resolved)
from .parsers import Log, LogError
from .parsers.dataflash import as_text

FIRMWARE = re.compile(r"(ArduCopter|ArduPlane|ArduRover|APM:Rover|APM:Copter|Rover|ArduSub|Blimp)\s+"
                      r"(V\d\S*)(?:\s+\((\w+)\))?")
FAMILY = {"APM:Copter": "ArduCopter", "ArduRover": "Rover", "APM:Rover": "Rover"}
# ArduPlane reports these as text only, not in ERR (events.cpp and is_flying.cpp).
PLANE_FAILSAFE = re.compile(r"^(?!PreArm|Arm:).*failsafe(?:[ .-]+(?:(?:short|long) event )?on\b|: switched)", re.I)
PLANE_CRASH = re.compile(r"^(?:crash|hard landing) detected", re.I)
BOARD = re.compile(r"^(\S.*?) [0-9A-F]{8} [0-9A-F]{8} [0-9A-F]{8}$")
ENOUGH = 0.9  # share of the time that must have records before it counts as covered
MAX_EVENTS = 2000
BARE = re.compile(r"([A-Z][A-Z0-9]{1,3})(\[\d\])?(?:\.([A-Za-z]\w*))?")  # a record, or one field of it
RECORD = re.compile(r"\b([A-Z][A-Z0-9]{1,4})(\[\d\])?\.([A-Za-z]\w*)")
MAX_TRACK_POINTS = 5000
MAX_FLIGHTS = 500  # armed or airborne periods in one log


def spans(t, mask, min_duration=0.0) -> list[tuple[float, float]]:
    """Time ranges where `mask` stays true, broken wherever samples stop arriving."""
    if not len(t):
        return []
    gap = max(1.0, 5 * float(np.median(np.diff(t)))) if len(t) > 1 else 1.0
    out, start = [], None
    m = np.asarray(mask, bool)
    edges = np.flatnonzero(np.diff(m) | (np.diff(t) > gap)) + 1
    for part in np.split(np.arange(len(t)), edges):
        if m[part[0]] and t[part[-1]] - t[part[0]] >= min_duration:
            out.append((float(t[part[0]]), float(t[part[-1]])))
    return out


def inside(t, ranges):
    """Which times fall in `ranges`, which must be in order and not overlap."""
    if not len(ranges):
        return np.zeros(len(t), bool)
    a, b = np.array(ranges, float).T
    i = np.searchsorted(a, t, "right") - 1
    return (i >= 0) & (t <= b[i])


def between(t, a, b) -> slice:
    """The part of sorted times `t` from a to b. Much cheaper than a mask when called for many ranges."""
    return slice(np.searchsorted(t, a, "left"), np.searchsorted(t, b, "right"))


def overlap(x, y) -> list[tuple[float, float]]:
    """Common parts of two lists of ordered ranges."""
    out, i, j = [], 0, 0
    while i < len(x) and j < len(y):
        a, b = max(x[i][0], y[j][0]), min(x[i][1], y[j][1])
        if b > a:
            out.append((a, b))
        if x[i][1] < y[j][1]:
            i += 1
        else:
            j += 1
    return out


def covered(t, ranges) -> float:
    """Share of `ranges` in which samples kept arriving, from 0 to 1."""
    total = sum(b - a for a, b in ranges)
    if not inside(t, ranges).any() or total <= 0:
        return 0.0
    gap = max(1.0, 5 * float(np.median(np.diff(t)))) if len(t) > 1 else 1.0
    steps = np.concatenate([np.diff(np.concatenate([[a], t[between(t, a, b)], [b]])) for a, b in ranges])
    return float(steps[steps <= gap].sum() / total)


def transitions(t, on) -> list[tuple[float, bool]]:
    """State changes of a recorded flag. A hole in the records does not change the state."""
    k = np.flatnonzero(np.diff(on)) + 1
    return [(0.0, bool(on[0])), *((float(t[i]), bool(on[i])) for i in k)]


def held(t, on, ranges) -> float:
    """Seconds in `ranges` for which a sampled condition was true. Each sample counts until the next one, but not across a hole."""
    if not len(t):
        return 0.0
    step = float(np.median(np.diff(t))) if len(t) > 1 else 0.0
    seconds = 0.0
    for a, b in ranges:
        k = between(t, a, b)
        dt = np.diff(np.append(t[k], b))
        seconds += float(np.where(dt > max(1.0, 5 * step), step, dt)[np.asarray(on, bool)[k]].sum())
    return seconds


def nearest(t_ref, v_ref, t, tolerance=0.5):
    """Recorded value closest in time to each `t`, or NaN if none is within `tolerance` seconds."""
    if not len(t_ref):
        return np.full(len(t), np.nan)
    i = np.clip(np.searchsorted(t_ref, t), 1, max(len(t_ref) - 1, 1))
    i = np.where(np.abs(t_ref[i - 1] - t) <= np.abs(t_ref[np.minimum(i, len(t_ref) - 1)] - t), i - 1,
                 np.minimum(i, len(t_ref) - 1))
    return np.where(np.abs(t_ref[i] - t) <= tolerance, np.asarray(v_ref, float)[i], np.nan)


def distance_m(lat1, lon1, lat2, lon2):
    la1, lo1, la2, lo2 = map(np.radians, (lat1, lon1, lat2, lon2))
    a = np.sin((la2 - la1) / 2) ** 2 + np.cos(la1) * np.cos(la2) * np.sin((lo2 - lo1) / 2) ** 2
    return 2 * 6371008.8 * np.arcsin(np.sqrt(np.clip(a, 0, 1)))


def clock(t: float) -> str:
    return f"{int(t // 60)}:{t % 60:04.1f}"


class Flight:
    """Everything the rules, charts and report need, derived once from a Log."""

    def __init__(self, log: Log):
        self.log, self.params, self.duration = log, log.params, log.duration
        self.channels: dict[str, dict] = {}
        self._identify()
        self._arming()
        self.warnings = self._params_in_force()
        self._gps()
        self._build_channels()
        for module in (ekf, motors, px4, control):
            module.channels(self)
        self.modes = self._modes()
        self.events = self._events()

    def param(self, *names):
        return next((self.params[n] for n in names if n in self.params), None)

    def _params_in_force(self) -> list[str]:
        """Judge the flight by the settings it started with, not by changes made later."""
        p = self.log.get("PARM", "Name", "Value")
        if not p or not self.armed:
            return []
        first: dict[str, float] = {}
        for t, n, v in zip(p["t"].tolist(), as_text(p["Name"]), p["Value"].tolist()):
            if np.isfinite(v) and (t <= self.armed[0][0] or n not in first):
                first[n] = float(v)
        self.params = {**self.log.params, **first}
        late = sorted(n for n, v in first.items() if self.log.params.get(n, v) != v and not n.startswith("STAT_"))
        if not late:
            return []
        more = f" and {len(late) - 10} more" if len(late) > 10 else ""
        return [f"Parameters changed after the first arming: {', '.join(late[:10])}{more}. "
                "The checks use the values from the first arming."]

    # --- identity -------------------------------------------------------------------------

    def _identify(self):
        texts = [s for _, s in self.log.messages]
        ver = self.log.get("VER", "FWS")
        if ver:
            texts.insert(0, ver["FWS"][0].split(b"\0")[0].decode("utf-8", "replace")
                         if isinstance(ver["FWS"][0], bytes) else str(ver["FWS"][0]))
        hits = [m for m in map(FIRMWARE.search, texts) if m]
        hit = next((m for m in hits if m[3]), hits[0] if hits else None)  # prefer the one with a build hash
        self.firmware = FAMILY.get(hit[1], hit[1]) if hit else None
        self.version, self.git_hash = (hit[2][:40], hit[3]) if hit else (None, None)
        self.board = next((m[1][:60] for m in map(BOARD.match, texts) if m), None)
        if self.board is None and "APM 2" in texts:
            self.board = "APM 2"
        self.frame = next((s[7:].strip()[:60] for s in texts if s.startswith("Frame: ")), None)
        self.simulated = bool(self.log.get("SIM") or self.log.get("SIM2")
                              or any(k.startswith("SIM_") for k in self.params)
                              or (self.log.get("VER", "BT") is not None and self.log.tables["VER"]["BT"][0] == 3))
        self.vehicle = {"ArduPlane": "Fixed-wing", "Rover": "Rover", "ArduSub": "Underwater ROV",
                        "ArduCopter": "Multicopter"}.get(self.firmware)
        if self.firmware == "ArduPlane" and self.param("Q_ENABLE"):
            self.vehicle = "VTOL"
        for name, value in self.log.identity.items():
            if name != "started_at" and value is not None:
                setattr(self, name, value)
        if self.firmware == "ArduCopter" and any(k.startswith(("H_RSC", "H_SW_TYPE", "H_SWASH")) for k in self.params):
            self.vehicle = "Helicopter"

    def _arming(self):
        """Armed and airborne periods. None when the log does not say."""
        changes, state = [], self.log.lossy  # telemetry gives the state, not the moment of arming
        arm = self.log.get("ARM", "ArmState")
        ev = self.log.get("EV", "Id")
        if arm:
            changes = [(t, bool(s)) for t, s in zip(arm["t"].tolist(), arm["ArmState"].tolist())]
        elif ev:
            changes = [(t, i == 10) for t, i in zip(ev["t"].tolist(), ev["Id"].tolist()) if i in (10, 11)]
        stat = self.log.get("STAT", "Armed")
        if changes and not changes[0][1] and stat:  # the arming itself was not logged: see when STAT first shows it
            on = stat["t"][stat["Armed"] > 0]
            if len(on) and on[0] < changes[0][0]:
                changes = [(0.0, False), (float(on[0]), True)] + changes
        if not changes and stat:
            changes, state = transitions(stat["t"], stat["Armed"] > 0), True
        self.armed = self._ranges(changes)
        self.armed_at_end = bool(changes and changes[-1][1])
        # Was the vehicle already armed, or already in the air, when the log started? Then the true start is not known.
        under_way = lambda changes, state: bool(changes) and (state if changes[0][1] else changes[0][0] > 0)
        self.under_way = {"armed": under_way(changes, state), "airborne": False}
        air = self.log.get("STAT", "isFlying")
        lifts = [(t, i == 28) for t, i in zip(ev["t"].tolist(), ev["Id"].tolist()) if i in (18, 28)] if ev else []
        if any(up for _, up in lifts):
            self.airborne, self.under_way["airborne"] = self._ranges(lifts), under_way(lifts, False)
        elif air:
            flying = transitions(air["t"], air["isFlying"] > 0)
            self.airborne, self.under_way["airborne"] = self._ranges(flying), under_way(flying, True)
        else:
            self.airborne = None
        if self.airborne and self.armed is not None:  # a vehicle is not flying once it is disarmed
            self.airborne = overlap(self.airborne, self.armed)
        if max(len(self.armed or []), len(self.airborne or [])) > MAX_FLIGHTS:
            raise LogError("This log arms or takes off more often than any real flight, so it was not analysed. It may be damaged.")
        # The window that rules look at: flight if known, else armed time.
        self.window = self.airborne or self.armed or []

    def _ranges(self, changes) -> list[tuple[float, float]] | None:
        if not changes:
            return None
        # A log that opens with "disarmed" or "landed" began in the opposite state, unless it says so at time zero.
        out, start = [], None if changes[0][1] or changes[0][0] == 0 else 0.0
        for t, on in changes:
            if on and start is None:
                start = t
            elif not on and start is not None:
                out.append((start, t))
                start = None
        if start is not None:
            out.append((start, self.duration))
        return out

    # --- GPS ------------------------------------------------------------------------------

    def _gps(self):
        self.gps = self.gpa = None
        self.fix, self.gps_gaps, self.no_fix = np.array([], bool), [], []
        self.home = self.home_source = None
        self.homes = None  # times and places of every home position recorded up to the last disarm
        g = self.log.get("GPS", "Status", "Lat", "Lng")
        if not g:
            return
        inst = 0
        if "U" in g and (g["U"] == 1).any():  # the receiver the autopilot actually used most
            ids, n = np.unique(g["I"][g["U"] == 1], return_counts=True)
            inst = ids[n.argmax()]
        elif "I" in g:
            inst = g["I"].min()
        g = self.log.get("GPS", inst=inst)
        self.gps, self.gps_inst = g, int(inst)
        self.gpa = self.log.get("GPA", inst=inst)
        t = g["t"]
        self.fix = (g["Status"] >= 3) & (np.abs(g["Lat"]) + np.abs(g["Lng"]) > 1e-6) & (np.abs(g["Lat"]) <= 90) & (np.abs(g["Lng"]) <= 180)
        if self.fix.any():
            # Before arming, waiting for a first fix is normal. From arming on, every second without one counts.
            first = min([t[self.fix][0]] + [a for a, _ in (self.armed or [])[:1]])
            step = max(1.0, 5 * float(np.median(np.diff(t)))) if len(t) > 1 else 1.0
            # Two different things: the receiver reported no fix, or no record was logged.
            self.no_fix = [(max(a, first), b) for a, b in spans(t, ~self.fix) if b > first]
            i = np.flatnonzero(np.diff(t) > step)
            holes = [(float(t[k]), float(t[k + 1])) for k in i]
            if self.armed:
                holes += [(self.armed[0][0], float(t[0])), (float(t[-1]), self.armed[-1][1])]
            self.gps_gaps = sorted((max(a, first), b) for a, b in holes if b - max(a, first) > step)
        org = self.log.get("ORGN", "Type", "Lat", "Lng")
        if org is not None and (org["Type"] == 1).any():
            k = np.flatnonzero((org["Type"] == 1) & (np.abs(org["Lat"]) > 1e-6)
                               & (np.abs(org["Lat"]) <= 90) & (np.abs(org["Lng"]) <= 180)
                               # PX4 moves home to where the vehicle landed (Commander.cpp)
                               & (org["t"] <= (self.armed[-1][1] if self.armed else np.inf)))
            if len(k):
                self.homes = org["t"][k], org["Lat"][k], org["Lng"][k]
                self.home = (float(org["Lat"][k[-1]]), float(org["Lng"][k[-1]]))
                self.home_source = "home position recorded by the autopilot at that time"
        if self.home is None and self.fix.any():
            after = self.fix & (t >= (self.armed[0][0] if self.armed else 0))
            if after.any():
                k = np.flatnonzero(after)[0]
                self.home = (float(g["Lat"][k]), float(g["Lng"][k]))
                self.home_source = "first 3D fix after arming; the log has no home position recorded before the last disarm"

    def track(self) -> dict:
        out = {"segments": [], "home": None, "takeoff": None, "landing": None,
               "outages": sorted(self.no_fix + self.gps_gaps), "waypoints": self.waypoints()}
        if self.home:
            out["home"] = {"lat": round(self.home[0], 7), "lon": round(self.home[1], 7)}
        if self.gps is None or not self.fix.any():
            return out
        g, t = self.gps, self.gps["t"]
        alt = self.channels.get("alt")
        height = nearest(alt["t"], alt["v"], t) if alt else np.full(len(t), np.nan)
        speed = g.get("Spd", np.full(len(t), np.nan))
        step = max(1, int(np.ceil(self.fix.sum() / MAX_TRACK_POINTS)))

        def num(x, nd):
            return round(float(x), nd) if np.isfinite(x) else None

        for a, b in spans(t, self.fix):
            k = np.arange(len(t))[between(t, a, b)]
            k = np.unique(np.append(k[::step], k[-1]))
            out["segments"].append([{"t": round(float(t[i]), 3), "lat": round(float(g["Lat"][i]), 7),
                                     "lon": round(float(g["Lng"][i]), 7), "alt": num(height[i], 2),
                                     "speed": num(speed[i], 2)} for i in k])
        if self.airborne:
            if not self.under_way["airborne"]:
                out["takeoff"] = self._place(self.airborne[0][0])
            if not (self.armed_at_end and self.airborne[-1][1] >= self.duration):
                out["landing"] = self._place(self.airborne[-1][1])
        return out

    def waypoints(self) -> list[dict]:
        """The items of the stored mission that have a position."""
        return [{"seq": m["seq"], "name": mission.name(m["command"]), "lat": round(m["lat"], 7), "lon": round(m["lon"], 7), "alt": m["alt"]}
                for m in mission.items(self)[0] if m["lat"] is not None]

    def _place(self, when, tolerance=1.0):
        t = self.gps["t"][self.fix]
        i = np.abs(t - when).argmin()
        if abs(t[i] - when) > tolerance:
            return None
        return {"t": round(float(when), 3), "lat": round(float(self.gps["Lat"][self.fix][i]), 7),
                "lon": round(float(self.gps["Lng"][self.fix][i]), 7)}

    # --- channels -------------------------------------------------------------------------

    def add(self, name, label, unit, source, t, v):
        v = np.asarray(v, np.float64)
        ok = np.abs(v) < 1e12  # drops NaN, infinity and corrupted numbers
        if ok.any():
            self.channels[name] = {"label": label, "unit": unit, "source": source, "t": t[ok], "v": v[ok]}

    def _build_channels(self):
        get, add = self.log.get, self.add
        if (x := get("POS", "RelHomeAlt")):
            add("alt", "Altitude", "m", "POS.RelHomeAlt", x["t"], x["RelHomeAlt"])
        elif (x := get("CTUN", "Alt")) and self.firmware != "ArduPlane":
            add("alt", "Altitude", "m", "CTUN.Alt", x["t"], x["Alt"])
        elif (x := get("GPS", "RelAlt", inst=getattr(self, "gps_inst", 0))):
            add("alt", "Altitude", "m", "GPS.RelAlt", x["t"], x["RelAlt"])
        if (x := get("BARO", "Alt", inst=0)):
            add("baro_alt", "Barometer altitude", "m", "BARO.Alt", x["t"], x["Alt"])
        elif (x := get("CTUN", "BarAlt")):
            add("baro_alt", "Barometer altitude", "m", "CTUN.BarAlt", x["t"], x["BarAlt"])
        if "alt" not in self.channels and "baro_alt" in self.channels:
            b = self.channels["baro_alt"]
            add("alt", "Altitude", "m", b["source"], b["t"], b["v"])
        if (x := get("CTUN", "DAlt")):
            target, source = x["DAlt"], "CTUN.DAlt"
            if "Alt" in x and self.channels.get("alt", {}).get("source") == "POS.RelHomeAlt":
                # CTUN counts from the EKF origin, which can be metres away from the height of home.
                home = self.channels["alt"]
                up = np.interp(x["t"], home["t"], home["v"], np.nan, np.nan) - x["Alt"]
                target, source = target + np.where(np.isfinite(nearest(home["t"], home["v"], x["t"])), up, np.nan), "CTUN.DAlt, moved to home with POS.RelHomeAlt and CTUN.Alt"
            add("alt_target", "Target altitude", "m", source, x["t"], target)

        if (x := get("ATT", "Roll", "Pitch")):
            for ax in ("Roll", "Pitch", "Yaw"):
                # Before version 3.1.1 the targets had other names. YawIn was the pilot's stick, not a target.
                target = "Des" + ax if "Des" + ax in x else "NavYaw" if ax == "Yaw" else ax + "In"
                if ax in x:
                    add(ax.lower(), ax, "°", f"ATT.{ax}", x["t"], x[ax])
                if target in x and (ax != "Yaw" or np.any(x[target])):
                    add(f"{ax.lower()}_target", f"Target {ax.lower()}", "°", f"ATT.{target}", x["t"], x[target])

        g = self.gps
        if g is not None:
            src = f"GPS[{self.gps_inst}]"
            for col, name, label, unit in (("Spd", "gps_speed", "Ground speed", "m/s"),
                                           ("Alt", "gps_alt", "GPS altitude above sea level", "m")):
                if col in g:
                    add(name, label, unit, f"{src}.{col}", g["t"][self.fix], g[col][self.fix])
            if "VZ" in g:
                add("climb", "Climb rate", "m/s", f"{src}.VZ, sign reversed", g["t"][self.fix], -g["VZ"][self.fix].astype(float))
            for col, name, label in (("NSats", "gps_sats", "Satellites"), ("HDop", "gps_hdop", "HDOP"),
                                     ("Status", "gps_status", "Fix type")):
                if col in g:
                    add(name, label, "", f"{src}.{col}", g["t"], g[col])
        if self.gpa is not None:
            for col, name, label in (("HAcc", "gps_hacc", "Horizontal accuracy"), ("VAcc", "gps_vacc", "Vertical accuracy")):
                if col in self.gpa and np.any(self.gpa[col]):
                    add(name, label, "m", f"GPA[{self.gps_inst}].{col}", self.gpa["t"], self.gpa[col])
            if "VDop" in self.gpa:
                add("gps_vdop", "VDOP", "", f"GPA[{self.gps_inst}].VDop", self.gpa["t"], self.gpa["VDop"])

        self._battery_channels()
        for col, name, label in (("Vcc", "board_volt", "Board voltage"), ("VServo", "servo_volt", "Servo rail voltage")):
            x = get("POWR", col)
            if x is not None and np.any(x[col] > 1):  # boards that cannot measure it log zero
                add(name, label, "V", f"POWR.{col}", x["t"], x[col])
        if "board_volt" not in self.channels and (x := get("BAT", "Vcc", inst=0)) and np.any(x["Vcc"] > 1):
            add("board_volt", "Board voltage", "V", "CURR.Vcc", x["t"], x["Vcc"])

        x = get("CTUN")
        col = next((c for c in ("ThO", "ThrOut") if x and c in x), None)
        if col:
            v = x[col].astype(float)
            # Plane logs percent. Copter logs 0-1, or 0-1000 before version 3.3.
            k = 1 if self.firmware == "ArduPlane" else (100 if np.nanmax(v) <= 1.5 else 0.1)
            add("throttle", "Throttle output", "%", f"CTUN.{col}", x["t"], v * k)

        for i in range(3):
            sfx = "" if i == 0 else f"_{i + 1}"
            x = get("VIBE", "VibeX", "VibeY", "VibeZ", inst=i)
            if x:
                for ax in "XYZ":
                    add(f"vibe_{ax.lower()}{sfx}", f"Vibration {ax}", "m/s²", f"VIBE[{i}].Vibe{ax}", x["t"], x[f"Vibe{ax}"])
            if x and "Clip" in x:
                add(f"clip{sfx}", f"Clipping, IMU {i + 1}", "count", f"VIBE[{i}].Clip", x["t"], x["Clip"])
            elif (y := get("VIBE", f"Clip{i}")):
                add(f"clip{sfx}", f"Clipping, IMU {i + 1}", "count", f"VIBE.Clip{i}", y["t"], y[f"Clip{i}"])
        if (x := get("IMU", "AccX", "AccY", "AccZ", inst=0)):
            for ax in "XYZ":
                add(f"acc_{ax.lower()}", f"Acceleration {ax}", "m/s²", f"IMU[0].Acc{ax}", x["t"], x[f"Acc{ax}"])

    def _battery_channels(self):
        """The first two batteries that measured a voltage. `batt_no` holds the monitor number, which also names its settings."""
        self.battery_note = "No battery records in this log."
        self.batt_no = {}
        for i in range(9):
            if len(self.batt_no) == 2:
                break
            x = self.log.get("BAT", "Volt", inst=i)
            if not x:
                continue
            n, tag, src = "batt2" if self.batt_no else "batt", f" {i + 1}" if i else "", f"BAT[{i}]"
            t, volt = x["t"], x["Volt"].astype(float)
            if not np.any(volt > 2.5):  # an unconnected input floats at a volt or so
                if not self.batt_no:
                    self.battery_note = "The log has battery records but no voltage: the battery monitor was not connected or not set up."
                continue
            self.batt_no[n] = i + 1
            self.add(f"{n}_volt", f"Battery{tag} voltage", "V", f"{src}.Volt", t, volt)
            if "VoltR" in x and np.any(x["VoltR"] > 1):
                self.add(f"{n}_volt_rest", f"Battery{tag} resting voltage (estimated)", "V", f"{src}.VoltR", t, x["VoltR"])
            # A missing current sensor logs a constant zero or -1, which must not look like "no load".
            if "Curr" in x and np.any(x["Curr"] > 0.05):
                cur = x["Curr"].astype(float)
                self.add(f"{n}_curr", f"Battery{tag} current", "A", f"{src}.Curr", t, cur)
                self.add(f"{n}_power", f"Battery{tag} power", "W", f"{src}.Volt x {src}.Curr", t, volt * cur)
                if "CurrTot" in x:
                    self.add(f"{n}_mah", f"Battery{tag} capacity used", "mAh", f"{src}.CurrTot", t, x["CurrTot"])
                if "EnrgTot" in x and np.any(x["EnrgTot"] > 0):
                    self.add(f"{n}_wh", f"Battery{tag} energy used", "Wh", f"{src}.EnrgTot", t, x["EnrgTot"])
            if "Temp" in x and np.any(x["Temp"]):
                self.add(f"{n}_temp", f"Battery{tag} temperature", "°C", f"{src}.Temp", t, x["Temp"])
        c, main = self.log.get("BCL"), self.batt_no.get("batt", 1) - 1
        self.cells = []
        if c:
            sel = c["I"] == main if "I" in c else np.ones(len(c["t"]), bool)
            for k in range(1, 13):
                v = c.get(f"V{k}")
                if v is not None and sel.any():
                    v = v[sel].astype(float) / 1000
                    v[(v < 0.5) | (v > 6)] = np.nan  # 0 or 65535 means the cell is not fitted
                    self.add(f"cell_{k}", f"Cell {k}", "V", f"BCL[{main}].V{k}", c["t"][sel], v)
                    if f"cell_{k}" in self.channels:
                        self.cells.append(v)
            self.cells_t = c["t"][sel]

    def batt_prefix(self, key="batt") -> str:
        n = self.batt_no.get(key, 1)
        return "BATT" if n == 1 else f"BATT{n}"

    def value(self, name, ranges=None):
        """(t, v) of a channel, limited to `ranges`."""
        c = self.channels.get(name)
        if c is None:
            return np.array([]), np.array([])
        if ranges is None:
            return c["t"], c["v"]
        m = inside(c["t"], ranges)
        return c["t"][m], c["v"][m]

    # --- modes and events -----------------------------------------------------------------

    def _modes(self) -> list[dict]:
        m = self.log.get("MODE", "Mode")
        if not m:
            return []
        names = MODES.get(self.firmware, {})
        # Plane and Rover numbered these reasons differently before version 4, so do not guess at them.
        known = "Rsn" in m and not (self.firmware in ("ArduPlane", "Rover") and (self.version or "").startswith(("V2", "V3")))
        out = []
        for i, t in enumerate(m["t"].tolist()):
            raw = m["Mode"][i]
            if isinstance(raw, str) and not raw.replace(".", "").isdigit():
                name = raw.replace("_", " ").title().replace("Rtl", "RTL").replace("Alt Hold", "AltHold")[:30]
            else:
                name = names.get(int(float(raw)), f"Mode {int(float(raw))}")
            rsn = int(m["Rsn"][i]) if known else None
            if out and out[-1]["name"] == name:
                continue
            if out:
                out[-1]["t1"] = t
            out.append({"t0": t, "t1": self.duration, "name": name, "reason": REASONS.get(rsn), "code": rsn})
        return out

    def _events(self) -> list[dict]:
        out = []

        def add(t, kind, status, title, detail, source, confirmed=True):
            out.append({"t": round(float(t), 3), "kind": kind, "status": status, "title": title, "detail": detail,
                        "source": source, "confirmed": confirmed})

        flips = 0
        for i, m in enumerate(self.modes):
            fs = m["code"] in FAILSAFE_REASONS
            # After some crashes the mode flips many times a second. Show that once.
            quick = i > 0 and m["t0"] - self.modes[i - 1]["t0"] < 0.25
            flips = flips + 1 if quick else 0
            if flips > 3 and not fs:
                out[-1].update(title="Mode changed repeatedly", detail=f"Rapid changes, ending in {m['name']} at {clock(m['t0'])}")
                continue
            add(m["t0"], "failsafe" if fs else "mode", "warning" if fs else "information", f"Mode: {m['name']}",
                f"Reason: {m['reason']}" if m["reason"] else "", "MODE")
        ev = self.log.get("EV", "Id")
        if ev:
            last: dict[int, tuple[float, dict]] = {}
            for t, i in zip(ev["t"].tolist(), ev["Id"].astype(int).tolist()):
                seen = last.get(i)
                if seen and t - seen[0] < 1:  # some firmware repeats an event on every loop
                    seen[1]["repeats"] = seen[1].get("repeats", 1) + 1
                    seen[1]["detail"] = f"Repeated {seen[1]['repeats']} times until {clock(t)}"
                else:
                    add(t, "arming" if i in (10, 11) else "event", "warning" if i in EVENT_WARNINGS else "information",
                        EVENTS.get(i, f"Event {i}"), "", "EV")
                    seen = (t, out[-1])
                last[i] = (t, seen[1])
        err = self.log.get("ERR", "Subsys", "ECode")
        if err:
            for t, s, c in zip(err["t"].tolist(), err["Subsys"].astype(int).tolist(), err["ECode"].astype(int).tolist()):
                status = "information" if resolved(s, c) or s == 10 else "critical" if s in SEVERE else "warning"
                add(t, "failsafe" if s in FAILSAFES else "error", status, SUBSYSTEMS.get(s, f"Subsystem {s}"),
                    error_text(s, c).capitalize(), "ERR")
                out[-1]["error"] = (s, c)
        for e in self.log.events:
            add(*(e[k] for k in ("t", "kind", "status", "title", "detail", "source")))
        plane = self.firmware == "ArduPlane"
        crashed = self.log.get("STAT", "Crash") if plane else None
        if crashed and (crashed["Crash"] > 0).any():
            add(crashed["t"][crashed["Crash"] > 0][0], "crash", "critical", "Crash or hard landing detected", "", "STAT")
        for t, text in self.log.messages:
            kind, status = (("crash", "critical") if plane and PLANE_CRASH.match(text) else
                            ("failsafe", "warning") if plane and PLANE_FAILSAFE.match(text) else ("message", "information"))
            add(t, kind, status, text[:300], "", "MSG")
        for a, b in self.no_fix:
            add(a, "gps", "warning", "No 3D GPS fix", f"The receiver reported no 3D fix until {clock(b)}", "GPS")
        for a, b in self.gps_gaps:
            add(a, "gps", "information", "GPS records missing", f"Nothing was logged until {clock(b)}. "
                "This is missing data, not proof of a GPS fault.", "GPS")
        return sorted(out, key=lambda e: e["t"])

    def while_armed(self, kind=None, source=None) -> list[dict]:
        """Recorded events while armed. An error can be logged just as the vehicle disarms, so allow one second."""
        ranges = [(a - 1, b + 1) for a, b in self.armed or [(0, self.duration)]]
        return [e for e in self.events if kind in (None, e["kind"]) and source in (None, e["source"])
                and not ("error" in e and resolved(*e["error"])) and any(a <= e["t"] <= b for a, b in ranges)]

    # --- summary metrics ------------------------------------------------------------------

    def started_at(self) -> str | None:
        if self.log.identity.get("started_at"):
            return self.log.identity["started_at"]
        g = self.gps
        if g is None or not self.fix.any():
            return None
        week = g.get("GWk", g.get("Week"))
        ms = g.get("GMS", g.get("TimeMS"))
        if week is None or ms is None:
            return None
        i = np.flatnonzero(self.fix)[0]
        if not 1000 < week[i] < 5000:
            return None
        when = datetime(1980, 1, 6, tzinfo=UTC) + timedelta(weeks=int(week[i]), milliseconds=int(ms[i]))
        leap = 18 if when >= datetime(2017, 1, 1, tzinfo=UTC) else 17 if when >= datetime(2015, 7, 1, tzinfo=UTC) else 16
        return (when - timedelta(seconds=leap + float(g["t"][i]))).isoformat(timespec="seconds")

    def metric(self, key, label, value, unit="", source="", note="", digits=1):
        if value is not None and not isinstance(value, str):
            value = round(float(value), digits) if np.isfinite(value) else None
        return {"key": key, "label": label, "value": value, "unit": unit, "source": source, "note": note}

    def _peak(self, key, label, name, how, digits=1, note="", ranges="window"):
        ranges = self.window if ranges == "window" else ranges
        c = self.channels.get(name)
        if c is None:
            return self.metric(key, label, None, note="Not recorded in this log.")
        t, v = self.value(name, ranges or None)
        if not len(v):
            return self.metric(key, label, None, c["unit"], c["source"], "Not recorded during the flight.")
        i = how(v)
        when = f"At {clock(t[i])}."
        return self.metric(key, label, v[i], c["unit"], c["source"], f"{when} {note}".strip(), digits)

    def overview(self) -> list[dict]:
        M = self.metric
        total = lambda r: sum(b - a for a, b in r)
        where = "while airborne" if self.airborne else "while armed" if self.armed else "over the whole log"
        out = [M("duration", "Log duration", self.duration, "s", "timestamps", "First to last record."),
               M("armed", "Armed duration", total(self.armed) if self.armed is not None else None, "s", "ARM / EV",
                 "" if self.armed is not None else "Arming was not recorded in this log."),
               M("airborne", "Flight duration", total(self.airborne) if self.airborne is not None else None, "s",
                 "STAT / EV", "Takeoff to landing, as detected by the autopilot." if self.airborne is not None
                 else "Takeoff and landing were not recorded in this log.")]
        out.append(self._peak("max_alt", "Maximum altitude", "alt", np.argmax, note="Above home."))
        out.append(self._peak("max_speed", "Maximum ground speed", "gps_speed", np.argmax))
        up = self._peak("max_climb", "Maximum vertical speed", "climb", lambda v: np.abs(v).argmax())
        if up["value"] is not None:
            up["note"] += " Climbing." if up["value"] > 0 else " Descending."
            up["value"] = abs(up["value"])
        out.append(up)

        dist = far = avg = None
        if self.gps is not None and self.fix.any():
            t, v = self.value("gps_speed", self.window or None)
            dt = np.diff(t)
            ok = dt <= max(1.0, 5 * float(np.median(dt))) if len(dt) else np.array([], bool)
            if ok.any():
                dist = float((((v[1:] + v[:-1]) / 2) * dt)[ok].sum())
                avg = dist / float(dt[ok].sum())
            m = self.fix & (inside(self.gps["t"], self.window) if self.window else True)
            if self.home and m.any():
                home = self.home
                if self.homes:  # each flight in the log is measured from its own home
                    i = np.maximum(np.searchsorted(self.homes[0], self.gps["t"][m], "right") - 1, 0)
                    home = self.homes[1][i], self.homes[2][i]
                far = float(distance_m(*home, self.gps["Lat"][m], self.gps["Lng"][m]).max())
        none = "No usable GPS position in this log."
        out += [M("distance", "Distance travelled", dist, "m", "integral of GPS.Spd",
                  f"Ground distance {where}. Periods without GPS are left out." if dist is not None else none, 0),
                M("max_distance", "Maximum distance from home", far, "m", "GPS.Lat, GPS.Lng" + ", ORGN" * bool(self.homes),
                  f"Home is the {self.home_source}." if far is not None else none, 0),
                M("avg_speed", "Average ground speed", avg, "m/s", "GPS.Spd", where.capitalize() + "." if avg is not None else none)]
        out.append(self._peak("max_roll", "Maximum roll", "roll", lambda v: np.abs(v).argmax()))
        out.append(self._peak("max_pitch", "Maximum pitch", "pitch", lambda v: np.abs(v).argmax()))
        out += [m for m in self.battery_metrics() if m["key"] in ("mah", "max_current", "min_volt")]
        t, v = self.value("gps_sats", self.window or None)
        out.append(M("sats", "Satellites, median", float(np.median(v)) if len(v) else None, "", "GPS.NSats",
                     f"Lowest {int(v.min())}, highest {int(v.max())}, {where}." if len(v) else none, 0))
        names = list(dict.fromkeys(m["name"] for m in self.modes))
        out.append(M("modes", "Flight modes", ", ".join(names[:10]) + (f" and {len(names) - 10} more" if len(names) > 10 else "") or None, "", "MODE", "" if names else "No mode records."))
        known = bool(self.log.get("MODE") or self.log.get("EV") or self.log.get("ERR"))
        # PX4 messages of level "error" are shown as information, but they were recorded as errors.
        warn = sum(e["status"] in ("warning", "critical") or (e["kind"], e["source"]) == ("error", "MSG") for e in self.events)
        # One failsafe can appear in several records, so count the first kind of record that has any.
        fails = next((n for s in ("ERR", "MODE", "MSG") if (n := len(self.while_armed("failsafe", s)))), 0)
        out += [M("warnings", "Recorded errors, failsafes and GPS losses", warn if known else None, "", "ERR, EV, MODE, GPS, MSG",
                  "Other text messages, even those marked as warnings, are in the timeline but not counted here." if known else "", 0),
                M("failsafes", "Failsafe events", fails if known else None, "", "ERR, MODE, MSG", "While armed." if known else "", 0)]
        return out

    def battery_metrics(self) -> list[dict]:
        M, out = self.metric, []
        has_v, has_i = "batt_volt" in self.channels, "batt_curr" in self.channels
        no_i = self.battery_note if not has_v else "No current sensor data in this log."
        t, v = self.value("batt_volt")
        out.append(M("start_volt", "Voltage at start", float(np.median(v[:5])) if len(v) else None, "V", "BAT.Volt",
                     "" if len(v) else self.battery_note, 2))
        for key, label, name, how in (("min_volt", "Minimum voltage", "batt_volt", np.argmin),
                                      ("max_current", "Maximum current", "batt_curr", np.argmax),
                                      ("max_power", "Maximum power", "batt_power", np.argmax)):
            m = self._peak(key, label, name, how, 2 if key == "min_volt" else 1)
            if name not in self.channels:
                m["note"] = self.battery_note if name == "batt_volt" else no_i
            out.append(m)
        t, i = self.value("batt_curr", self.window or None)
        out.append(M("avg_current", "Average current", float(i.mean()) if len(i) else None, "A", "BAT.Curr", "" if len(i) else no_i))
        t, q = self.value("batt_mah")
        used = float(q.max() - q[0]) if len(q) else None
        name = f"{self.batt_prefix()}_CAPACITY"
        cap = self.param(name)
        note = (NO_CHARGE if has_i else no_i) if used is None else f"Configured capacity is {cap:.0f} mAh ({name})." if cap else ""
        out.append(M("mah", "Battery capacity used", used, "mAh", "BAT.CurrTot", note, 0))
        t, e = self.value("batt_wh")
        if len(e):
            out.append(M("wh", "Energy used", float(e.max() - e[0]), "Wh", "BAT.EnrgTot"))
        else:
            t, p = self.value("batt_power")
            wh = float(np.trapezoid(p, t) / 3600) if len(p) > 1 else None
            out.append(M("wh", "Energy used", wh, "Wh", "integral of BAT.Volt x BAT.Curr", no_i if wh is None else ""))
        out.append(self._peak("max_temp", "Maximum battery temperature", "batt_temp", np.argmax))
        cells, t = self.cells, getattr(self, "cells_t", None)
        if len(cells) > 1:
            spread = np.nan_to_num(np.fmax.reduce(cells) - np.fmin.reduce(cells))  # a cell can lack values
            k = spread.argmax()
            out.append(M("cell_spread", "Largest cell difference", spread[k] * 1000, "mV", "BCL",
                         f"Highest minus lowest of {len(cells)} cells, at {clock(t[k])}.", 0))
        else:
            out.append(M("cell_spread", "Largest cell difference", None, "mV", "BCL", "Individual cell voltages were not logged."))
        return out

    def vibration_metrics(self) -> list[dict]:
        out = []
        for i in range(3):
            sfx, imu = ("" if i == 0 else f"_{i + 1}"), f"IMU {i + 1}"
            for name, label in (("vibe_x", "Peak X"), ("vibe_y", "Peak Y"), ("vibe_z", "Peak Z"), ("px4_vibe", "Peak level")):
                if f"{name}{sfx}" not in self.channels:
                    continue
                m = self._peak(f"{name}{sfx}", f"{label}, {imu}", f"{name}{sfx}", np.argmax)
                _, v = self.value(f"{name}{sfx}", self.window or None)
                if len(v):
                    m["note"] = f"{m['note']} Median {np.median(v):.1f}."
                out.append(m)
            for clip in (f"clip{sfx}", f"px4_clip{sfx}"):
                if clip in self.channels:
                    out.append(self.metric(clip, f"Clipping, {imu}", self.clips(clip)[0], "",
                                           self.channels[clip]["source"], "Times the accelerometer hit its limit.", 0))
        if not out:
            out.append(self.metric("vibe", "Vibration", None, "m/s²", "VIBE", "This log has no vibration records that can be shown."))
        return out

    def clips(self, name):
        """Increase of a clip counter during flight, with the times of each step. None without records.

        Each flight is counted on its own: handling between flights also moves the counter."""
        total, times = None, []
        t_all, v_all = self.value(name)
        for a, b in self.window or [(0.0, self.duration)]:
            t, v = (x[between(t_all, a, b)] for x in (t_all, v_all))
            if len(v) > 1:
                up = np.maximum(np.diff(v), 0)
                total = (total or 0) + int(up.sum())
                times.append(t[1:][up > 0])
        return total, np.concatenate(times) if times else np.array([])

    # --- coverage and charts --------------------------------------------------------------

    def coverage(self) -> dict:
        items = []

        def item(key, label, tables, why, t=None):
            got = next((n for n in tables if self.log.get(n)), None)
            times = t if t is not None else self.log.tables[got]["t"] if got else np.array([])
            if not len(times):
                items.append({"key": key, "label": label, "status": "missing", "detail": why})
                return
            share = covered(times, self.armed or [(0.0, self.duration)])
            ok = share >= ENOUGH
            items.append({"key": key, "label": label, "status": "available" if ok else "partial",
                          "detail": f"{len(times):,} records" + ("" if ok else f", covering {share:.0%} of the {'armed time' if self.armed else 'log'}")})

        ch = lambda n: self.channels[n]["t"] if n in self.channels else np.array([])
        item("attitude", "Attitude", ["ATT"], "No attitude records.")
        item("gps", "GPS position", ["GPS"], "No 3D GPS fix in this log.", self.gps["t"][self.fix] if self.gps is not None else np.array([]))
        item("altitude", "Altitude", [], "No altitude records.", ch("alt"))
        item("voltage", "Battery voltage", [], self.battery_note, ch("batt_volt"))
        item("current", "Battery current", [], "No current sensor data.", ch("batt_curr"))
        item("board", "Board voltage", [], "The board did not log its supply voltage.", ch("board_volt"))
        item("vibration", "Vibration", ["VIBE", "PX4V"], "No vibration records.")
        item("imu", "Accelerometer and gyro", ["IMU"], "No IMU records.")
        item("motors", "Motor outputs", ["RCOU", "MOT"], "No motor output records that this version can read.")
        item("ekf", "Position estimator (EKF)", ["XKF1", "NKF1", "EKF1"], "No estimator records.")
        for key, label, got, why in (("arming", "Arming state", self.armed is not None, "Arming was not recorded."),
                                     ("modes", "Flight modes", bool(self.modes), "No mode records."),
                                     ("params", "Parameters", bool(self.params), "No parameters in this log.")):
            items.append({"key": key, "label": label, "status": "available" if got else "missing", "detail": "Recorded" if got else why})
        points = {"available": 1.0, "partial": 0.5, "missing": 0.0}
        return {"percent": round(100 * sum(points[i["status"]] for i in items) / len(items)), "items": items}

    def charts(self) -> list[dict]:
        out = []

        def chart(id, title, group, unit, names, lines=(), kind="time"):
            names = [n for n in names if n in self.channels]
            if names and (kind == "time" or len(names) == 2):
                out.append({"id": id, "title": title, "group": group, "unit": unit, "channels": names, "kind": kind,
                            "lines": [{"value": v, "label": s, "status": st} for v, s, st in lines if v]})

        chart("altitude", "Altitude above home", "flight", "m", ["alt", "alt_target", "baro_alt"])
        chart("speed", "Ground speed", "flight", "m/s", ["gps_speed"])
        chart("climb", "Climb rate", "flight", "m/s", ["climb"])
        chart("throttle", "Throttle output", "flight", "%", ["throttle"])
        for ax in ("roll", "pitch", "yaw"):
            chart(ax, f"{ax.capitalize()}: target and actual", "attitude", "°", [f"{ax}_target", ax])
        low, crit = self.param("BATT_LOW_VOLT", "FS_BATT_VOLTAGE"), self.param("BATT_CRT_VOLT")
        chart("battery_voltage", "Battery voltage", "battery", "V", ["batt_volt", "batt_volt_rest", "batt2_volt"],
              [(low, "Low (your setting)", "warning"), (crit, "Critical (your setting)", "critical")])
        chart("battery_current", "Battery current", "battery", "A", ["batt_curr", "batt2_curr"])
        chart("battery_power", "Battery power", "battery", "W", ["batt_power", "batt2_power"])
        chart("battery_used", "Battery capacity used", "battery", "mAh", ["batt_mah", "batt2_mah"])
        chart("battery_temp", "Battery temperature", "battery", "°C", ["batt_temp", "batt2_temp"])
        chart("cells", "Cell voltages", "battery", "V", [f"cell_{k}" for k in range(1, 13)])
        self._scatter()
        chart("throttle_voltage", "Voltage against throttle", "battery", "V", ["xy_throttle", "xy_volt"], kind="scatter")
        chart("board_voltage", "Board voltage", "power", "V", ["board_volt", "servo_volt"])
        for ax, label in control.AXES:
            chart(f"rate_{ax}", f"{label} rate", "attitude", "°/s", [f"rate_{ax}", f"rate_{ax}_target"])
        limits = [(30, "May cause problems", "warning"), (60, "Usually causes problems", "critical")] if self.vehicle in VIBE_VEHICLES else []
        for i in range(3):
            sfx = "" if i == 0 else f"_{i + 1}"
            chart(f"vibration{sfx}", f"Vibration, IMU {i + 1}", "vibration", "m/s²", [f"vibe_{a}{sfx}" for a in "xyz"], limits)
        chart("clipping", "Accelerometer clipping", "vibration", "count", ["clip", "clip_2", "clip_3"])
        chart("accel", "Accelerometer, IMU 1", "vibration", "m/s²", ["acc_x", "acc_y", "acc_z"])
        chart("gps_sats", "Satellites", "gps", "", ["gps_sats"], [(12, "Low", "warning")])
        chart("gps_hdop", "GPS dilution of precision", "gps", "", ["gps_hdop", "gps_vdop"], [(2.0, "HDOP: possibly poor position", "warning")])
        chart("gps_accuracy", "GPS accuracy reported by the receiver", "gps", "m", ["gps_hacc", "gps_vacc"])
        return out + ekf.charts(self) + motors.charts(self) + px4.charts(self)

    def _scatter(self):
        """Throttle paired with each voltage sample. Both share one time base so points line up."""
        if "throttle" not in self.channels or "batt_volt" not in self.channels:
            return
        t, v = self.value("batt_volt", self.armed or None)
        th = nearest(*self.value("throttle"), t, 0.25)
        ok = np.isfinite(th)
        self.add("xy_throttle", "Throttle output", "%", self.channels["throttle"]["source"], t[ok], th[ok])
        self.add("xy_volt", "Battery voltage", "V", self.channels["batt_volt"]["source"], t[ok], v[ok])

    def sensors(self) -> list[dict]:
        out = []
        for table, name in (("IMU", "IMU"), ("BARO", "Barometer"), ("MAG", "Compass"), ("GPS", "GPS"),
                            ("ARSP", "Airspeed"), ("RFND", "Rangefinder"), ("BAT", "Battery monitor"), ("ESC", "ESC telemetry")):
            tb = self.log.get(table)
            if tb:
                n = len(np.unique(tb["I"])) if "I" in tb else 1
                out.append({"name": name, "detail": f"{n} logged"})
        return out


NO_CHARGE = "The log has the current but no record of the charge used."
VIBE_VEHICLES = ("Multicopter", "Helicopter", "VTOL", "Fixed-wing")
LIMITATIONS = [
    "This is a diagnostic aid, not an airworthiness or safety certification.",
    "Only recorded data is analysed. Damage, wear and faults that no sensor logged cannot be seen here.",
    "Causes suggested by a finding are possibilities to inspect, not conclusions.",
    "The control figures compare recorded targets with recorded movement. They are not PID tuning advice.",
]


def relabel(x, origin: dict[str, str], key=None):
    """Show the record names of the uploaded format instead of the internal ones."""
    if isinstance(x, dict):
        return {k: v if k in ("parameters", "message_counts") else relabel(v, origin, k) for k, v in x.items()}
    if isinstance(x, list):
        return [relabel(v, origin, key) for v in x]
    if isinstance(x, str) and key == "source":
        # A name that has no counterpart in the uploaded file is dropped, so that nobody looks for it there.
        parts = [(p, BARE.fullmatch(p)) for p in re.split(r", | / | to ", x)]
        name = lambda m: origin.get(f"{m[1]}.{m[3]}" if m[3] else m[1])
        m = RECORD.fullmatch(x)
        if m and m[2] and (exact := origin.get(x)):  # a second receiver can come from another message, which then needs no number
            return exact + (m[2] if exact == origin.get(f"{m[1]}.{m[3]}") and m[2] != "[0]" else "")
        x = ", ".join(dict.fromkeys(name(m) + (m[2] or "") if m else p for p, m in parts if not m or name(m)))
    if isinstance(x, str) and key in ("source", "technical", "note", "missing", "simple", "detail", "text", "output"):
        return RECORD.sub(lambda m: origin.get(m[1] + "." + m[3], origin.get(m[1], m[1]) + "." + m[3]) + (m[2] or ""), x)
    return x


def analyse(log: Log) -> tuple[dict, dict]:
    """The full analysis (see frontend/src/lib/types.ts) and the time series behind it."""
    from . import performance
    from .rules import evaluate, score

    f = Flight(log)
    charts = f.charts()
    findings = evaluate(f)
    events = f.events + [
        {"t": round(a, 3), "kind": "detected", "status": r["status"], "title": r["name"],
         "detail": f"Until {clock(b)}" if b > a else "", "source": f"rule {r['rule_id']}", "confirmed": False}
        for r in findings if r["status"] in ("warning", "critical") and r["rule_id"] in DETECTED for a, b in r["intervals"][:20]]
    events.sort(key=lambda e: e["t"])
    warnings = log.warnings + f.warnings
    if f.vehicle in ("Multicopter", "Helicopter", "Fixed-wing", "VTOL") and f.window and "alt" in f.channels \
            and incidents.descent_limit(f)[0] is None:
        warnings.append("No verified descent limit is known for this vehicle, so a sudden loss of altitude is only looked for "
                        "while control was lost.")
    if len(events) > MAX_EVENTS:  # drop plain messages first, never warnings
        keep = {id(e) for e in sorted(events, key=lambda e: e["status"] == "information")[:MAX_EVENTS]}
        warnings.append(f"The timeline shows {MAX_EVENTS:,} of {len(events):,} entries. All warnings are included.")
        events = [e for e in events if id(e) in keep]
    result = {
        "engine_version": __version__,
        "source": {
            "format": log.format, "simulated": f.simulated, "firmware": f.firmware, "firmware_version": f.version,
            "firmware_hash": f.git_hash, "board": f.board, "vehicle_type": f.vehicle, "frame": f.frame,
            "started_at": f.started_at(), "sensors": f.sensors(), "message_counts": log.counts, "warnings": warnings},
        "duration_s": round(f.duration, 3),
        "overview": f.overview(),
        "score": score(findings, f),
        "coverage": f.coverage(),
        "findings": findings,
        "events": [{k: e[k] for k in ("t", "kind", "status", "title", "detail", "source", "confirmed")} for e in events],
        "modes": [{k: m[k] for k in ("t0", "t1", "name", "reason")} for m in f.modes],
        "track": f.track(),
        "battery": f.battery_metrics(),
        "vibration": f.vibration_metrics(),
        "ekf": ekf.metrics(f),
        "motors": motors.summary(f),
        "spectrum": spectrum.analyse(f),
        "incidents": incidents.investigate(f, findings, events),
        "mission": mission.summary(f),
        "gps": gps.metrics(f),
        "control": control.metrics(f),
        "performance": {**performance.periods(f), **performance.measure(f, findings)},
        "charts": charts,
        "channels": {n: {"label": c["label"], "unit": c["unit"], "source": c["source"], "count": len(c["t"]),
                         "rate_hz": round((len(c["t"]) - 1) / np.ptp(c["t"]), 2) if len(c["t"]) > 1 and np.ptp(c["t"]) else 0.0}
                     for n, c in f.channels.items()},
        "parameters": dict(sorted(f.params.items())),
        "limitations": LIMITATIONS,
    }
    if log.origin:
        result = relabel(result, {"MSG": "STATUSTEXT" if log.lossy else "logged message"} | log.origin)
    return result, {n: (c["t"], c["v"]) for n, c in f.channels.items()}


DETECTED = {"VIB-001", "BAT-001", "GPS-002", "GPS-003", "PWR-002", "EKF-001", "EKF-004", "EKF-005", "MOT-001", "MOT-005",
            "PX4-VIB-001", "PX4-BAT-001"}  # measured by a rule, not logged as an event
