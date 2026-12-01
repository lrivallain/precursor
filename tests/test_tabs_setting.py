"""The mounted-tabs cap defaults to 6, persists, and is clamped on read."""

from __future__ import annotations

from fastapi.testclient import TestClient

from precursor.backend.main import create_app


def test_tabs_max_mounted_defaults_persists_and_clamps() -> None:
    app = create_app()
    with TestClient(app) as client:
        assert client.get("/api/settings").json()["tabs_max_mounted"] == 6

        assert (
            client.put("/api/settings", json={"tabs_max_mounted": 3}).json()["tabs_max_mounted"]
            == 3
        )
        assert client.get("/api/settings").json()["tabs_max_mounted"] == 3

        assert (
            client.put("/api/settings", json={"tabs_max_mounted": 500}).json()["tabs_max_mounted"]
            == 30
        )
        assert (
            client.put("/api/settings", json={"tabs_max_mounted": 0}).json()["tabs_max_mounted"]
            == 1
        )

        client.put("/api/settings", json={"tabs_max_mounted": 6})
