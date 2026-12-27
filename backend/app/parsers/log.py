"""The format-independent view of a log that the analysis works on."""
from dataclasses import dataclass, field

import numpy as np

Table = dict[str, np.ndarray]


class LogError(Exception):
    """The log cannot be analysed. The message is shown to the user."""


@dataclass
class Log:
    format: str
    tables: dict[str, Table]  # every table has "t": seconds from the first record, ascending
    duration: float
    params: dict[str, float] = field(default_factory=dict)
    messages: list[tuple[float, str]] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    bad_bytes: int = 0  # unreadable bytes between valid records
    dropped_rows: int = 0  # records with impossible timestamps
    truncated: bool = False

    def get(self, name: str, *cols: str, inst: int | None = None) -> Table | None:
        """Table `name`, or None when it is empty or lacks one of `cols`. Filters by instance."""
        tb = self.tables.get(name)
        if tb is None or any(c not in tb for c in cols):
            return None
        if inst is not None:
            key = next((k for k in ("I", "IMU", "C") if k in tb), None)
            if key is None:
                return tb if inst == 0 else None
            sel = tb[key] == inst
            tb = {k: v[sel] for k, v in tb.items()}
        return tb if len(tb["t"]) else None
