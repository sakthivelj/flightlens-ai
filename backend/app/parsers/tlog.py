"""MAVLink telemetry logs (.tlog): what a ground station received, with the time it received it.

Each packet follows an eight byte time in microseconds. pymavlink supplies the message layouts. Packets are located in one
pass and decoded as whole columns, because pymavlink's own reader takes minutes for a long flight.
"""
import mmap
import re
from datetime import UTC, datetime

import numpy as np
from pymavlink.dialects.v20.ardupilotmega import mavlink_map

from .. import px4
from .log import (MAYBE_SMOOTHED, SMOOTHED, VEHICLE_TYPES, Columns, Log, LogError, changes, degrees_from_quaternion, ekf_family, hold,
                  temperature)

# Years 2001 to 2100 in microseconds start with a zero byte and 0x03 to 0x0e. Then the start byte of MAVLink 1 or 2.
PACKET = re.compile(rb"\x00[\x03-\x0e].{6}[\xfd\xfe]", re.S)
FIRMWARES = {**dict.fromkeys((1, *range(19, 26)), "ArduPlane"), **dict.fromkeys((2, 3, 4, 13, 14, 15, 29, 35), "ArduCopter"),
             10: "Rover", 11: "Rover", 12: "ArduSub"}  # MAV_TYPE
GROUND_STATION, INVALID = 6, 8  # MAV_TYPE_GCS, MAV_AUTOPILOT_INVALID
WANTED = ("SYS_STATUS PARAM_VALUE GPS_RAW_INT SCALED_IMU RAW_IMU ATTITUDE LOCAL_POSITION_NED GLOBAL_POSITION_INT SERVO_OUTPUT_RAW "
          "NAV_CONTROLLER_OUTPUT VFR_HUD ATTITUDE_TARGET SCALED_IMU2 GPS2_RAW POWER_STATUS SCALED_IMU3 BATTERY_STATUS AUTOPILOT_VERSION "
          "EKF_STATUS_REPORT ESTIMATOR_STATUS VIBRATION HOME_POSITION EXTENDED_SYS_STATE STATUSTEXT ESC_TELEMETRY_1_TO_4 "
          "ESC_TELEMETRY_5_TO_8 ESC_TELEMETRY_9_TO_12").split()
MISSION = ("MISSION_ITEM", "MISSION_ITEM_INT")
IDS = {c.msgname: i for i, c in mavlink_map.items()}
MAX_TEXTS = 5_000

# ArduCopter events.cpp, crash_check.cpp and Rover crash_check.cpp, versions 3.4 to 4.5.
# ArduPlane's texts are handled in analysis.py.
FAILSAFE = re.compile(r"^(?!PreArm|Arm:)(?!.*cleared)(?:.*failsafe|gps glitch or compass error|low battery)", re.I)
CRASH = re.compile(r"^crash: |^potential thrust loss", re.I)


def _table() -> np.ndarray:
    crc = np.arange(256, dtype=np.uint16)
    for _ in range(8):
        crc = (crc >> 1) ^ np.where(crc & 1, 0x8408, 0).astype(np.uint16)
    return crc


CRC = _table()


def _packet_end(b, at: int) -> int:
    """Where the packet whose time starts at `at` ends, or 0 when there is no packet. The caller checks the file size."""
    if at + 11 > len(b) or b[at] or not 3 <= b[at + 1] <= 14:
        return 0
    if b[at + 8] == 0xFE:
        return at + 16 + b[at + 9]
    if b[at + 8] == 0xFD and b[at + 10] <= 1:  # other flags mean a packet that no known reader understands
        return at + 20 + b[at + 9] + 13 * b[at + 10]
    return 0


def looks_like_tlog(head: bytes) -> bool:
    at = 0
    for _ in range(4):
        at = _packet_end(head, at)
        if not at or at > len(head):
            return False
    return True


