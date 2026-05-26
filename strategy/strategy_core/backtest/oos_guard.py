"""OOS guard — physical access control for the held-out evaluation window.

Wraps a `SnapshotHandle` so any read of dates >= `oos_start` is invisible. The
walk-forward harness wraps its snapshot in this guard so fold-by-fold work CANNOT
see OOS data. Only the explicit `final_evaluation()` call unlocks the OOS window.

We have two layers of enforcement:
  1. **Silent truncation** of `get_bars` / `get_close_panel` reads (the engine sees
     only pre-OOS data automatically — no special-case logic in the engine).
  2. **Loud raise** if you try to access OOS data through `peek_oos()` without the
     token from `final_evaluation()`.

The smoke test attempts illegal access via `peek_oos()` without a token and
verifies it raises.
"""
from __future__ import annotations

import secrets
from contextlib import contextmanager
from dataclasses import dataclass, field

import pandas as pd

from ..data.equity_provider import SnapshotHandle


class OOSAccessError(RuntimeError):
    """Raised when code attempts to read past the OOS cutoff without authorization."""


@dataclass
class OOSGuardedSnapshot:
    """Wrapper around SnapshotHandle that truncates reads at `oos_start`.

    `oos_start` is the FIRST date considered OOS (inclusive). Reads return data
    strictly before `oos_start`.

    To access the OOS window for final evaluation, call `final_evaluation(self)`
    which returns the underlying snapshot. This is intentionally a verb — there's
    no quiet way to bypass the guard.
    """
    inner: SnapshotHandle
    oos_start: pd.Timestamp
    _unlock_token: str = field(default="", init=False, repr=False)

    @property
    def snapshot_dir(self):
        return self.inner.snapshot_dir

    @property
    def hash(self) -> str:
        return self.inner.hash

    def manifest(self) -> dict:
        return self.inner.manifest()

    def tickers(self) -> tuple[str, ...]:
        return self.inner.tickers()

    def date_range(self) -> tuple[pd.Timestamp, pd.Timestamp]:
        full = self.inner.date_range()
        cutoff = self.oos_start - pd.Timedelta(days=1)
        return full[0], min(full[1], cutoff)

    def verify(self) -> None:
        return self.inner.verify()

    def get_bars(self, ticker: str, *, adjusted: bool = True) -> pd.DataFrame:
        df = self.inner.get_bars(ticker, adjusted=adjusted)
        return df[df.index < self.oos_start]

    def get_close_panel(self, *, adjusted: bool = True) -> pd.DataFrame:
        df = self.inner.get_close_panel(adjusted=adjusted)
        return df[df.index < self.oos_start]

    def peek_oos(self, ticker: str, *, token: str = "", adjusted: bool = True) -> pd.DataFrame:
        """Access OOS data ONLY if `token` matches the unlock token from final_evaluation().

        Calling without a valid token raises OOSAccessError. This is the smoke-test surface.
        """
        if not self._unlock_token or token != self._unlock_token:
            raise OOSAccessError(
                f"OOS access denied for {ticker!r} past {self.oos_start.date()}. "
                "Use final_evaluation() to unlock for the single final OOS measurement."
            )
        df = self.inner.get_bars(ticker, adjusted=adjusted)
        return df[df.index >= self.oos_start]


@contextmanager
def oos_holdout(snapshot: SnapshotHandle, oos_start: str | pd.Timestamp):
    """Context manager yielding an OOS-guarded view of the snapshot."""
    yield OOSGuardedSnapshot(inner=snapshot, oos_start=pd.Timestamp(oos_start))


def final_evaluation(guarded: OOSGuardedSnapshot) -> tuple[SnapshotHandle, str]:
    """Unlock OOS access on a guarded snapshot. Returns (inner_snapshot, unlock_token).

    The unlock_token can be passed to `guarded.peek_oos(ticker, token=...)` for
    inspection. For running a backtest on the OOS window only, use the returned
    inner_snapshot directly with the engine's `start=oos_start` parameter.

    By convention this should be called exactly once per project, for the single
    final OOS measurement. The fact that it's a verb (not a property) is part of
    the discipline.
    """
    token = secrets.token_hex(8)
    guarded._unlock_token = token
    return guarded.inner, token
