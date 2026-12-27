"""Frequency analysis of accelerometer and gyro data.

Sources, best first: batches from the sensor (ISBH and ISBD), raw samples (ACC, GYR), then the filtered IMU record.
Scaling and field meanings: libraries/AP_InertialSensor/BatchSampler.cpp and LogStructure.h (Copter-4.5).
The numeric choices below are FlightLens choices, not ArduPilot limits.
"""

from collections import Counter

import numpy as np

from . import analysis as an  # as a module: analysis imports this file first

MIN_RATE = 45.0  # Hz; nominal 50 Hz records arrive a little slower
MIN_WINDOWS = 8  # averaged, so that chance does not look like a peak
MAX_JITTER = 0.15  # typical timing error of a window, as a share of the sample interval
MIN_PEAK_DB = 10.0  # above the local floor
MIN_PEAK_HZ = 5.0  # below this the aircraft's own movement dominates
MAX_SOURCES = 8
MAX_BATCHES = 50_000  # hours of real recording
MAX_WINDOWS = 6000  # per source; longer flights are sampled evenly
CELLS = 56_000  # of all spectrograms together, which keeps the JSON near 300 kB
KINDS = {"acc": ("Accelerometer", "dB, (m/s²)²/Hz", "INS_ACCEL_FILTER"), "gyr": ("Gyro", "dB, (rad/s)²/Hz", "INS_GYRO_FILTER")}


def psd(windows, rate):
    """One-sided power spectral density of each window. `windows` is (n, size); the result is (n, size // 2 + 1).

    The sum of a row times rate / size equals the variance of that window (Parseval), apart from the Hann weighting."""
    size = windows.shape[-1]
    w = 0.5 - 0.5 * np.cos(2 * np.pi * np.arange(size) / size)
    p = np.abs(np.fft.rfft((windows - windows.mean(-1, keepdims=True)) * w)) ** 2 / (rate * (w**2).sum())
    p[..., 1:-1] *= 2
    return p


def db(p):
    return 10 * np.log10(np.maximum(p, 1e-12))


