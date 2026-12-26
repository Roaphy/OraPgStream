#!/bin/bash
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


echo "Starting CDC Tool Installer..."
echo "================================="

# -------------------------------
# Helper: ask yes/no
# -------------------------------
ask_install() {
    read -p "$1 is missing. Install it? (y/n): " choice
    case "$choice" in
        y|Y ) return 0 ;;
        * ) return 1 ;;
    esac
}

# -------------------------------
# Check command exists
# -------------------------------
check_cmd() {
    command -v "$1" >/dev/null 2>&1
}

# -------------------------------
# 1. SYSTEM PACKAGES
# -------------------------------
echo "Checking system packages..."

PACKAGES=("python3" "git" "gcc")

for pkg in "${PACKAGES[@]}"; do
    if ! check_cmd "$pkg"; then
        echo "$pkg not found"
        if ask_install "$pkg"; then
            sudo apt update
            sudo apt install -y $pkg
        else
            echo "Skipping $pkg"
        fi
    else
        echo "$pkg found"
    fi
done

# -------------------------------
# 2. PYTHON VENV
# -------------------------------
if ! check_cmd "python3"; then
    echo "Python3 required. Exiting."
    exit 1
fi

echo "Setting up virtual environment..."

if [ ! -d "venv" ]; then
    python3 -m venv venv
fi

source venv/bin/activate

pip install --upgrade pip
pip install oracledb psycopg2-binary pyyaml sqlparse

echo "Python environment ready"


# 3. Export environment
export LD_LIBRARY_PATH=$ORACLE_PATH
export PATH=$PATH:$ORACLE_PATH

echo "Oracle environment configured"

# -------------------------------
# 4. CREATE PROJECT STRUCTURE
# -------------------------------
echo "Creating project structure..."

mkdir -p ~/ora2pg-cdc/{orchestrator,cdc_engine,state,config}
tar -xzvf OraPgStream.tar.gz
tar -xzvf PgApply.tar.gz
mv OraPgStream pg_apply ~/ora2pg-cdc/cdc_engine/
mv main.py ~/ora2pg-cdc/orchestrator/
cd ~/ora2pg-cdc

# -------------------------------
# 5. SQLITE INIT
# -------------------------------
echo "Initializing SQLite..."

sqlite3 ~/ora2pg-cdc/state/state.db <<EOF

PRAGMA journal_mode = WAL;

BEGIN;

-- Resume point. One row, written by the tool.
CREATE TABLE IF NOT EXISTS scn_state (
    last_scn    INTEGER,
    incarnation INTEGER
);

-- apply_after_scn and saved_scn.
CREATE TABLE IF NOT EXISTS cdc_meta (
    key   TEXT PRIMARY KEY,
    value INTEGER
);

-- Row changes already applied (dedup window).
CREATE TABLE IF NOT EXISTS applied_fingerprints (
    fingerprint TEXT PRIMARY KEY,
    applied_at  INTEGER NOT NULL,
    scn         INTEGER NOT NULL
);

-- Rows waiting for their foreign-key parent.
CREATE TABLE IF NOT EXISTS fk_retry_queue (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    scn         INTEGER NOT NULL,
    xid         TEXT    NOT NULL,
    owner       TEXT    NOT NULL,
    tbl         TEXT    NOT NULL,
    operation   TEXT    NOT NULL,
    sql_redo    TEXT    NOT NULL,
    fingerprint TEXT    NOT NULL UNIQUE,
    attempt     INTEGER NOT NULL DEFAULT 0,
    last_error  TEXT,
    queued_at   INTEGER NOT NULL
);

-- One row per applied Oracle transaction, checked against PostgreSQL after a crash.
CREATE TABLE IF NOT EXISTS applied_commits (
    xid        TEXT    NOT NULL,
    commit_scn INTEGER NOT NULL,
    pg_txid    INTEGER NOT NULL,
    PRIMARY KEY (xid, commit_scn)
);

COMMIT;

EOF

echo "SQLite ready"

# -------------------------------
# 6. ORACLE CONNECTION
# -------------------------------
echo ""
echo "Oracle Connection Setup"
echo "--------------------------"

read -p "Oracle Host: " ORA_HOST
read -p "Oracle Port (default 1521): " ORA_PORT
ORA_PORT=${ORA_PORT:-1521}

read -p "Oracle Service/SID: " ORA_SERVICE
read -p "Oracle User: " ORA_USER
read -s -p "Oracle Password: " ORA_PASS
echo ""

# -------------------------------
# 7. POSTGRES CONNECTION
# -------------------------------
echo ""
echo "PostgreSQL Connection Setup"
echo "------------------------------"

read -p "Postgres Host: " PG_HOST
read -p "Postgres Port (default 5432): " PG_PORT
PG_PORT=${PG_PORT:-5432}

read -p "Database: " PG_DB
read -p "User: " PG_USER
read -s -p "Password: " PG_PASS
echo ""


# -------------------------------
# 8. SAVE CONFIG
# -------------------------------
echo "Saving configuration..."

cat > config/config.yaml <<EOF
oracle:
  host: "$ORA_HOST"
  port: $ORA_PORT
  service: "$ORA_SERVICE"
  user: "$ORA_USER"
  password: "$ORA_PASS"

postgres:
  host: "$PG_HOST"
  port: $PG_PORT
  database: "$PG_DB"
  user: "$PG_USER"
  password: "$PG_PASS"

oracle_client_path: "$ORACLE_PATH"
EOF

#  ------------------------------
#   READING SCHEMAS
#  ------------------------------

schema=""
echo "" >> config/config.yaml
echo "schemas:" >> config/config.yaml
while [[ "${schema,,}" != "no" ]]; do
    read -p "Enter Schema (or type 'no' to continue): " schema

    if [[ "${schema,,}" != "no" ]]; then
        echo "  - $schema" >> config/config.yaml
    fi
done


echo "Config saved at config/config.yaml"

# -------------------------------
# 9. TEST CONNECTIONS
# -------------------------------
echo "Testing connections..."

python <<EOF
import oracledb
import psycopg2
import sys

oracle_ok = False
pg_ok = False

print("Testing Oracle connection...")

try:
    conn = oracledb.connect(
        user="$ORA_USER",
        password="$ORA_PASS",
        dsn="$ORA_HOST:$ORA_PORT/$ORA_SERVICE"
    )
    print("Oracle connection successful")
    conn.close()
    oracle_ok = True
except Exception as e:
    print("Oracle connection failed")
    print("Possible causes:")
    print("   - Wrong credentials")
    print("   - Oracle service not reachable")
    print("   - Network issue (check host/port)")
    print(f"   Error: {e}")

print("\nTesting PostgreSQL connection...")

try:
    conn = psycopg2.connect(
        host="$PG_HOST",
        port=$PG_PORT,
        dbname="$PG_DB",
        user="$PG_USER",
        password="$PG_PASS"
    )
    print("PostgreSQL connection successful")
    conn.close()
    pg_ok = True
except Exception as e:
    print("PostgreSQL connection failed")
    print("Possible causes:")
    print("   - Wrong credentials")
    print("   - PostgreSQL not reachable")
    print("   - Network issue (check host/port)")
    print(f"   Error: {e}")

# Final status
print("\n=================================")

if oracle_ok and pg_ok:
    print("Step completed successfully!")
    sys.exit(0)
else:
    print("Setup completed with errors.")
    print("Please fix the connection issues and re-run the installer.")
    sys.exit(1)

EOF

# -------------------------------
# DONE
# -------------------------------
echo ""
echo "================================="
echo "Installation finished!"
echo "Next step:"
echo "Run your CDC tool"
