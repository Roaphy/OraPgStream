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

"""Three log files: alert.log, error.log and corrupt_data.log.

Log records contain metadata only (SCN, XID, owner, table, operation and
error codes). Row values and SQL text are never written to a log.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

_FORMAT = "%(asctime)s %(levelname)s %(message)s"


@dataclass(frozen=True)
class Loggers:
    alert: logging.Logger
    error: logging.Logger
    corrupt: logging.Logger


def setup_logging(log_dir: Path) -> Loggers:
    log_dir.mkdir(parents=True, exist_ok=True)

    def make(name: str, filename: str, console: bool) -> logging.Logger:
        logger = logging.getLogger(f"orapgstream.{name}")
        logger.setLevel(logging.INFO)
        logger.propagate = False
        for handler in list(logger.handlers):
            logger.removeHandler(handler)
            handler.close()
        formatter = logging.Formatter(_FORMAT)
        file_handler = logging.FileHandler(log_dir / filename, encoding="utf-8")
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)
        if console:
            stream_handler = logging.StreamHandler()
            stream_handler.setFormatter(formatter)
            logger.addHandler(stream_handler)
        return logger

    return Loggers(
        alert=make("alert", "alert.log", console=True),
        error=make("error", "error.log", console=True),
        corrupt=make("corrupt", "corrupt_data.log", console=True),
    )
