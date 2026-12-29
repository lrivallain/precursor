"""``precursor satellite``: lend this machine's tools to a gateway (ADR-0003).

Runs as a satellite instance (``precursor instance add <name> --role
satellite``): ``pair`` it with the link the gateway shows, list the folders it
shares in its ``policy.json``, then ``run`` it.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
from collections.abc import Sequence
from pathlib import Path

from precursor.backend import instances
from precursor.backend.config import get_settings
from precursor.backend.logging_config import configure_logging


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


def _cmd_run(_args: argparse.Namespace) -> int:
    from precursor.backend.services.satellite_node.link import SatelliteLink, SignedOut

    data_dir = _data_dir()
    settings = get_settings()
    configure_logging(settings.log_level, log_file=Path(data_dir) / "logs" / "satellite.log")
    try:
        instances.claim_data_dir(data_dir)
        asyncio.run(SatelliteLink(data_dir).run_forever())
    except instances.DataDirInUseError as exc:
        raise SystemExit(f"This satellite already runs: {exc}") from exc
    except SignedOut as exc:
        logging.getLogger(__name__).error("%s", exc)
        print(exc)
        return 2
    except KeyboardInterrupt:
        return 0
    return 0


def _cmd_status(args: argparse.Namespace) -> int:
    from precursor.backend.services.satellite_node import config, policy

    data_dir = _data_dir()
    status: dict[str, object] = {"running": instances.data_dir_in_use(data_dir)}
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
    run = sub.add_parser("run", help="Connect to the gateway and serve this machine's tools.")
    run.set_defaults(func=_cmd_run)
    status = sub.add_parser("status", help="Show the gateway, the shared folders and the state.")
    status.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")
    status.set_defaults(func=_cmd_status)
    return parser


def main(argv: Sequence[str]) -> int:
    args = build_parser().parse_args(list(argv))
    result: int = args.func(args)
    return result
