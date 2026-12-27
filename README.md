# OraPgStream

**OraPgStream** is a lightweight, agentless Change Data Capture (CDC) tool that streams data changes from **Oracle** to **PostgreSQL** in near real time using LogMiner.

OraPgStream runs in your own environment. It needs only your Oracle and PostgreSQL databases and has no external streaming services.

## Supported versions

- **Python:** 3.10+ (the current dependencies require Python 3.10 or newer).
- **Oracle Database:** Exact supported version range is not yet confirmed against a live instance. Requires LogMiner and `V$LOGMNR_CONTENTS` (note: current code uses `CONTINUOUS_MINE`).
- **PostgreSQL:** Exact supported version range is not yet confirmed against a live instance. The apply engine uses `pg_current_xact_id()` (available in PostgreSQL 13+).

## Key features

- Real-time CDC using Oracle LogMiner
- SCN-based tracking for reliable replay and resume from the last processed state
- Schema-level replication
- Applies changes to PostgreSQL in batches
- Rejects unsafe `UPDATE` and `DELETE` statements that have no safe `WHERE` clause
- Lightweight Python implementation with minimal dependencies

## How it works

```text
Oracle (redo logs / LogMiner)
        |
        v
OraPgStream (CDC engine: reads V$LOGMNR_CONTENTS)
        |
        v
PostgreSQL (PgApply: applies changes in transactions)
```

OraPgStream reads committed `INSERT`, `UPDATE`, and `DELETE` changes for the configured schemas from Oracle LogMiner. It groups changes by Oracle transaction (`XID`), translates them into parameterized PostgreSQL statements, and applies them in batches. Progress is saved in local SQLite.

## Repository layout

```text
cleanroom/                 Supported implementation
  orapgstream/             Core modules (config, oracle, translate, applier, stream, state, models, logs)
  ora_pg_stream.py         OraPgStream entry point
  pg_apply.py              PgApply retry worker entry point
  config.example.yaml      Configuration example
  requirements.txt         Python dependencies
  tests/                   Unit tests (fake database connections)
DmlGenerator.py            Legacy demo workload generator (not used by cleanroom/)
install.sh                 Legacy installer (not used by cleanroom/)
```

The `cleanroom/` directory replaces the earlier packaged tool. The old `OraPgStream.tar.gz` and `PgApply.tar.gz` download-and-install flow is **legacy**: those archives are not in this repository. Do not use the legacy root files for production.

## Prerequisites

- Python 3.10+ and the packages in [`cleanroom/requirements.txt`](cleanroom/requirements.txt): `oracledb`, `psycopg2-binary`, `PyYAML`, `sqlglot`
- An accessible Oracle Database with LogMiner enabled (see below)
- An accessible PostgreSQL database
- An initial data load: OraPgStream does not do the initial load. Use a copy tool such as `ora2pg` for the schema and initial data, then use OraPgStream for ongoing changes.

### Oracle setup

Run the following as a privileged user:

```sql
-- Enable supplemental logging (required for CDC)
ALTER DATABASE ADD SUPPLEMENTAL LOG DATA;
ALTER DATABASE ADD SUPPLEMENTAL LOG DATA (ALL) COLUMNS;

-- Build LogMiner dictionary in redo logs
EXEC DBMS_LOGMNR_D.BUILD(OPTIONS => DBMS_LOGMNR_D.STORE_IN_REDO_LOGS);
```

These steps are required for accurate CDC. For better performance under load, consider increasing PGA (`pga_aggregate_target`, `pga_aggregate_limit`) and the shared pool (`shared_pool_size`). Tune these values for your system and workload.

## Install

Use a virtual environment on the machine that runs the stream:

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r cleanroom/requirements.txt
```

`oracledb` runs in thin mode, so Oracle client libraries are not needed.

## Configure

```bash
cp cleanroom/config.example.yaml cleanroom/config.yaml
export ORACLE_PASSWORD='...'
export PGPASSWORD='...'
```

Edit `cleanroom/config.yaml`: set the connection fields, `schemas`, and `sslrootcert` if needed.

- Passwords come only from environment variables named by `password_env`. A literal `password` key in the YAML stops startup with an error.
- `sslmode` may be `require`, `verify-ca`, or `verify-full` (default `verify-full`). `prefer`, `allow`, and `disable` are refused.
- By default, state and logs go to `~/ora2pg-cdc/cleanroom/state` and `~/ora2pg-cdc/cleanroom/log`.

## Run

```bash
# stream changes (Ctrl+C stops cleanly)
python cleanroom/ora_pg_stream.py --config cleanroom/config.yaml

