"""``precursor instance …``: add, list and remove named instances."""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from collections.abc import Sequence
from pathlib import Path

from precursor.backend import instances


def _cmd_add(args: argparse.Namespace) -> int:
    instance, port = instances.add(args.name, port=args.port, color=args.color or "")
    print(f"Instance {instance.name!r} added on port {port}.")
    print(f"  data directory: {instance.data_dir}")
    print(f"  start it with:  precursor --instance {instance.name} service start")
    return 0


def _row(instance: instances.Instance) -> dict[str, object]:
    state, url = instances.state_of(instance)
    return {
        "name": instance.name,
        "port": instances.port_of(instance),
        "data_dir": instance.data_dir,
        "color": instance.color,
        "state": state,
        "running": state != "stopped",
        "url": url,
    }


def _rows() -> list[dict[str, object]]:
    return [_row(i) for i in instances.all_instances()]


def _cmd_list(args: argparse.Namespace) -> int:
    rows = _rows()
    if args.json:
        print(json.dumps(rows, indent=2))
        return 0
    width = max(len(str(r["name"])) for r in rows)
    for r in rows:
        state = f"{r['state']}  {r['url']}" if r["running"] else "stopped"
        print(f"{r['name']!s:<{width}}  {r['port']!s:>5}  {state:<32}  {r['data_dir']}")
    return 0


def _cmd_remove(args: argparse.Namespace) -> int:
    instance = instances.remove(args.name)
    print(f"Instance {instance.name!r} removed from the registry.")
    data_dir = Path(instance.data_dir)
    # Only ever delete a directory `add` created, never one somebody pointed at.
    if args.delete_data and data_dir.parent == instances.root() / "instances":
        try:
            shutil.rmtree(data_dir)
        except OSError as exc:
            print(f"error: could not delete all of {data_dir}: {exc}", file=sys.stderr)
            return 1
        print(f"Deleted {data_dir}")
    else:
        print(f"Its data is still in {data_dir}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="precursor instance",
        description=(
            "Named instances, each with its own port, database and data directory. "
            "Select one for any command with `precursor --instance <name> …`."
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    add = sub.add_parser("add", help="Add an instance.")
    add.add_argument("name", help="Lowercase letters, digits and dashes (e.g. work).")
    add.add_argument("--port", type=int, default=None, help="Port (default: the next free one).")
    add.add_argument("--color", default=None, help="Colour shown for it, e.g. #2f81f7.")
    add.set_defaults(func=_cmd_add)

    ls = sub.add_parser("list", help="List the instances and whether they run.")
    ls.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")
    ls.set_defaults(func=_cmd_list)

    rm = sub.add_parser("remove", help="Remove an instance from the registry.")
    rm.add_argument("name")
    rm.add_argument(
        "--delete-data",
        action="store_true",
        help="Also delete its data directory (database, workspaces, logs). Cannot be undone.",
    )
    rm.set_defaults(func=_cmd_remove)
    return parser


def main(argv: Sequence[str]) -> int:
    args = build_parser().parse_args(list(argv))
    try:
        result: int = args.func(args)
        return result
    except instances.InstanceError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
