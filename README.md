<div align="center">
  <img src="docs/brand/icon.png" width="88" alt="OraPgStream icon">
  <h1>OraPgStream</h1>
  <p><em>OraPgStream is a lightweight, agentless Change Data Capture (CDC) tool that streams data changes from Oracle to PostgreSQL in near real time using LogMiner.</em></p>
  <p>
    <a href="LICENSE"><img src="https://img.shields.io/badge/license-Apache--2.0-blue?style=flat-square" alt="License: Apache-2.0"></a>
    <a href="https://github.com/Roaphy/OraPgStream/actions/workflows/go.yml"><img src="https://img.shields.io/github/actions/workflow/status/Roaphy/OraPgStream/go.yml?style=flat-square&amp;label=Go%20CI&amp;logo=github" alt="Go CI"></a>
    <a href="https://github.com/Roaphy/OraPgStream/actions/workflows/roaphy-gate.yml"><img src="https://img.shields.io/github/actions/workflow/status/Roaphy/OraPgStream/roaphy-gate.yml?style=flat-square&amp;label=gate&amp;logo=github" alt="gate"></a>
    <a href="https://github.com/Roaphy/OraPgStream/actions/workflows/rpm.yml"><img src="https://img.shields.io/github/actions/workflow/status/Roaphy/OraPgStream/rpm.yml?style=flat-square&amp;label=RPM%20build&amp;logo=github" alt="RPM build"></a>
    <a href="https://scorecard.dev/viewer/?uri=github.com/Roaphy/OraPgStream"><img src="https://api.scorecard.dev/projects/github.com/Roaphy/OraPgStream/badge" alt="OpenSSF Scorecard"></a>
  </p>
  <p><sub>A <a href="https://github.com/Roaphy">Roaphy</a> tool</sub></p>
</div>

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
cmd/gui/                   Go web GUI entry point
internal/cleanroom/        Supported Python implementation
  orapgstream/             Core modules (config, oracle, translate, applier, stream, state, models, logs)
  ora_pg_stream.py         OraPgStream entry point
  pg_apply.py              PgApply retry worker entry point
  config.example.yaml      Configuration example
  requirements.txt         Python dependencies
  tests/                   Unit tests (fake database connections)
internal/dml/              Go bridge for the demo workload generator
web/                       HTML, CSS and JavaScript assets for the GUI
```

The legacy `install.sh`, root `DmlGenerator.py` and the `OraPgStream.tar.gz` /
`PgApply.tar.gz` download-and-install flow are removed. Use the Go web GUI
and the `internal/cleanroom/` commands below.

## Go web GUI

The repository now ships a small Go web GUI. It serves the assets in `web/`
and exposes a health endpoint.

### Build and run

```bash
go build -o orapgstream ./cmd/gui
./orapgstream
```

Open `http://127.0.0.1:8768`. Set `PORT` to change the port. The web assets are embedded in the binary.

The GUI invokes the Python implementation in `internal/cleanroom/` and the
demo workload generator in `internal/dml/` when needed. Python 3.10+ must be
available on the host.

## Prerequisites

- Python 3.10+ and the packages in [`internal/cleanroom/requirements.txt`](internal/cleanroom/requirements.txt): `oracledb`, `psycopg2-binary`, `PyYAML`, `sqlglot`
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
pip install -r internal/cleanroom/requirements.txt
```

`oracledb` runs in thin mode, so Oracle client libraries are not needed.

## Configure

```bash
cp internal/cleanroom/config.example.yaml internal/cleanroom/config.yaml
export ORACLE_PASSWORD='...'
export PGPASSWORD='...'
```

Edit `internal/cleanroom/config.yaml`: set the connection fields, `schemas`, and `sslrootcert` if needed.

- Passwords come only from environment variables named by `password_env`. A literal `password` key in the YAML stops startup with an error.
- `sslmode` may be `require`, `verify-ca`, or `verify-full` (default `verify-full`). `prefer`, `allow`, and `disable` are refused.
- By default, state and logs go to `~/ora2pg-cdc/internal/cleanroom/state` and `~/ora2pg-cdc/internal/cleanroom/log`.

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

With no saved SCN, the stream starts at the current Oracle SCN and clears the old fingerprint window. Stop the stream before you change `schemas`. See [`internal/cleanroom/README.md`](internal/cleanroom/README.md) for translation rules and limits.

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

## Install on RHEL or Fedora (yum)

Build the RPM on a RHEL or Fedora machine, then install it locally:

```bash
bash packaging/build-rpm.sh
sudo yum localinstall ~/rpmbuild/RPMS/*/*.rpm
```

The package creates the `orapgstream` user, installs the engine under
`/opt/orapgstream/engine`, and installs the web GUI under
`/opt/orapgstream/bin`. It also installs two systemd units:
`orapgstream` (the stream) and `orapgstream-gui` (the web GUI).

After install, set the passwords and config:

```bash
sudoedit /etc/orapgstream/orapgstream.env
sudoedit /etc/orapgstream/config.yaml
sudo systemctl enable --now orapgstream
sudo systemctl enable --now orapgstream-gui
```

Open the GUI at `http://127.0.0.1:8768`.

Credentials live only in `/etc/orapgstream/orapgstream.env` (mode 0600). Do not
put passwords in `/etc/orapgstream/config.yaml`.

## Upgrade

Install the newer RPM over the old one and restart both services:

```bash
sudo yum localinstall ~/rpmbuild/RPMS/*/*.rpm
sudo systemctl restart orapgstream orapgstream-gui
```

The config in `/etc/orapgstream` and the local state stay in place. If you run
a GUI binary built from source instead, replace
`/opt/orapgstream/bin/orapgstream-gui` with the new build and restart
`orapgstream-gui`.

## Tests

Install the runtime packages from [`internal/cleanroom/requirements.txt`](internal/cleanroom/requirements.txt) and the test dependency pinned in the `dev` extra of [`internal/cleanroom/pyproject.toml`](internal/cleanroom/pyproject.toml), then run:

```bash
pip install -r internal/cleanroom/requirements.txt pytest==9.2.0
python -m pytest internal/cleanroom/tests
```

The tests use fake database connections; they do not need Oracle or PostgreSQL.

## Support and security

- **Questions, bugs, and feature requests:** open an issue at <https://github.com/Roaphy/OraPgStream/issues>.
- **Security problems:** do not open a public issue. Use GitHub Private Vulnerability Reporting at <https://github.com/Roaphy/OraPgStream/security/advisories/new>. See the [Roaphy security policy](https://github.com/Roaphy/.github/blob/main/SECURITY.md).

## License

This project is licensed under the Apache License, Version 2.0. See [`LICENSE`](LICENSE) and [`NOTICE`](NOTICE).

Copyright 2026 Mustafa Hassan.
