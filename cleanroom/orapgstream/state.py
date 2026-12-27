# Copyright 2026 Mustafa Hassan
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Local SQLite state: SCN resume point, dedup window and FK retry queue.

Write methods commit at once unless called inside ``with store.transaction()``.
"""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class RetryItem:
    id: int
    scn: int
    xid: str
    owner: str | None
    table: str
    operation: str
    payload: str
    fingerprint: str
    attempt: int


_SCHEMA = """
CREATE TABLE IF NOT EXISTS scn_state (
    last_scn    INTEGER NOT NULL,
    incarnation INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS cdc_meta (
    key   TEXT PRIMARY KEY,
    value INTEGER
);

CREATE TABLE IF NOT EXISTS applied_fingerprints (
    fingerprint TEXT PRIMARY KEY,
    applied_at  INTEGER NOT NULL,
    scn         INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS fk_retry_queue (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    scn         INTEGER NOT NULL,
    xid         TEXT    NOT NULL,
    owner       TEXT,
    tbl         TEXT    NOT NULL,
    operation   TEXT    NOT NULL,
    payload     TEXT    NOT NULL,
    fingerprint TEXT    NOT NULL UNIQUE,
    attempt     INTEGER NOT NULL DEFAULT 0,
    last_error  TEXT,
    queued_at   INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS applied_commits (
    xid        TEXT    NOT NULL,
    commit_scn INTEGER NOT NULL,
    pg_txid    INTEGER NOT NULL,
    PRIMARY KEY (xid, commit_scn)
);

CREATE INDEX IF NOT EXISTS idx_fingerprints_order
    ON applied_fingerprints (applied_at);
"""


class StateStore:
    def __init__(self, db_path: str | Path) -> None:
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.path), timeout=30)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(_SCHEMA)
        self._conn.commit()
        self._in_txn = False

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Group several writes into one SQLite transaction."""
        if self._in_txn:
            yield
            return
        self._in_txn = True
        try:
            with self._conn:
                yield
        finally:
            self._in_txn = False

    def _write(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        cursor = self._conn.execute(sql, params)
        if not self._in_txn:
            self._conn.commit()
        return cursor

    def close(self) -> None:
        self._conn.close()

    # -- SCN resume point ---------------------------------------------------

    def get_last_scn(self) -> int | None:
        row = self._conn.execute(
            "SELECT last_scn FROM scn_state ORDER BY rowid DESC LIMIT 1"
        ).fetchone()
        return int(row["last_scn"]) if row is not None else None

    def set_last_scn(self, scn: int, incarnation: int = 0) -> None:
        cursor = self._write(
            "UPDATE scn_state SET last_scn = ?, incarnation = ?",
            (int(scn), int(incarnation)),
        )
        if cursor.rowcount == 0:
            self._write(
                "INSERT INTO scn_state (last_scn, incarnation) VALUES (?, ?)",
                (int(scn), int(incarnation)),
            )

    def get_meta(self, key: str) -> int | None:
        row = self._conn.execute(
            "SELECT value FROM cdc_meta WHERE key = ?", (key,)
        ).fetchone()
        return (
            int(row["value"]) if row is not None and row["value"] is not None else None
        )

    def set_meta(self, key: str, value: int) -> None:
        self._write(
            "INSERT INTO cdc_meta (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, int(value)),
        )

    # -- fingerprint dedup window ------------------------------------------

    def has_fingerprint(self, fingerprint: str) -> bool:
        row = self._conn.execute(
            "SELECT 1 FROM applied_fingerprints WHERE fingerprint = ?", (fingerprint,)
        ).fetchone()
        return row is not None

    def add_fingerprint(self, fingerprint: str, scn: int) -> None:
        self._write(
            "INSERT OR IGNORE INTO applied_fingerprints (fingerprint, applied_at, scn) "
            "VALUES (?, ?, ?)",
            (fingerprint, int(time.time()), int(scn)),
        )

    def prune_fingerprints(self, window: int) -> None:
        if window < 1:
            return
        self._write(
            "DELETE FROM applied_fingerprints WHERE rowid NOT IN ("
            "SELECT rowid FROM applied_fingerprints "
            "ORDER BY applied_at DESC, rowid DESC LIMIT ?)",
            (int(window),),
        )

    def clear_fingerprints(self) -> None:
        self._write("DELETE FROM applied_fingerprints")

    # -- FK retry queue -----------------------------------------------------

    def enqueue_fk_retry(
        self,
        scn: int,
        xid: str,
        owner: str | None,
        table: str,
        operation: str,
        payload: str,
        fingerprint: str,
        error: str | None = None,
    ) -> bool:
        cursor = self._write(
            "INSERT OR IGNORE INTO fk_retry_queue "
            "(scn, xid, owner, tbl, operation, payload, fingerprint, attempt, last_error, queued_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?)",
            (
                int(scn),
                xid,
                owner,
                table,
                operation,
                payload,
                fingerprint,
                error,
                int(time.time()),
            ),
        )
        return cursor.rowcount > 0

    def list_fk_retries(self, limit: int) -> list[RetryItem]:
        rows = self._conn.execute(
            "SELECT id, scn, xid, owner, tbl, operation, payload, fingerprint, attempt "
            "FROM fk_retry_queue ORDER BY scn, id LIMIT ?",
            (int(limit),),
        ).fetchall()
        return [
            RetryItem(
                id=int(row["id"]),
                scn=int(row["scn"]),
                xid=row["xid"],
                owner=row["owner"],
                table=row["tbl"],
                operation=row["operation"],
                payload=row["payload"],
                fingerprint=row["fingerprint"],
                attempt=int(row["attempt"]),
            )
            for row in rows
        ]

    def mark_retry_error(self, item_id: int, error: str) -> None:
        self._write(
            "UPDATE fk_retry_queue SET attempt = attempt + 1, last_error = ? WHERE id = ?",
            (error, int(item_id)),
        )

    def delete_retry(self, item_id: int) -> None:
        self._write("DELETE FROM fk_retry_queue WHERE id = ?", (int(item_id),))

    def count_fk_retries(self) -> int:
        row = self._conn.execute("SELECT COUNT(*) AS n FROM fk_retry_queue").fetchone()
        return int(row["n"])

    # -- applied commits ----------------------------------------------------

    def record_applied_commit(self, xid: str, commit_scn: int, pg_txid: int) -> None:
        self._write(
            "INSERT OR REPLACE INTO applied_commits (xid, commit_scn, pg_txid) "
            "VALUES (?, ?, ?)",
            (xid, int(commit_scn), int(pg_txid)),
        )

    # -- status (metadata only) --------------------------------------------

    def status(self) -> dict:
        row = self._conn.execute(
            "SELECT COUNT(*) AS n FROM applied_fingerprints"
        ).fetchone()
        commit_row = self._conn.execute(
            "SELECT COUNT(*) AS n FROM applied_commits"
        ).fetchone()
        return {
            "last_scn": self.get_last_scn(),
            "fingerprints": int(row["n"]),
            "fk_retries": self.count_fk_retries(),
            "applied_commits": int(commit_row["n"]),
        }
