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

from decimal import Decimal

import pytest

from orapgstream.translate import (
    InvalidIdentifierError,
    TranslationError,
    UnsupportedStatementError,
    UnsafeStatementError,
    translate,
)


def placeholders(sql: str) -> int:
    return sql.count("%s")


def test_literal_values_are_never_rewritten():
    evil = "SYSDATE NVL(1) seq.NEXTVAL TO_DATE('x','y') HEXTORAW('00')"
    stmt = translate(
        "INSERT INTO \"HR\".\"EMP\" (\"ID\", \"NAME\") VALUES (1, '"
        + evil.replace("'", "''")
        + "')"
    )
    assert stmt.sql == 'INSERT INTO "HR"."EMP" ("ID", "NAME") VALUES (%s, %s)'
    assert stmt.params == (1, evil)
    assert placeholders(stmt.sql) == len(stmt.params)


def test_update_removes_rowid_when_pk_predicate_remains():
    stmt = translate(
        "UPDATE \"HR\".\"EMP\" SET \"NAME\" = 'x' WHERE \"ID\" = 7 AND ROWID = 'AAAB'"
    )
    assert stmt.sql == 'UPDATE "HR"."EMP" SET "NAME" = %s WHERE "ID" = %s'
    assert stmt.params == ("x", 7)
    assert "ROWID" not in stmt.sql


def test_rowid_only_update_is_rejected():
    with pytest.raises(UnsafeStatementError):
        translate("UPDATE \"HR\".\"T\" SET \"A\" = 1 WHERE ROWID = 'AAAB'")


def test_rowid_only_delete_is_rejected():
    with pytest.raises(UnsafeStatementError):
        translate("DELETE FROM \"HR\".\"T\" WHERE ROWID = 'AAAB'")


def test_statement_without_where_is_rejected():
    with pytest.raises(UnsafeStatementError):
        translate("DELETE FROM \"HR\".\"T\"")
    with pytest.raises(UnsafeStatementError):
        translate("UPDATE \"HR\".\"T\" SET \"A\" = 1")


def test_sysdate_nvl_and_sequence():
    stmt = translate(
        "UPDATE \"HR\".\"T\" SET \"D\" = SYSDATE, \"D2\" = SYSTIMESTAMP, "
        "\"N\" = NVL(\"N\", 0), \"ID\" = seq1.NEXTVAL "
        "WHERE \"ID\" = 1"
    )
    assert "CURRENT_TIMESTAMP" in stmt.sql
    assert "COALESCE" in stmt.sql
    assert "SYSDATE" not in stmt.sql
    assert "NEXTVAL(%s)" in stmt.sql
    assert stmt.params == (0, '"seq1"', 1)
    assert placeholders(stmt.sql) == len(stmt.params)


def test_oracle_date_functions_and_masks():
    stmt = translate(
        "INSERT INTO \"HR\".\"T\" (\"TS\", \"TZ\", \"D\") VALUES ("
        "TO_TIMESTAMP('2024-01-12 10:00:00', 'YYYY-MM-DD HH24:MI:SS'), "
        "TO_TIMESTAMP_TZ('2024-01-12 10:00:00.123456 +00:00', "
        "'YYYY-MM-DD HH24:MI:SS.FF6 TZH:TZM'), "
        "TO_DATE('12-JAN-2024', 'DD-MON-YYYY'))"
    )
    assert "TO_TIMESTAMP(CAST(%s AS TEXT), %s)" in stmt.sql
    assert "TO_DATE(CAST(%s AS TEXT), %s)" in stmt.sql
    assert stmt.params == (
        "2024-01-12 10:00:00",
        "YYYY-MM-DD HH24:MI:SS",
        "2024-01-12 10:00:00.123456 +00:00",
        "YYYY-MM-DD HH24:MI:SS.US TZH:TZM",
        "12-JAN-2024",
        "DD-MON-YYYY",
    )
    assert placeholders(stmt.sql) == len(stmt.params)


