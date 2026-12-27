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

"""Shared data types for the clean-room CDC engine."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass


def make_fingerprint(
    xid: str, owner: str, table: str, operation: str, sql_redo: str
) -> str:
    """Stable change fingerprint, same input fields as the documented design."""
    raw = f"{xid}|{owner}|{table}|{operation}|{sql_redo}".encode()
    return hashlib.sha256(raw).hexdigest()


@dataclass(frozen=True)
class RawChange:
    """One row change as read from LogMiner, before translation."""

    scn: int
    xid: str
    owner: str
    table: str
    operation: str
    sql_redo: str

    def fingerprint(self) -> str:
        return make_fingerprint(
            self.xid, self.owner, self.table, self.operation, self.sql_redo
        )


@dataclass(frozen=True)
class Transaction:
    """All changes of one Oracle transaction, released at COMMIT."""

    xid: str
    commit_scn: int
    changes: tuple[RawChange, ...]
