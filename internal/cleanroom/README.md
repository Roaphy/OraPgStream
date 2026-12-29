# OraPgStream / PgApply — clean-room version

This folder is a new, independently written implementation of the OraPgStream
purpose: stream committed row changes from Oracle LogMiner into PostgreSQL.
It was written from documented behavior only. It does not contain code from
the original binaries.

The original `README.md`, `install.sh` and `DmlGenerator.py` in the repository
root are untouched and are not used by this folder.

## What it does

- Reads committed `INSERT`, `UPDATE` and `DELETE` changes for the configured
  Oracle schemas from `V$LOGMNR_CONTENTS`.
- Groups changes by Oracle transaction (`XID`). `COMMIT` releases the
  transaction; `ROLLBACK` drops it. Long `SQL_REDO` values (`CSF = 1`) are
  joined from their fragments first.
- Translates each statement into PostgreSQL and applies it in batches.
- Saves the resume SCN in local SQLite (`scn_state`), keeps a rolling change
  fingerprint window (`applied_fingerprints`) and a foreign-key retry queue
  (`fk_retry_queue`).
- `PgApply` (`pg_apply.py`) is the standalone retry worker for the queue.

An initial data load is not part of this tool. Use a copy tool such as ora2pg
first, then start this stream. Oracle log setup (supplemental logging and a
LogMiner dictionary) is the same as described in the root `README.md`.

## Safety design

- **Passwords come from environment variables only.** The config names the
  variables with `password_env`. A literal `password` key in the YAML is a
  startup error. Passwords are not written to logs or state.
- **Every DML statement is parameterized.** Data literals become `%s` bind
  parameters. Values are never edited with text patterns, so text such as
  `SYSDATE`, `NVL(1)` or `seq.NEXTVAL` inside a column value stays unchanged.
- **SQL is translated on a syntax tree** (sqlglot), not with regular
  expressions on raw SQL.
- **Unsafe statements are rejected and quarantined** (`corrupt_data.log`):
  `UPDATE`/`DELETE` without `WHERE`, or with a `WHERE` that only has a `ROWID`
  predicate. No full-table change is ever issued.
- **PostgreSQL transport is encrypted.** `sslmode` may be `require`,
  `verify-ca` or `verify-full` (default `verify-full`). `prefer`, `allow` and
  `disable` are refused.
- **Each Oracle transaction is atomic in PostgreSQL.** A tracking table
  `orapgstream.applied_transactions` is written in the same transaction, so a
  replay after a crash is a no-op. Foreign-key violations (SQLSTATE 23503) move
  only the failing row to the retry queue; the rest of the transaction applies.
  Any other database error stops the stream and does not advance the SCN.
- **Logs contain metadata only** — SCN, XID, owner, table, operation, reason
  and SQLSTATE/constraint names. Row values and SQL text are never logged.

## Files

```
internal/cleanroom/
  orapgstream/
    config.py      load YAML, read secrets from environment, validate
    translate.py   Oracle SQL tree -> parameterized PostgreSQL statement
    oracle.py      LogMiner reader and transaction/CSF grouping
    state.py       SQLite state (SCN, fingerprints, retry queue)
    applier.py     PgApply engine (savepoints, retry queue, tracking table)
    stream.py      OraPgStream loop
    models.py      change and transaction data types
    logs.py        alert.log, error.log, corrupt_data.log
  ora_pg_stream.py OraPgStream entry point
  pg_apply.py      PgApply entry point
  config.example.yaml
  requirements.txt
  tests/
```

## Install

Use a virtual environment on the machine that runs the stream:

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r internal/cleanroom/requirements.txt
```

`oracledb` runs in thin mode, so no Oracle client libraries are needed.

## Configure

```bash
cp internal/cleanroom/config.example.yaml internal/cleanroom/config.yaml
export ORACLE_PASSWORD='...'
export PGPASSWORD='...'
```

Edit `config.yaml`: set connection fields, `schemas`, and (if needed)
`sslrootcert`. By default state and logs go to
`~/ora2pg-cdc/internal/cleanroom/state` and `~/ora2pg-cdc/internal/cleanroom/log`. Those paths
are separate from the original tool's files.

## Run

```bash
# stream changes (Ctrl+C stops cleanly)
python internal/cleanroom/ora_pg_stream.py --config internal/cleanroom/config.yaml

