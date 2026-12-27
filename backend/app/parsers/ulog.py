"""PX4 ULog files (.ulg), old and new topic names.

pyulog reads the file. It trusts the file in several places, so it runs behind the guards in _Reader and _Limited.
Column meanings come from the msg/ folder of PX4 1.6, 1.9, 1.11, 1.13, 1.14, 1.16 and the main branch of 2026.
"""
import contextlib
import io
import json
import lzma
import os
import re
from datetime import UTC, datetime

import numpy as np
from pyulog import ULog
from pyulog.libevents_parse.parser import Parser

from .. import px4
from .log import SMOOTHED, VEHICLE_TYPES, Columns, Log, LogError, changes, degrees_from_quaternion, hold, temperature

# Topics with a state: the first record can be older than the log and is still true when the log starts.
STATES = {"vehicle_status", "vehicle_land_detected", "home_position", "failsafe_flags", "estimator_selector_status",
          "failure_detector_status"}
# Test ratio -> the measurements behind it, and the setting that switches each on: (topic, parameter, its bit).
AIDS = {"SV": (("gnss_vel", "EKF2_GPS_CTRL", 4), ("ev_vel", "EKF2_EV_CTRL", 4)),
        "SP": (("gnss_pos", "EKF2_GPS_CTRL", 1), ("ev_pos", "EKF2_EV_CTRL", 1)),
        "SM": (("mag", "", 0), ("gnss_yaw", "EKF2_GPS_CTRL", 8), ("ev_yaw", "EKF2_EV_CTRL", 8))}
TOPICS = STATES | {f"estimator_aid_src_{a[0]}" for x in AIDS.values() for a in x} | {
    "vehicle_attitude", "vehicle_attitude_setpoint", "vehicle_angular_velocity", "vehicle_rates_setpoint", "vehicle_gps_position",
    "sensor_gps", "vehicle_global_position", "vehicle_local_position", "vehicle_local_position_setpoint", "vehicle_air_data",
    "battery_status", "system_power", "sensor_combined", "vehicle_magnetometer", "actuator_outputs", "actuator_motors",
    "esc_status", "estimator_status", "estimator_status_flags",
    "estimator_local_position", "estimator_innovations", "ekf2_innovations", "vehicle_imu_status", "navigator_mission_item",
                   "event"}
MAX_FIELDS = 20_000
MAX_TEXTS = 5_000
MAX_METADATA = 16 << 20


class _Limited:
    """pyulog steps back and reads again when it meets damage. This stops a file made of nothing but damage."""

    def __init__(self, f, size: int):
        self.f, self.left, self.short, self.rest = f, 20 * size + (50 << 20), False, 0

    def read(self, n: int) -> bytes:
        data = self.f.read(n)
        self.left -= max(len(data), 16)
        if self.left < 0:
            raise LogError("The log is too damaged to read.")
        self.short = 0 < len(data) < n or (not data and self.short)  # ends in the middle of a record
        self.rest = len(data) if 0 < len(data) < n else self.rest
        return data

    def __getattr__(self, name):
        return getattr(self.f, name)


def _flat_size(name: str, formats, depth=0) -> int:
    """Number of columns of a topic, counted before pyulog expands it. A small file can ask for billions."""
    total = 0
    for kind, count, _ in formats[name].fields:
        total += max(count, 1) * (1 if kind in ULog._UNPACK_TYPES else max(1, _flat_size(kind, formats, depth + 1)))
        if total > MAX_FIELDS or depth > 8:
            raise LogError("The log describes impossibly large records, so it was not analysed.")
    return total


class _Unused:
    def __init__(self, msg_id: int):
        self.msg_id, self.message_name = msg_id, ""


class _Reader(ULog):
    lost = 0  # unreadable bytes
    fields = 0

    class _MessageData(ULog._MessageData):
        def initialize(self, data, header, subscriptions, ulog_object):
            bad = super().initialize(data, header, subscriptions, ulog_object)
            ulog_object.lost += (3 + len(data)) * bad
            return bad

    def _MessageAddLogged(self, data, header, formats):  # called by pyulog where it expects a class
        name = ULog.parse_string(data[3:])
        if name not in TOPICS:
            return _Unused(int.from_bytes(data[1:3], "little"))
        self.fields += _flat_size(name, formats)
        if self.fields > 10 * MAX_FIELDS:
            raise LogError("The log describes impossibly many records, so it was not analysed.")
        return ULog._MessageAddLogged(data, header, formats)

    def _check_packet_corruption(self, header):
        bad = super()._check_packet_corruption(header)
        self.lost += bad
        return bad

    def _find_sync(self, last_n_bytes=-1):
        before = self._file_handle.tell()
        found = super()._find_sync(last_n_bytes)
        if found:
            self.lost += max(0, self._file_handle.tell() - len(ULog.SYNC_BYTES) - before)
        return found


