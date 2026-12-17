"""How a plugin's built frontend bundle is served and cached (#680).

A plugin's files keep their paths across its versions, so the browser must
revalidate them (``no-cache``), an unchanged file costs a 304, and the entry's
URL carries the file's version so a copy cached earlier is never run.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from precursor.backend.main import create_app
from precursor.backend.plugins import LoadedPlugin, section_extension
from precursor.backend.plugins import assets as assets_mod

PLUGIN_ID = "bundled"
ENTRY_PATH = f"/api/plugins/{PLUGIN_ID}/assets/index.js"
BUNDLE = "export default function register() {}\n"


@pytest.fixture()
def web_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """An enabled plugin whose package ships ``web/index.js``."""
    from precursor.backend.plugins import registry as registry_module

    web = tmp_path / "web"
    web.mkdir()
    (web / "index.js").write_bytes(BUNDLE.encode())
    monkeypatch.setattr(assets_mod, "plugin_web_dir", lambda pid: web if pid == PLUGIN_ID else None)

    reg = registry_module.get_registry()
    plugin = LoadedPlugin(id=PLUGIN_ID, package=PLUGIN_ID)
    plugin.frontend_extensions.append(section_extension(id=PLUGIN_ID, title="Bundled"))
    reg.plugins[PLUGIN_ID] = plugin
    try:
        yield web
    finally:
        del reg.plugins[PLUGIN_ID]


@pytest.fixture()
def client(web_dir: Path) -> Iterator[TestClient]:
    with TestClient(create_app()) as c:
        yield c


def _touch_later(path: Path) -> None:
    """Move a file's mtime forward, as a new build would."""
    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000_000))


def test_asset_is_revalidated_on_every_load(client: TestClient) -> None:
    r = client.get(ENTRY_PATH)
    assert r.status_code == 200
    assert r.text == BUNDLE
    assert r.headers["content-type"].startswith("text/javascript")
    assert r.headers["cache-control"] == "no-cache"
    assert r.headers["etag"]


def test_matching_etag_gets_a_304_without_a_body(client: TestClient) -> None:
    etag = client.get(ENTRY_PATH).headers["etag"]
    r = client.get(ENTRY_PATH, headers={"If-None-Match": etag})
    assert r.status_code == 304
    assert r.content == b""
    assert r.headers["etag"] == etag
    assert r.headers["cache-control"] == "no-cache"


@pytest.mark.parametrize(
    "header",
    [
        '"other", {etag}',  # a list: any member may match
        "W/{etag}",  # weak comparison, as If-None-Match calls for
        "*",  # any existing file, whatever the Starlette version
    ],
)
def test_if_none_match_forms_that_match(client: TestClient, header: str) -> None:
    etag = client.get(ENTRY_PATH).headers["etag"]
    r = client.get(ENTRY_PATH, headers={"If-None-Match": header.format(etag=etag)})
    assert r.status_code == 304


def test_another_etag_gets_the_full_file(client: TestClient) -> None:
    r = client.get(ENTRY_PATH, headers={"If-None-Match": '"stale", W/"older"'})
    assert r.status_code == 200
    assert r.text == BUNDLE


def test_a_stale_etag_wins_over_a_current_if_modified_since(client: TestClient) -> None:
    """Browsers send both; a rebuild within the same second must still get a 200."""
    last_modified = client.get(ENTRY_PATH).headers["last-modified"]
    r = client.get(
        ENTRY_PATH,
        headers={"If-None-Match": '"stale"', "If-Modified-Since": last_modified},
    )
    assert r.status_code == 200
    assert r.text == BUNDLE


def test_a_new_build_is_not_answered_with_304(client: TestClient, web_dir: Path) -> None:
    etag = client.get(ENTRY_PATH).headers["etag"]
    _touch_later(web_dir / "index.js")
    r = client.get(ENTRY_PATH, headers={"If-None-Match": etag})
    assert r.status_code == 200
    assert r.headers["etag"] != etag


def test_descriptor_entry_carries_the_bundle_version(client: TestClient, web_dir: Path) -> None:
    def entry() -> str:
        (descriptor,) = [
            d for d in client.get("/api/plugins").json() if d["plugin_id"] == PLUGIN_ID
        ]
        return str(descriptor["entry"])

    first = entry()
    assert first == f"{ENTRY_PATH}?v={(web_dir / 'index.js').stat().st_mtime_ns}"
    _touch_later(web_dir / "index.js")
    assert entry() != first


def test_versioned_entry_url_still_serves_the_file(client: TestClient) -> None:
    url = assets_mod.plugin_entry_url(PLUGIN_ID)
    assert url is not None and "?v=" in url
    r = client.get(url)
    assert r.status_code == 200
    assert r.text == BUNDLE


def test_no_entry_url_without_a_bundle(web_dir: Path) -> None:
    (web_dir / "index.js").unlink()
    assert assets_mod.plugin_entry_url(PLUGIN_ID) is None
    assert assets_mod.plugin_entry_url("unknown") is None
