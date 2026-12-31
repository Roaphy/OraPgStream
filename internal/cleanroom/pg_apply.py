#!/usr/bin/env python3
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

"""PgApply entry point: drain the foreign-key retry queue and show state."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from orapgstream.applier import ApplyError, PgApplier  # noqa: E402
from orapgstream.config import ConfigError, load_config  # noqa: E402
from orapgstream.logs import setup_logging  # noqa: E402
from orapgstream.state import StateStore  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Apply queued PostgreSQL retries for OraPgStream."
    )
    parser.add_argument(
        "--config",
        default=None,
        help="path to config.yaml (default: ~/ora2pg-cdc/cleanroom/config/config.yaml)",
    )
    parser.add_argument(
        "--watch",
        action="store_true",
        help="keep draining the retry queue until stopped",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=None,
        help="seconds between retry passes with --watch (default: config poll_interval)",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="maximum retry rows per pass (default: config batch_size)",
    )
    parser.add_argument(
        "--status",
        action="store_true",
        help="print local state counters and exit (no database connection)",
    )
    args = parser.parse_args(argv)
    try:
        cfg = load_config(args.config, require_secrets=not args.status)
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 2
    if args.interval is not None and args.interval <= 0:
        print("config error: --interval must be positive", file=sys.stderr)
        return 2
    if args.limit is not None and args.limit < 1:
        print("config error: --limit must be at least 1", file=sys.stderr)
        return 2

    state = StateStore(cfg.state_dir / "state.db")
    try:
        if args.status:
            print(json.dumps(state.status(), sort_keys=True))
            return 0
        loggers = setup_logging(cfg.log_dir)
        applier = PgApplier(
            cfg.postgres,
            state,
            loggers,
            tracking_schema=cfg.tracking_schema,
            max_fk_attempts=cfg.max_fk_attempts,
            fingerprint_window=cfg.fingerprint_window,
        )
        limit = args.limit if args.limit is not None else cfg.batch_size
        interval = args.interval if args.interval is not None else cfg.poll_interval
        try:
            applier.connect()
            while True:
                stats = applier.drain_fk_retries(limit)
                if stats.has_activity():
                    loggers.alert.info(
                        "retry pass applied=%d waiting=%d dropped=%d remaining=%d",
                        stats.retries_applied,
                        stats.retries_waiting,
                        stats.retries_dropped,
                        state.count_fk_retries(),
                    )
                    if stats.retries_waiting == 0 and not args.watch:
                        break
                if not args.watch:
                    break
                time.sleep(interval)
            return 0
        except ApplyError as exc:
            loggers.error.error("PgApply stopped: %s", exc)
            return 1
        except KeyboardInterrupt:
            loggers.alert.info("PgApply stopped by user")
            return 0
        finally:
            applier.close()
    finally:
        state.close()


if __name__ == "__main__":
    raise SystemExit(main())
