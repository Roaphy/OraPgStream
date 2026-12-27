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

from orapgstream.oracle import LogRow, _to_log_row, group_log_rows


def row(scn, xid, op, owner="HR", table="EMP", sql="SQL", csf=0, rs_id=None, ssn=None):
    return LogRow(
        scn=scn,
        xid=xid,
        operation=op,
        owner=owner,
        table=table,
        sql_redo=sql,
        csf=csf,
        rs_id=rs_id,
        ssn=ssn,
    )


def test_commit_releases_transaction_and_pending_blocks_safe_scn():
    rows = [
        row(10, "X1", "INSERT", sql="INSERT 1"),
        row(11, "X2", "UPDATE", sql="UPDATE 2"),
        row(12, "X1", "COMMIT", owner=None, table=None, sql=None),
    ]
    result = group_log_rows(rows, 10, 15)
    assert len(result.transactions) == 1
    txn = result.transactions[0]
    assert txn.xid == "X1" and txn.commit_scn == 12
    assert [change.scn for change in txn.changes] == [10]
    assert result.pending_xids == ("X2",)
    # X2 started at SCN 11, so SCN 10 is the last safe resume point.
    assert result.safe_scn == 10
    assert result.end_scn == 15


def test_all_committed_advances_to_end_scn():
    rows = [
        row(10, "X1", "DELETE", sql="DELETE 1"),
        row(11, "X1", "COMMIT", owner=None, table=None, sql=None),
    ]
    result = group_log_rows(rows, 10, 15)
    assert len(result.transactions) == 1
    assert result.pending_xids == ()
    assert result.safe_scn == 15


def test_rollback_drops_changes():
    rows = [
        row(10, "X1", "INSERT", sql="INSERT 1"),
        row(11, "X1", "ROLLBACK", owner=None, table=None, sql=None),
    ]
    result = group_log_rows(rows, 10, 15)
    assert result.transactions == ()
    assert result.pending_xids == ()
    assert result.safe_scn == 15


def test_commit_for_other_schema_xid_is_ignored():
    rows = [row(11, "OTHER", "COMMIT", owner=None, table=None, sql=None)]
    result = group_log_rows(rows, 10, 15)
    assert result.transactions == ()
    assert result.safe_scn == 15


def test_long_sql_fragments_are_joined():
    rows = [
        row(
            10,
            "X1",
            "INSERT",
            sql="INSERT INTO T VALUES ('part1",
            csf=1,
            rs_id="R1",
            ssn=1,
        ),
        row(10, "X1", "INSERT", sql="part2", csf=1, rs_id="R1", ssn=1),
        row(10, "X1", "INSERT", sql="part3')", csf=0, rs_id="R1", ssn=1),
        row(11, "X1", "COMMIT", owner=None, table=None, sql=None),
    ]
    result = group_log_rows(rows, 10, 15)
    assert len(result.transactions) == 1
    change = result.transactions[0].changes[0]
    assert change.sql_redo == "INSERT INTO T VALUES ('part1part2part3')"
    assert change.scn == 10
    assert result.safe_scn == 15


def test_pending_fragment_holds_safe_scn():
    rows = [row(10, "X1", "INSERT", sql="part1", csf=1, rs_id="R1", ssn=1)]
    result = group_log_rows(rows, 10, 15)
    assert result.transactions == ()
    assert result.pending_xids == ("X1",)
    assert result.safe_scn == 9


def test_incomplete_fragment_at_commit_is_reported():
    rows = [
        row(10, "X1", "INSERT", sql="part1", csf=1, rs_id="R1", ssn=1),
        row(11, "X1", "COMMIT", owner=None, table=None, sql=None),
    ]
    result = group_log_rows(rows, 10, 15)
    assert result.transactions == ()
    assert len(result.corrupt) == 1
    assert result.corrupt[0].reason == "incomplete SQL fragment at COMMIT"
    assert result.corrupt[0].xid == "X1"
    assert result.safe_scn == 15


def test_missing_metadata_is_reported_as_corrupt():
    rows = [
        row(10, "X1", "INSERT", owner=None, sql="INSERT 1"),
        row(11, "X1", "DELETE", sql="   ", owner="HR", table="EMP"),
        row(12, "X1", "COMMIT", owner=None, table=None, sql=None),
    ]
    result = group_log_rows(rows, 10, 15)
    assert len(result.corrupt) == 2
    reasons = " ".join(item.reason for item in result.corrupt)
    assert "missing XID, owner or table name" in reasons
    assert "empty SQL_REDO" in reasons
    assert "INSERT 1" not in reasons


def test_to_log_row_handles_raw_xid_and_lower_operation():
    converted = _to_log_row(
        (10, b"\x00\x01\xab", "insert", "HR", "EMP", "SQL", 0, "R1", 3)
    )
    assert converted.xid == "0001AB"
    assert converted.operation == "INSERT"
    assert converted.scn == 10
    assert converted.ssn == 3
