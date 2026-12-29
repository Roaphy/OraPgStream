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

from orapgstream.state import StateStore


def make_store(tmp_path) -> StateStore:
    return StateStore(tmp_path / "state.db")


def test_scn_roundtrip(tmp_path):
    store = make_store(tmp_path)
    try:
        assert store.get_last_scn() is None
        store.set_last_scn(100)
        assert store.get_last_scn() == 100
        store.set_last_scn(200)
        assert store.get_last_scn() == 200
        assert store.status()["last_scn"] == 200
    finally:
        store.close()


def test_fingerprints_and_window(tmp_path):
    store = make_store(tmp_path)
    try:
        for index in range(4):
            store.add_fingerprint(f"fp{index}", index)
            assert store.has_fingerprint(f"fp{index}")
        store.prune_fingerprints(2)
        remaining = [store.has_fingerprint(f"fp{i}") for i in range(4)]
        assert remaining == [False, False, True, True]
        store.clear_fingerprints()
        assert not store.has_fingerprint("fp3")
    finally:
        store.close()


def test_fk_retry_queue(tmp_path):
    store = make_store(tmp_path)
    try:
        assert store.enqueue_fk_retry(
            scn=10,
            xid="X1",
            owner="HR",
            table="CHILD",
            operation="INSERT",
            payload='{"sql":"%s"}',
            fingerprint="fp1",
            error="sqlstate=23503",
        )
        assert not store.enqueue_fk_retry(
            scn=10,
            xid="X1",
            owner="HR",
            table="CHILD",
            operation="INSERT",
            payload='{"sql":"%s"}',
            fingerprint="fp1",
            error="sqlstate=23503",
        )
        items = store.list_fk_retries(10)
        assert len(items) == 1
        item = items[0]
        assert item.table == "CHILD" and item.fingerprint == "fp1"
        assert item.attempt == 0
        store.mark_retry_error(item.id, "sqlstate=23503 attempts=1")
        assert store.list_fk_retries(10)[0].attempt == 1
        store.delete_retry(item.id)
        assert store.count_fk_retries() == 0
    finally:
        store.close()


def test_transaction_groups_writes(tmp_path):
    store = make_store(tmp_path)
    try:
        with store.transaction():
            store.set_last_scn(50)
            store.add_fingerprint("fp", 50)
            store.record_applied_commit("X1", 50, 999)
        assert store.get_last_scn() == 50
        assert store.has_fingerprint("fp")
        assert store.status()["applied_commits"] == 1
        assert store.get_meta("missing") is None
        store.set_meta("saved_scn", 50)
        assert store.get_meta("saved_scn") == 50
    finally:
        store.close()