def parse(path) -> Log:
    with open(path, "rb") as f, contextlib.redirect_stdout(io.StringIO()):  # pyulog prints its complaints
        file = _Limited(f, os.path.getsize(path))
        try:
            u = _Reader(file, TOPICS)
        except (LogError, MemoryError):
            raise
        except Exception as e:  # pyulog can fail in many ways on a damaged file
            raise LogError(f"The log is too damaged to read ({type(e).__name__}).") from e
        texts, (events, unexplained) = _texts(u), _events(u)
    with np.errstate(all="ignore"):  # damaged numbers overflow
        log = _convert(u, texts, events, file)
    if unexplained:
        log.warnings.append(f"This log has no usable description of {unexplained:,} of its PX4 events. They are listed by number.")
    return log


# --- messages ---------------------------------------------------------------------------------


def _texts(u) -> list[tuple[int, int, str]]:
    """(microseconds, syslog level, text). Tagged messages come from a companion computer or other programs."""
    found = u.logged_messages + [m for ms in u.logged_messages_tagged.values() for m in ms]
    found.sort(key=lambda m: (m.log_level, m.timestamp))  # the worst first, in case there are too many
    out = [(m.timestamp, min(max(m.log_level - 48, 0), 7), px4.ANSI.sub("", m.message[:600])) for m in found[:MAX_TEXTS]]
    return sorted(out)


def _definitions(u) -> Parser | None:
    """Event texts stored in the log itself. pyulog would otherwise download them, which this server must never do."""
    parts = u.msg_info_multiple_dict.get("metadata_events")
    if not parts:
        return None
    raw = lzma.LZMADecompressor(memlimit=256 << 20).decompress(b"".join(parts[0]), max_length=MAX_METADATA)
    data = json.loads(raw)
    # The texts are templates. Refuse those that could grow without limit.
    for part in data["components"].values():
        for group in part.get("event_groups", {}).values():
            group["events"] = {k: e for k, e in group.get("events", {}).items()
                               if len(e["message"]) < 1000 and not re.search(r":\.\d\d\d", e["message"])}
        part["enums"] = {k: e for k, e in part.get("enums", {}).items()
                         if len(e["entries"]) <= 256 and all(len(x["description"]) < 300 for x in e["entries"].values())}
    parser = Parser()
    parser.load_definitions(data)
    parser.set_profile("normal")
    return parser


def _events(u) -> tuple[list[tuple[int, int, str]], int]:
    """PX4 events (1.12 and newer) as text, and the number of those that the log cannot explain."""
    found = [d.data for d in u.data_list if d.name == "event" and {"timestamp", "id", "log_levels"} <= d.data.keys()]
    if not found:
        return [], 0
    parser, d, out, unexplained = None, max(found, key=lambda d: len(d["id"])), [], 0
    with contextlib.suppress(Exception):  # the descriptions can be damaged
        parser = _definitions(u)
    args = [d[k] for i in range(64) if (k := f"arguments[{i}]") in d]
    # Two levels in one byte: the first is for the log, the second for the ground station. Some failsafes are severe only in the second.
    logged, shown = d["log_levels"].astype(int) >> 4 & 15, d["log_levels"].astype(int) & 15
    worst = np.minimum(logged, shown)
    for i in np.sort(np.argsort(worst, kind="stable")[:MAX_TEXTS]).tolist():  # the worst first, in case there are too many
        at, number, level, e = int(d["timestamp"][i]), int(d["id"][i]), int(logged[i]), None
        if worst[i] >= 7:  # debug and protocol
            continue
        with contextlib.suppress(Exception):
            e = parser.parse(number, bytes(int(a[i]) for a in args)) if parser else None
            e = e and (e.group(), e.message()[:300])
        if e is None:
            unexplained += 1
            out.append((at, int(worst[i]), px4.unexplained(number, int(worst[i]))))
        elif e[0] == "default" and level < 7:
            out.append((at, level, e[1]))
    return out, unexplained


# --- conversion -------------------------------------------------------------------------------


