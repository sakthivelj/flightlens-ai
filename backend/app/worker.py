"""Analyses one upload in its own process, so a hostile or huge log cannot take the server down.

Run by the server as `python -m app.worker <folder>`. Exit code 2 means the log was refused, with the reason on stdout.
"""
import json
import os
import sys
from pathlib import Path

import numpy as np
import polars as pl

from .analysis import analyse
from .parsers import LogError, parse


MAX_RESULT = 8_000_000  # characters; a long real flight gives about 300,000
MAX_SAMPLES = 50_000_000


def limit_memory(mb: int) -> None:
    try:
        import resource
    except ImportError:  # Windows has no equivalent here; the time limit still applies
        return
    resource.setrlimit(resource.RLIMIT_AS, (mb << 20, mb << 20))


def mute_native_stderr() -> None:
    """pymavlink's C indexer prints one line per unreadable byte. Drop that, but keep Python's own tracebacks."""
    sys.stderr = os.fdopen(os.dup(2), "w", encoding="utf-8", errors="replace", buffering=1)
    null = os.open(os.devnull, os.O_WRONLY)
    os.dup2(null, 2)
    os.close(null)


def main(folder: Path) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    mute_native_stderr()
    limit_memory(int(os.environ.get("ANALYSIS_MEMORY_MB", "2048")))
    try:
        result, series = analyse(parse(folder / "upload"))
        text = json.dumps(result, allow_nan=False)
        if len(text) > MAX_RESULT or sum(len(t) for t, _ in series.values()) > MAX_SAMPLES:
            raise LogError("This log holds far more data than a normal flight, so it was not analysed. It may be damaged.")
    except LogError as e:
        print(e)
        return 2
    except MemoryError:
        print("This log needs more memory than the server allows.")
        return 2
    pl.DataFrame({
        "channel": pl.Series(np.repeat(list(series), [len(t) for t, _ in series.values()]) if series else [], dtype=pl.String),
        "t": np.concatenate([t for t, _ in series.values()]) if series else np.array([], float),
        "v": np.concatenate([v for _, v in series.values()]) if series else np.array([], float),
    }).write_parquet(folder / "series.parquet", row_group_size=100_000)
    (folder / "analysis.json").write_text(text, "utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1])))
