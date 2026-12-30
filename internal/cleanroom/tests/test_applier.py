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

from __future__ import annotations

from pathlib import Path

import pytest

from orapgstream.applier import (
    ApplyError,
    PgApplier,
    decode_statement,
    encode_statement,
)
from orapgstream.config import PostgresConfig
from orapgstream.logs import setup_logging
from orapgstream.models import RawChange, Transaction
from orapgstream.state import StateStore
from orapgstream.translate import PreparedStatement


class FakeDbError(Exception):
    def __init__(self, pgcode: str):
        super().__init__(pgcode)
        self.pgcode = pgcode


class FakeCursor:
    def __init__(self, conn: FakeConnection):
        self.conn = conn
        self._one = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self.conn.executed.append((sql, params))
        self._one = None
        if sql.startswith('INSERT INTO "orapgstream"."applied_transactions"'):
            key = (params[0], params[1])
            if key in self.conn.applied:
                return
            self.conn.pending_added.add(key)
            self._one = (1,)
            return
        if sql == "SELECT pg_current_xact_id()::text":
            self._one = (str(self.conn.pg_txid),)
            return
        if self.conn.fail is not None and self.conn.fail(sql, params):
            raise FakeDbError(self.conn.fail_code)

    def fetchone(self):
        return self._one


class FakeConnection:
    def __init__(self, fail=None, fail_code="23503"):
        self.executed = []
        self.applied = set()
        self.pending_added = set()
        self.fail = fail
        self.fail_code = fail_code
        self.pg_txid = 4242
        self.commits = 0
        self.rollbacks = 0
        self.autocommit = False

    def cursor(self):
        return FakeCursor(self)

    def commit(self):
        self.applied.update(self.pending_added)
        self.pending_added.clear()
        self.commits += 1

    def rollback(self):
        self.pending_added.clear()
        self.rollbacks += 1

    def close(self):
        pass


def change(sql, scn=10, xid="X1", op="INSERT", owner="HR", table="EMP"):
    return RawChange(
        scn=scn,
        xid=xid,
        owner=owner,
        table=table,
        operation=op,
        sql_redo=sql,
    )


def make_applier(tmp_path: Path, fake: FakeConnection | None = None, **kwargs):
    fake = fake or FakeConnection()
    cfg = PostgresConfig(
        host="pg.example",
        port=5432,
        database="target",
        user="cdc_app",
        password="pg-secret",
    )
    state = StateStore(tmp_path / "state.db")
    loggers = setup_logging(tmp_path / "log")
    applier = PgApplier(
        cfg,
        state,
        loggers,
        fingerprint_window=kwargs.pop("fingerprint_window", 100),
        max_fk_attempts=kwargs.pop("max_fk_attempts", 10),
        connect_factory=lambda _cfg: fake,
    )
    return applier, state, fake, tmp_path / "log"


def dml_calls(fake: FakeConnection):
    return [
        (sql, params)
        for sql, params in fake.executed
        if sql.startswith(('INSERT INTO "HR"', 'UPDATE "HR"', 'DELETE FROM "HR"'))
    ]


def test_apply_transaction_uses_parameters_and_records_state(tmp_path):
    applier, state, fake, log_dir = make_applier(tmp_path)
    sql1 = 'INSERT INTO "HR"."EMP" ("ID", "NAME") VALUES (1, \'secret-SYSDATE\')'
    sql2 = 'UPDATE "HR"."EMP" SET "NAME" = \'x\' WHERE "ID" = 1 AND ROWID = \'AA\''
    txn = Transaction(
        xid="X1",
        commit_scn=100,
        changes=(change(sql1, scn=10), change(sql2, scn=11, op="UPDATE")),
    )
    try:
        stats = applier.apply_transaction(txn)
        assert stats.transactions == 1
        assert stats.applied_changes == 2
        assert stats.quarantined == 0
        dml = dml_calls(fake)
        assert len(dml) == 2
        assert dml[0][0] == 'INSERT INTO "HR"."EMP" ("ID", "NAME") VALUES (%s, %s)'
        assert dml[0][1] == (1, "secret-SYSDATE")
        assert "secret-SYSDATE" not in dml[0][0]
        assert dml[1][1] == ("x", 1)
        assert ("X1", 100) in fake.applied
        assert state.has_fingerprint(txn.changes[0].fingerprint())
        assert state.has_fingerprint(txn.changes[1].fingerprint())
        assert state.status()["applied_commits"] == 1
        assert state.count_fk_retries() == 0

        # A replay of the same transaction must not execute DML again.
        again = applier.apply_transaction(txn)
        assert again.applied_changes == 0
        assert again.skipped_changes == 2
        assert len(dml_calls(fake)) == 2

        alert_log = (log_dir / "alert.log").read_text(encoding="utf-8")
        assert "secret-SYSDATE" not in alert_log
    finally:
        applier.close()
        state.close()


