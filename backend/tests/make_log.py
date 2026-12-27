"""Writes small, valid ArduPilot .BIN logs with chosen faults. For tests only: these are not real flights.

Every log carries a SIM_ parameter, so the application marks it as simulated.
"""
import struct

import numpy as np

HEAD = b"\xa3\x95"
CODES = {"Q": "Q", "B": "B", "f": "f", "c": "h", "C": "H", "L": "i", "I": "I", "H": "H", "N": "16s", "Z": "64s", "n": "4s"}
FORMATS = {
    "PARM": (129, "QNf", "TimeUS,Name,Value"), "MSG": (130, "QZ", "TimeUS,Message"), "EV": (131, "QB", "TimeUS,Id"),
    "ERR": (132, "QBB", "TimeUS,Subsys,ECode"), "MODE": (133, "QBBB", "TimeUS,Mode,ModeNum,Rsn"),
    "GPS": (134, "QBBIHBcLLffffB", "TimeUS,I,Status,GMS,GWk,NSats,HDop,Lat,Lng,Alt,Spd,GCrs,VZ,U"),
    "BAT": (135, "QBfffff", "TimeUS,Inst,Volt,VoltR,Curr,CurrTot,Res"), "VIBE": (136, "QBfffI", "TimeUS,IMU,VibeX,VibeY,VibeZ,Clip"),
    "ATT": (137, "Qffffff", "TimeUS,DesRoll,Roll,DesPitch,Pitch,DesYaw,Yaw"), "POS": (138, "QLLff", "TimeUS,Lat,Lng,Alt,RelHomeAlt"),
    "CTUN": (139, "Qff", "TimeUS,ThO,Alt"), "POWR": (140, "Qf", "TimeUS,Vcc"),
}
PARAMS = {"SIM_SPEEDUP": 1, "BATT_LOW_VOLT": 14.0, "BATT_CRT_VOLT": 13.2, "BATT_LOW_TIMER": 10, "BATT_CAPACITY": 5000, "EK3_GLITCH_RAD": 25}


def record(name: str, *values) -> bytes:
    type_id, fmt, _ = FORMATS[name]
    values = [v.encode() if isinstance(v, str) else round(v * 100) if f in "cC" else round(v * 1e7) if f == "L" else v
              for f, v in zip(fmt, values)]
    return HEAD + bytes([type_id]) + struct.pack("<" + "".join(CODES[f] for f in fmt), *values)


def make(path, fault: str | None = None, seconds=60, vehicle="ArduCopter V4.5.7 (abcdef12)", params=None) -> None:
    """Hover flight: armed at 5 s, takeoff at 7 s, landing and disarm 5 s before the end."""
    rows = [(0.0, record("MSG", 0, vehicle))]
    rows += [(0.0, record("PARM", 0, k, float(v))) for k, v in {**PARAMS, **(params or {})}.items()]
    end = seconds - 5
    us = lambda t: int(1e6 + t * 1e6)
    ev = lambda t, i: rows.append((t, record("EV", us(t), i)))
    ev(5, 10), ev(7, 28)
    rows.append((0.1, record("MODE", us(0.1), 5, 5, 1)))
    if fault != "power_cut":
        ev(end - 1, 18), ev(end, 11)
    if fault == "crash":
        rows.append((40, record("ERR", us(40), 12, 1)))
    if fault == "radio_failsafe":
        rows += [(30, record("ERR", us(30), 5, 1)), (30.01, record("MODE", us(30.01), 6, 6, 3)), (33, record("ERR", us(33), 5, 0))]
    rng = np.random.default_rng(1)
    used = 0.0
    for t in np.arange(0, seconds, 0.1):
        if fault == "log_gap" and 25 < t < 32:
            continue
        fly = t >= 7 and (t < end - 1 or fault == "power_cut")
        alt = float(np.clip((t - 7) * 2, 0, 20)) if fly else 0.0
        if fly and fault != "power_cut":
            alt = min(alt, max(0.0, (end - 1 - t) * 2))
        lat, lon = -35.0 + 0.00001 * min(max(t - 7, 0), end - 8), 149.0
        rows.append((t, record("ATT", us(t), 0, float(rng.normal(0, 1)), 0, float(rng.normal(0, 1)), 90, 90)))
        rows.append((t, record("POS", us(t), lat, lon, 500 + alt, alt)))
        rows.append((t, record("CTUN", us(t), 0.4 if fly else 0.0, alt)))
        current = (20 + 10 * np.sin(t)) if fly else 0.5
        used += current * 0.1 / 3.6
        volt = 16.4 - 0.02 * current - used * 0.0005
        if fault == "low_battery" and 30 < t < 45:
            volt = 13.6
        if fault == "voltage_dip" and 30 < t < 33:
            volt = 13.6
        if fault != "no_battery":
            rows.append((t, record("BAT", us(t), 0, volt, volt + 0.02 * current, current if fault != "no_current" else 0.0,
                                   used if fault != "no_current" else 0.0, 0.02)))
        vibe = 45.0 if fault == "vibration" and 20 < t < 40 else 70.0 if fault == "severe_vibration" and 20 < t < 40 else 8.0
        clip = int(max(0, t - 10) * 10) if fault == "clipping" else 0
        if fault != "no_vibration":
            rows.append((t, record("VIBE", us(t), 0, vibe, vibe * 0.8, 6.0, clip)))
        rows.append((t, record("POWR", us(t), 5.0 - (0.4 if fault == "brownout" and 30 < t < 31 else 0))))
        if round(t * 10) % 2 == 0 and not (fault == "gps_records_missing" and 20 < t < 30):
            lost = fault == "gps_loss" and 20 < t < 30
            jump = 0.001 if fault == "gps_jump" and t > 30 else 0  # about 110 m
            rows.append((t, record("GPS", us(t), 0, 1 if lost else 3, 200_000_000 + int(t * 1000), 2300, 4 if lost else 16,
                                   9.9 if lost else 0.8, 0.0 if lost else lat + jump, 0.0 if lost else lon, 500 + alt,
                                   1.1 if fly else 0.0, 0.0, 0.0, 1)))
    rows.sort(key=lambda r: r[0])
    out = b""
    for name, (type_id, fmt, cols) in {"FMT": (128, "BBnNZ", "Type,Length,Name,Format,Columns"), **FORMATS}.items():
        size = 3 + struct.calcsize("<" + "".join(CODES[f] for f in fmt))
        out += HEAD + b"\x80" + struct.pack("<BB4s16s64s", type_id, size, name.encode(), fmt.encode(), cols.encode())
    with open(path, "wb") as f:
        f.write(out + b"".join(r for _, r in rows))
