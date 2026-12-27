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

"""Translate Oracle LogMiner DML into parameterized PostgreSQL statements.

Safety rules:
* Only single INSERT / UPDATE / DELETE statements are accepted.
* Data values are never edited as text. Every SQL literal becomes a bind
  parameter and is passed separately to the driver.
* Oracle SQL is parsed into a syntax tree. Rewrites touch only syntax nodes
  that represent Oracle functions, identifiers and ROWID predicates.
* Unquoted Oracle identifiers become lowercase quoted PostgreSQL identifiers.
  Quoted Oracle identifiers keep their exact spelling.
* UPDATE / DELETE statements without a real WHERE predicate are rejected.
  A ROWID predicate is removed only when another predicate remains.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError


class TranslationError(Exception):
    """Base class for statements that cannot be translated safely."""


class UnsupportedStatementError(TranslationError):
    """The statement shape is not a plain supported DML statement."""


class UnsafeStatementError(TranslationError):
    """The statement would change an unsafe number of rows."""


class InvalidIdentifierError(TranslationError):
    """An identifier cannot be emitted safely."""


@dataclass(frozen=True)
class PreparedStatement:
    operation: str
    owner: str | None
    table: str
    sql: str
    params: tuple[Any, ...]


# ---------------------------------------------------------------------------
# Date/time format masks (masks are code, not row data)
# ---------------------------------------------------------------------------

_STRFTIME_TO_PG = (
    ("%Y", "YYYY"),
    ("%y", "YY"),
    ("%m", "MM"),
    ("%d", "DD"),
    ("%H", "HH24"),
    ("%I", "HH12"),
    ("%M", "MI"),
    ("%S", "SS"),
    ("%f", "US"),
    ("%b", "MON"),
    ("%B", "MONTH"),
    ("%p", "AM"),
    ("%j", "DDD"),
    ("%a", "DY"),
    ("%A", "DAY"),
    ("%z", "OF"),
    ("%Z", "TZ"),
    ("%%", "%"),
)


def _strftime_mask_to_pg(mask: str) -> str:
    """Turn the internal strftime mask from sqlglot into a PostgreSQL mask."""
    out: list[str] = []
    i = 0
    while i < len(mask):
        for token, pg in _STRFTIME_TO_PG:
            if mask.startswith(token, i):
                out.append(pg)
                i += len(token)
                break
        else:
            out.append(mask[i])
            i += 1
    return "".join(out)


_ORACLE_MASK_TOKENS = (
    ("RRRR", "YYYY"),
    ("YYYY", "YYYY"),
    ("FF9", "US"),
    ("FF6", "US"),
    ("FF3", "US"),
    ("FF", "US"),
    ("MONTH", "MONTH"),
    ("MON", "MON"),
    ("DAY", "DAY"),
    ("DY", "DY"),
    ("HH24", "HH24"),
    ("HH12", "HH12"),
    ("HH", "HH24"),
    ("TZH", "TZH"),
    ("TZM", "TZM"),
    ("MI", "MI"),
    ("SS", "SS"),
    ("TZ", "TZ"),
    ("AM", "AM"),
    ("PM", "PM"),
    ("YY", "YY"),
    ("RR", "RR"),
    ("MM", "MM"),
    ("DDD", "DDD"),
    ("DD", "DD"),
    ("IW", "IW"),
    ("WW", "WW"),
    ("Q", "Q"),
    ("J", "J"),
)


def _oracle_mask_to_pg(mask: str) -> str:
    """Map an Oracle date format mask to a PostgreSQL mask.

    Text inside double quotes is copied as-is. Unknown characters are copied.
    """
    out: list[str] = []
    i = 0
    n = len(mask)
    while i < n:
        ch = mask[i]
        if ch == '"':
            end = mask.find('"', i + 1)
            if end == -1:
                out.append(mask[i:])
                break
            out.append(mask[i : end + 1])
            i = end + 1
            continue
        upper = mask[i:].upper()
        for token, pg in _ORACLE_MASK_TOKENS:
            if upper.startswith(token):
                out.append(pg)
                i += len(token)
                break
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _mask_to_pg(mask: str) -> str:
    """Convert a mask that is either an Oracle mask or a strftime mask."""
    if "%" in mask:
        return _strftime_mask_to_pg(mask)
    return _oracle_mask_to_pg(mask)


# ---------------------------------------------------------------------------
# Syntax-tree helpers
# ---------------------------------------------------------------------------


def _as_text(node: exp.Expression) -> exp.Expression:
    return exp.cast(node.copy(), "text")


def _require_string_literal(node: exp.Expression | None, what: str) -> str:
    if isinstance(node, exp.Literal) and node.is_string:
        return node.this
    raise UnsupportedStatementError(f"{what} must be a string literal")


def _rewrite_functions(node: exp.Expression) -> exp.Expression:
    """Rewrite Oracle-only functions into PostgreSQL forms.

    Literals inside these forms stay as literal nodes for now. They become
    bind parameters in the final pass.
    """
    if isinstance(node, exp.StrToDate):
        source = node.this
        fmt = node.args.get("format")
        if fmt is None:
            return exp.cast(source.copy(), "date")
        mask = _require_string_literal(fmt, "TO_DATE format")
        return exp.Anonymous(
            this="to_date",
            expressions=[
                _as_text(source),
                exp.Literal.string(_strftime_mask_to_pg(mask)),
            ],
        )

    if isinstance(node, exp.StrToTime):
        source = node.this
        fmt = node.args.get("format")
        if fmt is None:
            return exp.cast(source.copy(), "timestamp")
        mask = _require_string_literal(fmt, "TO_TIMESTAMP format")
        return exp.Anonymous(
            this="to_timestamp",
            expressions=[
                _as_text(source),
                exp.Literal.string(_strftime_mask_to_pg(mask)),
            ],
        )

    if isinstance(node, exp.Systimestamp):
        return exp.CurrentTimestamp()

    if isinstance(node, exp.DecodeCase):
        return _rewrite_decode(node)

    if isinstance(node, exp.TimeToStr):
        fmt = node.args.get("format")
        if fmt is None:
            raise UnsupportedStatementError("TO_CHAR format is required")
        mask = _require_string_literal(fmt, "TO_CHAR format")
        source = node.this.copy()
        source_name = source.name.lower() if isinstance(source, exp.Anonymous) else ""
        if source_name == "to_date":
            # PostgreSQL to_char() takes timestamp, not date.
            source = exp.cast(source, "timestamp")
        return exp.Anonymous(
            this="to_char",
            expressions=[source, exp.Literal.string(_mask_to_pg(mask))],
        )

    if isinstance(node, exp.ToChar):
        fmt = node.args.get("format")
        if fmt is None:
            raise UnsupportedStatementError("TO_CHAR format is required")
        mask = _require_string_literal(fmt, "TO_CHAR format")
        return exp.Anonymous(
            this="to_char",
            expressions=[node.this.copy(), exp.Literal.string(_mask_to_pg(mask))],
        )

    if isinstance(node, exp.ToNumber):
        fmt = node.args.get("format")
        if fmt is None:
            return exp.cast(node.this.copy(), "numeric")
        mask = _require_string_literal(fmt, "TO_NUMBER format")
        return exp.Anonymous(
            this="to_number",
            expressions=[_as_text(node.this), exp.Literal.string(mask)],
        )

    if isinstance(node, exp.Anonymous):
        name = (node.name or "").upper()
        args = list(node.expressions)

        if name in ("EMPTY_BLOB", "EMPTY_CLOB"):
            if args:
                raise UnsupportedStatementError(f"{name} takes no arguments")
            return exp.Null()

        if name == "HEXTORAW":
            if len(args) != 1:
                raise UnsupportedStatementError("HEXTORAW takes one argument")
            return exp.Anonymous(
                this="decode",
                expressions=[_as_text(args[0]), exp.Literal.string("hex")],
            )

        if name == "TO_DATE":
            if len(args) == 1:
                return exp.cast(args[0].copy(), "date")
            if len(args) == 2:
                mask = _require_string_literal(args[1], "TO_DATE format")
                return exp.Anonymous(
                    this="to_date",
                    expressions=[
                        _as_text(args[0]),
                        exp.Literal.string(_oracle_mask_to_pg(mask)),
                    ],
                )
            raise UnsupportedStatementError("TO_DATE argument count is not supported")

        if name == "TO_TIMESTAMP":
            if len(args) == 1:
                return exp.cast(args[0].copy(), "timestamp")
            if len(args) == 2:
                mask = _require_string_literal(args[1], "TO_TIMESTAMP format")
                return exp.Anonymous(
                    this="to_timestamp",
                    expressions=[
                        _as_text(args[0]),
                        exp.Literal.string(_oracle_mask_to_pg(mask)),
                    ],
                )
            raise UnsupportedStatementError(
                "TO_TIMESTAMP argument count is not supported"
            )

        if name == "TO_TIMESTAMP_TZ":
            if len(args) == 1:
                return exp.cast(args[0].copy(), "timestamptz")
            if len(args) == 2:
                mask = _require_string_literal(args[1], "TO_TIMESTAMP_TZ format")
                return exp.Anonymous(
                    this="to_timestamp",
                    expressions=[
                        _as_text(args[0]),
                        exp.Literal.string(_oracle_mask_to_pg(mask)),
                    ],
                )
            raise UnsupportedStatementError(
                "TO_TIMESTAMP_TZ argument count is not supported"
            )

        if name == "NVL2":
            if len(args) != 3:
                raise UnsupportedStatementError("NVL2 takes three arguments")
            return exp.Case(
                ifs=[
                    exp.If(
                        this=exp.Not(
                            this=exp.Is(this=args[0].copy(), expression=exp.Null())
                        ),
                        true=args[1].copy(),
                    )
                ],
                default=args[2].copy(),
            )

    return node


def _rewrite_decode(node: exp.DecodeCase) -> exp.Expression:
    """Build a standard CASE for Oracle DECODE.

    The built-in generator repeats the comparison literal, which would break
    the one-placeholder-one-parameter rule. This version keeps every literal
    occurrence as its own syntax node.
    """
    args = list(node.expressions)
    if len(args) < 3:
        raise UnsupportedStatementError("DECODE needs at least three arguments")
    operand = args[0]
    rest = args[1:]
    ifs: list[exp.If] = []
    while len(rest) >= 2:
        search, result = rest[0], rest[1]
        rest = rest[2:]
        if isinstance(search, exp.Null):
            condition: exp.Expression = exp.Is(
                this=operand.copy(), expression=exp.Null()
            )
        elif isinstance(search, exp.Literal):
            condition = exp.EQ(this=operand.copy(), expression=search.copy())
        else:
            condition = exp.Or(
                this=exp.EQ(this=operand.copy(), expression=search.copy()),
                expression=exp.And(
                    this=exp.Is(this=operand.copy(), expression=exp.Null()),
                    expression=exp.Is(this=search.copy(), expression=exp.Null()),
                ),
            )
        ifs.append(exp.If(this=condition, true=result.copy()))
    default = rest[0].copy() if rest else None
    return exp.Case(ifs=ifs, default=default)


def _rewrite_sequences(node: exp.Expression) -> exp.Expression:
    """Turn Oracle seq.NEXTVAL / seq.CURRVAL into nextval()/currval()."""
    if not isinstance(node, exp.Column):
        return node
    ident = node.this
    table = node.args.get("table")
    if (
        isinstance(ident, exp.Identifier)
        and not ident.quoted
        and ident.name.upper() in ("NEXTVAL", "CURRVAL")
        and isinstance(table, exp.Identifier)
    ):
        func = "nextval" if ident.name.upper() == "NEXTVAL" else "currval"
        name = table.name if table.quoted else table.name.lower()
        if not name or "\x00" in name:
            raise InvalidIdentifierError("sequence name is not valid")
        # PostgreSQL resolves the text argument as a relation name.
        regclass_text = '"' + name.replace('"', '""') + '"'
        return exp.Anonymous(
            this=func,
            expressions=[exp.Literal.string(regclass_text)],
        )
    return node


def _rewrite_bottom_up(node: exp.Expression, fn) -> exp.Expression:
    """Apply fn to children before their parent, so nested functions work."""
    for key, value in list(node.args.items()):
        if isinstance(value, exp.Expression):
            node.set(key, _rewrite_bottom_up(value, fn))
        elif isinstance(value, list):
            node.set(
                key,
                [
                    _rewrite_bottom_up(item, fn)
                    if isinstance(item, exp.Expression)
                    else item
                    for item in value
                ],
            )
    return fn(node)


def _split_and(node: exp.Expression) -> list[exp.Expression]:
    if isinstance(node, exp.And):
        return _split_and(node.this) + _split_and(node.expression)
    return [node]


def _combine_and(parts: Iterable[exp.Expression]) -> exp.Expression:
    combined = None
    for part in parts:
        combined = part if combined is None else exp.And(this=combined, expression=part)
    if combined is None:
        raise UnsafeStatementError("WHERE clause is empty")
    return combined


def _is_rowid_column(node: exp.Expression) -> bool:
    return (
        isinstance(node, exp.Column)
        and isinstance(node.this, exp.Identifier)
        and node.this.name.lower() == "rowid"
        and not node.table
    )


def _is_rowid_predicate(node: exp.Expression) -> bool:
    if isinstance(node, exp.EQ):
        return _is_rowid_column(node.this) or _is_rowid_column(node.expression)
    return False


def _mentions_rowid(node: exp.Expression) -> bool:
    return any(
        isinstance(col, exp.Column)
        and isinstance(col.this, exp.Identifier)
        and col.this.name.lower() == "rowid"
        for col in node.find_all(exp.Column)
    )


def _clean_where(statement: exp.Expression) -> None:
    where = statement.args.get("where")
    if not isinstance(where, exp.Where) or where.this is None:
        raise UnsafeStatementError("statement has no WHERE clause")
    parts = _split_and(where.this)
    kept = [part for part in parts if not _is_rowid_predicate(part)]
    if not kept:
        raise UnsafeStatementError("WHERE clause contains only a ROWID predicate")
    combined = _combine_and(kept)
    where.set("this", combined)
    if _mentions_rowid(combined):
        raise UnsafeStatementError("unsupported ROWID predicate")


def _reject_extra_args(statement: exp.Expression, allowed: set[str]) -> None:
    for key, value in statement.args.items():
        if key in allowed:
            continue
        if value:
            raise UnsupportedStatementError(
                f"statement clause '{key}' is not supported"
            )


def _table_parts(table: exp.Expression) -> tuple[str | None, str]:
    if not isinstance(table, exp.Table):
        raise UnsupportedStatementError("target is not a plain table")
    if not isinstance(table.this, exp.Identifier) or not table.name:
        raise UnsupportedStatementError("target table name is not valid")
    if table.args.get("catalog"):
        raise UnsupportedStatementError(
            "catalog-qualified table names are not supported"
        )
    owner = table.db or None
    return owner, table.name


def _normalise_and_validate_identifier(ident: exp.Identifier) -> None:
    if not ident.quoted:
        ident.set("this", ident.name.lower())
        ident.set("quoted", True)
    name = ident.name
    if not name or "\x00" in name or "%" in name:
        raise InvalidIdentifierError(
            "identifier contains an empty name, NUL or a percent sign"
        )


def _normalise_identifiers(tree: exp.Expression) -> None:
    for ident in tree.find_all(exp.Identifier):
        _normalise_and_validate_identifier(ident)


def _literal_value(node: exp.Literal) -> Any:
    if node.is_string:
        return node.this
    text = node.this
    if "." not in text and "e" not in text.lower():
        try:
            return int(text)
        except ValueError:
            pass
    try:
        return Decimal(text)
    except InvalidOperation:
        try:
            return float(text)
        except ValueError:
            raise TranslationError("numeric literal is not supported") from None


def _parameterize(tree: exp.Expression) -> tuple[exp.Expression, tuple[Any, ...]]:
    """Replace every data literal with a %s placeholder, in textual order."""
    params: list[Any] = []

    def replace(node: exp.Expression) -> exp.Expression:
        if isinstance(node, exp.Literal):
            params.append(_literal_value(node))
            return exp.Var(this="%s")
        if isinstance(node, exp.Boolean):
            params.append(bool(node.this))
            return exp.Var(this="%s")
        return node

    new_tree = tree.transform(replace, copy=True)
    return new_tree, tuple(params)


def _prepare_insert(tree: exp.Insert) -> tuple[str | None, str, exp.Expression]:
    _reject_extra_args(tree, {"this", "expression"})
    schema = tree.this
    if not isinstance(schema, exp.Schema):
        raise UnsupportedStatementError("INSERT without a column list is not supported")
    owner, table = _table_parts(schema.this)
    columns = schema.expressions
    if not columns or not all(isinstance(col, exp.Identifier) for col in columns):
        raise UnsupportedStatementError("INSERT column list is not valid")
    values = tree.expression
    if not isinstance(values, exp.Values):
        raise UnsupportedStatementError("only INSERT ... VALUES is supported")
    rows = values.expressions
    if not rows or not all(isinstance(row, exp.Tuple) for row in rows):
        raise UnsupportedStatementError("INSERT values are not valid")
    if any(len(row.expressions) != len(columns) for row in rows):
        raise UnsupportedStatementError("INSERT column and value counts differ")
    return owner, table, tree


def _prepare_update(tree: exp.Update) -> tuple[str | None, str, exp.Expression]:
    _reject_extra_args(tree, {"this", "expressions", "where"})
    owner, table = _table_parts(tree.this)
    assignments = tree.expressions
    if not assignments:
        raise UnsupportedStatementError("UPDATE has no assignments")
    for assignment in assignments:
        if not isinstance(assignment, exp.EQ) or not isinstance(
            assignment.this, exp.Column
        ):
            raise UnsupportedStatementError("UPDATE assignment is not a plain column")
        # PostgreSQL does not allow a table qualifier on the left side of SET.
        assignment.this.set("table", None)
    _clean_where(tree)
    return owner, table, tree


def _prepare_delete(tree: exp.Delete) -> tuple[str | None, str, exp.Expression]:
    _reject_extra_args(tree, {"this", "where"})
    owner, table = _table_parts(tree.this)
    _clean_where(tree)
    return owner, table, tree


def translate(sql_redo: str) -> PreparedStatement:
    """Translate one Oracle DML statement into a parameterized PostgreSQL one."""
    if not isinstance(sql_redo, str) or not sql_redo.strip():
        raise TranslationError("statement text is empty")
    try:
        statements = [
            statement
            for statement in sqlglot.parse(sql_redo, read="oracle")
            if statement is not None
        ]
    except ParseError:
        raise TranslationError("statement could not be parsed") from None
    if len(statements) != 1:
        raise UnsupportedStatementError("exactly one SQL statement is required")

    tree = statements[0]
    if isinstance(tree, exp.Insert):
        owner, table, tree = _prepare_insert(tree)
        operation = "INSERT"
    elif isinstance(tree, exp.Update):
        owner, table, tree = _prepare_update(tree)
        operation = "UPDATE"
    elif isinstance(tree, exp.Delete):
        owner, table, tree = _prepare_delete(tree)
        operation = "DELETE"
    else:
        raise UnsupportedStatementError("only INSERT, UPDATE and DELETE are supported")

    # Rewrite Oracle syntax on the tree. Literal data is not touched here.
    tree = _rewrite_bottom_up(tree.copy(), _rewrite_sequences)
    tree = _rewrite_bottom_up(tree, _rewrite_functions)

    # Validate the result is still the same DML shape after rewriting.
    if operation == "INSERT" and not isinstance(tree, exp.Insert):
        raise UnsupportedStatementError("unexpected statement after rewrite")
    if operation == "UPDATE" and not isinstance(tree, exp.Update):
        raise UnsupportedStatementError("unexpected statement after rewrite")
    if operation == "DELETE" and not isinstance(tree, exp.Delete):
        raise UnsupportedStatementError("unexpected statement after rewrite")

    _normalise_identifiers(tree)
    tree, params = _parameterize(tree)
    sql = tree.sql(dialect="postgres")
    if not sql:
        raise TranslationError("translation produced empty SQL")
    if sql.count("%s") != len(params):
        raise TranslationError("placeholder and parameter counts differ")
    if "%" in sql.replace("%s", ""):
        raise TranslationError("generated SQL contains an unescaped percent sign")

    return PreparedStatement(
        operation=operation,
        owner=owner,
        table=table,
        sql=sql,
        params=params,
    )
