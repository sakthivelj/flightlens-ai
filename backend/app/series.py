"""Reads stored channels back, reduced to what a chart can show."""
from pathlib import Path

import numpy as np
import polars as pl


def read(folder: Path, names: list[str], t0: float | None = None, t1: float | None = None) -> dict:
    q = pl.scan_parquet(folder / "series.parquet").filter(pl.col("channel").is_in(names))
    if t0 is not None:
        q = q.filter(pl.col("t") >= t0)
    if t1 is not None:
        q = q.filter(pl.col("t") <= t1)
    parts = {k[0]: g for k, g in q.collect().group_by("channel", maintain_order=True)}
    return {n: (parts[n]["t"].to_numpy(), parts[n]["v"].to_numpy()) for n in names if n in parts}


def reduce(t: np.ndarray, v: np.ndarray, points: int, even: bool = False) -> tuple[list, list]:
    """Keep the lowest and highest sample of each bucket so peaks survive. Gaps in the log become None."""
    n = len(t)
    if n == 0:
        return [], []
    step = np.diff(t)
    gaps = np.flatnonzero(step > max(1.0, 5 * float(np.median(step)))) if n > 1 else np.array([], int)
    if n <= points:
        keep = np.arange(n)
    elif even:  # scatter pairs: both channels must keep the same samples
        keep = np.arange(0, n, int(np.ceil(n / points)))
    else:
        cuts = np.linspace(0, n, max(points // 2, 1) + 1).astype(int)[:-1]
        size = np.diff(np.append(cuts, n))
        group = np.repeat(np.arange(len(cuts)), size)
        order = np.lexsort((v, group))  # by bucket, then value
        keep = np.unique(np.concatenate([order[cuts], order[cuts + size - 1], [0, n - 1]]))
    if even or not len(gaps):
        return np.round(t[keep], 4).tolist(), np.round(v[keep], 5).tolist()
    keep = np.unique(np.concatenate([keep, gaps, gaps + 1]))
    tt, vv = np.round(t[keep], 4).tolist(), np.round(v[keep], 5).tolist()
    for k in np.searchsorted(keep, gaps)[::-1].tolist():
        tt.insert(k + 1, tt[k])
        vv.insert(k + 1, None)
    return tt, vv
