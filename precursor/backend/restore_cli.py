"""``precursor restore``: put a folder backup back into an instance's data directory."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from pydantic import ValidationError

from precursor.backend.config import get_settings
from precursor.backend.services import restore


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="precursor restore",
        description=(
            "Restore a backup written by Settings → Backup into an instance's data "
            "directory (the default one, or `precursor --instance <name> restore …`). "
            "Nothing is deleted: blobs and archived folders are merged, and the "
            "current data is copied aside first."
        ),
    )
    parser.add_argument("backup_dir", type=Path, help="The backup folder (it holds db/, blobs/).")
    parser.add_argument(
        "--snapshot",
        default="latest",
        help="`latest` (default), a snapshot file name or its timestamp (20261201-031500).",
    )
    parser.add_argument(
        "--stop", action="store_true", help="Stop the instance if it runs (it stays stopped)."
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="Show what would change and write nothing."
    )
    parser.add_argument(
        "--no-safety-copy",
        action="store_true",
        help=(
            f"Skip the copy of the current data under <data dir>/{restore.SAFETY_DIR}/. "
            "An interrupted run then can lose what the old database had only in its WAL."
        ),
    )
    return parser


def main(argv: Sequence[str]) -> int:
    args = build_parser().parse_args(list(argv))
    try:
        cfg = get_settings()
        plan = restore.build_plan(args.backup_dir.expanduser().resolve(), cfg, args.snapshot)
        if args.dry_run:
            print(f"Dry run for instance {cfg.instance or 'default'!r}: nothing is written.")
            print("\n".join(restore.describe(plan)))
            return 0
        restore.ensure_stopped(cfg, stop=args.stop)
        # What a live server wrote meanwhile counts: plan again, on the snapshot chosen.
        plan = restore.build_plan(args.backup_dir.expanduser().resolve(), cfg, plan.snapshot.name)
        print("\n".join(restore.apply(plan, safety_copy=not args.no_safety_copy)))
    except (restore.RestoreError, ValidationError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0