# one poll cycle only (useful for a first test or cron)
python cleanroom/ora_pg_stream.py --config cleanroom/config.yaml --once

# drain the foreign-key retry queue once, or keep watching it
python cleanroom/pg_apply.py --config cleanroom/config.yaml
python cleanroom/pg_apply.py --config cleanroom/config.yaml --watch

# show local state counters (no database connection)
python cleanroom/pg_apply.py --config cleanroom/config.yaml --status
```

With no saved SCN, the stream starts at the current Oracle SCN and clears the old fingerprint window. Stop the stream before you change `schemas`. See [`cleanroom/README.md`](cleanroom/README.md) for translation rules and limits.

## Production safety

**What OraPgStream reads from Oracle**

- Committed `INSERT`, `UPDATE`, and `DELETE` changes for the configured schemas from `V$LOGMNR_CONTENTS`, using `DBMS_LOGMNR.START_LOGMNR` with `DICT_FROM_ONLINE_CATALOG` and `CONTINUOUS_MINE`.
- The current SCN from `V$DATABASE`.
- It does not write to Oracle. The Oracle user needs access to `V$LOGMNR_CONTENTS`, `V$DATABASE`, and the `DBMS_LOGMNR` package. Initial supplemental logging and dictionary setup need a privileged user.

**What OraPgStream writes to PostgreSQL**

- Translated DML for the replicated tables. Every statement is parameterized, and each Oracle transaction is applied in one PostgreSQL transaction.
- A tracking schema and table, `<tracking_schema>.applied_transactions` (default `orapgstream.applied_transactions`), written in the same transaction to make crash replay a no-op.
- The PostgreSQL user needs connect, `CREATE` for the tracking schema/table (unless they already exist), and `INSERT`/`UPDATE`/`DELETE` on the target tables. Sequence access is also needed when redo statements use sequences.
- `UPDATE` and `DELETE` statements with no `WHERE` clause, or with only a `ROWID` predicate, are rejected and quarantined in `corrupt_data.log`. The tool never sends a full-table change for them.
- Foreign-key violations (SQLSTATE 23503) move the affected row to the local retry queue. Any other database error stops the stream and does not advance the SCN.
- Logs contain metadata only (SCN, XID, owner, table, operation, reason, and SQLSTATE/constraint names). Row values and SQL text are never logged.

Limits: no DDL replication, no `UPDATE ... FROM`, no `INSERT ... SELECT`, no Oracle date arithmetic, and no `ROWID`-only statements.

**Not tested against a live database yet.** The tests use fake connections only. Test on a lab copy of your databases before you use it with real data.

## Tests

Install the runtime packages from [`cleanroom/requirements.txt`](cleanroom/requirements.txt) and the test dependency pinned in the `dev` extra of [`cleanroom/pyproject.toml`](cleanroom/pyproject.toml), then run:

```bash
pip install -r cleanroom/requirements.txt pytest==9.2.0
python -m pytest cleanroom/tests
```

The tests use fake database connections; they do not need Oracle or PostgreSQL.

## Support and security

- **Questions, bugs, and feature requests:** open an issue at <https://github.com/Roaphy/OraPgStream/issues>.
- **Security problems:** do not open a public issue. Use GitHub Private Vulnerability Reporting at <https://github.com/Roaphy/OraPgStream/security/advisories/new>. See the [Roaphy security policy](https://github.com/Roaphy/.github/blob/main/SECURITY.md).

## License

This project is licensed under the Apache License, Version 2.0. See [`LICENSE`](LICENSE) and [`NOTICE`](NOTICE).

Copyright 2026 Mustafa Hassan.

OraPgStream is maintained as a standalone repository in the Roaphy organization. It was originally published at `Desho-1/OraPgStream`.
