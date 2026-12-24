#!/usr/bin/env python3
"""OraPgStream entry point: stream Oracle changes into PostgreSQL."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from orapgstream.config import ConfigError, load_config  # noqa: E402
from orapgstream.stream import run_stream  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Stream committed Oracle row changes into PostgreSQL."
    )
    parser.add_argument(
        "--config",
        default=None,
        help="path to config.yaml (default: ~/ora2pg-cdc/cleanroom/config/config.yaml)",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="run one poll cycle and exit",
    )
    args = parser.parse_args(argv)
    try:
        cfg = load_config(args.config)
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 2
    try:
        return run_stream(cfg, once=args.once)
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