def test_fk_violation_queues_row_and_retry_applies_it(tmp_path):
    def fail(sql, params):
        return params is not None and "missing-parent" in params

    fake = FakeConnection(fail=fail)
    applier, state, fake, log_dir = make_applier(tmp_path, fake)
    good_sql = 'INSERT INTO "HR"."CHILD" ("ID", "NAME") VALUES (1, \'ok\')'
    bad_sql = 'INSERT INTO "HR"."CHILD" ("ID", "NAME") VALUES (2, \'missing-parent\')'
    txn = Transaction(
        xid="X1",
        commit_scn=100,
        changes=(
            change(good_sql, scn=10, table="CHILD"),
            change(bad_sql, scn=11, table="CHILD"),
        ),
    )
    try:
        stats = applier.apply_transaction(txn)
        assert stats.applied_changes == 1
        assert stats.queued_fk == 1
        assert state.count_fk_retries() == 1
        assert state.has_fingerprint(txn.changes[0].fingerprint())
        assert not state.has_fingerprint(txn.changes[1].fingerprint())
        assert ("X1", 100) in fake.applied
        executed_sql = [sql for sql, _ in fake.executed]
        assert "ROLLBACK TO SAVEPOINT orapg_change" in executed_sql
        assert "RELEASE SAVEPOINT orapg_change" in executed_sql

        # The parent row arrives; the retry now succeeds with bind parameters.
        fake.fail = None
        retry_stats = applier.drain_fk_retries()
        assert retry_stats.retries_applied == 1
        assert state.count_fk_retries() == 0
        assert state.has_fingerprint(txn.changes[1].fingerprint())
        last_sql, last_params = dml_calls(fake)[-1]
        assert last_sql == 'INSERT INTO "HR"."CHILD" ("ID", "NAME") VALUES (%s, %s)'
        assert last_params == (2, "missing-parent")

        alert_log = (log_dir / "alert.log").read_text(encoding="utf-8")
        assert "missing-parent" not in alert_log
    finally:
        applier.close()
        state.close()


def test_retry_exhaustion_drops_row_and_logs_metadata_only(tmp_path):
    def fail(sql, params):
        return params is not None and "missing-parent" in params

    fake = FakeConnection(fail=fail)
    applier, state, fake, log_dir = make_applier(tmp_path, fake, max_fk_attempts=1)
    bad_sql = 'INSERT INTO "HR"."CHILD" ("ID", "NAME") VALUES (2, \'missing-parent\')'
    txn = Transaction(
        xid="X1", commit_scn=100, changes=(change(bad_sql, table="CHILD"),)
    )
    try:
        applier.apply_transaction(txn)
        assert state.count_fk_retries() == 1
        stats = applier.drain_fk_retries()
        assert stats.retries_dropped == 1
        assert state.count_fk_retries() == 0
        corrupt_log = (log_dir / "corrupt_data.log").read_text(encoding="utf-8")
        assert "retry dropped" in corrupt_log
        assert "X1" in corrupt_log
        assert "CHILD" in corrupt_log
        assert "missing-parent" not in corrupt_log
    finally:
        applier.close()
        state.close()


def test_unsafe_statement_is_quarantined_and_other_changes_apply(tmp_path):
    applier, state, fake, log_dir = make_applier(tmp_path)
    bad_sql = 'DELETE FROM "HR"."EMP" WHERE ROWID = \'AAAB\''
    good_sql = 'INSERT INTO "HR"."EMP" ("ID") VALUES (1)'
    txn = Transaction(
        xid="X1",
        commit_scn=100,
        changes=(
            change(bad_sql, scn=10, op="DELETE"),
            change(good_sql, scn=11),
        ),
    )
    try:
        stats = applier.apply_transaction(txn)
        assert stats.quarantined == 1
        assert stats.applied_changes == 1
        dml = dml_calls(fake)
        assert len(dml) == 1
        assert dml[0][1] == (1,)
        corrupt_log = (log_dir / "corrupt_data.log").read_text(encoding="utf-8")
        assert "quarantined" in corrupt_log
        assert "UnsafeStatementError" in corrupt_log
        assert "AAAB" not in corrupt_log
    finally:
        applier.close()
        state.close()


def test_non_fk_error_stops_apply_without_advancing_state(tmp_path):
    def fail(sql, params):
        return sql.startswith('INSERT INTO "HR"')

    fake = FakeConnection(fail=fail, fail_code="42P01")
    applier, state, fake, log_dir = make_applier(tmp_path, fake)
    sql = 'INSERT INTO "HR"."EMP" ("ID") VALUES (1)'
    txn = Transaction(xid="X1", commit_scn=100, changes=(change(sql, scn=10),))
    try:
        with pytest.raises(ApplyError) as info:
            applier.apply_transaction(txn)
        message = str(info.value)
        assert "xid=X1" in message
        assert "sqlstate=42P01" in message
        assert "INSERT INTO" not in message
        assert fake.rollbacks >= 1
        assert not state.has_fingerprint(txn.changes[0].fingerprint())
        assert state.status()["applied_commits"] == 0
        assert state.get_last_scn() is None
    finally:
        applier.close()
        state.close()


def test_apply_changes_in_batches_keeps_all_transactions(tmp_path):
    applier, state, fake, log_dir = make_applier(tmp_path)
    txns = [
        Transaction(
            xid=f"X{i}",
            commit_scn=100 + i,
            changes=(
                change(
                    f'INSERT INTO "HR"."EMP" ("ID") VALUES ({i})',
                    scn=10 + i,
                    xid=f"X{i}",
                ),
            ),
        )
        for i in range(3)
    ]
    try:
        stats = applier.apply_changes_in_batches(txns, batch_size=2)
        assert stats.transactions == 3
        assert stats.applied_changes == 3
        assert len(fake.applied) == 3
        assert len(dml_calls(fake)) == 3
    finally:
        applier.close()
        state.close()


def test_statement_payload_roundtrip_preserves_values():
    statement = PreparedStatement(
        operation="INSERT",
        owner="HR",
        table="EMP",
        sql='INSERT INTO "HR"."EMP" ("ID", "NAME") VALUES (%s, %s)',
        params=(7, "O'Brien\nline2"),
    )
    payload = encode_statement(statement)
    decoded = decode_statement(payload)
    assert decoded == statement
    with pytest.raises(ValueError):
        decode_statement(
            '{"operation":"INSERT","owner":"HR","table":"T","sql":"SELECT 1","params":[]}'
        )
