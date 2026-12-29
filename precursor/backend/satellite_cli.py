"""``precursor satellite``: lend this machine's tools to a gateway (ADR-0003).

Runs as a satellite instance (``precursor instance add <name> --role
satellite``): ``pair`` it with the link the gateway shows, list the folders it
shares in its ``policy.json``, then ``run`` it.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from collections.abc import Sequence

from precursor.backend import instances
from precursor.backend.config import get_settings
from precursor.backend.logging_config import configure_logging, log_path


def _data_dir() -> str:
    """The selected instance's data dir, once it is known to be a satellite."""
    name = get_settings().instance or instances.DEFAULT
    instance = instances.find(name)
    if instance is None or instance.role != instances.SATELLITE:
        raise SystemExit(
            f"Instance {name!r} is not a satellite. Add one with "
            "`precursor instance add <name> --role satellite`, then pass `--instance <name>`."
        )
    return instance.data_dir


def _cmd_pair(args: argparse.Namespace) -> int:
    from precursor.backend.services.satellite_node import config, link, policy
    from precursor.backend.services.satellites import pairing_link

    data_dir = _data_dir()
    try:
        # A running satellite would save its old session over the new one.
        instances.claim_data_dir(data_dir)
    except instances.DataDirInUseError as exc:
        raise SystemExit(f"Stop this satellite first, then pair it again ({exc}).") from exc
    try:
        parsed = pairing_link.parse(args.link)
        token = asyncio.run(link.pair(parsed))
    except (pairing_link.PairingLinkError, link.PairingFailed) as exc:
        raise SystemExit(str(exc)) from exc
    saved = config.save(
        data_dir,
        config.SatelliteConfig(
            url=parsed.url,
            name=parsed.name,
            session_token=token,
            connect_token=parsed.token,
            tunnel_id=parsed.tunnel,
        ),
    )
    template = policy.write_template(data_dir)
    print(f"Paired with {parsed.url} as {parsed.name!r} ({saved}).")
    print(f"  shared folders: {template or policy.path_in(data_dir)}")
    print(
        '    add roots there, e.g. {"path": "/Users/me/projects", "write": false, "commands": false}'
    )
    print("  then run:       precursor --instance <this instance> satellite run")
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    from precursor.backend.services.satellite_node.runtime import run

    data_dir = _data_dir()
    settings = get_settings()
    configure_logging(args.log_level or settings.log_level, log_file=log_path())
    try:
        from precursor.backend.services.satellite_node.service import bind_host

        return run(
            data_dir, port=args.port or settings.port, host=bind_host(args.host or settings.host)
        )
    except KeyboardInterrupt:
        return 0


def _cmd_status(args: argparse.Namespace) -> int:
    from precursor.backend.services.satellite_node import config, policy

    data_dir = _data_dir()
    from precursor.backend.services.satellite_node.runtime import read_link_state

    status: dict[str, object] = {"running": instances.data_dir_in_use(data_dir)}
    link = read_link_state(data_dir)
    status["connected"] = link.connected if link and status["running"] else False
    from precursor.backend import supervisor

    recorded = supervisor.status().state
    status["local_ui"] = recorded.url if recorded is not None else None
    try:
        cfg = config.load(data_dir)
        status["gateway"] = cfg.url if cfg else None
        status["name"] = cfg.name if cfg else None
    except config.ConfigError as exc:
        status["error"] = str(exc)
    try:
        status["shared"] = policy.load(data_dir).summary()["roots"]
    except policy.PolicyError as exc:
        status["policy_error"] = str(exc)
    status["policy_file"] = str(policy.path_in(data_dir))
    if args.json:
        print(json.dumps(status, indent=2))
        return 0
    for key, value in status.items():
        print(f"{key:>12}: {value}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="precursor satellite", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    pair = sub.add_parser("pair", help="Pair with a gateway, from the link it shows.")
    pair.add_argument("link", help="The precursor-satellite:1:... link.")
    pair.set_defaults(func=_cmd_pair)
    run = sub.add_parser(
        "run", help="Connect to the gateway, serve this machine's tools and the gateway's UI."
    )
    run.add_argument("--port", type=int, default=None, help="Local UI port (default: its own).")
    run.add_argument("--log-level", default=None)
    # Passed by `service start` as for the app: the UI binds loopback only.
    run.add_argument("--host", default=None, help=argparse.SUPPRESS)
    run.add_argument("--strict-port", action="store_true", help=argparse.SUPPRESS)
    run.set_defaults(func=_cmd_run)
    status = sub.add_parser("status", help="Show the gateway, the shared folders and the state.")
    status.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")
    status.set_defaults(func=_cmd_status)
    return parser


def main(argv: Sequence[str]) -> int:
    argv = list(argv)
    # A satellite instance run without a subcommand (or with the app's own
    # flags, as `service start` and the login items pass them) runs.
    if not argv or argv[0].startswith("-"):
        argv = ["run", *argv]
    args = build_parser().parse_args(argv)
    result: int = args.func(args)
    return result
