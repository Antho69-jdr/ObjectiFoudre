"""Mémoire des points déjà calculés (SQLite). Le terrain ne bouge pas : un calcul sert longtemps."""
from __future__ import annotations

import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path

DATA_DIR = Path(os.environ.get("DATA_DIR", Path(__file__).parent / "data"))
MAX_ROWS = 5000    # environ 200 Mo


def _connect() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DATA_DIR / "points.db", timeout=10)
    db.execute("CREATE TABLE IF NOT EXISTS points (id TEXT PRIMARY KEY, result TEXT NOT NULL, "
               "overlay BLOB NOT NULL, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)")
    return db


def get(point_id: str) -> dict | None:
    with closing(_connect()) as db:
        row = db.execute("SELECT result FROM points WHERE id = ?", (point_id,)).fetchone()
    return json.loads(row[0]) if row else None


def get_overlay(point_id: str) -> bytes | None:
    with closing(_connect()) as db:
        row = db.execute("SELECT overlay FROM points WHERE id = ?", (point_id,)).fetchone()
    return row[0] if row else None


def put(point_id: str, result: dict, overlay: bytes) -> None:
    with closing(_connect()) as db, db:
        db.execute("INSERT OR REPLACE INTO points (id, result, overlay) VALUES (?, ?, ?)",
                   (point_id, json.dumps(result), overlay))
        db.execute("DELETE FROM points WHERE rowid IN "
                   "(SELECT rowid FROM points ORDER BY rowid DESC LIMIT -1 OFFSET ?)", (MAX_ROWS,))