def _convert(u, texts, events, file) -> Log:
    best: dict[tuple[str, int], object] = {}
    for d in u.data_list:  # a damaged file can subscribe twice
        key = d.name, d.multi_id
        if "timestamp" in d.data and (key not in best or len(d.data["timestamp"]) > len(best[key].data["timestamp"])):
            best[key] = d
    if not best:
        raise LogError("The log has none of the records that the analysis needs.")
    start = float(u.start_timestamp)
    middle = [float(np.median(d.data["timestamp"])) for d in best.values()]
    if start > max(middle):  # a damaged header
        start = min(float(d.data["timestamp"].min()) for d in best.values())

    topics: dict[str, dict[int, tuple[np.ndarray, dict]]] = {}
    for (name, i), d in sorted(best.items()):
        ts = d.data["timestamp"].astype(np.float64)
        t, cols = ts / 1e6, d.data
        if name in STATES:
            t = np.maximum(t, start / 1e6)
            if t[0] - start / 1e6 < 2:  # logged a moment after the start
                t[0] = start / 1e6
        elif (old := ts < start).any():  # the last value from before the log began
            t, cols = t[~old], {k: v[~old] for k, v in cols.items()}
        if len(t):
            topics.setdefault(name, {})[i] = t, cols

    # An empty tuple of times and columns stands for a topic that is not in the log.
    first = lambda *names: next((next(iter(topics[n].values())) for n in names if n in topics), (np.array([]), {}))
    c, warnings = Columns(), []

    def pick(topic: str, cols: dict, **wanted):
        """Columns by their first existing source field."""
        return {name: next(((cols[k], f"{topic}.{k}") for k in ([fields] if isinstance(fields, str) else fields) if k in cols),
                           None)
                for name, fields in wanted.items()}

    params = {k: float(v) for k, v in list(u.initial_parameters.items())[:MAX_TEXTS] if isinstance(v, (int, float))
              and np.isfinite(v)}
    changed = [(ts / 1e6, k, float(v)) for ts, k, v in u.changed_parameters[:MAX_TEXTS] if isinstance(v, (int, float))
               and np.isfinite(v)]

    number = u.msg_info_dict.get("ver_sw_release")
    named = px4.version_name(number) if isinstance(number, int) else None
    version = named[1] if named else (0, 0)
    ts, status = first("vehicle_status")
    kind = int(status["system_type"][-1]) if "system_type" in status else 0
    vehicle = "VTOL" if status.get("is_vtol", np.zeros(1)).any() else VEHICLE_TYPES.get(kind or int(params.get("MAV_TYPE", 0)))

    def section(what, convert, *args) -> list:
        """A damaged file or a future PX4 version can lack a field that all known versions have. Lose that part only."""
        try:
            return convert(c, first, *args) or []
        except (KeyError, IndexError, TypeError, ValueError):
            warnings.append(f"The {what} records have an unknown layout, so some of them were left out.")
            return []

    section("attitude", _attitude, pick, warnings, status)
    home_t, home = first("home_position")
    home_alt = home["alt"].astype(float) if "alt" in home else np.array([])
    if "valid_alt" in home:
        home_alt = np.where(home["valid_alt"] > 0, home_alt, np.nan)
    if not np.isfinite(home_alt).any():
        home_t, home_alt = np.array([]), np.array([])
    section("position", _position, topics, pick, warnings, vehicle, home_t, home_alt, home)
    section("power", _power, topics, pick, warnings)
    section("sensor", _sensors, topics, pick, version, bool(named))
    section("motor output", _outputs, topics)
    section("estimator", _estimator, topics, pick, version, params)

    out_events = section("status", _status, ts, status, version, bool(named))
    if params:
        rows = [(start / 1e6, k, v) for k, v in params.items()] + changed
        t, names, values = zip(*rows)
        c.add("PARM", t, {"Name": (np.array(names, object), "parameter.name"), "Value": (np.array(values), "parameter.value")})
        params |= {k: v for _, k, v in changed}
    drops = u.dropouts[:1_000_000]
    if drops:
        c.add("DROP", [d.timestamp / 1e6 for d in drops], {"Ms": (np.array([d.duration for d in drops], float),
                                                                  "dropout.duration")})
        total = sum(d.duration for d in drops) / 1000
        warnings.append(f"PX4 could not write part of the log: {len(drops):,} dropouts, {total:.2f} s in total. "
                        "Nothing is known about those moments.")

    tables, lo, duration, dropped = c.finish()
    armed = tables.get("ARM")
    is_armed = lambda t: bool(armed is not None and (k := np.searchsorted(armed["t"], t + 1, "right"))
                              and armed["ArmState"][:k][-1]
                              or armed is not None
                              and (armed["ArmState"][(armed["t"] > t - 1) & (armed["t"] <= t + 1)] > 0).any())
    if events:  # PX4 also logs an event as a text that ends with a tab. Keep that one when the event has no description.
        known = np.array([e[0] for e in events if not px4.UNEXPLAINED.match(e[2])], float)
        texts = sorted([m for m in texts if not m[2].endswith("\t") or not (np.abs(known - m[0]) < 1e5).any()] + events)
    messages = []
    for us, level, text in texts:
        t, text = us / 1e6 - lo, " ".join(text.split())
        if t > duration + 60 or not text:
            continue
        e = px4.text_event(t, level, text, is_armed(t)) if t > -1 else None  # older ones belong to the time before the log
        t = min(max(t, 0.0), duration)
        out_events.append(e) if e else messages.append((t, text))
    for e in out_events:
        e["t"] = min(max(e["t"] - (0 if e["source"] == "MSG" else lo), 0.0), duration)

    system = str(u.msg_info_dict.get("sys_name", "PX4"))[:40]
    board = str(u.msg_info_dict.get("ver_hw", ""))[:60]
    identity = {
        "firmware": "PX4" if system == "PX4" else system, "version": named[0] if named else None,
        "git_hash": str(u.msg_info_dict["ver_sw"])[:12] if "ver_sw" in u.msg_info_dict else None, "board": board or None,
                "vehicle": vehicle,
        "frame": f"Airframe {params['SYS_AUTOSTART']:.0f}" if params.get("SYS_AUTOSTART") else None,
        "started_at": _started(first, start), "simulated": "SITL" in board or bool(params.get("SYS_HITL")) or bool(
            "hil_state" in status and (status["hil_state"] == 1).any())}
    # a damaged length makes pyulog skip the rest of the file
    lost = u.lost + (file.rest if file.short and file.rest > 2000 else 0)
    counts: dict[str, int] = {}
    for d in best.values():
        counts[d.name] = counts.get(d.name, 0) + len(d.data["timestamp"])
    return Log(format="PX4 ULog", tables=tables, duration=duration, params=params, messages=messages, counts=counts,
               warnings=warnings,
               bad_bytes=max(lost, int(u.file_corruption and not file.short)), dropped_rows=dropped, truncated=file.short,
               autopilot="PX4" if system == "PX4" else "other", origin=c.origin, identity=identity, events=out_events)


