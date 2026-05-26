"""
Database initialization (currently unused at runtime — kept for legacy compat).

The redesigned dashboard reads data from Alpaca + the bot log file rather than
a local SQLite store. We retain this module so older imports still resolve.
"""
from __future__ import annotations

from pathlib import Path

from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()


def init_db(app):
    """Initialise the SQLAlchemy extension. We do not create tables: the
    dashboard does not persist anything locally any more."""
    db.init_app(app)
    data_dir = Path("dashboard/data")
    data_dir.mkdir(parents=True, exist_ok=True)
