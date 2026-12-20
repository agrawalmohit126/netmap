"""Tiny SQLite helper (plain sqlite3, no ORM, easy for beginners)."""
import sqlite3
from contextlib import contextmanager
from pathlib import Path

# The database file is created next to the "app" folder: netmap/netmap.db
DB_PATH = Path(__file__).resolve().parent.parent / "netmap.db"


@contextmanager
def db():
    """Open a connection, commit on success, always close it."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row  # rows behave like dictionaries
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db():
    """Create the table the first time the server starts."""
    with db() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS readings (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                operator      TEXT    NOT NULL,
                network_type  TEXT    NOT NULL,
                download_mbps REAL    NOT NULL,
                upload_mbps   REAL    NOT NULL,
                ping_ms       REAL    NOT NULL,
                signal_dbm    INTEGER,
                latitude      REAL    NOT NULL,
                longitude     REAL    NOT NULL,
                hour          INTEGER NOT NULL,      -- 0..23, used for time-of-day filter
                created_at    TEXT    NOT NULL,      -- 'YYYY-MM-DD HH:MM:SS' (IST)
                status        TEXT    NOT NULL DEFAULT 'valid'   -- 'valid' or 'flagged'
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_readings_operator ON readings(operator)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_readings_status ON readings(status)")
