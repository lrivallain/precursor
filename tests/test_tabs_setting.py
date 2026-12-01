"""The mounted-tabs cap defaults to 6, persists, and rejects out-of-range values."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from precursor.backend.main import create_app
from precursor.backend.services.tab_settings import _tab_count


def test_tabs_max_mounted_defaults_and_persists() -> None:
    app = create_app()
    with TestClient(app) as client:
        assert client.get("/api/settings").json()["tabs_max_mounted"] == 6

        updated = client.put("/api/settings", json={"tabs_max_mounted": 3})
        assert updated.json()["tabs_max_mounted"] == 3
        assert client.get("/api/settings").json()["tabs_max_mounted"] == 3

        client.put("/api/settings", json={"tabs_max_mounted": 6})


@pytest.mark.parametrize("value", [0, 31, -2])
def test_tabs_max_mounted_out_of_range_is_rejected(value: int) -> None:
    app = create_app()
    with TestClient(app) as client:
        response = client.put("/api/settings", json={"tabs_max_mounted": value})
        assert response.status_code == 422
        assert client.get("/api/settings").json()["tabs_max_mounted"] == 6


def test_a_stored_value_out_of_range_is_clamped_on_read() -> None:
    assert _tab_count(500) == 30
    assert _tab_count(0) == 1
    assert _tab_count(True) is None
    assert _tab_count("4") is None