def test_empty_lobs_and_hextoraw():
    stmt = translate(
        "INSERT INTO \"HR\".\"L\" (\"ID\", \"B\", \"C\", \"H\") "
        "VALUES (1, EMPTY_BLOB(), EMPTY_CLOB(), HEXTORAW('AB12'))"
    )
    assert stmt.sql.endswith("VALUES (%s, NULL, NULL, DECODE(CAST(%s AS TEXT), %s))")
    assert stmt.params == (1, "AB12", "hex")


def test_decode_becomes_case_without_extra_placeholders():
    stmt = translate(
        "INSERT INTO \"HR\".\"T\" (\"X\") VALUES (DECODE(\"A\", 1, 'one', 'other'))"
    )
    assert stmt.sql.endswith("VALUES (CASE WHEN \"A\" = %s THEN %s ELSE %s END)")
    assert stmt.params == (1, "one", "other")
    assert placeholders(stmt.sql) == len(stmt.params)


def test_nested_to_char_and_to_date():
    stmt = translate(
        "INSERT INTO \"HR\".\"T\" (\"X\") VALUES "
        "(TO_CHAR(TO_DATE('12-JAN-2024', 'DD-MON-YYYY'), 'DD-MON-YYYY'))"
    )
    assert "TO_CHAR(CAST(TO_DATE(CAST(%s AS TEXT), %s) AS TIMESTAMP), %s)" in stmt.sql
    assert stmt.params == ("12-JAN-2024", "DD-MON-YYYY", "DD-MON-YYYY")
    assert placeholders(stmt.sql) == len(stmt.params)


def test_to_number_one_and_two_arguments():
    stmt = translate("INSERT INTO T (A, B) VALUES (TO_NUMBER('12.5'), TO_NUMBER('12.5','999.9'))")
    assert "CAST(%s AS DECIMAL)" in stmt.sql
    assert "TO_NUMBER(CAST(%s AS TEXT), %s)" in stmt.sql
    assert stmt.params == ("12.5", "12.5", "999.9")


def test_identifier_case_handling():
    unquoted = translate("INSERT INTO HR.EMP (ID, NAME) VALUES (1, 'O''Brien')")
    assert unquoted.sql == 'INSERT INTO "hr"."emp" ("id", "name") VALUES (%s, %s)'
    assert unquoted.params == (1, "O'Brien")
    assert unquoted.owner == "HR"
    assert unquoted.table == "EMP"

    quoted = translate('INSERT INTO "HR"."MixedCase" ("Col") VALUES (1)')
    assert quoted.sql == 'INSERT INTO "HR"."MixedCase" ("Col") VALUES (%s)'


def test_update_alias_qualifier_removed_on_set_only():
    stmt = translate(
        'UPDATE "HR"."EMP" a SET a."X" = 1, "Y" = a."Y" + 1 WHERE a."ID" = 2'
    )
    assert 'SET "X" = %s, "Y" = "a"."Y" + %s' in stmt.sql
    assert 'WHERE "a"."ID" = %s' in stmt.sql
    assert stmt.params == (1, 1, 2)


def test_multi_row_insert_and_decimal():
    stmt = translate("INSERT INTO HR.T (A, B) VALUES (1, 2.50), (3, 4)")
    assert stmt.sql == 'INSERT INTO "hr"."t" ("a", "b") VALUES (%s, %s), (%s, %s)'
    assert stmt.params == (1, Decimal("2.50"), 3, 4)


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT 1 FROM DUAL",
        "DROP TABLE X",
        "CREATE TABLE X (A NUMBER)",
        "DELETE FROM T; DROP TABLE T",
        "INSERT INTO T (A) SELECT A FROM S",
    ],
)
def test_unsupported_statements_are_rejected(sql):
    with pytest.raises(TranslationError):
        translate(sql)


def test_insert_without_column_list_is_rejected():
    with pytest.raises(UnsupportedStatementError):
        translate("INSERT INTO HR.T VALUES (1, 2)")


def test_identifier_with_percent_sign_is_rejected():
    with pytest.raises(InvalidIdentifierError):
        translate('INSERT INTO "HR"."T" ("bad%col") VALUES (1)')


def test_empty_and_unparseable_sql():
    with pytest.raises(TranslationError):
        translate("   ")
    with pytest.raises(TranslationError):
        translate("INSERT INTO T (A) VALUES (")
