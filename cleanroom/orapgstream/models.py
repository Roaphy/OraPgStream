"""Shared data types for the clean-room CDC engine."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass


def make_fingerprint(xid: str, owner: str, table: str, operation: str, sql_redo: str) -> str:
    """Stable change fingerprint, same input fields as the documented design."""
    raw = f"{xid}|{owner}|{table}|{operation}|{sql_redo}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


@dataclass(frozen=True)
class RawChange:
    """One row change as read from LogMiner, before translation."""

    scn: int
    xid: str
    owner: str
    table: str
    operation: str
    sql_redo: str

    def fingerprint(self) -> str:
        return make_fingerprint(self.xid, self.owner, self.table, self.operation, self.sql_redo)


@dataclass(frozen=True)
class Transaction:
    """All changes of one Oracle transaction, released at COMMIT."""

    xid: str
    commit_scn: int
    changes: tuple[RawChange, ...]
