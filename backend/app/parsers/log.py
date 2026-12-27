"""The format-independent view of a log that the analysis works on."""
from dataclasses import dataclass, field

import numpy as np

Table = dict[str, np.ndarray]
# Ends the source name of an EKF test ratio that PX4 smoothed and capped before logging it, for certain or possibly.
SMOOTHED, MAYBE_SMOOTHED = " (smoothed)", " (may be smoothed)"
# MAV_TYPE of the MAVLink standard, which PX4 also logs
VEHICLE_TYPES = {**dict.fromkeys((2, 13, 14, 15, 29, 35), "Multicopter"), **dict.fromkeys((3, 4), "Helicopter"), 1: "Fixed-wing",
                 10: "Rover", 12: "Underwater ROV", **dict.fromkeys(range(19, 26), "VTOL")}


class LogError(Exception):
    """The log cannot be analysed. The message is shown to the user."""


@dataclass
class Log:
    format: str
    tables: dict[str, Table]  # every table has "t": seconds from the first record, ascending
    duration: float
    params: dict[str, float] = field(default_factory=dict)
    messages: list[tuple[float, str]] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    bad_bytes: int = 0  # unreadable bytes between valid records
    dropped_rows: int = 0  # records with impossible timestamps
    truncated: bool = False
    # Parsers for other formats fill `tables` with ArduPilot record names, columns and units, so the analysis
    # works on one vocabulary. These fields carry what does not fit that vocabulary.
    autopilot: str = "ArduPilot"  # or "PX4" or "other"; decides which rules have a verified limit
    origin: dict[str, str] = field(default_factory=dict)  # "BAT.Volt" -> "SYS_STATUS.voltage_battery", for display
    # firmware, version, git_hash, board, vehicle, frame, started_at, simulated
    identity: dict[str, str | bool | None] = field(default_factory=dict)
    events: list[dict] = field(default_factory=list)  # already decoded: t, kind, status, title, detail, source
    lossy: bool = False  # a telemetry copy: a record that is absent proves nothing, and the end is not a power loss

    def get(self, name: str, *cols: str, inst: int | None = None) -> Table | None:
        """Table `name`, or None when it is empty or lacks one of `cols`. Filters by instance."""
        tb = self.tables.get(name)
        if tb is None or any(c not in tb for c in cols):
            return None
        if inst is not None:
            key = next((k for k in ("I", "IMU", "C") if k in tb), None)
            if key is None:
                return tb if inst == 0 else None
            sel = tb[key] == inst
            tb = {k: v[sel] for k, v in tb.items()}
        return tb if len(tb["t"]) else None


class Columns:
    """Collects converted columns from another log format as ArduPilot tables."""

    def __init__(self):
        self.origin: dict[str, str] = {}
        self._parts: dict[str, list[Table]] = {}

    def add(self, name: str, t, cols: dict[str, tuple | None], **keys) -> None:
        """`cols` maps a column to (values, source name), or to None when the log lacks it. `keys` are constants, such as I=0.

        Not-a-number means unknown. A column that is never known is left out, so it counts as missing, not as zero.
        """
        out: Table = {}
        for col, got in cols.items():
            if got is None:
                continue
            v = np.asarray(got[0])
            if v.dtype != object:
                v = v.astype(np.float32 if v.dtype == np.float32 else np.float64)
                v[~np.isfinite(v)] = np.nan
                if np.isnan(v).all():
                    continue
            out[col] = v
            if "I" in keys:
                self.origin.setdefault(f"{name}[{keys['I']}].{col}", got[1])
            self.origin.setdefault(f"{name}.{col}", got[1])
        if not out or not len(t):
            return
        self.origin.setdefault(name, cols[next(iter(out))][1].split(".")[0])
        out |= {k: np.full(len(t), v) for k, v in keys.items()}
        self._parts.setdefault(name, []).append({**out, "t": np.asarray(t, np.float64)})

    def finish(self) -> tuple[dict[str, Table], float, float, int]:
        """(tables in time order from zero, time of the first record, duration, rows with impossible times)."""
        from .dataflash import _clean_times

        joined = {}
        for name, parts in self._parts.items():
            cols = dict.fromkeys(c for p in parts for c in p)  # instances may differ in what they record
            joined[name] = {c: np.concatenate([p.get(c, np.full(len(p["t"]), np.nan)) for p in parts]) for c in cols}
        if not joined:
            raise LogError("The log has none of the records that the analysis needs.")
        lo, hi, dropped = _clean_times(joined)
        tables = {n: tb for n, tb in joined.items() if len(tb["t"])}
        for tb in tables.values():
            tb["t"] = tb["t"] - lo
        return tables, lo, hi - lo, dropped


def degrees_from_quaternion(w, x, y, z):
    """Roll, pitch and yaw (0 to 360) in degrees."""
    w, x, y, z = (np.asarray(v, float) for v in (w, x, y, z))
    n = w * w + x * x + y * y + z * z
    n = np.where(np.abs(n - 1) < 0.1, n, np.nan)  # all zeros means that no attitude was known
    return (np.degrees(np.arctan2(2 * (w * x + y * z), n - 2 * (x * x + y * y))),
            np.degrees(np.arcsin(np.clip(2 * (w * y - z * x) / n, -1, 1))),
            np.degrees(np.arctan2(2 * (w * z + x * y), n - 2 * (y * y + z * z))) % 360)


def temperature(v, warnings, scale=1.0):
    """Battery temperatures in °C. Zero means unknown. Some drivers log another scale, which gives impossible values."""
    v = np.asarray(v, float) * scale
    bad = np.isfinite(v) & ((v < -60) | (v > 200))
    text = "The log holds battery temperatures that are impossible, so they were left out."
    if bad.any() and text not in warnings:
        warnings.append(text)
    return np.where(bad | (v == 0), np.nan, v)


def ekf_family(params) -> str | None:
    """Record prefix of the estimator that the settings name, or None when they do not tell. For telemetry of ArduPilot."""
    if (kind := params.get("AHRS_EKF_TYPE")) is not None:
        return {1: "EKF", 2: "NKF", 3: "XKF"}.get(kind)
    found = [p for p, prefix in (("EKF", "EKF_"), ("NKF", "EK2_"), ("XKF", "EK3_")) if any(n.startswith(prefix) for n in params)]
    return found[0] if len(found) == 1 else None


def changes(v):
    """Positions where `v` starts or differs from the row before."""
    return np.flatnonzero(np.concatenate([[True], v[1:] != v[:-1]])) if len(v) else np.array([], int)


def hold(t_ref, v_ref, t, max_age: float):
    """The last value recorded before each `t`, or not-a-number when it is older than `max_age` seconds."""
    if not len(t_ref):
        return np.full(len(t), np.nan)
    i = np.searchsorted(t_ref, t, "right") - 1
    age = t - t_ref[np.maximum(i, 0)]
    return np.where((i >= 0) & (age <= max_age), np.asarray(v_ref, float)[np.maximum(i, 0)], np.nan)
