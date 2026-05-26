"""Paper-trading US equity options bot.

Hard constraint: this package will refuse to operate unless TRADING_MODE=paper.
Enforcement lives in options_bot.settings and is validated at every broker boundary.
"""

__version__ = "0.1.0"
