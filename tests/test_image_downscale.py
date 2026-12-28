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

    mime, data = downscale.model_image(write_blob(photo), "image/jpeg")

    assert mime == "image/jpeg"
    assert len(data) <= downscale.MAX_IMAGE_BYTES
    assert _decode(data).size == (2048, 1536)


def test_small_or_fitting_images_are_sent_as_they_are() -> None:
    small = _encode(_noise(200, 200), "PNG")
    assert downscale.model_image(write_blob(small), "image/png") == ("image/png", small)

    fits = _encode(_noise(800, 600), "JPEG", quality=95)
    assert len(fits) > downscale.SMALL_IMAGE_BYTES
    sha = write_blob(fits)
    assert downscale.model_image(sha, "image/jpeg") == ("image/jpeg", fits)
    # The verdict is remembered, so later turns don't decode it again.
    assert sidecar_path(sha, "model-v1.keep").exists()


def test_the_exif_orientation_is_applied() -> None:
    exif = Image.Exif()
    exif[0x0112] = 6  # rotated 90°: the stored landscape frame is a portrait photo
    photo = _encode(_noise(4000, 3000), "JPEG", quality=90, exif=exif.tobytes())

    _mime, data = downscale.model_image(write_blob(photo), "image/jpeg")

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


@pytest.mark.parametrize(("mode", "key"), [("RGB", (0, 0, 0)), ("L", 0)])
def test_a_png_colour_key_is_put_on_white_in_a_jpeg(mode: str, key: object) -> None:
    photo = _noise(3000, 3000, mode)
    photo.paste(key, (0, 0, 600, 600))
    data = _encode(photo, "PNG", transparency=key)

    shrunk = downscale.shrink_image(data)

    assert shrunk is not None
    assert shrunk[0] == "image/jpeg"
    corner = _decode(shrunk[1]).convert("L").getpixel((50, 50))
    assert isinstance(corner, int) and corner > 240


def test_a_result_warm_up_could_not_store_is_handed_to_hydration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    photo = _encode(_noise(3000, 2250), "JPEG", quality=95)
    sha = write_blob(photo)

    def disk_full(*_args: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(downscale, "write_sidecar", disk_full)
    downscale.warm_model_image(sha)

    def recompute(_sha: str) -> None:
        raise AssertionError("resized again on the event loop")

    monkeypatch.setattr(downscale, "_compute", recompute)
    mime, data = downscale.model_image(sha, "image/jpeg")
    assert (mime, _decode(data).size) == ("image/jpeg", (2048, 1536))


def test_a_png_photo_that_stays_too_big_becomes_a_jpeg_on_white() -> None:
    photo = _noise(2048, 2048, "RGBA")
    photo.putpixel((0, 0), (0, 0, 0, 0))
    data = _encode(photo, "PNG")
    assert len(data) > downscale.MAX_IMAGE_BYTES

    mime, out = downscale.model_image(write_blob(data), "image/png")

    assert mime == "image/jpeg"
    assert len(out) <= downscale.MAX_IMAGE_BYTES
    assert _decode(out).mode == "RGB"


def test_what_pillow_cannot_read_is_sent_as_is_and_not_retried(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    junk = os.urandom(downscale.SMALL_IMAGE_BYTES + 1)
    sha = write_blob(junk)
    assert downscale.model_image(sha, "image/heic") == ("image/heic", junk)

    def fail(_data: bytes) -> None:
        raise AssertionError("decoded again")

    monkeypatch.setattr(downscale, "shrink_image", fail)
    assert downscale.model_image(sha, "image/heic") == ("image/heic", junk)


def test_a_one_off_failure_is_retried_next_turn(monkeypatch: pytest.MonkeyPatch) -> None:
    photo = _encode(_noise(3000, 2250), "JPEG", quality=95)
    sha = write_blob(photo)
    real_shrink = downscale.shrink_image

    def out_of_memory(_data: bytes) -> None:
        raise MemoryError

    monkeypatch.setattr(downscale, "shrink_image", out_of_memory)
    assert downscale.model_image(sha, "image/jpeg") == ("image/jpeg", photo)
    assert not sidecar_path(sha, "model-v1.keep").exists()

    monkeypatch.setattr(downscale, "shrink_image", real_shrink)
    mime, data = downscale.model_image(sha, "image/jpeg")
    assert (mime, _decode(data).size) == ("image/jpeg", (2048, 1536))


def test_an_image_with_too_many_pixels_is_not_decoded(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(downscale, "MAX_DECODE_PIXELS", 3000 * 3000 - 1)
    big = _encode(_noise(3000, 3000), "PNG")

    assert downscale.shrink_image(big) is None


def test_a_16_bit_grayscale_png_keeps_its_tones() -> None:
    gradient = Image.linear_gradient("L").resize((3000, 3000)).convert("I")
    sixteen = gradient.point(lambda v: v * 256).convert("I;16")
    shrunk = downscale.shrink_image(_encode(sixteen, "PNG"))

    assert shrunk is not None
    img = _decode(shrunk[1])
    assert img.size == (2048, 2048)
    low, high = img.convert("L").getextrema()
    assert low < 20 and high > 230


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
    downscale.warm_model_image(small.sha256)
    downscale.warm_model_image("0" * 64)

    assert not list(sidecar_path(small.sha256, "x").parent.glob("*.model-v1.*"))
