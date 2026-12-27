"""ArduPilot DataFlash logs, binary (.BIN) and text (.log).

pymavlink finds the records and their formats. Values are decoded here as whole columns,
which is far faster than one Python object per message and lets us account for bad bytes.
"""
import contextlib
import io
import mmap
import re
from collections import defaultdict

import numpy as np
from pymavlink import DFReader

from .log import Log, LogError, Table

DTYPES = {
    "a": "V64", "b": "i1", "B": "u1", "g": "<f2", "h": "<i2", "H": "<u2", "i": "<i4", "I": "<u4",
    "f": "<f4", "d": "<f8", "n": "S4", "N": "S16", "Z": "S64", "c": "<i2", "C": "<u2", "e": "<i4",
    "E": "<u4", "L": "<i4", "M": "u1", "q": "<i8", "Q": "<u8",
}
SCALE = {"c": 0.01, "C": 0.01, "e": 0.01, "E": 0.01, "L": 1e-7}
# Tables that only describe the log. They have no useful data columns for analysis.
META = {"FMT", "FMTU", "UNIT", "MULT", "FILE"}
# Second and third sensors had their own message names before instance fields existed.
RENAMED = {"GPS2": ("GPS", 1), "GPA2": ("GPA", 1), "BAT2": ("BAT", 1), "CURR2": ("BAT", 1), "CUR2": ("BAT", 1),
           "IMU2": ("IMU", 1), "IMU3": ("IMU", 2), "BAR2": ("BARO", 1), "BAR3": ("BARO", 2),
           "MAG2": ("MAG", 1), "MAG3": ("MAG", 2), "CURR": ("BAT", 0)}


