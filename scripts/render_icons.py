"""Render Precursor's PNG and ICO icons from their two SVG sources.

    python3 scripts/render_icons.py            # or: make icons

Two series, both under ``frontend/public/``:

- transparent, for favicons: ``logo.svg`` -> ``icons/favicon-{32,192,512}.png``
  and ``favicon.ico`` (16, 32 and 48 px);
- on the blue background, where a backdrop is expected (installed app, home
  screens): ``icons/icon.svg`` -> ``icons/icon-{192,512}.png``,
  ``icons/icon-512-maskable.png`` and ``icons/apple-touch-icon.png``.

Each size is drawn from the SVG by a headless Chrome or Edge (stdlib only, no
Playwright), so small sizes stay sharp. Set ``PRECURSOR_ICON_BROWSER`` to the
browser's executable when it is not found on its own.
"""

from __future__ import annotations

import os
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PUBLIC = ROOT / "frontend" / "public"
LOGO = PUBLIC / "logo.svg"
BLUE = PUBLIC / "icons" / "icon.svg"

PNG_TARGETS: list[tuple[Path, str, int]] = [
    (LOGO, "icons/favicon-32.png", 32),
    (LOGO, "icons/favicon-192.png", 192),
    (LOGO, "icons/favicon-512.png", 512),
    (BLUE, "icons/icon-192.png", 192),
    (BLUE, "icons/icon-512.png", 512),
    (BLUE, "icons/icon-512-maskable.png", 512),
    (BLUE, "icons/apple-touch-icon.png", 180),
]
ICO_TARGET = "favicon.ico"
ICO_SIZES = (16, 32, 48)

BROWSER_CANDIDATES = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "google-chrome",
    "chromium",
    "chromium-browser",
    "microsoft-edge",
)


def find_browser() -> str:
    explicit = os.environ.get("PRECURSOR_ICON_BROWSER")
    if explicit:
        return explicit
    for candidate in BROWSER_CANDIDATES:
        found = candidate if Path(candidate).is_file() else shutil.which(candidate)
        if found:
            return found
    sys.exit("No Chrome, Edge or Chromium found; set PRECURSOR_ICON_BROWSER.")


def render(browser: str, svg: Path, size: int) -> bytes:
    """Screenshot ``svg`` drawn at size x size."""
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "icon.png"
        # A fixed-size image pinned top-left: headless lays some window sizes
        # out wider than requested and would centre a bare SVG off-screen.
        page = Path(tmp) / "icon.html"
        page.write_text(
            "<!doctype html><style>html,body{margin:0;background:transparent}"
            "img{position:fixed;left:0;top:0}</style>"
            f'<img src="{svg.as_uri()}" width="{size}" height="{size}">'
        )
        subprocess.run(
            [
                browser,
                "--headless=new",
                "--disable-gpu",
                "--hide-scrollbars",
                "--force-device-scale-factor=1",
                "--default-background-color=00000000",
                f"--user-data-dir={tmp}/profile",
                f"--window-size={size},{size}",
                f"--screenshot={out}",
                page.as_uri(),
            ],
            check=True,
            capture_output=True,
        )
        data = out.read_bytes()
    if png_size(data) != (size, size):
        sys.exit(f"{svg.name} rendered at {png_size(data)}, expected {size}x{size}.")
    return data


def png_size(data: bytes) -> tuple[int, int]:
    if data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR":
        raise ValueError("not a PNG")
    width, height = struct.unpack(">II", data[16:24])
    return width, height


def pack_ico(pngs: list[bytes]) -> bytes:
    """An ICO holding each PNG as is (PNG entries are valid since Windows Vista)."""
    header = struct.pack("<HHH", 0, 1, len(pngs))
    offset = len(header) + 16 * len(pngs)
    entries, blobs = b"", b""
    for data in pngs:
        width, height = png_size(data)
        # 0 stands for 256 in the one-byte width and height fields.
        entries += struct.pack(
            "<BBBBHHII", width % 256, height % 256, 0, 0, 1, 32, len(data), offset
        )
        blobs += data
        offset += len(data)
    return header + entries + blobs


def main() -> None:
    browser = find_browser()
    for svg, target, size in PNG_TARGETS:
        (PUBLIC / target).write_bytes(render(browser, svg, size))
        print("  ✓", f"frontend/public/{target}")
    ico = pack_ico([render(browser, LOGO, size) for size in ICO_SIZES])
    (PUBLIC / ICO_TARGET).write_bytes(ico)
    print("  ✓", f"frontend/public/{ICO_TARGET}")


if __name__ == "__main__":
    main()