def find_peaks(freqs, level) -> list[tuple[float, float]]:
    """(Hz, dB) of narrow peaks that stand clear of the spectrum around them, strongest first."""
    n = len(level)
    half = min(20, (n - 1) // 2)
    if half < 4:
        return []
    padded = np.pad(level, half, mode="reflect")
    floor = np.median(np.lib.stride_tricks.sliding_window_view(padded, 2 * half + 1), axis=1)
    k = np.flatnonzero((level[1:-1] >= level[:-2]) & (level[1:-1] > level[2:])) + 1
    k = k[(level[k] - floor[k] >= MIN_PEAK_DB) & (freqs[k] >= MIN_PEAK_HZ)]
    out: list[tuple[float, float]] = []
    for i in k[np.argsort(-level[k])]:
        if all(abs(freqs[i] - f) > 4 * (freqs[1] - freqs[0]) for f, _ in out):
            a, b, c = level[i - 1 : i + 2]
            shift = 0.5 * (a - c) / (a - 2 * b + c) if a - 2 * b + c < 0 else 0.0
            out.append((float(freqs[i] + shift * (freqs[1] - freqs[0])), float(b)))
        if len(out) == 5:
            break
    return out


# --- reading windows ------------------------------------------------------------------------


def _size(rate, limit=1024):
    return 2 ** int(np.log2(min(limit, 1024, max(rate * 2.6, 64))))


def _batches(f):
    """Complete sensor batches as {(kind, instance): [(start time, rate, samples)]}. Incomplete ones are dropped."""
    h = f.log.get("ISBH", "N", "type", "instance", "mul", "smp_cnt", "SampleUS", "TimeUS", "smp_rate")
    d = f.log.get("ISBD", "N", "seqno", "x", "y", "z")
    if not h or not d or any(d[c].dtype.kind != "V" for c in "xyz"):
        return {}, 0
    cuts = np.flatnonzero(np.diff(d["N"].astype(np.int64)) != 0) + 1
    first, last = np.concatenate([[0], cuts]), np.concatenate([cuts, [len(d["N"])]])
    lag = np.clip((h["TimeUS"].astype(float) - h["SampleUS"].astype(float)) / 1e6, 0, 60)
    out, dropped = {}, 0
    for a, b in zip(first[:MAX_BATCHES].tolist(), last.tolist()):
        k = int(np.searchsorted(h["t"], d["t"][a], "right")) - 1  # the header is written just before its first data
        count, rate = (int(h["smp_cnt"][k]), float(h["smp_rate"][k])) if k >= 0 else (0, 0.0)
        whole = (
            k >= 0
            and h["N"][k] == d["N"][a]
            and count == (b - a) * 32 >= 128
            and h["mul"][k] > 0
            and MIN_RATE <= rate <= 100_000
            and np.array_equal(d["seqno"][a:b], np.arange(b - a))
        )
        kind = {0: "acc", 1: "gyr"}.get(int(h["type"][k])) if whole else None
        t = float(h["t"][k] - lag[k])
        if not kind:
            dropped += 1
        elif an.inside(np.array([t, t + count / rate]), f.window).all():
            out.setdefault((kind, int(h["instance"][k])), []).append((t, rate, (a, b, float(h["mul"][k]))))
    return out, dropped


def _from_batches(f):
    found, dropped = _batches(f)
    d = f.log.tables.get("ISBD")
    sensors = max(1, len({*f.log.tables["IMU"]["I"].tolist()})) if f.log.get("IMU", "I") else None
    options, out = int(f.param("INS_LOG_BAT_OPT") or 0), []
    for (kind, inst), items in sorted(found.items()):
        rate = float(np.median([r for _, r, _ in items]))
        count = Counter(b - a for _, _, (a, b, _) in items).most_common(1)[0][0]
        items = [x for x in items if abs(x[1] - rate) < 0.01 * rate and x[2][1] - x[2][0] == count]
        size = _size(rate, count * 32)
        starts, parts = [], []
        for t, _, (a, b, mul) in items[:: max(1, len(items) // 2000)]:
            xyz = np.stack([np.frombuffer(d[c][a:b].tobytes(), "<i2") for c in "xyz"]) / mul
            for i in range(0, xyz.shape[1] - size + 1, size):
                starts.append(t + i / rate)
                parts.append(xyz[:, i : i + size])
        # Write_ISBH() adds the number of sensors to the second pass, which is after the filters. There is a second pass with
        # option 4, and with option 2 for sensors that log at sensor rate (option 1).
        second = bool(sensors) and inst >= sensors
        counted = bool(sensors) or not options & 4 or inst == 0  # else it can belong to either pass
        after, state = second or options & 3 == 2 and counted, ""
        if after:
            state = ", after the autopilot's filters"
        elif options & 6 == 4 and counted or options & 7 == 3 and sensors and (kind, inst + sensors) in found:
            state = ", before the filters"
        name = f"{KINDS[kind][0]}, IMU {inst - sensors + 1 if second else inst + 1}{state}"
        if options & 6 and not state:
            name = f"{KINDS[kind][0]}, sensor set {inst + 1}, filter state unknown"
        out.append((kind, name, "ISBD", rate, np.array(starts), np.array(parts), after))
    return out, dropped


def _from_records(f, table, kind, columns, clock, inst):
    """Windows from evenly timed single records. None with a reason when the timing does not allow it."""
    x = f.log.get(table, *columns, inst=inst)
    if not x:
        return None, "there are no records"
    t, v = x["t"], np.stack([x[c].astype(float) for c in columns])
    if clock in x:
        own = x[clock].astype(float) / 1e6
        t = own - np.median(own - t)
    # A record that does not follow the one before it breaks the run, so nothing is joined across it.
    ok = np.isfinite(v).all(0) & (np.abs(v) < 1e6).all(0) & np.isfinite(t) & an.inside(t, f.window)
    t, v = t[ok], v[:, ok]
    if len(t) < 64:
        return None, "there are too few records in flight"
    step = float(np.median(np.diff(t)))
    rate = 1 / step if step > 0 else 0.0
    if not MIN_RATE <= rate <= 100_000:
        return None, f"{table} was recorded at {rate:.0f} Hz, and at least 50 Hz is needed"
    size = _size(rate)
    n = (len(t) - size) // (size // 2) + 1
    if n < 1:
        return None, "the flight is too short"
    first = np.arange(n) * (size // 2)
    first = first[:: max(1, int(np.ceil(n / MAX_WINDOWS)))]
    use, grid = [], np.arange(size) - (size - 1) / 2
    for i in first.tolist():
        w = t[i : i + size]
        d = np.diff(w)
        mean = (w[-1] - w[0]) / (size - 1)
        error = w - w.mean() - grid * mean
        if d.min() > 0 and d.max() < 2.5 * step and abs(mean - step) < 0.05 * step and error.std() < MAX_JITTER * step:
            use.append(i)
    if len(use) < MIN_WINDOWS:
        return None, f"only {len(use)} periods of {table} were evenly timed and long enough; {MIN_WINDOWS} are needed"
    seconds = np.array([t[i + size - 1] - t[i] for i in use])
    rate = float((size - 1) / np.median(seconds))
    return (rate, t[use], np.stack([v[:, i : i + size] for i in use])), ""


# --- context: what is known about motor speed and filters -----------------------------------


def _markers(f):
    """(motor speeds as (low, median, high), autopilot FFT median, markers to draw, remark)."""
    speeds, out, remark = [], [], ""

    def flying(tb, col, scale=1.0, low=1.0):
        v = tb[col].astype(float)[an.inside(tb["t"], f.window)] * scale
        return v[np.isfinite(v) & (v > low) & (v < 20_000)]

    def speed(v, label):
        if len(v) >= 10:
            speeds.append(tuple(np.percentile(v, [10, 50, 90]).tolist()))
            out.append((speeds[-1][1], label))

    esc = f.log.get("ESC", "RPM", "I")
    if esc:
        motor = {i: m for m, i in f.motors["esc_of"].items()}
        for i in np.unique(esc["I"])[:12].tolist():
            name = f"Motor {motor[i]}" if i in motor else f"ESC {int(i) + 1}"  # the order of the ESCs is not that of the motors
            speed(flying({c: esc[c][esc["I"] == i] for c in ("t", "RPM")}, "RPM", 1 / 60), f"{name} speed (ESC, median)")
    rpm = f.log.get("RPM")
    for c in ("rpm1", "rpm2", "RPM"):
        if rpm and c in rpm:
            speed(flying(rpm, c, 1 / 60), f"RPM sensor {c[3:] or ''}".strip() + " (median)")
    own = None
    fft = f.log.get("FTN1", "PkAvg")
    if fft and len(v := flying(fft, "PkAvg")):
        own, limit = float(np.median(v)), f.param("FFT_MINHZ") or 0
        if own <= 1.05 * limit:  # it reports the edge of its search range when it finds nothing inside
            own, remark = (
                None,
                (
                    f"The autopilot's own FFT stayed near the lower limit of its search range ({limit:g} Hz, FFT_MINHZ), "
                    "so it is not shown as a measurement."
                ),
            )
        else:
            out.append((own, "Autopilot's own FFT (FTN1, median)"))
    for table, col in (("FTNS", "NF"), ("FTN", "NF1")):
        x = f.log.get(table, col, inst=0)
        if x and len(v := flying(x, col)) >= 10:
            out.append((float(np.median(v)), f"Notch filter in flight ({table}, median)"))
            break
    for p in ("INS_HNTCH", "INS_HNTC2"):
        if f.param(f"{p}_ENABLE") and 0 < (hz := f.param(f"{p}_FREQ") or 0) < 20_000:
            out.append((float(hz), f"Notch filter setting ({p}_FREQ)"))
    return speeds, own, [{"hz": round(hz, 1), "label": label} for hz, label in out], remark


def _peak_note(hz, step, rate, speeds, own):
    """What the peak at `hz` agrees with. A speed that moved over a wide range would agree with almost any peak, so it proves nothing."""
    notes, wide, near = [], False, max(1.5 * step, 0.02 * hz)
    for k in (1, 2, 3, 4):
        hits = [k * (hi - lo) <= 0.3 * mid for lo, mid, hi in speeds if k * lo - near <= hz <= k * hi + near]
        if any(hits):
            notes.append("matches motor speed" if k == 1 else f"matches {k} times motor speed")
            break
        wide |= bool(hits)
    if not notes:
        for k in (1, 2):  # above half the sample rate, vibration shows up at its distance from a multiple of the rate
            if any(
                k * mid > rate / 2 and k * (hi - lo) <= 0.1 * rate and abs(abs(k * mid - rate * round(k * mid / rate)) - hz)
                <= k * (hi - lo) / 2 + near
                for lo, mid, hi in speeds
            ):
                notes.append(f"could be {'' if k == 1 else '2 times '}motor speed, seen at a wrong, lower frequency")
                break
    if own and abs(hz - own) <= max(1.5 * step, 0.1 * own):
        notes.append("close to the autopilot's own FFT result")
    if not speeds:
        notes.append("could be a motor, propeller or frame vibration; motor speed was not recorded")
    elif not notes and wide:
        notes.append("motor speed changed too much in flight to compare this peak with it")
    elif not notes and any(hi > rate / 2 for _, _, hi in speeds):
        notes.append("motor speed was above what these records can show, so this peak cannot be compared with it")
    elif not notes:
        notes.append("does not match the measured motor speed; the frame or a loose part could cause it")
    text = "; ".join(notes)
    return text if text.startswith("matches") else text[0].upper() + text[1:]


# --- one source to one Spectrum -------------------------------------------------------------


def _spectrum(f, id, kind, name, source, rate, starts, windows, cells, speeds, own, markers):
    order = np.argsort(starts, kind="stable")
    starts, size = starts[order], windows.shape[-1]
    power = np.concatenate([psd(windows[order[i : i + 256]], rate) for i in range(0, len(order), 256)])[..., 1:]
    freqs = np.arange(1, size // 2 + 1) * rate / size
    level = db(power.mean(0))
    peaks = [
        {"axis": ax, "hz": round(hz, 1), "level": round(v, 1), "note": _peak_note(hz, freqs[0], rate, speeds, own)}
        for ax, row in zip("xyz", level)
        for hz, v in find_peaks(freqs, row)
    ]
    return {
        "id": id,
        "label": name,
        "source": source,
        "unit": KINDS[kind][1],
        "sample_hz": round(rate, 1),
        "resolution_hz": round(rate / size, 3),
        "windows": len(starts),
        "freqs": np.round(freqs, 2).tolist(),
        "psd": {ax: np.round(row, 1).tolist() for ax, row in zip("xyz", level)},
        "peaks": sorted(peaks, key=lambda p: -p["level"]),
        "markers": [m for m in markers if m["hz"] <= rate / 2],
        "spectrogram": _spectrogram(starts + size / rate / 2, freqs, power.sum(1), cells),
    }


def _spectrogram(t, freqs, power, cells):
    """All axes together. A time step without data is null, never filled from its neighbours."""
    if len(t) < 2 or t[-1] <= t[0]:
        return None
    step = max(1, int(np.ceil(len(freqs) / 128)))
    rows = len(freqs) // step
    span = float(t[-1] - t[0])
    n = int(np.clip(span / (1.5 * max(float(np.median(np.diff(t))), 1e-3)), 1, max(1, min(160, cells // rows))))
    k = np.minimum(((t - t[0]) / span * n).astype(int), n - 1)
    narrow = power[:, : rows * step].reshape(len(t), rows, step).max(2)  # the maximum keeps narrow peaks visible
    total, count = np.zeros((n, rows)), np.bincount(k, minlength=n)
    np.add.at(total, k, narrow)
    return {
        "t": np.round(t[0] + (np.arange(n) + 0.5) * span / n, 2).tolist(),
        "f": np.round(freqs[: rows * step].reshape(rows, step).mean(1), 1).tolist(),
        "db": [np.round(db(row / c)).astype(int).tolist() if c else [None] * rows for row, c in zip(total, count.tolist())],
    }


def analyse(f) -> dict:
    empty = lambda why: {"note": f"Frequency analysis is not possible for this log: {why}.", "sources": []}
    if not f.window:
        return empty("no flight was found in it, and ground vibration says nothing about the flight")
    found, notes, reasons = [], [], []
    batches, dropped = _from_batches(f)
    for x in batches:
        if len(x[4]) >= MIN_WINDOWS:
            found.append(x)
        else:
            reasons.append(
                f"only {len(x[4])} complete sensor batches of {x[1]} are in the flight; {MIN_WINDOWS} windows are needed"
            )
    if found:
        notes.append("Uses the sensor batches (ISBH, ISBD) that the autopilot recorded at high speed.")
    if dropped:
        notes.append(f"{dropped} incomplete batches were left out.")
    records = [
        ("ACC", "acc", ("AccX", "AccY", "AccZ")),
        ("GYR", "gyr", ("GyrX", "GyrY", "GyrZ")),
        ("IMU", "acc", ("AccX", "AccY", "AccZ")),
        ("IMU", "gyr", ("GyrX", "GyrY", "GyrZ")),
    ]
    for table, kind, columns in records:
        if any(x[0] == kind for x in found if table != "IMU" or x[3] != "IMU"):
            continue  # a better source of the same kind exists
        for inst in range(3):
            if not f.log.get(table, *columns, inst=inst):
                continue
            got, why = _from_records(f, table, kind, columns, "SampleUS", inst)
            if got:
                found.append((kind, f"{KINDS[kind][0]}, IMU {inst + 1}", f"{table}[{inst}]", *got, table == "IMU"))
            elif why not in reasons:
                reasons.append(why)
    if not found:
        return empty("; ".join(reasons[:4]) if reasons else "it has no batch sampler, raw or IMU records")
    found = found[:MAX_SOURCES]
    if any(x[2].startswith("IMU") for x in found):
        top = max(x[3] for x in found if x[2].startswith("IMU")) / 2
        cut = [f"{KINDS[k][0].lower()} {v:g} Hz ({KINDS[k][2]})" for k in KINDS if (v := f.param(KINDS[k][2]) or 0) > 0]
        notes.append(
            f"Uses IMU records, which show at most {top:.0f} Hz. Motor vibration is often faster than that. "
            "Faster vibration can also appear here at a wrong, lower frequency."
        )
        notes.append(
            f"These records are already filtered, which hides higher frequencies: {', '.join(cut)}."
            if cut
            else "These records may already be filtered. The filter setting is not in this log."
        )
        if f.log.autopilot == "ArduPilot":
            notes.append("For a better result, turn on batch sampling (INS_LOG_BAT_MASK) for one flight.")
    else:
        notes.append(f"The highest usable frequency is {min(x[3] for x in found) / 2:.0f} Hz, half of the sample rate.")
        if any(x[6] for x in found):
            cut = [f"{p} = {v:g} Hz" for p in ("INS_ACCEL_FILTER", "INS_GYRO_FILTER") if (v := f.param(p) or 0) > 0]
            notes.append(
                "The spectra after the filters show what the filters let through" + (f" ({', '.join(cut)})." if cut else ".")
            )
    speeds, own, markers, remark = _markers(f)
    if not speeds:
        notes.append("Motor speed was not recorded, so no peak can be tied to a motor.")
    if remark:
        notes.append(remark)
    sources = [
        _spectrum(
            f,
            f"{source.split('[')[0].lower()}-{kind}-{i + 1}",
            kind,
            name,
            source,
            rate,
            starts,
            windows,
            CELLS // len(found),
            speeds,
            own,
            markers,
        )
        for i, (kind, name, source, rate, starts, windows, _) in enumerate(found)
    ]
    return {"note": " ".join(notes), "sources": sources}
