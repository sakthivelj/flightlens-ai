"""Figures of the GPS receiver. The checks are in rules.py."""
import numpy as np

from . import analysis as A


def metrics(f) -> list[dict]:
    M, out = f.metric, []
    if f.gps is None:
        return [M("gps_fix", "GPS", None, "", "", "This log has no GPS records.")]
    armed = f.armed or [(0.0, f.duration)]
    where = "while armed" if f.armed else "over the whole log"
    total = sum(b - a for a, b in armed)
    holes = A.overlap(f.gps_gaps, armed)
    length = lambda r: float(sum(b - a for a, b in r))
    # Without arming records there is no moment from which a fix is expected, so the wait for the first one counts too.
    lost = total if not f.fix.any() else length(A.overlap(f.no_fix, armed)) if f.armed else A.held(f.gps["t"], ~f.fix, armed)
    out += [M("gps_lost", "Time without a 3D fix", lost, "s", "GPS.Status", f"The receiver said so, {where}." if f.fix.any() else "The receiver never had a 3D fix."),
            M("gps_missing", "Time without GPS records", length(holes) if f.fix.any() else None, "s", "GPS", f"Nothing was logged, {where}. This is not proof of a GPS fault." if f.fix.any() else "Not measured, because the receiver never had a 3D fix.")]
    for name, label, digits, worst in (("gps_sats", "Satellites", 0, np.min), ("gps_hdop", "HDOP", 2, np.max), ("gps_vdop", "VDOP", 2, np.max),
                                       ("gps_hacc", "Horizontal accuracy", 2, np.max), ("gps_vacc", "Vertical accuracy", 2, np.max)):
        c, (t, v) = f.channels.get(name), f.value(name, armed)
        if c is None or not len(v):
            out.append(M(name, f"{label}, median", None, "", "", "Not recorded in this log." if c is None else f"Not recorded {where}."))
            continue
        w = worst(v)
        out.append(M(name, f"{label}, median", np.median(v), c["unit"], c["source"],
                     f"{'Lowest' if worst is np.min else 'Worst'} {w:.{digits}f} at {A.clock(t[np.flatnonzero(v == w)[0]])}.", digits))
    t = f.gps["t"]
    if len(t) > 2:
        out.append(M("gps_rate", "Position records", 1 / float(np.median(np.diff(t))) if np.median(np.diff(t)) > 0 else None, "per second", "GPS", ""))
    out.append(_receivers(f, armed, where))
    return out


def _receivers(f, armed, where) -> dict:
    """How far apart two receivers put the vehicle. Their antennas can be some way apart, which also counts."""
    M, all_ = f.metric, f.log.get("GPS")
    others = [i for i in np.unique(all_["I"]) if i != f.gps_inst] if "I" in all_ else []
    k = f.fix & A.inside(f.gps["t"], armed)
    for i in others:
        g = f.log.get("GPS", "Status", "Lat", "Lng", inst=i)
        if not g:
            continue
        ok = (g["Status"] >= 3) & (np.abs(g["Lat"]) + np.abs(g["Lng"]) > 1e-6)
        if ok.sum() < 10 or k.sum() < 10:
            continue
        t = f.gps["t"][k]
        lat, lon = (A.nearest(g["t"][ok], g[c][ok], t, 0.15) for c in ("Lat", "Lng"))
        d = A.distance_m(f.gps["Lat"][k].astype(float), f.gps["Lng"][k].astype(float), lat, lon)
        d = d[np.isfinite(d)]
        if len(d) >= 10:
            return M("gps_apart", "Distance between two receivers, median", np.median(d), "m", f"GPS[{f.gps_inst}], GPS[{int(i)}]",
                     f"95 % of the time below {np.percentile(d, 95):.1f} m, {where}. It includes the distance between the antennas and any time shift between the records.", 1)
    return M("gps_apart", "Distance between two receivers", None, "m", "", "Only one receiver with a position was recorded.")
