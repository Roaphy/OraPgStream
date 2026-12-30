# OraPgStream

**OraPgStream** is a lightweight, agentless Change Data Capture (CDC) tool that streams data changes from **Oracle** to **PostgreSQL** in near real-time using LogMiner.

Built for **simplicity**, **control**, and **speed**, OraPgStream runs entirely in your environment — no external services, no complex infrastructure.

---

## Key Features

- Fast to install — up and running in minutes  
- real-time CDC using Oracle LogMiner  
- SCN-based tracking for reliable replay
- Schema‑level replication  
- Fully local — no external connections  
- Simple and transparent architecture  
- Automatic resume from last processed state
- Resetlogs‑aware and SCN resetting for seamless replication
- Applies changes in **batches** for better performance
- Lightweight (Python-based, minimal dependencies)


## How It Works
Oracle (Redo Logs / LogMiner)
-->
OraPgStream (CDC Engine)
-->
PostgreSQL (Apply Engine)

## Project Structure
```sql
 ora2pg-cdc/
  ├── cdc_engine/      # OraPgStream engine
  ├── orchestrator/    # Workflow control (future use)
  ├── state/           # SCN tracking (SQLite)
  ├── config/          # Configuration files
```
---

## Prerequisites

Make sure the following are installed:

- Python 3.8+
- PostgreSQL instance (accessible)
- Oracle instance (accessible)

### Required Python packages:
- `oracledb`
- `psycopg2`
- `pyyaml`


## Important: Before running OraPgStream
- OraPgStream is designed to complement tools like ora2pg. Use ora2pg for the initial load (schema + data), then use OraPgStream to stream ongoing changes in real time.
-  Enable LogMiner (Oracle), Run the following as a privileged user: 

```sql
-- Enable supplemental logging (required for CDC)
ALTER DATABASE ADD SUPPLEMENTAL LOG DATA;
ALTER DATABASE ADD SUPPLEMENTAL LOG DATA (ALL) COLUMNS;

-- Build LogMiner dictionary in redo logs
EXEC DBMS_LOGMNR_D.BUILD(OPTIONS => DBMS_LOGMNR_D.STORE_IN_REDO_LOGS);
```

## Notes
These steps are mandatory for accurate CDC
- This tool interacts with database internals (LogMiner, system views). Ensure proper privileges are granted before execution.
- For better performance under load, consider increasing:
  * PGA (pga_aggregate_target, pga_aggregate_limit)
  * Shared Pool (shared_pool_size)

*(Tune based on your system capacity and workload)*

---

# Getting Started

OraPgStream is simple to deploy. You do not need to build it from source or run any Python checks.

1. Download the latest release (V2.2) assets `OraPgStream.tar.gz` and `PgApply.tar.gz` from the Releases page, and download `install.sh` from this repository.
2. Put all three files in the same folder. Run `bash install.sh`. The installer does all setup for you:
   - checks and installs the needed system packages
   - creates the Python virtual environment and installs the dependencies
   - unpacks `OraPgStream.tar.gz` and `PgApply.tar.gz`
   - initializes the SQLite state database
   - asks for your Oracle and PostgreSQL connection details and schemas
   - saves the configuration to `config/config.yaml`
   - tests both connections
3. Run `./OraPgStream`.
### Note: OraPgStream runs continuously as a live replication tool
To stop replication safely, press `Ctrl+C`.

## What OraPgStream Does
- Reads changes from Oracle using LogMiner
- Tracks progress using SCN (System Change Number)
- Converts Oracle redo into executable SQL
- Applies changes to PostgreSQL in batches
- Logs all operations for full visibility

## Security & Transparency
- Runs entirely locally
- No external API calls
- No data leaves your environment
- Full logging and traceability

## Why OraPgStream beats the alternatives

| Approach | Latency | Complexity | External Services | Cost |
|----------|---------|------------|-------------------|------|
| **Ora2pg (batch)** | Minutes/hours | Low | None | Free |
| **GoldenGate** | Milliseconds | Very high | Optional | $$$$$ |
| **Debezium + Kafka** | Milliseconds | Very high | Kafka, ZK, Connect | Infrastructure cost |
| **OraPgStream** | Milliseconds | **Low** | **None** | **Free** |

> **Note:** Self-managed deployments may require additional infrastructure and operational resources such as servers, storage, monitoring, maintenance, and platform administration. OraPgStream requires no external streaming infrastructure.


