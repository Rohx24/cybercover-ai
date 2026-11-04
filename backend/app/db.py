"""
SQLite persistence using the built-in sqlite3 module and plain SQL.

Two tables:
- sessions:    the full chat history per session (so multi-turn works)
- assessments: every calculator run (inputs + result) for the history view

Every query uses "?" placeholders. Values are never formatted into the SQL
string, which is what prevents SQL injection.
"""

import json
import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_DB_PATH = "./data/cybercover.db"

CREATE_TABLES_SQL = """
CREATE TABLE IF NOT EXISTS sessions (
    session_id    TEXT PRIMARY KEY,
    messages_json TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS assessments (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id  TEXT NOT NULL,
    scenario    TEXT NOT NULL,
    inputs_json TEXT NOT NULL,
    result_json TEXT NOT NULL,
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_assessments_session ON assessments(session_id);
"""


# Read the DB path from the environment each time, so tests or Docker can
# point it somewhere else without code changes.
def _db_path() -> str:
    return os.getenv("DB_PATH", DEFAULT_DB_PATH)


# Current UTC time as an ISO-8601 string (sortable and readable).
def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# Open a connection, commit if the block succeeds, and always close it.
# One short-lived connection per call keeps things simple and thread-safe.
@contextmanager
def _connect() -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(_db_path())
    conn.row_factory = sqlite3.Row  # rows behave like dicts: row["scenario"]
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


# Create the data folder and tables if they don't exist. Called on startup.
def init_db() -> None:
    Path(_db_path()).parent.mkdir(parents=True, exist_ok=True)
    with _connect() as conn:
        conn.executescript(CREATE_TABLES_SQL)


# Return the stored conversation for a session, or [] for a new session.
def load_messages(session_id: str) -> list[dict]:
    with _connect() as conn:
        row = conn.execute(
            "SELECT messages_json FROM sessions WHERE session_id = ?", (session_id,)
        ).fetchone()
    return json.loads(row["messages_json"]) if row else []


# Insert or replace the whole conversation for a session ("upsert").
def save_messages(session_id: str, messages: list[dict]) -> None:
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO sessions (session_id, messages_json, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(session_id) DO UPDATE SET
                messages_json = excluded.messages_json,
                updated_at    = excluded.updated_at
            """,
            (session_id, json.dumps(messages), _now()),
        )


# Store one calculator run and return its new id.
def save_assessment(session_id: str, scenario: str, inputs: dict, result: dict) -> int:
    with _connect() as conn:
        cursor = conn.execute(
            """
            INSERT INTO assessments (session_id, scenario, inputs_json, result_json, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (session_id, scenario, json.dumps(inputs), json.dumps(result), _now()),
        )
        return int(cursor.lastrowid)


# All calculator runs for a session, newest first.
def list_assessments(session_id: str) -> list[dict]:
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT id, scenario, inputs_json, result_json, created_at
            FROM assessments
            WHERE session_id = ?
            ORDER BY id DESC
            """,
            (session_id,),
        ).fetchall()
    return [
        {
            "id": row["id"],
            "scenario": row["scenario"],
            "inputs": json.loads(row["inputs_json"]),
            "result": json.loads(row["result_json"]),
            "created_at": row["created_at"],
        }
        for row in rows
    ]
