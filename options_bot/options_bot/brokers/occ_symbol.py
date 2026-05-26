"""OCC option symbol encoding.

Format: {ROOT:<=6}{YY}{MM}{DD}{C|P}{STRIKE*1000 zero-padded to 8 digits}
Example: AAPL250516C00150000 -> AAPL, 2025-05-16, Call, $150.00 strike.

Brokers (including Alpaca) accept and return this format; we keep encode/decode
in one place so callers never hand-roll strike padding or right characters.
"""

from __future__ import annotations

from datetime import date

from options_bot.brokers.base import OptionContract, OptionRight


def encode_occ(underlying: str, expiry: date, right: OptionRight, strike: float) -> str:
    if len(underlying) > 6:
        raise ValueError(f"underlying root '{underlying}' exceeds 6 chars; mini/adjusted options not supported")
    root = underlying.upper().ljust(6).rstrip()  # OCC pads root to 6 with spaces, but most APIs strip
    r = "C" if right is OptionRight.CALL else "P"
    strike_int = round(strike * 1000)
    if strike_int <= 0 or strike_int > 99_999_999:
        raise ValueError(f"strike {strike} out of representable OCC range")
    return f"{root}{expiry:%y%m%d}{r}{strike_int:08d}"


def decode_occ(occ: str) -> OptionContract:
    """Parse an OCC symbol back into a contract. Raises ValueError on malformed input."""
    if len(occ) < 15:
        raise ValueError(f"OCC symbol too short: '{occ}'")
    # Walk backwards: last 8 chars are strike, char -9 is right, prior 6 are date, the rest is root.
    strike_str = occ[-8:]
    right_char = occ[-9]
    date_str = occ[-15:-9]
    root = occ[:-15]
    if not strike_str.isdigit() or not date_str.isdigit():
        raise ValueError(f"OCC symbol '{occ}' has non-digit strike/date fields")
    if right_char not in ("C", "P"):
        raise ValueError(f"OCC symbol '{occ}' has invalid right char '{right_char}'")
    yy, mm, dd = int(date_str[0:2]), int(date_str[2:4]), int(date_str[4:6])
    # OCC dates use 2-digit year. Treat as 20xx — equity options don't predate 2001 in this system.
    expiry = date(2000 + yy, mm, dd)
    strike = int(strike_str) / 1000.0
    right = OptionRight.CALL if right_char == "C" else OptionRight.PUT
    return OptionContract(
        occ_symbol=occ,
        underlying=root.strip(),
        expiry=expiry,
        strike=strike,
        right=right,
    )