def _started(first, start) -> str | None:
    t, g = first("vehicle_gps_position", "sensor_gps")
    if "time_utc_usec" not in g or "fix_type" not in g:
        return None
    ok = np.flatnonzero((g["fix_type"] >= 3) & (g["time_utc_usec"] > 1.3e15) & (g["time_utc_usec"] < 4e15))
    if not len(ok):
        return None
    return datetime.fromtimestamp(int(g["time_utc_usec"][ok[0]]) / 1e6 - (t[ok[0]] - start / 1e6),
                                  UTC).isoformat(timespec="seconds")


def _known(v, bad):
    return np.where(bad, np.nan, np.asarray(v, float))


def _attitude(c, first, pick, warnings, status) -> None:
    t, a = first("vehicle_attitude")
    ts, s = first("vehicle_attitude_setpoint")
    if "q[0]" in a:
        cols = {n: (v, "vehicle_attitude.q") for n, v in zip(("Roll", "Pitch", "Yaw"),
                                                             degrees_from_quaternion(*(a[f"q[{i}]"] for i in range(4))))}
        if "roll_body" in s:
            for n, k in (("DesRoll", "roll_body"), ("DesPitch", "pitch_body"), ("DesYaw", "yaw_body")):
                v = np.degrees(s[k].astype(float))
                cols[n] = hold(ts, v % 360 if n == "DesYaw" else v, t, 0.5), f"vehicle_attitude_setpoint.{k}"
        elif "q_d[0]" in s:
            for n, v in zip(("DesRoll", "DesPitch", "DesYaw"), degrees_from_quaternion(*(s[f"q_d[{i}]"] for i in range(4)))):
                cols[n] = hold(ts, v, t, 0.5), "vehicle_attitude_setpoint.q_d"
        c.add("ATT", t, cols)
        if status.get("is_vtol_tailsitter", np.zeros(1)).any():
            warnings.append("This is a tailsitter. Roll, pitch and yaw are shown for the hover position, "
                            "so forward flight looks like a steep pitch.")
    tr, r = first("vehicle_angular_velocity")
    src = [("vehicle_angular_velocity", f"xyz[{i}]") for i in range(3)]
    if not r:
        tr, r, src = t, a, [("vehicle_attitude", k) for k in ("rollspeed", "pitchspeed", "yawspeed")]
    ts, s = first("vehicle_rates_setpoint")
    if src[0][1] in r:
        cols = {n: (np.degrees(r[k]), f"{topic}.{k}") for n, (topic, k) in zip("RPY", src) if k in r}
        cols |= {n: (hold(ts, np.degrees(s[k].astype(float)), tr, 0.5), f"vehicle_rates_setpoint.{k}")
                 for n, k in (("RDes", "roll"), ("PDes", "pitch"), ("YDes", "yaw")) if k in s}
        c.add("RATE", tr, cols)


