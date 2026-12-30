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

"""Apply engine (PgApply): applies Oracle transactions to PostgreSQL safely.

* Each Oracle transaction is applied in one PostgreSQL transaction.
* A small table in PostgreSQL records applied (xid, commit_scn) pairs in the
  same PostgreSQL transaction. A replay after a crash is therefore a no-op.
* Every DML statement is executed with bind parameters, never string-built SQL.
* Foreign-key violations (SQLSTATE 23503) move the row to the local retry queue
  and do not roll back the other changes of the transaction.
* Other database errors stop the apply. The SCN is not advanced, so the same
  changes are retried after the operator fixes the target problem.
"""

from __future__ import annotations

import base64
import datetime as dt
import json
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from .config import PostgresConfig
from .logs import Loggers
from .models import RawChange, Transaction
from .state import StateStore
from .translate import PreparedStatement, TranslationError, translate

FK_VIOLATION = "23503"


class ApplyError(Exception):
    """PostgreSQL apply stopped. The message holds metadata and error codes only."""


@dataclass
class ApplyStats:
    transactions: int = 0
    applied_changes: int = 0
    skipped_changes: int = 0
    queued_fk: int = 0
    quarantined: int = 0
    retries_applied: int = 0
    retries_waiting: int = 0
    retries_dropped: int = 0

    def merge(self, other: ApplyStats) -> None:
        self.transactions += other.transactions
        self.applied_changes += other.applied_changes
        self.skipped_changes += other.skipped_changes
        self.queued_fk += other.queued_fk
        self.quarantined += other.quarantined
        self.retries_applied += other.retries_applied
        self.retries_waiting += other.retries_waiting
        self.retries_dropped += other.retries_dropped

    def has_activity(self) -> bool:
        return bool(
            self.transactions
            or self.applied_changes
            or self.skipped_changes
            or self.queued_fk
            or self.quarantined
            or self.retries_applied
            or self.retries_waiting
            or self.retries_dropped
        )


# ---------------------------------------------------------------------------
# Parameter codec for the local retry queue
# ---------------------------------------------------------------------------


def _encode_param(value: Any) -> list[Any]:
    if value is None:
        return ["null", None]
    if isinstance(value, bool):
        return ["bool", value]
    if isinstance(value, int):
        return ["int", value]
    if isinstance(value, float):
        return ["float", repr(value)]
    if isinstance(value, Decimal):
        return ["dec", str(value)]
    if isinstance(value, str):
        return ["str", value]
    if isinstance(value, dt.datetime):
        return ["dt", value.isoformat()]
    if isinstance(value, dt.date):
        return ["date", value.isoformat()]
    if isinstance(value, dt.time):
        return ["time", value.isoformat()]
    if isinstance(value, (bytes, bytearray)):
        return ["bytes", base64.b64encode(bytes(value)).decode("ascii")]
    raise TypeError(f"parameter type is not supported: {type(value).__name__}")


def _decode_param(item: Any) -> Any:
    if not isinstance(item, list) or len(item) != 2 or not isinstance(item[0], str):
        raise ValueError("bad parameter encoding")
    tag, raw = item
    if tag == "null":
        return None
    if tag == "bool":
        if not isinstance(raw, bool):
            raise ValueError("bad bool parameter")
        return raw
    if tag == "int":
        if not isinstance(raw, int) or isinstance(raw, bool):
            raise ValueError("bad int parameter")
        return raw
    if tag == "float":
        return float(raw)
    if tag == "dec":
        return Decimal(str(raw))
    if tag == "str":
        if not isinstance(raw, str):
            raise ValueError("bad str parameter")
        return raw
    if tag == "dt":
        return dt.datetime.fromisoformat(raw)
    if tag == "date":
        return dt.date.fromisoformat(raw)
    if tag == "time":
        return dt.time.fromisoformat(raw)
    if tag == "bytes":
        return base64.b64decode(raw.encode("ascii"), validate=True)
    raise ValueError("unknown parameter tag")


def encode_statement(statement: PreparedStatement) -> str:
    return json.dumps(
        {
            "operation": statement.operation,
            "owner": statement.owner,
            "table": statement.table,
            "sql": statement.sql,
            "params": [_encode_param(value) for value in statement.params],
        },
        separators=(",", ":"),
    )