class _Packets:
    """All packets of a file, with decoding by message and sender."""

    def __init__(self, buf):
        at, size, found, self.bad = 0, len(buf), [], 0
        while at < size:
            end = _packet_end(buf, at)
            if end and end <= size:
                found.append(at)
                at = end
                continue
            m = PACKET.search(buf, at + 1)
            if m is None:
                self.truncated = size - at < 300  # shorter than one packet: the file simply ends there
                self.bad += 0 if self.truncated else size - at
                break
            self.bad += m.start() - at
            at = m.start()
        else:
            self.truncated = False
        if not found:
            raise LogError("The telemetry log contains no readable packets.")
        self.data = d = np.frombuffer(buf, np.uint8)
        o = np.array(found, np.int64)
        us = np.zeros(len(o), np.int64)
        for i in range(8):
            us = us * 256 + d[o + i]
        self.t = us / 1e6
        self.start = o + 8
        self.v2 = d[o + 8] == 0xFD
        self.size = d[o + 9].astype(np.int64)
        self.head = np.where(self.v2, 10, 6)
        self.sys, self.comp = d[self.start + np.where(self.v2, 5, 3)], d[self.start + np.where(self.v2, 6, 4)]
        i = self.start + np.where(self.v2, 7, 5)
        more = np.minimum(i + 2, len(d) - 1)
        self.id = d[i] + np.where(self.v2, d[i + 1].astype(np.int64) * 256 + d[more].astype(np.int64) * 65536, 0)

    def _checked(self, k, extra: int) -> np.ndarray:
        """The rows of `k` whose checksum is right."""
        crc = np.full(len(k), 0xFFFF, np.uint16)
        start, stop = self.start[k], self.start[k] + self.head[k] + self.size[k]
        rows = np.arange(len(k))
        for j in range(1, int((stop - start).max(initial=0))):
            rows = rows[start[rows] + j < stop[rows]]
            c = crc[rows]
            crc[rows] = (c >> 8) ^ CRC[(c ^ self.data[start[rows] + j]) & 0xFF]
        crc = (crc >> 8) ^ CRC[(crc ^ extra) & 0xFF]
        ok = (self.data[stop] == crc & 0xFF) & (self.data[stop + 1] == crc >> 8)
        self.bad += int((stop - start + 10)[~ok].sum())
        return k[ok]

    def get(self, name: str, who=None):
        """(times, record array, positions) of a message, optionally from one (system, component)."""
        c = mavlink_map[IDS[name]]
        k = self.id == c.id
        if who:
            k &= (self.sys == who[0]) & (self.comp == who[1])
        k = self._checked(np.flatnonzero(k), c.crc_extra)
        kinds = [(int(n or 1), code) for n, code in re.findall(r"(\d*)([a-zA-Z])", c.unpacker.format)]
        dtype = np.dtype([(f, f"S{n}") if code == "s" else (f, "<" + {"b": "i1", "B": "u1", "h": "i2", "H": "u2", "i": "i4",
                                                                      "I": "u4",
                          "q": "i8", "Q": "u8", "f": "f4", "d": "f8"}[code], (n,) if arr else ())
                          for f, arr, (n, code) in zip(c.ordered_fieldnames, c.array_lengths, kinds)])
        rows = np.empty((len(k), dtype.itemsize), np.uint8)
        for i in range(0, len(k), 65536):  # chunked: keeps the index array small
            j, w = k[i:i + 65536, None], np.arange(dtype.itemsize)
            at = np.minimum(self.start[j] + self.head[j] + w, len(self.data) - 1)
            rows[i:i + 65536] = np.where(w < self.size[j], self.data[at], 0)  # MAVLink 2 leaves out zeros at the end
        return self.t[k], rows.view(dtype)[:, 0] if len(k) else np.empty(0, dtype), k


