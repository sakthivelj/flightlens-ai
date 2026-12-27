"""Log parsers. Each returns a Log: named tables of NumPy columns on one time base.

To add a format: write a module with `parse(path) -> Log` and add it to detect().
"""
from pathlib import Path

from .log import Log, LogError

__all__ = ["Log", "LogError", "detect", "parse"]


def detect(head: bytes) -> str:
    """Identify a log from its first bytes. File extensions are not trusted."""
    from .tlog import looks_like_tlog

    if head[:2] == b"\xa3\x95":
        return "dataflash_binary"
    if head[:7] == b"ULog\x01\x12\x35":
        return "ulog"
    if b"FMT, 128, 89, FMT" in head:
        return "dataflash_text"
    if looks_like_tlog(head):
        return "tlog"
    raise LogError("This file is not an ArduPilot, PX4 or MAVLink flight log. Upload an ArduPilot .BIN or .log file, "
                   "a PX4 .ulg file, or a MAVLink .tlog file.")


def parse(path: str | Path) -> Log:
    from . import dataflash, tlog, ulog

    with open(path, "rb") as f:
        kind = detect(f.read(65536))
    return {"dataflash_binary": dataflash.parse_binary, "dataflash_text": dataflash.parse_text,
            "ulog": ulog.parse, "tlog": tlog.parse}[kind](path)