def decode_statement(payload: str) -> PreparedStatement:
    data = json.loads(payload)
    if not isinstance(data, dict):
        raise ValueError("bad statement payload")
    operation = data.get("operation")
    owner = data.get("owner")
    table = data.get("table")
    sql = data.get("sql")
    encoded_params = data.get("params")
    if operation not in ("INSERT", "UPDATE", "DELETE"):
        raise ValueError("bad operation")
    if owner is not None and not isinstance(owner, str):
        raise ValueError("bad owner")
    if not isinstance(table, str) or not isinstance(sql, str):
        raise ValueError("bad table or SQL")
    if not isinstance(encoded_params, list):
        raise ValueError("bad parameters")
    expected_prefix = {
        "INSERT": "INSERT INTO ",
        "UPDATE": "UPDATE ",
        "DELETE": "DELETE FROM ",
    }[operation]
    if not sql.startswith(expected_prefix):
        raise ValueError("SQL does not match the operation")
    if "%" in sql.replace("%s", ""):
        raise ValueError("SQL has an unsafe percent sign")
    if sql.count("%s") != len(encoded_params):
        raise ValueError("placeholder count mismatch")
    return PreparedStatement(
        operation=operation,
        owner=owner,
        table=table,
        sql=sql,
        params=tuple(_decode_param(item) for item in encoded_params),
    )


# ---------------------------------------------------------------------------
# Error helpers (metadata only)
# ---------------------------------------------------------------------------


def _sqlstate(exc: BaseException) -> str:
    code = getattr(exc, "pgcode", None)
    if code is None:
        diag = getattr(exc, "diag", None)
        code = getattr(diag, "sqlstate", None) if diag is not None else None
    return str(code) if code else "unknown"


def _describe_error(exc: BaseException) -> str:
    parts = [f"error={type(exc).__name__}", f"sqlstate={_sqlstate(exc)}"]
    diag = getattr(exc, "diag", None)
    if diag is not None:
        for attr in ("schema_name", "table_name", "column_name", "constraint_name"):
            value = getattr(diag, attr, None)
            if value:
                parts.append(f"{attr}={value}")
    return " ".join(parts)


def _quote_identifier(name: str) -> str:
    if not name or not name.isidentifier() or "%" in name or "\x00" in name:
        raise ValueError("tracking schema is not a valid identifier")
    return '"' + name.replace('"', '""') + '"'


# ---------------------------------------------------------------------------
# Applier
# ---------------------------------------------------------------------------


