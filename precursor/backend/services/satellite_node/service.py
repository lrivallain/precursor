"""Where the service paths meet a satellite (ADR-0003, v2).

``service start --foreground``, which login items run, ends up in
``supervisor.run_foreground``; for a satellite instance it runs the satellite's
runtime there instead of the app. A detached ``service start`` needs nothing
here: its child is ``python -m precursor.backend``, which ``__main__`` sends to
``satellite run`` for a satellite instance.
"""

from __future__ import annotations

from precursor.backend import instances
from precursor.backend.config import get_settings
from precursor.backend.logging_config import configure_logging, log_path


def selected_satellite() -> instances.Instance | None:
    """The instance this process runs as, if it is a satellite."""
    instance = instances.find(get_settings().instance or instances.DEFAULT)
    return instance if instance is not None and instance.role == instances.SATELLITE else None


def run_if_satellite(*, port: int | None, log_level: str | None) -> bool:
    """Run the satellite in this process if it is one; whether it was."""
    instance = selected_satellite()
    if instance is None:
        return False
    from precursor.backend.services.satellite_node.runtime import NOT_PAIRED, run

    cfg = get_settings()
    configure_logging(log_level or cfg.log_level, log_file=log_path())
    code = run(instance.data_dir, port=port if port is not None else _free_port(cfg.port))
    # Not paired: a login item restarting it every 30 s would change nothing.
    if code and code != NOT_PAIRED:
        raise SystemExit(code)
    return True


def _free_port(preferred: int) -> int:
    """As the app does for a login item: its own port, or a free one if taken
    (a refusal would be a restart loop; ``runtime.json`` says where it went)."""
    from precursor.backend.__main__ import _resolve_port
    from precursor.backend.supervisor_ports import other_instances_ports

    avoid = frozenset(other_instances_ports())
    return int(_resolve_port("127.0.0.1", preferred, strict=False, avoid=avoid))
