"""The ICO packer of scripts/render_icons.py (rendering itself needs a browser)."""

from __future__ import annotations

import importlib.util
import struct
import sys
import zlib
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "render_icons.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("render_icons", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


render_icons = _load()


def _png(width: int, height: int) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    raw = b"".join(b"\0" + b"\0" * 4 * width for _ in range(height))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


def test_png_size_reads_ihdr() -> None:
    assert render_icons.png_size(_png(48, 32)) == (48, 32)


def test_png_size_rejects_other_data() -> None:
    with pytest.raises(ValueError):
        render_icons.png_size(b"GIF89a" + b"\0" * 30)


def test_pack_ico_indexes_each_png() -> None:
    pngs = [_png(16, 16), _png(32, 32), _png(256, 256)]
    ico = render_icons.pack_ico(pngs)

    assert struct.unpack("<HHH", ico[:6]) == (0, 1, 3)
    offset = 6 + 16 * 3
    for index, png in enumerate(pngs):
        entry = ico[6 + 16 * index : 22 + 16 * index]
        width, height, _, _, planes, bpp, length, start = struct.unpack("<BBBBHHII", entry)
        size = render_icons.png_size(png)[0]
        assert (width, height) == (size % 256, size % 256)
        assert (planes, bpp, length, start) == (1, 32, len(png), offset)
        assert ico[start : start + length] == png
        offset += length