def _position(c, first, topics, pick, warnings, vehicle, home_t, home_alt, home) -> None:
    # With two receivers show each; otherwise the topic that the estimator used, which is logged more often.
    name = "sensor_gps" if len(topics.get("sensor_gps",
                                          ())) > 1 or "vehicle_gps_position" not in topics else "vehicle_gps_position"
    for i, (t, g) in enumerate(list(topics.get(name, {}).values())[:4]):
        if "fix_type" not in g:
            continue
        fix = np.where(g["fix_type"] == 8, 1, g["fix_type"])  # 8 is a position guessed from older ones
        lat, lon = (g[new].astype(float) if new in g else g[old] * 1e-7 if old in g else np.full(len(t), np.nan)
                    for new, old in (("latitude_deg", "lat"), ("longitude_deg", "lon")))
        new = "latitude_deg" in g
        none = (lat == 0) & (lon == 0)
        cols = pick(name, g, Spd="vel_m_s")
        cols |= {"Status": (fix, f"{name}.fix_type"),
                 "Lat": (_known(lat, none), f"{name}.{'latitude_deg' if new else 'lat'}"),
                 "Lng": (_known(lon, none), f"{name}.{'longitude_deg' if new else 'lon'}")}
        if "altitude_msl_m" in g or "alt" in g:
            alt = g["altitude_msl_m"] if "altitude_msl_m" in g else g["alt"] * 1e-3
            cols["Alt"] = _known(alt, none), f"{name}.{'altitude_msl_m' if 'altitude_msl_m' in g else 'alt'}"
        if "satellites_used" in g:
            n = g["satellites_used"]
            cols["NSats"] = _known(n, (n == 255) | (n == 0) & (fix >= 3)), f"{name}.satellites_used"
        if "vel_d_m_s" in g and "vel_ned_valid" in g:
            cols["VZ"] = _known(g["vel_d_m_s"], g["vel_ned_valid"] == 0), f"{name}.vel_d_m_s"
        if "hdop" in g:
            cols["HDop"] = _known(g["hdop"], (g["hdop"] <= 0) | (g["hdop"] >= 99)), f"{name}.hdop"
        c.add("GPS", t, cols, I=i)
        acc = {n: (_known(g[k], (g[k] <= 0) | (g[k] >= top)), f"{name}.{k}")
               for n, k, top in (("HAcc", "eph", 1e5), ("VAcc", "epv", 1e5), ("VDop", "vdop", 99)) if k in g}
        c.add("GPA", t, acc, I=i)

    t, p = first("vehicle_global_position")
    if "lat" in p and "alt" in p:
        cols = pick("vehicle_global_position", p, Lat="lat", Lng="lon", Alt="alt")
        cols["RelHomeAlt"] = p["alt"] - hold(home_t, home_alt, t, np.inf), "vehicle_global_position.alt"
        for names, k in ((("Lat", "Lng"), "lat_lon_valid"), (("Alt", "RelHomeAlt"), "alt_valid")):  # 1.16: published even when invalid
            cols |= {n: (_known(cols[n][0], p[k] == 0), cols[n][1]) for n in names if k in p and cols[n]}
        c.add("POS", t, cols)
    if "lat" in home and "valid_hpos" in home:
        ok = (home["valid_hpos"] > 0) & ((home["lat"] != 0) | (home["lon"] != 0))
        th = first("home_position")[0][ok]
        cols = {n: (home[k][ok].astype(float), f"home_position.{k}") for n, k in (("Lat", "lat"), ("Lng", "lon"), ("Alt", "alt"))}
        c.add("ORGN", th, {"Type": (np.ones(len(th)), "home_position.valid_hpos"), **cols})

    t, l = first("vehicle_local_position")
    if "z" in l:
        z = _known(-l["z"], l["z_valid"] == 0) if "z_valid" in l else -l["z"].astype(float)
        ts, s = first("vehicle_local_position_setpoint")
        target = hold(ts, -s["z"].astype(float), t, 1.0) if "z" in s else None
        cols = {}
        if len(home_alt) and "ref_alt" in l:
            shift = l["ref_alt"] - hold(home_t, home_alt, t, np.inf)
            cols["Alt"] = z + shift, "vehicle_local_position.z"
            target = target + shift if target is not None else None
        elif np.isfinite(z).any():
            cols["Alt"] = z, "vehicle_local_position.z"
            warnings.append("The log has no home height. Altitude is measured from where the estimator started.")
        cols["DAlt"] = (target, "vehicle_local_position_setpoint.z") if target is not None else None
        ts, s = first("vehicle_rates_setpoint")
        axis, sign = ("thrust_body[0]", 1) if vehicle == "Fixed-wing" else ("thrust_body[2]", -1)
        key, sign = (axis, sign) if axis in s else ("thrust", 1)
        # A VTOL has two sets of motors, and other vehicles have thrust in both directions.
        if key in s and vehicle in ("Multicopter", "Helicopter", "Fixed-wing"):
            cols["ThO"] = hold(ts, sign * s[key].astype(float), t, 0.5), f"vehicle_rates_setpoint.{key}"
        c.add("CTUN", t, cols)
    t, b = first("vehicle_air_data")
    name = "vehicle_air_data"
    if not b:
        (t, b), name = first("sensor_combined"), "sensor_combined"
    if "baro_alt_meter" in b:
        v = _known(b["baro_alt_meter"], b["baro_alt_meter"] == 0)
        if np.isfinite(v).any():
            c.add("BARO", t, {"Alt": (v - v[np.isfinite(v)][0], f"{name}.baro_alt_meter")}, I=0)

    t, m = first("navigator_mission_item")
    if "latitude" in m and "sequence_current" in m:
        none = (m["latitude"] == 0) & (m["longitude"] == 0)
        c.add("CMD", t, {**pick("navigator_mission_item", m, CId="nav_cmd", Plan="instance_count"),
                         "CNum": (m["sequence_current"].astype(float) + 1, "navigator_mission_item.sequence_current"),
                         "Lat": (_known(m["latitude"], none), "navigator_mission_item.latitude"),
                         "Lng": (_known(m["longitude"], none), "navigator_mission_item.longitude"),
                         "Alt": (_known(m["altitude"], m["altitude_is_relative"] == 0), "navigator_mission_item.altitude")
                         if "altitude_is_relative" in m else None})
        if "CMD" in c.origin:
            warnings.append("Only the mission items that the vehicle worked on are in this log, not the whole mission.")


