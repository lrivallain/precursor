"""Image attachments are shrunk to what every model provider takes (#696 follow-up)."""

from __future__ import annotations

import base64
import io
import os
from pathlib import Path

import pytest
from PIL import Image

from precursor.backend import config
from precursor.backend.models import Attachment
from precursor.backend.services import image_downscale as downscale
from precursor.backend.services.attachment_extraction import (
    attachments_to_image_urls,
    warm_attachment_text_cache,
)
from precursor.backend.services.blob_store import sidecar_path, write_blob


@pytest.fixture(autouse=True)
def _blobs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("PRECURSOR_DATA_DIR", str(tmp_path))
    config.get_settings.cache_clear()
    yield
    config.get_settings.cache_clear()


def _noise(width: int, height: int, mode: str = "RGB") -> Image.Image:
    # Random pixels don't compress: a small image makes a large file, like a photo.
    return Image.frombytes(mode, (width, height), os.urandom(width * height * len(mode)))


def _encode(img: Image.Image, fmt: str, **options: object) -> bytes:
    out = io.BytesIO()
    img.save(out, fmt, **options)
    return out.getvalue()


def _decode(data: bytes) -> Image.Image:
    img = Image.open(io.BytesIO(data))
    img.load()
    return img


def _attachment(data: bytes, mime: str) -> Attachment:
    return Attachment(
        id=1, mime=mime, size=len(data), original_filename="x", sha256=write_blob(data)
    )


def test_a_phone_photo_is_downscaled_under_the_limit() -> None:
    photo = _encode(_noise(3000, 2250), "JPEG", quality=95)
    assert len(photo) > downscale.MAX_IMAGE_BYTES

    mime, data = downscale.model_image("abc", "image/jpeg", photo)

    assert mime == "image/jpeg"
    assert len(data) <= downscale.MAX_IMAGE_BYTES
    assert _decode(data).size == (2048, 1536)


def test_small_or_fitting_images_are_sent_as_they_are() -> None:
    small = _encode(_noise(200, 200), "PNG")
    assert downscale.model_image("s", "image/png", small) == ("image/png", small)

    fits = _encode(_noise(800, 600), "JPEG", quality=95)
    assert len(fits) > downscale.SMALL_IMAGE_BYTES
    assert downscale.shrink_image(fits) is None


def test_the_exif_orientation_is_applied() -> None:
    exif = Image.Exif()
    exif[0x0112] = 6  # rotated 90°: the stored landscape frame is a portrait photo
    photo = _encode(_noise(4000, 3000), "JPEG", quality=90, exif=exif.tobytes())

    _mime, data = downscale.model_image("rot", "image/jpeg", photo)

    assert _decode(data).size == (1536, 2048)


def test_a_screenshot_stays_a_png_with_its_transparency() -> None:
    shot = Image.new("RGBA", (4000, 2000), (0, 0, 0, 0))
    shot.paste((30, 120, 200, 255), (100, 100, 3900, 1900))
    data = _encode(shot, "PNG")

    shrunk = downscale.shrink_image(data)

    assert shrunk is not None
    mime, out = shrunk
    assert mime == "image/png"
    img = _decode(out)
    assert img.size == (2048, 1024)
    assert img.getpixel((0, 0))[3] == 0


def test_a_png_photo_that_stays_too_big_becomes_a_jpeg_on_white() -> None:
    photo = _noise(2048, 2048, "RGBA")
    photo.putpixel((0, 0), (0, 0, 0, 0))
    data = _encode(photo, "PNG")
    assert len(data) > downscale.MAX_IMAGE_BYTES

    mime, out = downscale.model_image("big", "image/png", data)

    assert mime == "image/jpeg"
    assert len(out) <= downscale.MAX_IMAGE_BYTES
    assert _decode(out).mode == "RGB"


def test_what_pillow_cannot_read_is_sent_as_is() -> None:
    junk = os.urandom(downscale.SMALL_IMAGE_BYTES + 1)
    assert downscale.model_image("junk", "image/heic", junk) == ("image/heic", junk)


def test_the_data_url_carries_the_shrunk_copy_and_it_is_cached() -> None:
    photo = _encode(_noise(3000, 2250), "PNG")
    att = _attachment(photo, "image/png")

    warm_attachment_text_cache([(att.sha256, att.mime)])
    cached = [
        p for ext in ("png", "jpg") if (p := sidecar_path(att.sha256, f"model-v1.{ext}")).exists()
    ]
    assert len(cached) == 1

    [url] = attachments_to_image_urls([att])
    header, b64 = url.split(",", 1)
    assert header == "data:image/jpeg;base64"
    assert base64.b64decode(b64) == cached[0].read_bytes()
    assert _decode(base64.b64decode(b64)).size == (2048, 1536)


def test_warming_skips_small_and_missing_blobs() -> None:
    small = _attachment(_encode(_noise(100, 100), "PNG"), "image/png")
    downscale.warm_model_image(small.sha256, small.mime)
    downscale.warm_model_image("0" * 64, "image/png")

    assert not list(sidecar_path(small.sha256, "x").parent.glob("*.model-v1.*"))
