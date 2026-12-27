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

"""OraPgStream main loop."""

from __future__ import annotations

import time

from .applier import ApplyError, ApplyStats, PgApplier
from .config import AppConfig
from .logs import Loggers, setup_logging
from .oracle import OracleSource, SourceError
from .state import StateStore


def _log_activity(
    loggers: Loggers, prefix: str, stats: ApplyStats, last_scn: int
) -> None:
    loggers.alert.info(
        "%s xids=%d changes=%d skipped=%d quarantined=%d fk_queued=%d "
        "retries_applied=%d retries_waiting=%d retries_dropped=%d last_scn=%d",
        prefix,
        stats.transactions,
        stats.applied_changes,
        stats.skipped_changes,
        stats.quarantined,
        stats.queued_fk,
        stats.retries_applied,
        stats.retries_waiting,
        stats.retries_dropped,
        last_scn,
    )


def run_stream(cfg: AppConfig, once: bool = False) -> int:
    loggers = setup_logging(cfg.log_dir)
    state = StateStore(cfg.state_dir / "state.db")
    source = OracleSource(cfg.oracle)
    applier = PgApplier(
        cfg.postgres,
        state,
        loggers,
        tracking_schema=cfg.tracking_schema,
        max_fk_attempts=cfg.max_fk_attempts,
        fingerprint_window=cfg.fingerprint_window,
    )
    try:
        try:
            source.connect()
            applier.connect()
        except (SourceError, ApplyError) as exc:
            loggers.error.error("startup failed: %s", exc)
            return 1

        saved = state.get_last_scn()
        if saved is None:
            try:
                last_scn = source.current_scn()
            except SourceError as exc:
                loggers.error.error("startup failed: %s", exc)
                return 1
            state.clear_fingerprints()
            state.set_last_scn(last_scn)
            loggers.alert.info(
                "fresh start start_scn=%d schemas=%s", last_scn, ",".join(cfg.schemas)
            )
        else:
            last_scn = saved
            loggers.alert.info(
                "resume start_scn=%d schemas=%s", last_scn, ",".join(cfg.schemas)
            )

        try:
            drain = applier.drain_fk_retries(cfg.batch_size)
        except ApplyError as exc:
            loggers.error.error("retry drain failed: %s", exc)
            return 1
        if drain.has_activity():
            _log_activity(loggers, "startup retry drain", drain, last_scn)

        while True:
            try:
                poll = source.poll(last_scn)
            except SourceError as exc:
                loggers.error.error("LogMiner poll failed: %s", exc)
                return 1

            for skipped in poll.corrupt:
                loggers.corrupt.warning(
                    "skipped row scn=%s xid=%s owner=%s table=%s op=%s reason=%s",
                    skipped.scn,
                    skipped.xid,
                    skipped.owner,
                    skipped.table,
                    skipped.operation,
                    skipped.reason,
                )

            stats = ApplyStats()
            if poll.transactions:
                try:
                    stats = applier.apply_changes_in_batches(
                        poll.transactions, cfg.batch_size
                    )
                except ApplyError as exc:
                    loggers.error.error("apply stopped: %s", exc)
                    return 1

            if state.count_fk_retries():
                try:
                    stats.merge(applier.drain_fk_retries(cfg.batch_size))
                except ApplyError as exc:
                    loggers.error.error("retry drain failed: %s", exc)
                    return 1

            previous_scn = last_scn
            if poll.safe_scn > last_scn:
                state.set_last_scn(poll.safe_scn)
                last_scn = poll.safe_scn

            if stats.has_activity():
                _log_activity(loggers, "poll", stats, last_scn)

            if once:
                break
            if last_scn == previous_scn or not poll.transactions:
                time.sleep(cfg.poll_interval)
        return 0
    except KeyboardInterrupt:
        loggers.alert.info("stopped by user at scn=%d", last_scn)
        return 0
    finally:
        applier.close()
        source.close()
        state.close()