def _refuse_endless_records(path) -> None:
    """A record type declared shorter than its own header makes the indexer loop forever."""
    with open(path, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as m:
        if re.search(rb"\xa3\x95\x80.[\x00-\x02]", m, re.S):
            raise LogError("The log is too damaged to read (impossible record length).")


def parse_binary(path) -> Log:
    _refuse_endless_records(path)
    noise = io.StringIO()  # pymavlink prints complaints; we report damage ourselves
    try:
        with contextlib.redirect_stdout(noise), contextlib.redirect_stderr(noise):
            reader = DFReader.DFReader_binary(str(path))
    except Exception as e:
        raise LogError(f"The log is too damaged to read ({type(e).__name__}).") from e
    try:
        size = reader.data_len
        data = np.frombuffer(reader.data_map, np.uint8)
        raw, starts, ends = {}, [], []
        truncated = False
        for type_id, fmt in reader.formats.items():
            offsets = np.asarray(reader.offsets[type_id], np.int64)
            if not len(offsets):
                continue
            whole = offsets + fmt.len <= size
            truncated |= not whole.all()
            offsets = offsets[whole]
            starts.append(offsets)
            ends.append(offsets + fmt.len)
            dtype = np.dtype([(c, DTYPES[f]) for c, f in zip(fmt.columns, fmt.format)])
            if fmt.name in META or dtype.itemsize != fmt.len - 3 or not len(offsets):
                continue
            rows = np.empty((len(offsets), dtype.itemsize), np.uint8)
            for i in range(0, len(offsets), 65536):  # chunked: keeps the index array small
                o = offsets[i:i + 65536, None] + 3
                rows[i:i + 65536] = data[o + np.arange(dtype.itemsize)]
            rec = rows.view(dtype)[:, 0]
            raw[fmt.name] = ({c: _scaled(rec[c], f) for c, f in zip(fmt.columns, fmt.format)}, fmt.format, offsets)
        if not starts:
            raise LogError("The log contains no readable records.")
        starts, ends = np.sort(np.concatenate(starts)), np.sort(np.concatenate(ends))
        # Padding after the last record is normal on flash-chip logs, so only count holes between records.
        bad = int(np.maximum(starts[1:] - ends[:-1], 0).sum() + starts[0]) if len(starts) else 0
        del data
    finally:
        with contextlib.suppress(BufferError):
            reader.close()
    log = _build(raw, "ArduPilot DataFlash (binary)")
    log.bad_bytes, log.truncated = bad, truncated
    return log


def _scaled(col, fmt):
    return col * SCALE[fmt] if fmt in SCALE else col.copy()


def parse_text(path) -> Log:
    formats: dict[str, tuple[str, list[str]]] = {}
    rows, lines = defaultdict(list), defaultdict(list)
    bad = 0
    header = []
    with open(path, encoding="utf-8", errors="replace") as f:
        for number, line in enumerate(f):
            name, _, rest = line.strip().partition(",")
            if name == "FMT":
                p = [s.strip() for s in rest.split(",")]
                if len(p) >= 5:
                    formats[p[2]] = (p[3], p[4:])
                continue
            if name not in formats:
                if formats:
                    bad += len(line)
                elif len(header) < 20 and line.strip():  # firmware and board lines before the first FMT
                    header.append((0.0, line.strip()[:200]))
                continue
            fmt, cols = formats[name]
            vals = [s.strip() for s in rest.split(",", len(cols) - 1)]
            if len(vals) == len(cols) == len(fmt):
                rows[name].append(vals)
                lines[name].append(number)
            else:
                bad += len(line)
    raw = {}
    for name, rs in rows.items():
        if name in META:
            continue
        fmt, cols = formats[name]
        out = {}
        for c, f, vals in zip(cols, fmt, zip(*rs)):
            if f in "nNZaM":  # text logs may store a mode as its name
                out[c] = np.array(vals, dtype=object)
            else:
                out[c] = np.array([_num(v) for v in vals])
        raw[name] = (out, fmt, np.array(lines[name]))
    if not raw:
        raise LogError("The log contains no readable records.")
    log = _build(raw, "ArduPilot DataFlash (text)")
    log.bad_bytes = bad
    log.messages = header + log.messages
    return log


def _num(v: str) -> float:
    try:
        return float(v)
    except ValueError:
        return np.nan


def _build(raw: dict[str, tuple[Table, str, np.ndarray]], format: str) -> Log:
    """`raw` maps a record name to its columns, format characters and position of each row in the file."""
    params = {}
    if "PARM" in raw:
        p = raw["PARM"][0]
        params = {n: float(v) for n, v in zip(as_text(p["Name"]), p["Value"]) if n and np.isfinite(v)}

    timed: dict[str, Table] = {}
    untimed = []
    for name, (tb, fmt, _) in raw.items():
        if name in ("CURR", "CURR2", "CUR2", "BAT", "BAT2"):
            _legacy_power_units(tb, fmt)
        gps = name in ("GPS", "GPS2")
        if "TimeUS" in tb:
            us = tb["TimeUS"].astype(np.float64)
        elif gps and "T" in tb:  # old GPS records: T is the autopilot clock, TimeMS is GPS time
            us = tb["T"] * 1e3
        elif gps and "Time" in tb:  # older still: GPS time of week is the only clock in the log
            us = np.where(tb["Time"] > 0, tb["Time"] * 1e3, np.nan)
        elif "TimeMS" in tb:
            us = tb["TimeMS"] * 1e3
        else:
            untimed.append(name)
            continue
        timed[name] = {**tb, "t": us / 1e6}
    if not timed:
        raise LogError("This log has no timestamps at all, which happens with very old ArduPilot versions. "
                       "Any result would be a guess, so it was not analysed.")
    warnings = _place_untimed(raw, timed, untimed)

    t0, t1, dropped = _clean_times(timed)
    tables: dict[str, Table] = {}
    for name, tb in timed.items():
        if not len(tb["t"]):
            continue
        tb["t"] = tb["t"] - t0
        new, inst = RENAMED.get(name, (name, 0))
        # The sensor number is called I, Inst or Instance depending on the record and firmware version.
        key = next((k for k in ("I", "Inst", "Instance") if k in tb), None)
        if key:
            tb["I"] = tb.pop(key)
        elif new in {n for n, _ in RENAMED.values()}:
            tb["I"] = np.full(len(tb["t"]), inst)
        if new in tables:  # merge the instances, keeping the fields they share
            old = tables[new]
            merged = {c: np.concatenate([old[c], tb[c]]) for c in old if c in tb}
            order = np.argsort(merged["t"], kind="stable")
            tables[new] = {c: v[order] for c, v in merged.items()}
        else:
            tables[new] = tb

    counts = {n: len(next(iter(tb.values()))) for n, (tb, *_) in sorted(raw.items())}
    log = Log(format=format, tables=tables, duration=t1 - t0, params=params, counts=counts,
              dropped_rows=dropped, warnings=warnings, messages=_messages(tables.get("MSG")))
    return log


def _place_untimed(raw, timed: dict[str, Table], untimed: list[str]) -> list[str]:
    """Old firmware logged some records without a time. Give each the time of the record before it."""
    flight = [n for n in untimed if n not in ("PARM", "CMD", "STRT")]
    if not flight:
        return []
    order = np.concatenate([raw[n][2] for n in timed])
    clock = np.concatenate([tb["t"] for tb in timed.values()])
    ok = np.isfinite(clock)
    if not ok.any():
        raise LogError("This log has no usable timestamps, so it was not analysed.")
    order, clock = order[ok], clock[ok]
    by_place = np.argsort(order)
    order, clock = order[by_place], clock[by_place]
    for name in flight:
        i = np.searchsorted(order, raw[name][2]) - 1
        timed[name] = {**raw[name][0], "t": clock[np.maximum(i, 0)]}
    steps = np.diff(np.unique(clock))
    step, worst = (float(np.median(steps)), float(steps.max())) if len(steps) else (0.0, 0.0)
    names = ", ".join(n[:16] for n in sorted(flight)[:30])
    return [f"This firmware logged {names} records without a time. They take the time of the "
            f"record before them, so expect errors of about {step:.2g} s, and up to {worst:.3g} s where the clock paused."]


def _legacy_power_units(tb: Table, fmt: str) -> None:
    """Integer fields mean centivolts, centiamps and millivolts. Newer firmware logs floats."""
    cols = [c for c in tb]
    for col, f in zip(cols, fmt):
        if f in "hH" and col in ("Volt", "Curr", "VoltR"):
            tb[col] = tb[col] / 100.0
        elif f in "hH" and col == "Vcc":
            tb[col] = tb[col] / 1000.0


def _clean_times(timed: dict[str, Table]) -> tuple[float, float, int]:
    """Drop records whose timestamp is far from the rest: corrupted bytes that looked valid.

    A real pause in logging leaves many records on both sides, so those are kept.
    """
    every = np.sort(np.concatenate([tb["t"] for tb in timed.values()]))
    every = every[np.isfinite(every)]
    if not len(every):
        raise LogError("The log contains no readable timestamps.")
    cuts = np.flatnonzero(np.diff(every) > 60) + 1
    groups = [g for g in np.split(every, cuts) if len(g) > max(5, 0.001 * len(every))]
    if not groups:
        groups = [every]
    lo, hi = groups[0][0], groups[-1][-1]
    dropped = 0
    for name, tb in timed.items():
        ok = (tb["t"] >= lo) & (tb["t"] <= hi)
        dropped += int((~ok).sum())
        order = np.flatnonzero(ok)
        order = order[np.argsort(tb["t"][order], kind="stable")]
        if len(order) != len(ok) or (np.diff(order) < 0).any():
            timed[name] = {c: v[order] for c, v in tb.items()}
    return float(lo), float(hi), dropped


def as_text(col) -> list[str]:
    return [(v.split(b"\0")[0].decode("utf-8", "replace") if isinstance(v, bytes) else str(v))[:300] for v in col.tolist()]


def _messages(tb: Table | None) -> list[tuple[float, str]]:
    """Rejoin long messages that newer firmware splits into numbered chunks."""
    if tb is None or "Message" not in tb:
        return []
    out: list[tuple[float, str]] = []
    seq = tb.get("Seq", np.zeros(len(tb["t"])))
    for t, s, text in zip(tb["t"].tolist(), seq, as_text(tb["Message"])):
        if s and out:
            out[-1] = (out[-1][0], (out[-1][1] + text)[:1000])
        else:
            out.append((t, text))
    return out