def parse(path) -> Log:
    with open(path, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as buf:
        p = _Packets(buf)
        try:
            with np.errstate(all="ignore"):  # damaged numbers overflow
                return _convert(p)
        finally:
            del p.data  # the map cannot be closed while an array still points into it


def _known(v, bad, scale=1.0):
    return np.where(bad, np.nan, np.asarray(v, float) * scale)


def _convert(p: _Packets) -> Log:
    t, h, k = p.get("HEARTBEAT")
    real = (h["autopilot"] != INVALID) & (h["type"] != GROUND_STATION)
    who, n = np.unique(np.stack([p.sys[k], p.comp[k]], 1)[real], axis=0, return_counts=True)
    if not len(who):
        raise LogError("The telemetry log has no heartbeat from an autopilot, so the vehicle cannot be identified.")
    me = tuple(int(x) for x in who[n.argmax()])
    mine = real & (p.sys[k] == me[0]) & (p.comp[k] == me[1])
    t, h = t[mine], h[mine]
    c = Columns()
    warnings = ["This is a telemetry log: a copy of what the ground station received over the radio link. It has fewer records than the log "
                "on the flight controller, and records are missing wherever the link was weak. Use the onboard log if you have it.",
                "Times are those of the ground station's clock, so records can be late by the delay of the radio link."]
    if len(who) > 1:
        warnings.append(f"The file holds telemetry from {len(who)} autopilots. Only system {me[0]}, component {me[1]} was analysed.")
    msg = {name: p.get(name, me)[:2] for name in WANTED}
    of_me = (p.sys == me[0]) & (p.comp == me[1])
    ids, n = np.unique(p.id[of_me], return_counts=True)
    counts = {mavlink_map[i].msgname if i in mavlink_map else f"Message {i}": int(c) for i, c in zip(ids.tolist(), n.tolist())}

    kind, maker = int(h["type"][-1]), int(h["autopilot"][-1])
    autopilot = {3: "ArduPilot", 12: "PX4"}.get(maker, "other")
    ours, px = autopilot == "ArduPilot", autopilot == "PX4"
    firmware = FIRMWARES.get(kind) if ours else "PX4" if px else f"MAVLink autopilot {maker}"
    params = _params(c, *msg["PARAM_VALUE"], px)
    vehicle = VEHICLE_TYPES.get(kind, "Rover" if kind == 11 else None)
    if firmware == "ArduPlane" and params.get("Q_ENABLE"):
        vehicle = "VTOL"
    version, git_hash = None, None
    _, a = msg["AUTOPILOT_VERSION"]
    a = a[a["flight_sw_version"] > 0]
    if len(a) and (named := px4.version_name(int(a["flight_sw_version"][-1]))):
        version = named
        raw = a["flight_custom_version"][-1].tobytes()
        if ours and re.fullmatch(rb"[0-9a-f]{8}", raw):
            git_hash = raw.decode()

    _motion(c, msg, firmware, px)
    _power(c, msg, ours, warnings)
    _sensors(c, msg, ours, version[1] if version and px else (0, 0))
    _estimator(c, msg, params if ours else {}, px, version[1] if version else (0, 0))
    armed = (h["base_mode"] & 128) > 0
    _mission(c, p, me, px, k[mine][armed][-1] if armed.any() else len(p.id), warnings)

    texts = _texts(*msg["STATUSTEXT"])
    events = _status(c, t, h, armed, msg["EXTENDED_SYS_STATE"], firmware, px)
    tables, lo, duration, dropped = c.finish()
    messages = []
    for at, level, text in texts:
        i = np.searchsorted(t, at, "right") - 1
        on = bool(armed[max(i, 0):i + 2].any())
        if px:
            e = px4.text_event(at, level, text, on)
        elif firmware != "ArduPlane" and CRASH.search(text):
            e = px4.event(at, "crash", "critical", text, "", "MSG")
        elif firmware != "ArduPlane" and FAILSAFE.search(text):
            e = px4.event(at, "failsafe", "warning", text, "", "MSG")
        else:
            e = None
        events.append(e) if e else messages.append((min(max(at - lo, 0.0), duration), text))
    for e in events:
        e["t"] = min(max(e["t"] - lo, 0.0), duration)

    told = any(re.search(r"\bV\d+\.\d+", text) for _, text in messages)  # the text also has the build hash
    simulated = bool((h["base_mode"] & 32).any() or np.isin(p.id[of_me], (IDS["SIMSTATE"], IDS["SIM_STATE"])).any())
    identity = {"firmware": firmware, "vehicle": vehicle, "simulated": simulated or None,
                "started_at": datetime.fromtimestamp(lo, UTC).isoformat(timespec="seconds")}
    if version and not (ours and told):
        identity |= {"version": version[0].replace("v", "V", 1) if ours else version[0], "git_hash": git_hash}
    return Log(format="MAVLink telemetry log", tables=tables, duration=duration, params=params, messages=messages, counts=counts,
               warnings=warnings, bad_bytes=p.bad, dropped_rows=dropped, truncated=p.truncated, autopilot=autopilot,
               origin=c.origin,
               identity=identity, events=events, lossy=True)


def _params(c, t, m, px) -> dict[str, float]:
    v = m["param_value"].astype(float)
    if px:  # PX4 sends the bits of a whole number in the field for a float
        v = np.where(m["param_type"] == 6, m["param_value"].copy().view("<i4").astype(float), v)
    names = np.array([n.decode("ascii", "replace") for n in m["param_id"].tolist()], object)
    ok = np.isfinite(v) & (names != "")
    t, v, names = t[ok], v[ok], names[ok]
    if len(t):
        c.add("PARM", t, {"Name": (names, "PARAM_VALUE.param_id"), "Value": (v, "PARAM_VALUE.param_value")})
    return dict(zip(names.tolist(), v.tolist()))


def _motion(c, msg, firmware, px) -> None:
    t, a = msg["ATTITUDE"]
    cols = {n: (np.degrees(a[f].astype(float)), f"ATTITUDE.{f}") for n,
            f in (("Roll", "roll"), ("Pitch", "pitch"), ("Yaw", "yaw"))}
    cols["Yaw"] = cols["Yaw"][0] % 360, "ATTITUDE.yaw"
    ts, s = msg["ATTITUDE_TARGET"]
    if len(ts):
        use = (s["type_mask"] & 128) == 0
        for n, v in zip(("DesRoll", "DesPitch", "DesYaw"), degrees_from_quaternion(*s["q"][use].T)):
            cols[n] = hold(ts[use], v, t, 1.0), "ATTITUDE_TARGET.q"
    else:
        ts, s = msg["NAV_CONTROLLER_OUTPUT"]
        for n, f in (("DesRoll", "nav_roll"), ("DesPitch", "nav_pitch")):
            cols[n] = hold(ts, s[f], t, 1.0), f"NAV_CONTROLLER_OUTPUT.{f}"
    c.add("ATT", t, cols)
    c.add("RATE", t, {n: (np.degrees(a[f].astype(float)), f"ATTITUDE.{f}") for n,
                      f in (("R", "rollspeed"), ("P", "pitchspeed"), ("Y", "yawspeed"))})

    for i, name in enumerate(("GPS_RAW_INT", "GPS2_RAW")):
        t, g = msg[name]
        if i and not (g["fix_type"] > 1).any():
            continue
        fix = np.where(px & (g["fix_type"] == 8), 1, g["fix_type"])  # PX4: a position guessed from older ones
        none = (g["lat"] == 0) & (g["lon"] == 0)
        top = 65535
        c.add("GPS", t, {
            "Status": (fix, f"{name}.fix_type"), "Lat": (_known(g["lat"], none, 1e-7), f"{name}.lat"),
            "Lng": (_known(g["lon"], none, 1e-7), f"{name}.lon"), "Alt": (_known(g["alt"], none, 1e-3), f"{name}.alt"),
            "Spd": (_known(g["vel"], g["vel"] == top, 0.01), f"{name}.vel"),
            "HDop": (_known(g["eph"], (g["eph"] == 0) | (g["eph"] >= 9900), 0.01), f"{name}.eph"),
            "NSats": (_known(g["satellites_visible"],
                             (g["satellites_visible"] == 255) | (g["satellites_visible"] == 0) & (fix >= 3)),
                      f"{name}.satellites_visible")}, I=i)
        c.add("GPA", t, {"VDop": (_known(g["epv"], (g["epv"] == 0) | (g["epv"] >= 9900), 0.01), f"{name}.epv"),
                         "HAcc": (_known(g["h_acc"], (g["h_acc"] == 0) | (g["h_acc"] > 1e8), 1e-3), f"{name}.h_acc"),
                         "VAcc": (_known(g["v_acc"], (g["v_acc"] == 0) | (g["v_acc"] > 1e8), 1e-3), f"{name}.v_acc")}, I=i)
    t, g = msg["GLOBAL_POSITION_INT"]
    none = (g["lat"] == 0) & (g["lon"] == 0)
    src = "GLOBAL_POSITION_INT"
    c.add("POS", t, {"Lat": (_known(g["lat"], none, 1e-7), f"{src}.lat"), "Lng": (_known(g["lon"], none, 1e-7), f"{src}.lon"),
                     "Alt": (_known(g["alt"], none, 1e-3), f"{src}.alt"),
                     "RelHomeAlt": (g["relative_alt"] * 1e-3, f"{src}.relative_alt")})
    t, v = msg["VFR_HUD"]
    c.add("CTUN", t, {"ThO": (v["throttle"] * (1.0 if firmware == "ArduPlane" else 0.01), "VFR_HUD.throttle")})


def _power(c, msg, ours, warnings) -> None:
    t, b = msg["BATTERY_STATUS"]
    cells = np.concatenate([b["voltages"], b["voltages_ext"]], 1).astype(float) if len(t) else np.zeros((0, 14))
    cells[(cells == 0) | (cells == 65535)] = np.nan
    if np.isfinite(cells).any():
        volt = np.where(np.isfinite(cells).any(1), np.nansum(cells, 1), np.nan) * 1e-3
        for i, number in enumerate(np.unique(b["id"])[:4].tolist()):
            k = b["id"] == number
            x, cur = b[k], b["current_battery"][k]
            i = number if ours else i  # ArduPilot sends the number of the monitor, which also names its settings
            current = _known(cur, cur == -1, 0.01)
            c.add("BAT", t[k], {
                "Volt": (volt[k], "BATTERY_STATUS.voltages"), "Curr": (current, "BATTERY_STATUS.current_battery"),
                "CurrTot": (_known(x["current_consumed"], x["current_consumed"] == -1), "BATTERY_STATUS.current_consumed")
                if (np.nan_to_num(current) != 0).any() else None,
                "RemPct": (_known(x["battery_remaining"], x["battery_remaining"] < 0), "BATTERY_STATUS.battery_remaining"),
                "Temp": (temperature(_known(x["temperature"], x["temperature"] == 32767), warnings, 0.01),
                         "BATTERY_STATUS.temperature")}, I=i)
            v = cells[k]
            used = np.flatnonzero(np.isfinite(v).any(0))
            # The first entry is the whole pack when cells are not measured. Equal entries are an average, not a measurement.
            full = v[:, used][np.isfinite(v[:, used]).all(1)]
            if len(used) > 1 and (full < 6000).all() and (np.ptp(full, 1) > 0).any():
                c.add("BCL", t[k], {f"V{j + 1}": (v[:, j], "BATTERY_STATUS.voltages") for j in used}, I=i)
    else:
        t, s = msg["SYS_STATUS"]
        off = (s["voltage_battery"] == 0) | (s["voltage_battery"] == 65535)
        c.add("BAT", t, {"Volt": (_known(s["voltage_battery"], off, 1e-3), "SYS_STATUS.voltage_battery"),
                         "Curr": (_known(s["current_battery"], off | (s["current_battery"] == -1), 0.01),
                                  "SYS_STATUS.current_battery"),
                         "RemPct": (_known(s["battery_remaining"], off | (s["battery_remaining"] < 0)),
                                    "SYS_STATUS.battery_remaining")}, I=0)
    t, v = msg["POWER_STATUS"]
    c.add("POWR", t, {"Vcc": (_known(v["Vcc"], v["Vcc"] == 0, 1e-3), "POWER_STATUS.Vcc"),
                      "VServo": (_known(v["Vservo"], v["Vservo"] == 0, 1e-3), "POWER_STATUS.Vservo")})


def _sensors(c, msg, ours, px_version) -> None:
    # ArduPilot fills RAW_IMU in the same units as SCALED_IMU (GCS_Common.cpp). Others send raw counts.
    first = "SCALED_IMU" if len(msg["SCALED_IMU"][0]) or not ours else "RAW_IMU"
    for i, name in enumerate((first, "SCALED_IMU2", "SCALED_IMU3")):
        t, s = msg[name]
        still = (s["xacc"] == 0) & (s["yacc"] == 0) & (s["zacc"] == 0)
        c.add("IMU", t, {**{f"Acc{a}": (_known(s[f"{a.lower()}acc"], still, 9.80665e-3), f"{name}.{a.lower()}acc")
                            for a in "XYZ"},
                         **{f"Gyr{a}": (_known(s[f"{a.lower()}gyro"], still, 1e-3), f"{name}.{a.lower()}gyro") for a in "XYZ"},
                         "T": (_known(s["temperature"], s["temperature"] == 0, 0.01), f"{name}.temperature")}, I=i)
        none = (s["xmag"] == 0) & (s["ymag"] == 0) & (s["zmag"] == 0)
        c.add("MAG", t, {f"Mag{a}": (_known(s[f"{a.lower()}mag"], none), f"{name}.{a.lower()}mag") for a in "XYZ"}, I=i)
    t, v = msg["VIBRATION"]
    clips = {f"Clip{i}": (v[f"clipping_{i}"], f"VIBRATION.clipping_{i}") for i in range(3)}
    if ours:
        c.add("VIBE", t, {**{f"Vibe{a}": (v[f"vibration_{a.lower()}"], f"VIBRATION.vibration_{a.lower()}") for a in "XYZ"},
                          **clips})
    elif px_version > (0, 0):  # PX4 puts its own metric in the Z field. It is in m/s² from version 1.13 on.
        c.add("PX4V", t, {"Acc": (v["vibration_z"], "VIBRATION.vibration_z") if px_version >= (1, 13) else None,
                          "Clip": clips["Clip0"]}, I=0)
    t, o = msg["SERVO_OUTPUT_RAW"]
    k = o["port"] == 0
    t, o = t[k], o[k]
    outs = [o[f"servo{i}_raw"].astype(float) for i in range(1, 17)]
    used = np.concatenate([v[(v != 0) & (v != 65535)] for v in outs])
    if len(used) and np.mean((used >= 500) & (used <= 2500)) > 0.99:  # else not servo pulses
        c.add("RCOU", t, {f"C{i + 1}": (_known(v, (v < 500) | (v > 2500)), f"SERVO_OUTPUT_RAW.servo{i + 1}_raw") for i,
                          v in enumerate(outs)})
    for first, name in ((0, "ESC_TELEMETRY_1_TO_4"), (4, "ESC_TELEMETRY_5_TO_8"), (8, "ESC_TELEMETRY_9_TO_12")):
        t, e = msg[name]
        for j in range(4):
            on = e["count"][:, j] > 0  # packets received from this ESC
            if on.any():
                c.add("ESC", t[on], {n: (e[f][on, j] * scale, f"{name}.{f}") if e[f][on, j].any() else None for n, f, scale in
                                     (("RPM", "rpm", 1.0), ("Volt", "voltage", 0.01), ("Curr", "current", 0.01),
                                      ("Temp", "temperature", 1.0))},
                      I=first + j)


def _estimator(c, msg, params, px, version) -> None:
    """The ratios have the meaning of XKF4: the square root of the test ratio, so 1 is where a measurement is refused."""
    p = ekf_family(params) or "XKF"
    t, e = msg["EKF_STATUS_REPORT"]
    names = {"SV": "velocity_variance", "SP": "pos_horiz_variance", "SH": "pos_vert_variance", "SM": "compass_variance",
             "SVT": "airspeed_variance"}
    src = "EKF_STATUS_REPORT"
    if not len(t):
        (t, e), src = msg["ESTIMATOR_STATUS"], "ESTIMATOR_STATUS"
        names = {"SV": "vel_ratio", "SP": "pos_horiz_ratio", "SH": "pos_vert_ratio", "SM": "mag_ratio", "SVT": "tas_ratio"}
    if px and version == (1, 11):  # see ulog.py
        del names["SH"]
    note = "" if not px or (0, 0) < version < (1, 16) else SMOOTHED if version > (0, 0) else MAYBE_SMOOTHED
    c.add(p + "4", t, {n: (_known(e[f], ~(e[f] > 0)), f"{src}.{f}{note}") for n, f in names.items()})  # zero: this sensor was not used
    t, l = msg["LOCAL_POSITION_NED"]
    c.add(p + "1", t, {n: (l[f].astype(float), f"LOCAL_POSITION_NED.{f}") for n, f in
                       (("PN", "x"), ("PE", "y"), ("PD", "z"), ("VN", "vx"), ("VE", "vy"), ("VD", "vz"))})


def _mission(c, p, me, px, last_armed, warnings) -> None:
    """The items of one mission transfer, read back from the vehicle or sent to it: the last one before the final disarming.

    A shorter new mission does not replace all items of the old one, so the transfers must not be mixed.
    """
    def rows(name):
        t, m, k = p.get(name)
        mine = (p.sys[k] == me[0]) & (p.comp[k] == me[1])
        ok = np.isin(m["mission_type"], (0, 255) if name == "MISSION_CLEAR_ALL" else (0,)) & (mine | (m["target_system"] == me[0]))
        return t[ok], m[ok], k[ok], mine[ok]

    items = {name: rows(name) for name in MISSION}
    at = np.sort(np.concatenate([x[2] for x in items.values()]))
    _, m, counted, mine = rows("MISSION_COUNT")
    later = np.searchsorted(at, np.append(counted[1:], len(p.id))) - np.searchsorted(at, counted)
    use = ~mine | (later > 0)  # a vehicle can be asked for the number alone
    starts = np.concatenate([counted[use], rows("MISSION_CLEAR_ALL")[2]])
    sizes = np.concatenate([m["count"][use].astype(int), np.zeros(len(starts) - use.sum(), int)])[np.argsort(starts)]
    read_back = np.concatenate([mine[use], np.zeros(len(starts) - use.sum(), bool)])[np.argsort(starts)]
    starts, first, stop = np.sort(starts), 0, len(p.id)

    def received(i):
        a, b = starts[i], np.append(starts, len(p.id))[i + 1]
        return len(np.unique(np.concatenate([x[1]["seq"][(x[2] > a) & (x[2] < b)] for x in items.values()])))

    if len(starts):
        i = max(np.searchsorted(starts, last_armed, "right") - 1, 0)
        got = received(i)
        if got < sizes[i] and read_back[i] and i and sizes[i - 1] == sizes[i] and received(i - 1) == sizes[i]:
            i, got = i - 1, sizes[i]  # an unfinished read-back does not replace the complete mission before it
        first, stop = starts[i], np.append(starts, stop)[i + 1]
        if got < sizes[i]:
            warnings.append(f"Only {got} of {sizes[i]} mission items were received, so the planned route is not complete.")
    for name, (t, m, k, _) in items.items():
        ok = (k >= first) & (k < stop)
        t, m = t[ok], m[ok]
        scale = 1e-7 if name.endswith("INT") else 1.0
        lat, lon = m["x"] * scale, m["y"] * scale
        none = (lat == 0) & (lon == 0) | ~np.isin(m["frame"], (0, 3, 5, 6, 10, 11))  # other frames hold metres, not degrees
        # PX4 has no home item
        c.add("CMD", t, {"CNum": (m["seq"].astype(float) + px, f"{name}.seq"), "CId": (m["command"], f"{name}.command"),
                         "Lat": (_known(lat, none), f"{name}.x"), "Lng": (_known(lon, none), f"{name}.y"),
                         "Alt": (_known(m["z"], none), f"{name}.z"),
                         "Prm1": (m["param1"], f"{name}.param1"), "Prm2": (m["param2"], f"{name}.param2"),
                         "Frame": (m["frame"].astype(float), f"{name}.frame")})
    t, h, _ = p.get("HOME_POSITION", me)
    ok = (h["latitude"] != 0) | (h["longitude"] != 0)
    c.add("ORGN", t[ok], {"Type": (np.ones(int(ok.sum())), "HOME_POSITION.latitude"),
                          "Lat": (h["latitude"][ok] * 1e-7, "HOME_POSITION.latitude"),
                          "Lng": (h["longitude"][ok] * 1e-7, "HOME_POSITION.longitude"),
                          "Alt": (h["altitude"][ok] * 1e-3, "HOME_POSITION.altitude")})


def _texts(t, m) -> list[tuple[float, int, str]]:
    """Status texts, with long ones rejoined and the copies from a second radio link left out."""
    out: list[list] = []
    parts: dict[int, tuple[int, list]] = {}
    seen: dict[str, float] = {}
    for at, level, raw, number, seq in zip(t[:MAX_TEXTS].tolist(), *(m[f][:MAX_TEXTS].tolist()
                                                                     for f in ("severity", "text", "id", "chunk_seq"))):
        text = raw.decode("utf-8", "replace").strip()
        last = parts.get(number)
        if number and seq and last and at - last[1][0] < 5:
            if seq == last[0] + 1:
                last[1][2] = (last[1][2] + raw.decode("utf-8", "replace"))[:600]
                parts[number] = seq, last[1]
            continue
        row = [at, min(level, 7), text]
        if number and not seq:
            parts[number] = 0, row
        if text and not at - seen.get(text, -1e9) < 0.5:
            out.append(row)
            seen[text] = at
    return [(at, level, " ".join(text.split())) for at, level, text in out]


def _status(c, t, h, armed, landed, firmware, px) -> list[dict]:
    """Modes, arming, flight state and the failsafe state from the heartbeat. Times are still those of the ground station."""
    k = changes(h["custom_mode"])
    modes = np.array([px4.custom_mode(int(n)) for n in h["custom_mode"][k]], object) if px else h["custom_mode"][k]
    c.add("MODE", t[k], {"Mode": (modes, "HEARTBEAT.custom_mode")} if px or firmware in FIRMWARES.values() else {})
    k = changes(armed)
    c.add("ARM", t[k], {"ArmState": (armed[k].astype(float), "HEARTBEAT.base_mode")})
    c.add("BEAT", t, {"State": (h["system_status"], "HEARTBEAT.system_status")})  # shows where the link was up
    events = px4.arming_events(t[k], armed[k], "HEARTBEAT.base_mode")

    state = h["system_status"]
    tl, l = landed
    known = l["landed_state"] > 0  # 1 on ground, 2 in air, 3 taking off, 4 landing
    if known.any():
        tl, fly, src = tl[known], l["landed_state"][known] != 1, "EXTENDED_SYS_STATE.landed_state"
    elif firmware in ("ArduCopter", "ArduPlane"):  # STANDBY means landed, ACTIVE means flying; other states do not say
        known = (state == 3) | (state == 4)
        tl, fly, src = t[known], state[known] == 4, "HEARTBEAT.system_status"
    else:
        tl, fly, src = t[:0], np.zeros(0, bool), ""
    fly = fly & (hold(t, armed, tl, 5.0) == 1)  # a disarmed vehicle is not flying, whatever its landing detector says
    k = changes(fly)
    c.add("STAT", tl[k], {"isFlying": (fly[k].astype(float), src)})

    if px:
        c.add("FSAF", t[armed], {"On": ((state[armed] == 5).astype(float), "HEARTBEAT.system_status")})
    if not px and firmware not in ("ArduCopter", "ArduPlane", "Rover"):
        return events
    for value, kind, status, title in ((5, "failsafe", "warning", "Failsafe active"),
                                       (6, "crash", "critical", "The autopilot reports a crash") if firmware == "ArduPlane" else
                                       (8, "event", "critical", "Flight terminated")):
        on = (state == value) & armed
        for i in np.flatnonzero(on & ~np.concatenate([[False], on[:-1]]))[:100]:
            events.append(px4.event(t[i], kind, status, title, "The heartbeat gives no reason.", "HEARTBEAT.system_status"))
    return events
