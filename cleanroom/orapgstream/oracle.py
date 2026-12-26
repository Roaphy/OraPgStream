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

"""Oracle LogMiner reader.

Reads committed row changes for the configured schemas. Changes are grouped by
XID: COMMIT releases the transaction, ROLLBACK drops it. Long SQL_REDO values
(CSF = 1 rows) are joined from their fragments before translation.
"""

from __future__ import annotations

from dataclasses import dataclass

from .config import OracleConfig
from .models import RawChange, Transaction


class SourceError(Exception):
    """Oracle connection or LogMiner read failed."""


@dataclass(frozen=True)
class LogRow:
    scn: int
    xid: str | None
    operation: str
    owner: str | None
    table: str | None
    sql_redo: str | None
    csf: int = 0
    rs_id: str | None = None
    ssn: int | None = None


@dataclass(frozen=True)
class SkippedRow:
    scn: int
    xid: str | None
    owner: str | None
    table: str | None
    operation: str
    reason: str


@dataclass(frozen=True)
class PollResult:
    transactions: tuple[Transaction, ...]
    corrupt: tuple[SkippedRow, ...]
    pending_xids: tuple[str, ...]
    safe_scn: int
    end_scn: int


def group_log_rows(
    rows: list[LogRow], start_scn: int, end_scn: int
) -> PollResult:
    """Group LogMiner rows into completed transactions.

    The returned safe_scn is below the first SCN of every transaction that has
    changes but no COMMIT yet. Those rows are read again on the next poll.
    """
    pending: dict[str, list[RawChange]] = {}
    pending_min: dict[str, int] = {}
    fragments: dict[tuple[str, str, int | str], list[str]] = {}
    fragment_meta: dict[tuple[str, str, int | str], LogRow] = {}
    committed: list[Transaction] = []
    corrupt: list[SkippedRow] = []

    def drop_transaction(xid: str) -> None:
        pending.pop(xid, None)
        pending_min.pop(xid, None)
        for key in [key for key in fragments if key[0] == xid]:
            fragments.pop(key, None)
            fragment_meta.pop(key, None)

    for row in rows:
        operation = row.operation
        xid = row.xid or ""

        if operation == "COMMIT":
            if xid in pending or any(key[0] == xid for key in fragments):
                if any(key[0] == xid for key in fragments):
                    corrupt.append(
                        SkippedRow(
                            scn=row.scn,
                            xid=xid,
                            owner=None,
                            table=None,
                            operation=operation,
                            reason="incomplete SQL fragment at COMMIT",
                        )
                    )
                    drop_transaction(xid)
                else:
                    committed.append(
                        Transaction(
                            xid=xid,
                            commit_scn=row.scn,
                            changes=tuple(pending.pop(xid)),
                        )
                    )
                    pending_min.pop(xid, None)
            continue

        if operation == "ROLLBACK":
            drop_transaction(xid)
            continue

        if operation not in ("INSERT", "UPDATE", "DELETE"):
            continue

        if not xid or not row.owner or not row.table:
            corrupt.append(
                SkippedRow(
                    scn=row.scn,
                    xid=xid or None,
                    owner=row.owner,
                    table=row.table,
                    operation=operation,
                    reason="missing XID, owner or table name",
                )
            )
            continue

        sql = row.sql_redo or ""
        key: tuple[str, str, int | str] = (
            xid,
            row.rs_id or "",
            row.ssn if row.ssn is not None else row.scn,
        )

        if row.csf == 1:
            if key not in fragments:
                fragments[key] = []
                fragment_meta[key] = row
            fragments[key].append(sql)
            first_scn = fragment_meta[key].scn
            pending_min[xid] = min(pending_min.get(xid, first_scn), first_scn)
            continue

        if key in fragments:
            parts = fragments.pop(key)
            meta = fragment_meta.pop(key)
            parts.append(sql)
            sql = "".join(parts)
            change_scn = meta.scn
        else:
            change_scn = row.scn

        if not sql.strip():
            corrupt.append(
                SkippedRow(
                    scn=change_scn,
                    xid=xid,
                    owner=row.owner,
                    table=row.table,
                    operation=operation,
                    reason="empty SQL_REDO",
                )
            )
            continue

        pending.setdefault(xid, []).append(
            RawChange(
                scn=change_scn,
                xid=xid,
                owner=row.owner,
                table=row.table,
                operation=operation,
                sql_redo=sql,
            )
        )
        pending_min[xid] = min(pending_min.get(xid, change_scn), change_scn)

    committed.sort(key=lambda txn: (txn.commit_scn, txn.xid))
    pending_xids = tuple(sorted(set(pending) | {key[0] for key in fragments}))
    if pending_min:
        safe_scn = min(pending_min.values()) - 1
    else:
        safe_scn = end_scn
    safe_scn = max(start_scn - 1, min(safe_scn, end_scn))
    return PollResult(
        transactions=tuple(committed),
        corrupt=tuple(corrupt),
        pending_xids=pending_xids,
        safe_scn=safe_scn,
        end_scn=end_scn,
    )


