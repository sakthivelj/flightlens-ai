"""Removes real-world positions from anything that leaves the app."""
import re

import numpy as np

_COORD = re.compile(r"-?\d{1,3}\.\d{4,}|-?\b\d{8,10}\b")  # 51.12345 or 511234567
_COORD_PARAM = re.compile(r"(^|_)(LAT|LON|LNG|LATITUDE|LONGITUDE)(_|$)")


def local_track(track: dict) -> list[list[dict]]:
    """The flight path in metres east and north of its reference point."""
    segs = track["segments"]
    if not segs:
        return []
    ref = track["home"] or segs[0][0]
    k = 111_319.49 * np.cos(np.radians(ref["lat"]))
    return [[{"t": p["t"], "east_m": round(float((p["lon"] - ref["lon"]) * k), 1),
              "north_m": round((p["lat"] - ref["lat"]) * 111_319.49, 1), "alt": p["alt"], "speed": p["speed"]}
             for p in s] for s in segs]


def local_waypoints(track: dict) -> list[dict]:
    ref = track["home"] or (track["segments"][0][0] if track["segments"] else None)
    if ref is None:
        return []
    k = 111_319.49 * np.cos(np.radians(ref["lat"]))
    return [{"seq": w["seq"], "name": w["name"], "east_m": round(float((w["lon"] - ref["lon"]) * k), 1),
             "north_m": round((w["lat"] - ref["lat"]) * 111_319.49, 1), "alt": w["alt"]} for w in track["waypoints"]]


def scrub(text: str) -> str:
    return _COORD.sub("[position]", text)


def scrub_name(filename: str) -> str:
    """Like scrub(), but keeps whole numbers: log files are often called 00000008.BIN."""
    return re.sub(r"-?\d{1,3}\.\d{4,}", "[position]", filename)


def _scrub_all(x):
    if isinstance(x, str):
        return scrub(x)
    if isinstance(x, dict):
        return {k: _scrub_all(v) for k, v in x.items()}
    return [_scrub_all(v) for v in x] if isinstance(x, list) else x


def scrub_texts(a: dict) -> dict:
    """Clean every text that came from the log or was written by a person."""
    return a | {
        "source": _scrub_all(a["source"]), "events": _scrub_all(a["events"]),
        "findings": [f | {"evidence": [e | {"text": scrub(e["text"])} if e["source"] == "MSG" else e for e in f["evidence"]]}
                     for f in a["findings"]],
        "incidents": _scrub_all(a["incidents"])}


def anonymise(a: dict) -> dict:
    out = scrub_texts(a)
    out["track"] = {"segments_local": local_track(a["track"]), "outages": a["track"]["outages"],
                    "waypoints_local": local_waypoints(a["track"]),
                    "note": "Coordinates removed. Positions are metres from the home position or first GPS fix."}
    out["parameters"] = {k: v for k, v in a["parameters"].items() if not _COORD_PARAM.search(k)}
    return out
