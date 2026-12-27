"""Log parsers. Each returns a Log: named tables of NumPy columns on one time base.

To add a format: write a module with `parse(path) -> Log` and add it to detect().
"""
from pathlib import Path

from .log import Log, LogError

__all__ = ["Log", "LogError", "detect", "parse"]


def detect(head: bytes) -> str:
    """Identify a log from its first bytes. File extensions are not trusted."""
    if head[:2] == b"\xa3\x95":
        return "dataflash_binary"
    if head[:4] == b"ULog":
        raise LogError("This is a PX4 ULog file. PX4 support is planned but not available yet.")
    if b"FMT, 128, 89, FMT" in head:
        return "dataflash_text"
    if head[8:9] in (b"\xfe", b"\xfd"):
        raise LogError("This looks like a MAVLink .tlog telemetry file. Tlog support is planned but not "
                       "available yet. Upload the .BIN log from the flight controller's SD card instead.")
    raise LogError("This file is not an ArduPilot DataFlash log. Upload a .BIN file from the flight "
                   "controller, or a .log text file converted from one.")


def parse(path: str | Path) -> Log:
    from . import dataflash

    with open(path, "rb") as f:
        kind = detect(f.read(65536))
    return dataflash.parse_binary(path) if kind == "dataflash_binary" else dataflash.parse_text(path)
