"""SQLite storage. One file, no migrations framework — the schema is small
enough that init_db() staying idempotent is the whole story."""
import sqlite3
from contextlib import contextmanager

from .config import DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS tutor (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT NOT NULL,
    email         TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    cohort        TEXT,
    created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS session (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    tutor_id    INTEGER NOT NULL REFERENCES tutor(id) ON DELETE CASCADE,
    code        TEXT NOT NULL UNIQUE,
    kind        TEXT NOT NULL DEFAULT 'one_on_one',
    mode        TEXT NOT NULL DEFAULT 'in_person',
    title       TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    started_at  TEXT NOT NULL,
    ended_at    TEXT,
    status      TEXT NOT NULL DEFAULT 'open'
);

CREATE TABLE IF NOT EXISTS attendee (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id       INTEGER NOT NULL REFERENCES session(id) ON DELETE CASCADE,
    student_name     TEXT NOT NULL,
    role             TEXT NOT NULL DEFAULT 'student',
    email            TEXT NOT NULL DEFAULT '',
    signed_at        TEXT NOT NULL,
    strokes          TEXT NOT NULL,
    pad_w            INTEGER NOT NULL,
    pad_h            INTEGER NOT NULL,
    draw_ms          INTEGER NOT NULL DEFAULT 0,
    user_agent       TEXT,
    ip               TEXT,
    on_tutor_device  INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS media (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id  INTEGER NOT NULL REFERENCES session(id) ON DELETE CASCADE,
    filename    TEXT NOT NULL,
    kind        TEXT NOT NULL DEFAULT 'photo',
    caption     TEXT NOT NULL DEFAULT '',
    captured_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_session_tutor  ON session(tutor_id, started_at);
CREATE INDEX IF NOT EXISTS idx_attendee_sess  ON attendee(session_id);
CREATE INDEX IF NOT EXISTS idx_media_sess     ON media(session_id);
"""


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


@contextmanager
def get_db():
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# Columns added after the first release. CREATE TABLE IF NOT EXISTS won't touch
# a database that already exists, so each one needs saying twice: once in SCHEMA
# for fresh installs, once here for everyone already carrying data.
ADDED_COLUMNS = [
    ("session", "mode", "ALTER TABLE session ADD COLUMN mode TEXT NOT NULL DEFAULT 'in_person'"),
    ("attendee", "role", "ALTER TABLE attendee ADD COLUMN role TEXT NOT NULL DEFAULT 'student'"),
    ("attendee", "email", "ALTER TABLE attendee ADD COLUMN email TEXT NOT NULL DEFAULT ''"),
]

# Indexes over a column from ADDED_COLUMNS can't live in SCHEMA: that runs
# first, and on a database predating the column the CREATE INDEX would fail
# before the ALTER ever ran.
ADDED_INDEXES = [
    "CREATE INDEX IF NOT EXISTS idx_attendee_email ON attendee(email)",
]


def init_db() -> None:
    with get_db() as conn:
        conn.executescript(SCHEMA)
        for table, column, ddl in ADDED_COLUMNS:
            present = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
            if column not in present:
                conn.execute(ddl)
        for ddl in ADDED_INDEXES:
            conn.execute(ddl)
