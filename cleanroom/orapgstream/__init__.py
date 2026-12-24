"""Clean-room OraPgStream / PgApply implementation.

This package streams row changes from Oracle LogMiner to PostgreSQL.
It is written from documented behavior only and uses a safe design:

* Database passwords come from environment variables, never from config files.
* SQL literals are moved to bind parameters before execution.
* Oracle SQL is translated on the syntax tree, never with text patterns on data.
* Statements without a usable WHERE clause are rejected, not applied.
"""

__version__ = "0.1.0"