def _power(c, first, topics, pick, warnings) -> None:
    packs = list(topics.get("battery_status", {}).values())
    packs = [p for p in packs if p[1].get("connected", np.ones(1)).any()] or packs
    for i, (t, b) in enumerate(packs[:4]):
        key = "voltage_v" if "voltage_v" in b else "voltage_filtered_v"
        if key not in b:
            continue
        off = ~(b[key] > 0)
        cols = {"Volt": (_known(b[key], off), f"battery_status.{key}")}
        for n, k, scale in (("Curr", "current_a", 1), ("CurrTot", "discharged_mah", 1), ("RemPct", "remaining", 100)):
            if k in b:
                v = b[k].astype(float)
                cols[n] = _known(v * scale, off | (v == -1) | (k == "remaining") & ((v < 0) | (v > 1))), f"battery_status.{k}"
        if "CurrTot" in cols and not (np.nan_to_num(cols["Curr"][0]) if "Curr" in cols else np.zeros(1)).any():
            del cols["CurrTot"]  # nothing measured the current
        if "temperature" in b:
            cols["Temp"] = temperature(b["temperature"], warnings), "battery_status.temperature"
        c.add("BAT", t, cols, I=i)
        cells = {f"V{k + 1}": b[f"voltage_cell_v[{k}]"] for k in range(14) if f"voltage_cell_v[{k}]" in b}
        cells = {k: v for k, v in cells.items() if (v > 0).any()}
        # Without a smart battery PX4 fills in the pack voltage divided by the number of cells. That is not a measurement.
        if len(cells) > 1 and any((v != cells["V1"]).any() for v in cells.values() if "V1" in cells):
            c.add("BCL", t, {k: (_known(v * 1000, ~(v > 0)), f"battery_status.voltage_cell_v[{int(k[1:]) - 1}]") for k,
                             v in cells.items()}, I=i)
    t, p = first("system_power")
    if p:
        cols = pick("system_power", p, Vcc=("voltage5v_v", "voltage5V_v"))
        if cols["Vcc"] and (cols["Vcc"][0] > 1).any():
            c.add("POWR", t, cols)


def _sensors(c, first, topics, pick, version, known) -> None:
    t, s = first("sensor_combined")
    c.add("IMU", t, pick("sensor_combined", s, **{f"Gyr{a}": f"gyro_rad[{i}]" for i, a in enumerate("XYZ")},
                         **{f"Acc{a}": f"accelerometer_m_s2[{i}]" for i, a in enumerate("XYZ")}), I=0)
    t, m = first("vehicle_magnetometer")
    name = "vehicle_magnetometer"
    if not m:
        (t, m), name = first("sensor_combined"), "sensor_combined"
    if "magnetometer_ga[0]" in m:
        none = np.all([m[f"magnetometer_ga[{i}]"] == 0 for i in range(3)], axis=0)
        c.add("MAG", t, {f"Mag{a}": (_known(m[f"magnetometer_ga[{i}]"] * 1000.0, none), f"{name}.magnetometer_ga[{i}]")
                         for i, a in enumerate("XYZ")}, I=0)
    for i, (t, v) in list(topics.get("vehicle_imu_status", {}).items())[:4]:
        clip = [v[k] for k in (f"accel_clipping[{j}]" for j in range(3)) if k in v]
        cols = {"Clip": (np.sum(clip, axis=0, dtype=float), "vehicle_imu_status.accel_clipping") if clip else None}
        # The unit became m/s² in version 1.13. Before that, and when the version is unknown, no limit applies.
        if known and version >= (1, 13):
            cols |= pick("vehicle_imu_status", v, Acc="accel_vibration_metric")
        c.add("PX4V", t, cols, I=i)