class PgApplier:
    def __init__(
        self,
        pg_config: PostgresConfig,
        state: StateStore,
        loggers: Loggers,
        *,
        tracking_schema: str = "orapgstream",
        max_fk_attempts: int = 10,
        fingerprint_window: int = 100_000,
        connect_factory: Callable[[PostgresConfig], Any] | None = None,
    ) -> None:
        self.config = pg_config
        self.state = state
        self.loggers = loggers
        self.max_fk_attempts = max(1, int(max_fk_attempts))
        self.fingerprint_window = max(1, int(fingerprint_window))
        self._tracking_schema = _quote_identifier(tracking_schema)
        self._tracking_table = f'{self._tracking_schema}."applied_transactions"'
        self._connect_factory = connect_factory
        self._conn: Any = None

    # -- connection ---------------------------------------------------------

    def connect(self) -> Any:
        if self._conn is not None:
            return self._conn
        try:
            if self._connect_factory is not None:
                conn = self._connect_factory(self.config)
            else:
                import psycopg2

                kwargs = {
                    "host": self.config.host,
                    "port": self.config.port,
                    "dbname": self.config.database,
                    "user": self.config.user,
                    "password": self.config.password,
                    "sslmode": self.config.sslmode,
                    "connect_timeout": 10,
                }
                if self.config.sslrootcert:
                    kwargs["sslrootcert"] = self.config.sslrootcert
                conn = psycopg2.connect(**kwargs)
        except Exception as exc:
            raise ApplyError(
                f"PostgreSQL connection failed: error={type(exc).__name__}"
            ) from exc
        try:
            conn.autocommit = False
            with conn.cursor() as cur:
                cur.execute(f"CREATE SCHEMA IF NOT EXISTS {self._tracking_schema}")
                cur.execute(
                    f"CREATE TABLE IF NOT EXISTS {self._tracking_table} ("
                    '"xid" text NOT NULL, '
                    '"commit_scn" bigint NOT NULL, '
                    'PRIMARY KEY ("xid", "commit_scn"))'
                )
            conn.commit()
        except Exception as exc:
            try:
                conn.close()
            except Exception:
                # Best effort close; keep the original error.
                pass
            raise ApplyError(
                f"cannot prepare PostgreSQL tracking table: {_describe_error(exc)}"
            ) from exc
        self._conn = conn
        return conn

    def close(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception:
                # Best effort close; the connection is being discarded.
                pass
            self._conn = None

    # -- transaction apply --------------------------------------------------

    def _prepare(
        self, txn: Transaction
    ) -> tuple[list[tuple[RawChange, str, PreparedStatement]], ApplyStats]:
        prepared: list[tuple[RawChange, str, PreparedStatement]] = []
        stats = ApplyStats()
        for change in txn.changes:
            fingerprint = change.fingerprint()
            if self.state.has_fingerprint(fingerprint):
                stats.skipped_changes += 1
                continue
            try:
                statement = translate(change.sql_redo)
            except TranslationError as exc:
                self.loggers.corrupt.warning(
                    "quarantined scn=%s xid=%s owner=%s table=%s op=%s reason=%s: %s",
                    change.scn,
                    change.xid,
                    change.owner,
                    change.table,
                    change.operation,
                    type(exc).__name__,
                    exc,
                )
                stats.quarantined += 1
                continue
            prepared.append((change, fingerprint, statement))
        return prepared, stats

    def apply_transaction(self, txn: Transaction) -> ApplyStats:
        conn = self.connect()
        prepared, stats = self._prepare(txn)

        applied: list[tuple[int, str]] = []
        queued: list[tuple[RawChange, str, PreparedStatement]] = []
        pg_txid = 0
        try:
            with conn.cursor() as cur:
                cur.execute(
                    f'INSERT INTO {self._tracking_table} ("xid", "commit_scn") '
                    'VALUES (%s, %s) ON CONFLICT ("xid", "commit_scn") DO NOTHING '
                    "RETURNING 1",
                    (txn.xid, txn.commit_scn),
                )
                row = cur.fetchone()
                if row is None:
                    conn.rollback()
                    stats.skipped_changes += len(prepared)
                    return stats
                for change, fingerprint, statement in prepared:
                    cur.execute("SAVEPOINT orapg_change")
                    try:
                        cur.execute(statement.sql, statement.params)
                    except Exception as exc:
                        if _sqlstate(exc) == FK_VIOLATION:
                            cur.execute("ROLLBACK TO SAVEPOINT orapg_change")
                            cur.execute("RELEASE SAVEPOINT orapg_change")
                            queued.append((change, fingerprint, statement))
                            continue
                        raise
                    cur.execute("RELEASE SAVEPOINT orapg_change")
                    applied.append((change.scn, fingerprint))
                cur.execute("SELECT pg_current_xact_id()::text")
                row = cur.fetchone()
                if row is not None and row[0] is not None:
                    pg_txid = int(row[0])
            conn.commit()
        except Exception as exc:
            try:
                conn.rollback()
            except Exception:
                # Best effort rollback; keep the original apply error.
                pass
            raise ApplyError(
                f"apply failed: xid={txn.xid} commit_scn={txn.commit_scn} "
                f"{_describe_error(exc)}"
            ) from exc

        try:
            with self.state.transaction():
                for change, fingerprint, statement in queued:
                    self.state.enqueue_fk_retry(
                        scn=change.scn,
                        xid=change.xid,
                        owner=change.owner,
                        table=change.table,
                        operation=change.operation,
                        payload=encode_statement(statement),
                        fingerprint=fingerprint,
                        error=f"sqlstate={FK_VIOLATION}",
                    )
                    self.loggers.alert.info(
                        "FK retry queued scn=%s xid=%s owner=%s table=%s op=%s",
                        change.scn,
                        change.xid,
                        change.owner,
                        change.table,
                        change.operation,
                    )
                for scn, fingerprint in applied:
                    self.state.add_fingerprint(fingerprint, scn)
                self.state.prune_fingerprints(self.fingerprint_window)
                self.state.record_applied_commit(txn.xid, txn.commit_scn, pg_txid)
        except Exception as exc:
            # PostgreSQL already committed. The tracking row in PostgreSQL makes
            # a replay safe; the SCN stays where it is until state is repaired.
            raise ApplyError(
                f"state update failed after commit: xid={txn.xid} "
                f"commit_scn={txn.commit_scn} error={type(exc).__name__}"
            ) from exc

        stats.transactions += 1
        stats.applied_changes += len(applied)
        stats.queued_fk += len(queued)
        return stats

    def apply_changes_in_batches(
        self,
        transactions: list[Transaction] | tuple[Transaction, ...],
        batch_size: int = 500,
    ) -> ApplyStats:
        if batch_size < 1:
            raise ValueError("batch_size must be at least 1")
        total = ApplyStats()
        batch: list[Transaction] = []
        batch_changes = 0

        def flush() -> None:
            nonlocal batch, batch_changes
            for txn in batch:
                total.merge(self.apply_transaction(txn))
            batch = []
            batch_changes = 0

        for txn in transactions:
            count = len(txn.changes) or 1
            if batch and batch_changes + count > batch_size:
                flush()
            batch.append(txn)
            batch_changes += count
        if batch:
            flush()
        return total

    # -- FK retry queue -----------------------------------------------------

    def drain_fk_retries(self, limit: int = 500) -> ApplyStats:
        conn = self.connect()
        stats = ApplyStats()
        items = self.state.list_fk_retries(max(1, int(limit)))
        for item in items:
            if self.state.has_fingerprint(item.fingerprint):
                with self.state.transaction():
                    self.state.delete_retry(item.id)
                stats.retries_applied += 1
                continue
            try:
                statement = decode_statement(item.payload)
            except Exception as exc:
                with self.state.transaction():
                    self.state.delete_retry(item.id)
                self.loggers.corrupt.warning(
                    "retry dropped scn=%s xid=%s owner=%s table=%s op=%s "
                    "reason=bad_payload error=%s",
                    item.scn,
                    item.xid,
                    item.owner,
                    item.table,
                    item.operation,
                    type(exc).__name__,
                )
                stats.retries_dropped += 1
                continue

            try:
                with conn.cursor() as cur:
                    cur.execute(statement.sql, statement.params)
                conn.commit()
            except Exception as exc:
                try:
                    conn.rollback()
                except Exception:
                    # Best effort rollback; record the retry error below.
                    pass
                state_code = _sqlstate(exc)
                attempts = item.attempt + 1
                with self.state.transaction():
                    self.state.mark_retry_error(
                        item.id, f"sqlstate={state_code} attempts={attempts}"
                    )
                    if attempts >= self.max_fk_attempts:
                        self.state.delete_retry(item.id)
                if attempts >= self.max_fk_attempts:
                    self.loggers.corrupt.warning(
                        "retry dropped after %d attempts scn=%s xid=%s owner=%s "
                        "table=%s op=%s %s",
                        attempts,
                        item.scn,
                        item.xid,
                        item.owner,
                        item.table,
                        item.operation,
                        _describe_error(exc),
                    )
                    stats.retries_dropped += 1
                else:
                    if state_code == FK_VIOLATION:
                        stats.retries_waiting += 1
                    else:
                        self.loggers.error.warning(
                            "retry error scn=%s xid=%s owner=%s table=%s op=%s "
                            "attempt=%d %s",
                            item.scn,
                            item.xid,
                            item.owner,
                            item.table,
                            item.operation,
                            attempts,
                            _describe_error(exc),
                        )
                        stats.retries_waiting += 1
                continue

            with self.state.transaction():
                self.state.delete_retry(item.id)
                self.state.add_fingerprint(item.fingerprint, item.scn)
                self.state.prune_fingerprints(self.fingerprint_window)
            stats.retries_applied += 1
            self.loggers.alert.info(
                "FK retry applied scn=%s xid=%s owner=%s table=%s op=%s",
                item.scn,
                item.xid,
                item.owner,
                item.table,
                item.operation,
            )
        return stats
