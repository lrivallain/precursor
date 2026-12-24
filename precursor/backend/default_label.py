"""The name shown for ``default``.

``default`` keeps its name wherever one is typed or stored (``--instance
default``, its login item, the quick prompt's choice): the registry keeps a
label to show instead (Precursor Manager, the quick prompt, the app's title).
The app reads it live, so it needs neither a restart nor the instance stopped.
"""

from __future__ import annotations

from dataclasses import replace

from precursor.backend import instances
from precursor.backend.instances import DEFAULT, Instance, InstanceError


def set_label(label: str) -> Instance:
    """Show ``default`` as ``label`` (``default`` or "": as ``default`` again)."""
    label = label.strip()
    if label == DEFAULT:
        label = ""
    elif label:
        instances.validate_name(label)
    with instances.registry_lock():
        if label and any(i.name == label for i in instances.named()):
            raise InstanceError(f"Instance {label!r} already exists.")
        updated = replace(instances.default_instance(), label=label)
        instances.save_default(updated)
    return updated
