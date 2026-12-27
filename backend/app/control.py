"""How well the vehicle followed its targets. Observations only: no tuning advice."""
import numpy as np

from . import analysis as A

AXES = (("roll", "Roll"), ("pitch", "Pitch"), ("yaw", "Yaw"))
MOVED = 2.0  # deg; with a steadier target than this a delay cannot be measured
MAX_DELAY = 1.0  # s


def channels(f) -> None:
    r = f.log.get("RATE")
    for col, (ax, label) in zip("RPY", AXES):
        if r and col in r:
            f.add(f"rate_{ax}", f"{label} rate", "°/s", f"RATE.{col}", r["t"], r[col])
            if f"{col}Des" in r and np.any(r[f"{col}Des"]):
                f.add(f"rate_{ax}_target", f"Target {label.lower()} rate", "°/s", f"RATE.{col}Des", r["t"], r[f"{col}Des"])


def delay(f, name, ranges) -> tuple[float, float] | str:
    """(seconds, step) by which the vehicle follows its target: the shift that makes the two curves fit best. Or why it is not known."""
    t, v = f.value(name, ranges)
    tt, target = f.value(f"{name}_target", ranges)
    if len(t) < 50 or len(tt) < 50:
        return "Too few records in flight."
    step = max(float(np.median(np.diff(t))), float(np.median(np.diff(tt))))
    if not 0 < step <= 0.105:
        return "Recorded less than 10 times a second, which is too slow to measure a delay."
    shifts = np.arange(0, MAX_DELAY + step / 2, step)
    total, moved, n, moves = np.zeros(len(shifts)), 0.0, 0, []
    for a, b in ranges:
        grid = np.arange(a + step, b - MAX_DELAY - step, step)
        ka, kt = A.between(t, a, b), A.between(tt, a, b)
        if len(grid) < 2 / step or len(t[ka]) < 2 or len(tt[kt]) < 2 or max(np.diff(t[ka]).max(), np.diff(tt[kt]).max()) > 1:
            continue
        turn = (lambda x: np.unwrap(x, period=360)) if f.channels[name]["unit"] == "°" else (lambda x: x)
        want, got = turn(target[kt].astype(float)), turn(v[ka].astype(float))
        if name == "yaw":
            got = got + 360 * np.round((np.median(want) - np.median(got)) / 360)
        w = np.interp(grid, tt[kt], want)
        for k, s in enumerate(shifts):
            d = np.interp(grid + s, t[ka], got) - w
            total[k] += float(((d - d.mean()) ** 2).sum())  # a steady offset is not a delay
        moves.append(w - w.mean())
        moved += float((moves[-1] ** 2).sum())
        n += len(grid)
    if n * step < 10:
        return "Less than 10 s without a gap in the records."
    if np.concatenate(moves).std() < MOVED:
        return "The target hardly moved, so a delay cannot be measured."
    i = int(total.argmin())
    if i == len(shifts) - 1 or total[i] > 0.5 * moved:
        return "The target and the movement do not match well enough at any delay."
    return float(shifts[i]), step


def metrics(f) -> list[dict]:
    from .performance import _tracking, _window, angle_runs, errors

    M = f.metric
    fly, basis, words = _window(f)
    if not fly:
        return [M("track_roll", "Roll error", None, "°", "", "No flight was recorded.")]
    out = []
    for m in _tracking(f, fly, words):
        name = m["key"].removeprefix("track_")
        out.append({**m, "label": f"{m['label']} (RMS)"})
        if m["value"] is None or name == "alt":
            continue
        ranges = angle_runs(f, name, fly)
        t, e = errors(f, name, ranges)
        out += [M(f"{name}_p95", f"{name.capitalize()} error, 95 % of the time below", np.percentile(np.abs(e), 95), "°", m["source"], "", 2),
                M(f"{name}_offset", f"{name.capitalize()} offset", e.mean(), "°", m["source"], "Average of actual minus target. Large swings, such as in a crash, also move it.", 2)]
        d = delay(f, name, ranges)
        out.append(M(f"{name}_delay", f"{name.capitalize()} delay", None if isinstance(d, str) else d[0] * 1000, "ms", m["source"],
                     d if isinstance(d, str) else f"Shorter than one step of {d[1] * 1000:.0f} ms, which is all these records can show." if d[0] == 0 else
                     f"Time by which the movement follows the target, in steps of {d[1] * 1000:.0f} ms.", 0))
    if f.vehicle in A.VIBE_VEHICLES and not f.log.lossy:
        for ax, label in AXES:
            if {f"rate_{ax}", f"rate_{ax}_target"} <= f.channels.keys():
                t, e = errors(f, f"rate_{ax}", fly, 0.1)
                if len(e) > 50:
                    c = f.channels[f"rate_{ax}"]["source"], f.channels[f"rate_{ax}_target"]["source"]
                    out.append(M(f"rate_{ax}", f"{label} rate error (RMS)", np.sqrt((e**2).mean()), "°/s", ", ".join(c), f"{words.capitalize()}.", 1))
    return out
