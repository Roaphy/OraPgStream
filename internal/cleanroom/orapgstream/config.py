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

"""Configuration loading.

Secrets never live in the YAML file. The file names an environment variable,
and the value is read from the process environment at startup.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

DEFAULT_CONFIG_PATH = Path("~/ora2pg-cdc/cleanroom/config/config.yaml").expanduser()
DEFAULT_STATE_DIR = Path("~/ora2pg-cdc/cleanroom/state").expanduser()
DEFAULT_LOG_DIR = Path("~/ora2pg-cdc/cleanroom/log").expanduser()

DEFAULT_ORACLE_PASSWORD_ENV = "ORACLE_PASSWORD"
DEFAULT_PG_PASSWORD_ENV = "PGPASSWORD"

# Only encrypted TLS modes are accepted.
_ALLOWED_SSLMODES = frozenset({"require", "verify-ca", "verify-full"})

_TOP_KEYS = frozenset(
    {
        "oracle",
        "postgres",
        "schemas",
        "state_dir",
        "log_dir",
        "batch_size",
        "poll_interval",
        "fingerprint_window",
        "tracking_schema",
        "max_fk_attempts",
    }
)
_ORACLE_KEYS = frozenset({"host", "port", "service", "user", "password_env", "dsn"})
_PG_KEYS = frozenset(
    {"host", "port", "database", "user", "password_env", "sslmode", "sslrootcert"}
)


class ConfigError(Exception):
    """The configuration is missing or not safe."""


@dataclass(frozen=True)
class OracleConfig:
    host: str | None
    port: int | None
    service: str | None
    user: str
    password: str = field(repr=False)
    password_env: str = DEFAULT_ORACLE_PASSWORD_ENV
    dsn: str | None = None


@dataclass(frozen=True)
class PostgresConfig:
    host: str
    port: int
    database: str
    user: str
    password: str = field(repr=False)
    password_env: str = DEFAULT_PG_PASSWORD_ENV
    sslmode: str = "verify-full"
    sslrootcert: str | None = None


@dataclass(frozen=True)
class AppConfig:
    oracle: OracleConfig
    postgres: PostgresConfig
    schemas: tuple[str, ...]
    state_dir: Path = DEFAULT_STATE_DIR
    log_dir: Path = DEFAULT_LOG_DIR
    batch_size: int = 500
    poll_interval: float = 2.0
    fingerprint_window: int = 100_000
    tracking_schema: str = "orapgstream"
    max_fk_attempts: int = 10


def _fail(message: str) -> ConfigError:
    return ConfigError(message)


def _check_keys(section: dict[str, Any], allowed: frozenset[str], where: str) -> None:
    unknown = sorted(set(section) - allowed)
    if unknown:
        raise _fail(f"{where}: unknown key(s): {', '.join(unknown)}")


def _require_text(section: dict[str, Any], key: str, where: str) -> str:
    value = section.get(key)
    if not isinstance(value, str) or not value.strip():
        raise _fail(f"{where}.{key} must be a non-empty string")
    return value.strip()


def _optional_text(section: dict[str, Any], key: str, where: str) -> str | None:
    value = section.get(key)
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise _fail(f"{where}.{key} must be a non-empty string when set")
    return value.strip()


def _port(
    section: dict[str, Any], key: str, where: str, default: int | None
) -> int | None:
    if key not in section or section[key] is None:
        return default
    value = section[key]
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not (1 <= value <= 65535)
    ):
        raise _fail(f"{where}.{key} must be a port number between 1 and 65535")
    return value


def _read_password(
    section: dict[str, Any], where: str, default_env: str, require_value: bool = True
) -> tuple[str, str]:
    """Return (env var name, secret). A literal password key is refused."""
    for forbidden in ("password", "passwd", "pwd", "secret"):
        if forbidden in section:
            raise _fail(
                f"{where}.{forbidden} is not allowed in the config file; "
                f"put the password in an environment variable and set {where}.password_env"
            )
    env_name = section.get("password_env", default_env)
    if not isinstance(env_name, str) or not env_name.strip():
        raise _fail(
            f"{where}.password_env must be a non-empty environment variable name"
        )
    env_name = env_name.strip()
    value = os.environ.get(env_name, "")
    if require_value and not value:
        raise _fail(
            f"environment variable {env_name} is not set or empty (needed for {where})"
        )
    return env_name, value


def _text_or_path(value: Any, where: str) -> Path:
    if not isinstance(value, str) or not value.strip():
        raise _fail(f"{where} must be a non-empty path string")
    return Path(value.strip()).expanduser()


def _positive_int(section: dict[str, Any], key: str, default: int) -> int:
    value = section.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise _fail(f"{key} must be a positive integer")
    return value


def load_config(
    path: str | os.PathLike[str] | None = None, *, require_secrets: bool = True
) -> AppConfig:
    config_path = Path(path).expanduser() if path is not None else DEFAULT_CONFIG_PATH
    try:
        text = config_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise _fail(
            f"cannot read config file {config_path}: {type(exc).__name__}"
        ) from exc
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise _fail(f"config file {config_path} is not valid YAML") from exc
    if not isinstance(data, dict):
        raise _fail("config root must be a mapping")
    _check_keys(data, _TOP_KEYS, "config")

    oracle_raw = data.get("oracle")
    if not isinstance(oracle_raw, dict):
        raise _fail("config.oracle must be a mapping")
    oracle_env, oracle_password = _read_password(
        oracle_raw, "oracle", DEFAULT_ORACLE_PASSWORD_ENV, require_secrets
    )
    _check_keys(oracle_raw, _ORACLE_KEYS, "oracle")
    oracle_dsn = _optional_text(oracle_raw, "dsn", "oracle")
    oracle_host = _optional_text(oracle_raw, "host", "oracle")
    oracle_service = _optional_text(oracle_raw, "service", "oracle")
    oracle_port = _port(oracle_raw, "port", "oracle", 1521 if not oracle_dsn else None)
    if oracle_dsn is None:
        if oracle_host is None:
            raise _fail("oracle.host is required (or set oracle.dsn)")
        if oracle_service is None:
            raise _fail("oracle.service is required (or set oracle.dsn)")
        if oracle_port is None:
            oracle_port = 1521
    oracle = OracleConfig(
        host=oracle_host,
        port=oracle_port,
        service=oracle_service,
        user=_require_text(oracle_raw, "user", "oracle"),
        password=oracle_password,
        password_env=oracle_env,
        dsn=oracle_dsn,
    )

    pg_raw = data.get("postgres")
    if not isinstance(pg_raw, dict):
        raise _fail("config.postgres must be a mapping")
    pg_env, pg_password = _read_password(
        pg_raw, "postgres", DEFAULT_PG_PASSWORD_ENV, require_secrets
    )
    _check_keys(pg_raw, _PG_KEYS, "postgres")
    sslmode = pg_raw.get("sslmode", "verify-full")
    if not isinstance(sslmode, str) or sslmode not in _ALLOWED_SSLMODES:
        raise _fail(
            "postgres.sslmode must be one of: " + ", ".join(sorted(_ALLOWED_SSLMODES))
        )
    sslrootcert = _optional_text(pg_raw, "sslrootcert", "postgres")
    postgres = PostgresConfig(
        host=_require_text(pg_raw, "host", "postgres"),
        port=_port(pg_raw, "port", "postgres", 5432) or 5432,
        database=_require_text(pg_raw, "database", "postgres"),
        user=_require_text(pg_raw, "user", "postgres"),
        password=pg_password,
        password_env=pg_env,
        sslmode=sslmode,
        sslrootcert=sslrootcert,
    )

    schemas_raw = data.get("schemas")
    if not isinstance(schemas_raw, list) or not schemas_raw:
        raise _fail("config.schemas must be a non-empty list of Oracle schema names")
    schemas: list[str] = []
    for item in schemas_raw:
        if not isinstance(item, str) or not item.strip():
            raise _fail("every entry of config.schemas must be a non-empty string")
        name = item.strip()
        if "," in name or "\x00" in name:
            raise _fail("schema names must not contain commas or NUL characters")
        schemas.append(name)

    state_dir = (
        _text_or_path(data["state_dir"], "state_dir")
        if "state_dir" in data
        else DEFAULT_STATE_DIR
    )
    log_dir = (
        _text_or_path(data["log_dir"], "log_dir")
        if "log_dir" in data
        else DEFAULT_LOG_DIR
    )

    poll_interval = data.get("poll_interval", 2.0)
    if (
        isinstance(poll_interval, bool)
        or not isinstance(poll_interval, (int, float))
        or poll_interval <= 0
    ):
        raise _fail("poll_interval must be a positive number")

    tracking_schema = data.get("tracking_schema", "orapgstream")
    if not isinstance(tracking_schema, str) or not tracking_schema.isidentifier():
        raise _fail("tracking_schema must be a simple SQL identifier")

    return AppConfig(
        oracle=oracle,
        postgres=postgres,
        schemas=tuple(schemas),
        state_dir=state_dir,
        log_dir=log_dir,
        batch_size=_positive_int(data, "batch_size", 500),
        poll_interval=float(poll_interval),
        fingerprint_window=_positive_int(data, "fingerprint_window", 100_000),
        tracking_schema=tracking_schema,
        max_fk_attempts=_positive_int(data, "max_fk_attempts", 10),
    )