# one poll cycle only (useful for a first test or cron)
python internal/cleanroom/ora_pg_stream.py --config internal/cleanroom/config.yaml --once

# drain the foreign-key retry queue once, or keep watching it
python internal/cleanroom/pg_apply.py --config internal/cleanroom/config.yaml
python internal/cleanroom/pg_apply.py --config internal/cleanroom/config.yaml --watch

# show local state counters (no database connection)
python internal/cleanroom/pg_apply.py --config internal/cleanroom/config.yaml --status
```

With no saved SCN, the stream starts at the current Oracle SCN and clears the
old fingerprint window. Stop the stream before you change `schemas`.

## Translation rules

Supported input: one `INSERT ... VALUES`, `UPDATE` or `DELETE` statement per
`SQL_REDO` row. Identifiers are quoted; unquoted Oracle identifiers become
lowercase PostgreSQL identifiers (`HR.EMP` -> `"hr"."emp"`), quoted identifiers
keep their exact spelling.

Rewrites performed on the syntax tree:

| Oracle | PostgreSQL |
|---|---|
| `SYSDATE`, `SYSTIMESTAMP` | `CURRENT_TIMESTAMP` |
| `NVL(a, b)` | `COALESCE(a, b)` |
| `NVL2(a, b, c)` | `CASE WHEN a IS NOT NULL THEN b ELSE c END` |
| `DECODE(...)` | `CASE WHEN ...` |
| `seq.NEXTVAL`, `seq.CURRVAL` | `nextval(...)`, `currval(...)` |
| `EMPTY_BLOB()`, `EMPTY_CLOB()` | `NULL` |
| `HEXTORAW(x)` | `decode(CAST(x AS text), 'hex')` |
| `TO_DATE(x, mask)` | `to_date(CAST(x AS text), mask)` |
| `TO_TIMESTAMP(x, mask)` | `to_timestamp(CAST(x AS text), mask)` |
| `TO_TIMESTAMP_TZ(x, mask)` | `to_timestamp(CAST(x AS text), mask)` |
| `TO_CHAR(x, mask)` | `to_char(x, mask)` |
| `TO_NUMBER(x)` / `TO_NUMBER(x, mask)` | `CAST(x AS numeric)` / `to_number(CAST(x AS text), mask)` |
| `ROWID = '...'` in `WHERE` | dropped, only if another predicate remains |
| alias-qualified `SET alias.col` | qualifier removed |

Format masks are converted for PostgreSQL (`DD-MON-YYYY`, `FF6` -> `US`, and
so on). Unknown Oracle functions are passed through unchanged; if PostgreSQL
rejects one, the stream stops, logs metadata to `error.log`, and leaves the SCN
where it is. Fix the target or the translation before you resume.

Limits: no DDL replication, no `UPDATE ... FROM`, no `INSERT ... SELECT`, no
Oracle date arithmetic (for example `SYSDATE + 1`), and no `ROWID`-only
statements (they are quarantined because there is no safe key to use).

## Tests

```bash
python -m pytest internal/cleanroom/tests
```

The tests use fake database connections; they do not need Oracle or
PostgreSQL. This code has not been run against a live Oracle/PostgreSQL pair
yet. Test it on a lab copy before you use it with real data.

## Log files

- `alert.log` — startup, resume point, poll summaries, FK queue activity.
- `error.log` — connection, LogMiner, apply and retry errors (codes only).
- `corrupt_data.log` — rows skipped because they are unsafe, incomplete or
  could not be applied after the retry limit.

---

## License

This clean-room implementation is licensed under the Apache License, Version 2.0.
See `../LICENSE`.

Copyright 2026 Mustafa Hassan.
