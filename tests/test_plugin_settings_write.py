"""A plugin's backend changing its own settings (``plugin_api.write_plugin_settings``)."""

from __future__ import annotations

from precursor import plugin_api
from precursor.backend.db import SessionLocal, init_db
from precursor.backend.models import AppSetting
from precursor.backend.plugins.settings import settings_key

PLUGIN = "write-settings-test"


async def test_a_plugin_backend_writes_its_own_settings() -> None:
    """What a voice command changes is what the settings page then shows."""
    await init_db()
    try:
        async with SessionLocal() as session:
            await plugin_api.write_plugin_settings(session, PLUGIN, {"reads": ["agenda"]})
        async with SessionLocal() as session:
            values = await plugin_api.read_plugin_settings(session, PLUGIN)
            assert values == {"reads": ["agenda"]}
            # It replaces the document: start from what was read.
            await plugin_api.write_plugin_settings(session, PLUGIN, {**values, "x": 1})
        assert await plugin_api.get_plugin_settings(PLUGIN) == {"reads": ["agenda"], "x": 1}
    finally:
        async with SessionLocal() as session:
            row = await session.get(AppSetting, settings_key(PLUGIN))
            if row is not None:
                await session.delete(row)
                await session.commit()
