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

from pathlib import Path

import pytest
import yaml

from orapgstream.config import ConfigError, load_config


def write_config(tmp_path: Path, monkeypatch, **sections) -> Path:
    data = {
        "oracle": {
            "host": "ora.example",
            "port": 1521,
            "service": "ORCL",
            "user": "cdc_user",
            "password_env": "TEST_ORA_PW",
        },
        "postgres": {
            "host": "pg.example",
            "port": 5432,
            "database": "target",
            "user": "cdc_app",
            "password_env": "TEST_PG_PW",
        },
        "schemas": ["HR"],
    }
    for key, value in sections.items():
        if isinstance(value, dict) and isinstance(data.get(key), dict):
            data[key].update(value)
        else:
            data[key] = value
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    monkeypatch.setenv("TEST_ORA_PW", "oracle-secret")
    monkeypatch.setenv("TEST_PG_PW", "pg-secret")
    return path


def test_load_config_ok_and_hides_passwords(tmp_path, monkeypatch):
    path = write_config(tmp_path, monkeypatch)
    cfg = load_config(path)
    assert cfg.oracle.password == "oracle-secret"
    assert cfg.postgres.password == "pg-secret"
    assert cfg.postgres.sslmode == "verify-full"
    assert cfg.schemas == ("HR",)
    assert cfg.batch_size == 500
    assert cfg.fingerprint_window == 100_000
    text = repr(cfg)
    assert "oracle-secret" not in text
    assert "pg-secret" not in text


def test_default_env_names(tmp_path, monkeypatch):
    path = tmp_path / "config.yaml"
    path.write_text(
        yaml.safe_dump(
            {
                "oracle": {
                    "dsn": "myhost:1521/ORCL",
                    "user": "u",
                },
                "postgres": {
                    "host": "pghost",
                    "database": "db",
                    "user": "u",
                },
                "schemas": ["HR"],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("ORACLE_PASSWORD", "a")
    monkeypatch.setenv("PGPASSWORD", "b")
    cfg = load_config(path)
    assert cfg.oracle.password_env == "ORACLE_PASSWORD"
    assert cfg.postgres.password_env == "PGPASSWORD"
    assert cfg.oracle.dsn == "myhost:1521/ORCL"
    assert cfg.oracle.password == "a"
    assert cfg.postgres.password == "b"


def test_missing_environment_variable(tmp_path, monkeypatch):
    path = write_config(tmp_path, monkeypatch)
    monkeypatch.delenv("TEST_ORA_PW")
    with pytest.raises(ConfigError) as info:
        load_config(path)
    assert "TEST_ORA_PW" in str(info.value)
    assert "oracle-secret" not in str(info.value)


def test_status_mode_does_not_need_secrets(tmp_path, monkeypatch):
    path = write_config(tmp_path, monkeypatch)
    monkeypatch.delenv("TEST_ORA_PW")
    monkeypatch.delenv("TEST_PG_PW")
    cfg = load_config(path, require_secrets=False)
    assert cfg.oracle.password == ""
    assert cfg.postgres.password == ""
    assert cfg.schemas == ("HR",)


def test_literal_password_is_refused(tmp_path, monkeypatch):
    path = write_config(tmp_path, monkeypatch, oracle={"password": "plain-text-secret"})
    with pytest.raises(ConfigError) as info:
        load_config(path)
    assert "password_env" in str(info.value)
    assert "plain-text-secret" not in str(info.value)


def test_weak_sslmode_is_refused(tmp_path, monkeypatch):
    path = write_config(tmp_path, monkeypatch, postgres={"sslmode": "prefer"})
    with pytest.raises(ConfigError) as info:
        load_config(path)
    assert "sslmode" in str(info.value)


def test_unknown_key_is_refused(tmp_path, monkeypatch):
    path = write_config(tmp_path, monkeypatch, batch_sizee=10)
    with pytest.raises(ConfigError) as info:
        load_config(path)
    assert "batch_sizee" in str(info.value)
