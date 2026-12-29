"""``precursor instance …``: add, list, set, rename and remove named instances."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence

from precursor.backend import autostart, instances, supervisor
from precursor.backend.manager import login_item


def _cmd_add(args: argparse.Namespace) -> int:
    instance, port = instances.add(
        args.name, port=args.port, color=args.color or "", role=args.role
    )
    if instance.role == instances.SATELLITE:
        print(f"Satellite instance {instance.name!r} added.")
        print(f"  data directory: {instance.data_dir}")
        print(f'  pair it with:   precursor --instance {instance.name} satellite pair "<link>"')
        return 0
    print(f"Instance {instance.name!r} added on port {port}.")
    print(f"  data directory: {instance.data_dir}")
    print(f"  start it with:  precursor --instance {instance.name} service start")
    return 0


def _cmd_set(args: argparse.Namespace) -> int:
    if not args.clear_color and not (args.color or "").strip():
        raise instances.InstanceError("--color needs a value; use --clear-color to drop it.")
    instance = instances.set_color(args.name, "" if args.clear_color else args.color)
    derived = (
        "the Precursor logo's"
        if instance.name == instances.DEFAULT
        else "one derived from its name"
    )
    shown = instance.color or derived
    print(f"Instance {instance.name!r} now uses the colour {shown}.")
    print("  open windows show it on their next reload.")
    return 0


def _cmd_rename(args: argparse.Namespace) -> int:
    # As the manager does: a login item moves with the name.
    instance = login_item.rename_with_login_item(args.old, args.new)
    if instance.name == instances.DEFAULT:
        print(f"Instance {instance.name!r} is now shown as {instance.shown_name!r}.")
        print(f"  commands still name it {instances.DEFAULT!r} (`--instance {instances.DEFAULT}`).")
        return 0
    print(f"Instance {args.old!r} is now {instance.name!r}.")
    print(f"  data directory: {instance.data_dir}")
    return 0


def _row(instance: instances.Instance) -> dict[str, object]:
    state, url = instances.state_of(instance)
    return {
        "name": instance.name,
        "label": instance.shown_name,
        "port": instances.port_of(instance),
        "data_dir": instance.data_dir,
        "color": instance.color,
        "role": instance.role,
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
    names = [
        f"{r['name']} ({r['label']})" if r["label"] != r["name"] else str(r["name"]) for r in rows
    ]
    names = [
        f"{n} [satellite]" if r["role"] == "satellite" else n
        for n, r in zip(names, rows, strict=True)
    ]
    width = max(len(n) for n in names)
    for name, r in zip(names, rows, strict=True):
        state = f"{r['state']}  {r['url'] or ''}".rstrip()
        print(f"{name:<{width}}  {r['port']!s:>5}  {state:<32}  {r['data_dir']}")
    return 0


def _cmd_remove(args: argparse.Namespace) -> int:
    instance, deleted = instances.remove(args.name, delete_data=args.delete_data)
    print(f"Instance {instance.name!r} removed from the registry.")
    print(
        f"Deleted {instance.data_dir}" if deleted else f"Its data is still in {instance.data_dir}"
    )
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
    add.add_argument(
        "--color", default=None, help="Colour shown for it: hex (#2f81f7) or a name (violet)."
    )
    add.add_argument(
        "--role",
        choices=(instances.FULL, instances.SATELLITE),
        default=instances.FULL,
        help="full (default): the whole app; satellite: lends this machine's tools to a gateway.",
    )
    add.set_defaults(func=_cmd_add)

    st = sub.add_parser("set", help="Change an instance's settings in the registry.")
    st.add_argument("name")
    colour = st.add_mutually_exclusive_group(required=True)
    colour.add_argument(
        "--color", help="Hex (#2f81f7) or a name: " + ", ".join(instances.NAMED_COLORS)
    )
    colour.add_argument(
        "--clear-color",
        action="store_true",
        help="Back to the colour derived from its name (the plain logo for `default`).",
    )
    st.set_defaults(func=_cmd_set)

    ls = sub.add_parser("list", help="List the instances and whether they run.")
    ls.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")
    ls.set_defaults(func=_cmd_list)

    mv = sub.add_parser(
        "rename",
        help=(
            "Rename a stopped instance (its data directory moves with it). "
            "`default` keeps its name and is shown as the new one."
        ),
    )
    mv.add_argument("old")
    mv.add_argument("new", help="Lowercase letters, digits and dashes.")
    mv.set_defaults(func=_cmd_rename)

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
    except (instances.InstanceError, autostart.AutostartError, supervisor.SupervisorError) as exc:
        # The last two: a login item `rename` moves, refused by the service manager.
        print(f"error: {exc}", file=sys.stderr)
        return 1