def _outputs(c, first, topics) -> None:
    # ponytail: only the first group that carries servo pulses; add the second group (AUX) when a rule needs it
    for i, (t, o) in topics.get("actuator_outputs", {}).items():
        n = int(o["noutputs"].max()) if "noutputs" in o else 16
        cols = {k: o[f"output[{k}]"] for k in range(min(n, 16)) if f"output[{k}]" in o}
        used = [v[np.isfinite(v) & (v != 0)] for v in cols.values()]
        used = np.concatenate(used) if used else np.array([])
        if len(used) and np.mean((used >= 500) & (used <= 2500)) > 0.99:  # else DShot, CAN or simulator values
            c.add("RCOU", t, {f"C{k + 1}": (_known(v, (v < 500) | (v > 2500)), f"actuator_outputs[{i}].output[{k}]") for k,
                              v in cols.items()})
            c.origin["RCOU"] = "actuator_outputs"
            break
    t, m = first("actuator_motors")  # version 1.13 or newer: commands by motor number, 1 is full thrust, not-a-number is stopped
    cols = {f"Mot{k + 1}": (100 * m[f"control[{k}]"], f"actuator_motors.control[{k}]") for k in range(12) if f"control[{k}]" in m}
    if len(t) and not any((v < 0).any() for v, _ in cols.values()):  # below zero is reverse thrust, which has no share of a range
        c.add("MOTN", t, cols)
    t, e = first("esc_status")
    for i in range(min(int(e["esc_count"].max()), 8) if "esc_count" in e and len(t) else 0):
        on = (e["esc_online_flags"].astype(int) >> i & 1) > 0 if "esc_online_flags" in e else np.ones(len(t), bool)
        cols = {}
        for n, k in (("RPM", "esc_rpm"), ("Volt", "esc_voltage"), ("Curr", "esc_current"), ("Temp", "esc_temperature")):
            v = e.get(f"esc[{i}].{k}")
            if v is not None and (v[on] != 0).any():  # an ESC that cannot measure it sends zero
                cols[n] = _known(np.abs(v) if n == "RPM" else v, ~on), f"esc_status.esc[{i}].{k}"
        c.add("ESC", t, cols, I=i)


def _aid(topics, params, col, core):
    """(times, test ratio, topic) of the measurements that the EKF took or refused, not smoothed, or None.

    estimator_status leaves out a measurement while the EKF does not use it, also when it keeps refusing it.
    """
    found = []
    for name, setting, bit in AIDS[col]:
        t, a = topics.get(topic := f"estimator_aid_src_{name}", {}).get(core, (None, {}))
        ratios = [v.astype(float) for k, v in a.items() if re.fullmatch(r"test_ratio(\[\d\])?", k)]
        off = params.get("EKF2_MAG_TYPE") in (5, 6) if name == "mag" else not int(params.get(setting, bit)) & bit
        if off or not ratios or not {"fused", "innovation_rejected"} <= a.keys():
            continue
        v, refused = np.sqrt(np.max(ratios, axis=0)), a["innovation_rejected"] > 0
        v = np.where(refused | (a["fused"] > 0) & (v <= 1), v, np.nan)  # neither: the EKF did not look at it
        if np.isfinite(v).any():
            found.append((t, v, topic))
    if len(found) > 1:
        t = found[0][0]
        return t, np.fmax.reduce([_highest(*x[:2], t) for x in found]), found[0][2]
    return found[0] if found else None


def _highest(t_ref, v, t):
    """The highest value since the time before, for each `t`, or the last one from up to 1.5 s before."""
    out, i = hold(t_ref, v, t, 1.5), np.searchsorted(t, t_ref)
    k = (i < len(t)) & (t[np.minimum(i, len(t) - 1)] - t_ref < 1.5)
    np.fmax.at(out, i[k], v[k])
    return out


def _estimator(c, first, topics, pick, version, params) -> None:
    tp, choice = first("estimator_selector_status")
    if "estimator_status" in topics:
        c.origin["XKF4"] = "estimator_status"
    for i, (t, s) in list(topics.get("estimator_status", {}).items())[:4]:
        cols = pick("estimator_status", s, SV="vel_test_ratio", SP="pos_test_ratio", SH="hgt_test_ratio",
                    SM=("mag_test_ratio", "hdg_test_ratio"), SVT="tas_test_ratio")
        if version == (1, 11):  # logged a position ratio in the height field (Ekf::get_innovation_test_status of its ECL)
            cols["SH"] = None
        # Version 1.16 began to smooth the ratios with 0.5 s and cap them at 2. It also renamed this field.
        smoothed = "hdg_test_ratio" in s
        cols = {k: (_known(v[0], ~(v[0] > 0)), v[1] + SMOOTHED * smoothed) for k, v in cols.items() if v}  # zero: not used
        for k in AIDS:
            if (smoothed or k not in cols or not np.isfinite(cols[k][0]).any()) and (a := _aid(topics, params, k, i)):
                cols[k] = _highest(*a[:2], t), f"{a[2]}.test_ratio"
        tf, flags = topics.get("estimator_status_flags", {}).get(i, (None, {}))
        if "cs_inertial_dead_reckoning" in flags:
            cols["Dead"] = hold(tf, flags["cs_inertial_dead_reckoning"], t, 3), "estimator_status_flags.cs_inertial_dead_reckoning"
        if {"cs_mag", "cs_mag_hdg", "cs_mag_3d"} <= flags.keys():
            field_only = (flags["cs_mag"] > 0) & (flags["cs_mag_hdg"] == 0) & (flags["cs_mag_3d"] == 0)
            cols["MagF"] = hold(tf, field_only, t, 3), "estimator_status_flags.cs_mag"
        if "primary_instance" in choice:
            cols["PI"] = hold(tp, choice["primary_instance"], t, np.inf), "estimator_selector_status.primary_instance"
        c.add("XKF4", t, cols, C=i)
    name = "estimator_local_position" if "estimator_local_position" in topics else "vehicle_local_position"
    for i, (t, l) in list(topics.get(name, {}).items())[:4]:
        cols = pick(name, l, PN="x", PE="y", PD="z", VN="vx", VE="vy", VD="vz")
        valid = {"PN": "xy_valid", "PE": "xy_valid", "PD": "z_valid", "VN": "v_xy_valid", "VE": "v_xy_valid", "VD": "v_z_valid"}
        c.add("XKF1", t, {k: (_known(v[0], l[valid[k]] == 0), v[1]) if valid[k] in l else v for k, v in cols.items() if v}, C=i)
    for i, (t, s) in list(topics.get("estimator_innovations", {}).items())[:4]:
        cols = pick("estimator_innovations", s, IVN="gps_hvel[0]", IVE="gps_hvel[1]", IVD="gps_vvel", IPN="gps_hpos[0]",
                    IPE="gps_hpos[1]",
                    IMX="mag_field[0]", IMY="mag_field[1]", IMZ="mag_field[2]", IYAW="heading", IVT="airspeed")
        _innovations(c, t, cols, i)
    t, s = first("ekf2_innovations")
    if s:
        _innovations(c, t, pick("ekf2_innovations", s, IVN="vel_pos_innov[0]", IVE="vel_pos_innov[1]", IVD="vel_pos_innov[2]",
                                IPN="vel_pos_innov[3]", IPE="vel_pos_innov[4]", IMX="mag_innov[0]", IMY="mag_innov[1]",
                                IMZ="mag_innov[2]",
                                IYAW="heading_innov", IVT="airspeed_innov"), 0)


