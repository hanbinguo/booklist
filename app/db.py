"""SQLite storage for the personal library and notes."""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from . import config

STATUSES = ("want_to_read", "reading", "read", "dropped")

SCHEMA = """
CREATE TABLE IF NOT EXISTS books (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    source      TEXT NOT NULL,
    source_id   TEXT NOT NULL,
    title       TEXT NOT NULL,
    authors     TEXT NOT NULL DEFAULT '[]',
    year        INTEGER,
    cover_url   TEXT,
    description TEXT,
    subjects    TEXT NOT NULL DEFAULT '[]',
    link        TEXT,
    status      TEXT NOT NULL DEFAULT 'want_to_read',
    rating      INTEGER,
    added_at    TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    UNIQUE (source, source_id)
);

CREATE TABLE IF NOT EXISTS notes (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    book_id     INTEGER NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    body        TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS notes_book ON notes(book_id);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def db_path() -> Path:
    return Path(config.DB_PATH)


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init() -> None:
    with connect() as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SCHEMA)


def _book_row(row: sqlite3.Row, note_count: int | None = None) -> dict:
    book = dict(row)
    book["authors"] = json.loads(book["authors"] or "[]")
    book["subjects"] = json.loads(book["subjects"] or "[]")
    if note_count is not None:
        book["note_count"] = note_count
    return book


def list_books(status: str | None = None, q: str | None = None) -> list[dict]:
    sql = """SELECT b.*, (SELECT COUNT(*) FROM notes n WHERE n.book_id = b.id) AS note_count
             FROM books b WHERE 1 = 1"""
    args: list = []
    if status:
        sql += " AND b.status = ?"
        args.append(status)
    if q:
        sql += " AND (b.title LIKE ? OR b.authors LIKE ?)"
        args += [f"%{q}%", f"%{q}%"]
    sql += " ORDER BY b.updated_at DESC, b.id DESC"
    with connect() as conn:
        return [_book_row(r) for r in conn.execute(sql, args)]


def get_book(book_id: int) -> dict | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()
        if not row:
            return None
        book = _book_row(row)
        book["notes"] = [
            dict(n)
            for n in conn.execute(
                "SELECT * FROM notes WHERE book_id = ? ORDER BY created_at DESC, id DESC", (book_id,)
            )
        ]
        return book


def find_book(source: str, source_id: str) -> dict | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT id FROM books WHERE source = ? AND source_id = ?", (source, source_id)
        ).fetchone()
    return get_book(row["id"]) if row else None


def add_book(data: dict) -> tuple[dict, bool]:
    """Insert a book. Returns (book, created); an existing copy is returned unchanged."""
    existing = find_book(data["source"], data["source_id"])
    if existing:
        return existing, False
    ts = now()
    with connect() as conn:
        cur = conn.execute(
            """INSERT INTO books (source, source_id, title, authors, year, cover_url, description,
                                  subjects, link, status, rating, added_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                data["source"],
                data["source_id"],
                data["title"],
                json.dumps(data.get("authors") or []),
                data.get("year"),
                data.get("cover_url"),
                data.get("description"),
                json.dumps(data.get("subjects") or []),
                data.get("link"),
                data.get("status") or "want_to_read",
                data.get("rating"),
                ts,
                ts,
            ),
        )
        book_id = cur.lastrowid
    return get_book(book_id), True


def update_book(book_id: int, fields: dict) -> dict | None:
    allowed = {k: v for k, v in fields.items() if k in ("status", "rating", "description")}
    if allowed:
        allowed["updated_at"] = now()
        sets = ", ".join(f"{k} = ?" for k in allowed)
        with connect() as conn:
            conn.execute(f"UPDATE books SET {sets} WHERE id = ?", [*allowed.values(), book_id])
    return get_book(book_id)


def delete_book(book_id: int) -> bool:
    with connect() as conn:
        return conn.execute("DELETE FROM books WHERE id = ?", (book_id,)).rowcount > 0


def add_note(book_id: int, body: str) -> dict | None:
    ts = now()
    with connect() as conn:
        if not conn.execute("SELECT 1 FROM books WHERE id = ?", (book_id,)).fetchone():
            return None
        cur = conn.execute(
            "INSERT INTO notes (book_id, body, created_at, updated_at) VALUES (?, ?, ?, ?)",
            (book_id, body, ts, ts),
        )
        conn.execute("UPDATE books SET updated_at = ? WHERE id = ?", (ts, book_id))
        return dict(conn.execute("SELECT * FROM notes WHERE id = ?", (cur.lastrowid,)).fetchone())


def update_note(note_id: int, body: str) -> dict | None:
    ts = now()
    with connect() as conn:
        if conn.execute("UPDATE notes SET body = ?, updated_at = ? WHERE id = ?", (body, ts, note_id)).rowcount == 0:
            return None
        return dict(conn.execute("SELECT * FROM notes WHERE id = ?", (note_id,)).fetchone())


def delete_note(note_id: int) -> bool:
    with connect() as conn:
        return conn.execute("DELETE FROM notes WHERE id = ?", (note_id,)).rowcount > 0
