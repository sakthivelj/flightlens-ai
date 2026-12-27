"""Removes real-world positions from anything that leaves the app."""
import re

import numpy as np

_POSITION = "|".join((
    # 51°12'34.5"N, or without the seconds
    r"-?\d{1,3}\s*(?:°|º|\ufffd|\bdeg\b)\s*\d{1,2}(?:[.,]\d+)?\s*['′’](?:\s*\d{1,2}(?:[.,]\d+)?\s*(?:[\"″”]|''))?\s*[NSEW]?",
    r"\b\d{1,3}[\s:]\d{1,2}[\s:]\d{1,2}(?:[.,]\d+)?\s*[NSEW]\b",  # 51 12 34.5 N
    r"-?\d{1,5}[.,]\d{4,}",  # 51.12345 or 51,12345
    r"-?\d{1,3}\.\d{3}\s?[NSEW]?[\s,;/_]{1,3}-?\d{1,3}\.\d{3}(?!\d)",  # 51.123 4.567
    r"(?i:(?<![a-z])(?:lat(?:itude)?|lon(?:gitude)?|lng)(?:_?(?:deg|e7))?)[\s:=_\"'(]*-?\d[\d.,]*"))  # lon 45678901
_NAME = re.compile(_POSITION)
_COORD = re.compile(_POSITION + r"|-?\b\d{8,10}\b")  # 511234567
_COORD_PARAM = re.compile(r"(^|_)(LAT|LON|LNG|LATITUDE|LONGITUDE)\d*(_|$)")
_FAR_M = 50_000  # an old mission from another place; its distance would give the home position away


def _local(ref: dict, p: dict) -> dict:
    """Metres east and north of `ref`, the short way round the globe."""
    k = 111_319.49
    return {"east_m": round(float(((p["lon"] - ref["lon"] + 540) % 360 - 180) * k * np.cos(np.radians(ref["lat"]))), 1),
            "north_m": round((p["lat"] - ref["lat"]) * k, 1)}


def local_track(track: dict) -> list[list[dict]]:
    """The flight path in metres east and north of its reference point."""
    segs = track["segments"]
    if not segs:
        return []
    ref = track["home"] or segs[0][0]
    return [[{"t": p["t"], **_local(ref, p), "alt": p["alt"], "speed": p["speed"]} for p in s] for s in segs]


def local_waypoints(track: dict) -> list[dict]:
    ref = track["home"] or (track["segments"][0][0] if track["segments"] else None)
    if ref is None:
        return []
    out = [{"seq": w["seq"], "name": w["name"], **_local(ref, w), "alt": w["alt"]} for w in track["waypoints"]]
    return [w for w in out if np.hypot(w["east_m"], w["north_m"]) < _FAR_M]


def scrub(text: str) -> str:
    return _COORD.sub("[position]", text)


def scrub_name(filename: str) -> str:
    """Like scrub(), but keeps whole numbers: log files are often called 00000008.BIN."""
    return _NAME.sub("[position]", filename)


def _scrub_all(x):
    if isinstance(x, str):
        return scrub(x)
    if isinstance(x, dict):
        return {k: _scrub_all(v) for k, v in x.items()}
    return [_scrub_all(v) for v in x] if isinstance(x, list) else x


def scrub_texts(a: dict) -> dict:
    """Clean every text: messages, mode names and more can come from the log and appear anywhere."""
    return {k: v if k in ("track", "parameters") else _scrub_all(v) for k, v in a.items()}


def anonymise(a: dict) -> dict:
    out, track = scrub_texts(a), a["track"]
    out["track"] = {"segments_local": local_track(track), "outages": track["outages"],
                    "note": "Coordinates removed. Positions are metres from the home position or first GPS fix."}
    if "waypoints" in track:  # not in the results of version 0.1
        near = out["track"]["waypoints_local"] = local_waypoints(track)
        if far := len(track["waypoints"]) - len(near):
            out["track"]["note"] += (f" {far} mission {'item was' if far == 1 else 'items were'} left out: "
                                     "more than 50 km away, or with no position to measure from.")
    out["parameters"] = {k: v for k, v in a["parameters"].items() if not _COORD_PARAM.search(k)}
    return out