def _innovations(c, t, cols, core) -> None:
    scale = {"IMX": 1000, "IMY": 1000, "IMZ": 1000, "IYAW": 180 / np.pi}  # gauss and radians
    c.add("XKF3", t, {k: (_known(v[0], v[0] == 0) * scale.get(k, 1), v[1]) for k, v in cols.items() if v}, C=core)


def _status(c, first, t, s, version, known) -> list[dict]:
    """Modes, arming and flight state, and the failures that PX4 recorded. Times are still those of the vehicle."""
    events = []
    armed = s["arming_state"] == 2 if "arming_state" in s else np.zeros(len(t), bool)
    if "arming_state" in s:
        k = changes(armed)
        c.add("ARM", t[k], {"ArmState": (armed[k].astype(float), "vehicle_status.arming_state")})
        events += px4.arming_events(t[k], armed[k], "vehicle_status.arming_state")
    if "nav_state" in s:
        k = changes(s["nav_state"])
        names = np.array([px4.nav_state(int(n), version if known else (0, 0)) for n in s["nav_state"][k]], object)
        c.add("MODE", t[k], {"Mode": (names, "vehicle_status.nav_state")})
    tl, land = first("vehicle_land_detected")
    if "landed" in land:
        fly = land["landed"] == 0
        if "arming_state" in s:  # a disarmed vehicle is not flying, whatever its landing detector says
            fly &= hold(t, armed, tl, np.inf) == 1
        k = changes(fly)
        c.add("STAT", tl[k], {"isFlying": (fly[k].astype(float), "vehicle_land_detected.landed")})
    if "failsafe" in s:
        on = s["failsafe"] > 0
        c.add("FSAF", t, {"On": (on.astype(float), "vehicle_status.failsafe")})
        tf, flags = first("failsafe_flags")
        if not flags:
            tf, flags = t, s
        for i in np.flatnonzero(on & ~np.concatenate([[False], on[:-1]]))[:100]:
            near = (tf >= t[i] - 1) & (tf <= t[i] + 1)
            seen = list(dict.fromkeys(text for k, text in px4.FLAGS.items() if k in flags and (flags[k][near] > 0).any()))
            detail = f"Conditions reported within one second: {', '.join(seen)}." if seen else "The log does not say why."
            events.append(px4.event(t[i], "failsafe", "warning" if armed[i] else "information",
                                    "Failsafe active" + ("" if armed[i] else " while disarmed"),
                                    detail, "vehicle_status.failsafe"))
    if "failure_detector_status" in s:
        bits = s["failure_detector_status"]
        c.add("FDET", t, {"Bits": (bits.astype(float), "vehicle_status.failure_detector_status")})
        events += px4.flag_events(t, bits, armed, px4.FAILURES_8BIT if bits.dtype.itemsize == 1 else px4.FAILURES_16BIT,
                                  "vehicle_status.failure_detector_status")
    else:  # from version 1.18 only in a topic of its own
        td, d = first("failure_detector_status")
        names = {i: k for i, k in enumerate(px4.FAILURE_FLAGS) if k in d}
        if names:
            bits = sum((d[k] > 0).astype(int) << i for i, k in names.items())
            c.add("FDET", td, {"Bits": (bits, "failure_detector_status.fd_*")})
            events += px4.flag_events(td, bits, hold(t, armed, td, np.inf) == 1, {i: px4.FAILURE_FLAGS[k] for i, k in names.items()},
                                      "failure_detector_status")
    return events
