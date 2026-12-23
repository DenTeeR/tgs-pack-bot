"""Remembers the packs this bot made, because Telegram has no way to list them."""

import sqlite3
import time
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class SavedPack:
    id: int
    name: str
    title: str
    kind: str


class Store:
    def __init__(self, folder: Path):
        folder.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(folder / "packs.db")
        self.db.execute("PRAGMA foreign_keys = ON")
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS packs (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL UNIQUE COLLATE NOCASE,
                title TEXT NOT NULL,
                kind TEXT NOT NULL,
                used_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS stickers (
                pack_id INTEGER NOT NULL REFERENCES packs (id) ON DELETE CASCADE,
                digest TEXT NOT NULL,
                PRIMARY KEY (pack_id, digest)
            ) WITHOUT ROWID;
            """
        )

    def save_pack(self, name: str, title: str, kind: str) -> None:
        with self.db:
            self.db.execute(
                "INSERT INTO packs (name, title, kind, used_at) VALUES (?, ?, ?, ?) "
                "ON CONFLICT (name) DO UPDATE SET title = excluded.title, kind = excluded.kind, used_at = excluded.used_at",
                (name, title, kind, time.time()),
            )

    def add_stickers(self, name: str, digests: Iterable[str]) -> None:
        with self.db:
            self.db.executemany(
                "INSERT OR IGNORE INTO stickers (pack_id, digest) SELECT id, ? FROM packs WHERE name = ?",
                [(digest, name) for digest in digests],
            )

    def digests(self, name: str) -> frozenset[str]:
        rows = self.db.execute(
            "SELECT digest FROM stickers JOIN packs ON packs.id = pack_id WHERE name = ?", (name,)
        )
        return frozenset(digest for (digest,) in rows)

    def forget_stickers(self, name: str) -> None:
        with self.db:
            self.db.execute("DELETE FROM stickers WHERE pack_id = (SELECT id FROM packs WHERE name = ?)", (name,))

    def forget_pack(self, name: str) -> None:
        with self.db:
            self.db.execute("DELETE FROM packs WHERE name = ?", (name,))

    def count(self) -> int:
        return self.db.execute("SELECT count(*) FROM packs").fetchone()[0]

    def recent(self, limit: int, offset: int = 0) -> list[SavedPack]:
        rows = self.db.execute(
            "SELECT id, name, title, kind FROM packs ORDER BY used_at DESC, id DESC LIMIT ? OFFSET ?", (limit, offset)
        )
        return [SavedPack(*row) for row in rows]

    def name_of(self, pack_id: int) -> str | None:
        row = self.db.execute("SELECT name FROM packs WHERE id = ?", (pack_id,)).fetchone()
        return row[0] if row else None