_START_LOGMNR = (
    "BEGIN DBMS_LOGMNR.START_LOGMNR("
    "STARTSCN => :start_scn, ENDSCN => :end_scn, "
    "OPTIONS => DBMS_LOGMNR.DICT_FROM_ONLINE_CATALOG + DBMS_LOGMNR.CONTINUOUS_MINE"
    "); END;"
)
_END_LOGMNR = "BEGIN DBMS_LOGMNR.END_LOGMNR; END;"


def _to_log_row(row) -> LogRow:
    xid = row[1]
    if isinstance(xid, (bytes, bytearray)):
        xid = bytes(xid).hex().upper()
    elif xid is not None:
        xid = str(xid)
    sql = row[5]
    if isinstance(sql, (bytes, bytearray)):
        sql = bytes(sql).decode("utf-8", "replace")
    elif sql is not None:
        sql = str(sql)
    return LogRow(
        scn=int(row[0]),
        xid=xid,
        operation=str(row[2] or "").strip().upper(),
        owner=str(row[3]) if row[3] is not None else None,
        table=str(row[4]) if row[4] is not None else None,
        sql_redo=sql,
        csf=int(row[6]) if row[6] is not None else 0,
        rs_id=str(row[7]) if row[7] is not None else None,
        ssn=int(row[8]) if row[8] is not None else None,
    )


class OracleSource:
    """Thin-mode Oracle connection and LogMiner polling."""

    def __init__(self, config: OracleConfig) -> None:
        self.config = config
        self._conn = None

    def connect(self) -> None:
        if self._conn is not None:
            return
        try:
            import oracledb
        except ImportError as exc:
            raise SourceError("python package oracledb is not installed") from exc
        cfg = self.config
        dsn = cfg.dsn or f"{cfg.host}:{cfg.port}/{cfg.service}"
        try:
            self._conn = oracledb.connect(user=cfg.user, password=cfg.password, dsn=dsn)
            self._conn.autocommit = True
        except Exception as exc:
            raise SourceError(
                f"Oracle connection failed: error={type(exc).__name__}"
            ) from exc

    def close(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception:
                # Best effort close; the connection is being discarded.
                pass
            self._conn = None

    def _require_conn(self):
        if self._conn is None:
            raise SourceError("Oracle connection is not open")
        return self._conn

    def current_scn(self) -> int:
        conn = self._require_conn()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT CURRENT_SCN FROM V$DATABASE")
                row = cur.fetchone()
        except Exception as exc:
            raise SourceError(
                f"cannot read Oracle CURRENT_SCN: error={type(exc).__name__}"
            ) from exc
        if row is None or row[0] is None:
            raise SourceError("Oracle CURRENT_SCN returned no value")
        return int(row[0])

    def poll(self, last_scn: int) -> PollResult:
        self.connect()
        end_scn = self.current_scn()
        start_scn = last_scn + 1
        if start_scn > end_scn:
            return PollResult(
                transactions=(),
                corrupt=(),
                pending_xids=(),
                safe_scn=last_scn,
                end_scn=end_scn,
            )
        rows = self._read_rows(start_scn, end_scn)
        return group_log_rows(rows, start_scn, end_scn)

    def _read_rows(self, start_scn: int, end_scn: int) -> list[LogRow]:
        conn = self._require_conn()
        owner_placeholders: list[str] = []
        binds: dict[str, object] = {"start_scn": start_scn, "end_scn": end_scn}
        for index, schema in enumerate(self.config.schemas):
            name = f"owner_{index}"
            owner_placeholders.append(f":{name}")
            binds[name] = schema
        query = (
            "SELECT SCN, XID, OPERATION, SEG_OWNER, TABLE_NAME, SQL_REDO, CSF, RS_ID, SSN "
            "FROM V$LOGMNR_CONTENTS "
            "WHERE SCN >= :start_scn AND SCN <= :end_scn AND ("
            "(OPERATION IN ('INSERT', 'UPDATE', 'DELETE') AND SEG_OWNER IN "
            f"({', '.join(owner_placeholders)})) "
            "OR OPERATION IN ('COMMIT', 'ROLLBACK')) "
            "ORDER BY SCN, RS_ID, SSN"
        )
        try:
            with conn.cursor() as cur:
                cur.execute(_START_LOGMNR, start_scn=start_scn, end_scn=end_scn)
            with conn.cursor() as cur:
                cur.execute(query, binds)
                raw_rows = cur.fetchall()
        except Exception as exc:
            raise SourceError(
                f"LogMiner read failed: error={type(exc).__name__}"
            ) from exc
        finally:
            try:
                with conn.cursor() as cur:
                    cur.execute(_END_LOGMNR)
            except Exception:
                # Best effort clean-up; keep the read result or original error.
                pass
        return [_to_log_row(row) for row in raw_rows]
