"""Shrink an image attachment to what every model provider takes.

GitHub Copilot refuses an image of ~3 MB and over with a 413, and a phone photo
is 3-8 MB at 4000+ px, while models look at ~1500 px anyway. The browser
downscales photos before upload (``frontend/src/lib/imageDownscale.ts``); this
is the guard for images that don't come through it: a plugin's or an API
client's upload, or one stored before the browser did.

The shrunk copy is cached beside its blob (``<sha256>.model-v1.<ext>``), since
history hydration replays every past image on every turn. Warm it off the event
loop with :func:`warm_model_image`.
"""

from __future__ import annotations

import io
import logging

from PIL import Image, ImageOps

from precursor.backend.services.blob_store import blob_path, read_blob, sidecar_path, write_sidecar

logger = logging.getLogger(__name__)

MAX_IMAGE_SIDE = 2048
# Under Copilot's 3 MB with room to spare; the browser aims at the same size.
MAX_IMAGE_BYTES = int(2.5 * 1024 * 1024)
# Images this small are sent as they are, without being decoded.
SMALL_IMAGE_BYTES = 512 * 1024
_JPEG_QUALITIES = (85, 75, 60)

# Bump when the output changes, to invalidate the cached copies.
_CACHE_SUFFIX = "model-v1"
_EXTENSIONS = {"image/png": "png", "image/jpeg": "jpg"}
_MIME_BY_EXTENSION = {ext: mime for mime, ext in _EXTENSIONS.items()}


def model_image(sha256: str, mime: str, data: bytes) -> tuple[str, bytes]:
    """The ``(mime, bytes)`` to send a model for the image blob ``sha256``.

    ``data`` itself when it is small enough or can't be decoded; else a copy at
    most :data:`MAX_IMAGE_SIDE` px on its long side and about
    :data:`MAX_IMAGE_BYTES`, cached on disk. Blocking (decode and resize).
    """
    if len(data) <= SMALL_IMAGE_BYTES:
        return mime, data
    cached = _read_cache(sha256)
    if cached is not None:
        return cached
    shrunk = shrink_image(data)
    if shrunk is None:
        return mime, data
    try:
        write_sidecar(sha256, f"{_CACHE_SUFFIX}.{_EXTENSIONS[shrunk[0]]}", shrunk[1])
    except OSError:
        logger.warning("Could not cache the downscaled image %s", sha256, exc_info=True)
    return shrunk


def warm_model_image(sha256: str, mime: str) -> None:
    """Compute (and cache) :func:`model_image` of a stored blob ahead of the turn."""
    try:
        if blob_path(sha256).stat().st_size <= SMALL_IMAGE_BYTES or _read_cache(sha256):
            return
        model_image(sha256, mime, read_blob(sha256))
    except FileNotFoundError:
        return


def shrink_image(data: bytes) -> tuple[str, bytes] | None:
    """A smaller ``(mime, bytes)`` copy of the image ``data``, or ``None`` when
    it already fits (or isn't an image Pillow can read: HEIC, SVG, corrupt)."""
    try:
        with Image.open(io.BytesIO(data)) as img:
            width, height = img.size
            if max(width, height) <= MAX_IMAGE_SIDE and len(data) <= MAX_IMAGE_BYTES:
                return None
            keep_png = img.format in ("PNG", "GIF")
            # A JPEG decodes straight at a fraction of its size: much faster.
            img.draft(None, _fit(width, height))
            # The first frame of an animation, the right way up.
            frame = ImageOps.exif_transpose(img)
            frame.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE), Image.Resampling.LANCZOS)
            return _encode(frame, keep_png=keep_png)
    except (OSError, ValueError, Image.DecompressionBombError):
        logger.warning("Could not downscale an image attachment; sending it as is", exc_info=True)
        return None


def _fit(width: int, height: int) -> tuple[int, int]:
    scale = min(1.0, MAX_IMAGE_SIDE / max(width, height))
    return max(1, round(width * scale)), max(1, round(height * scale))


def _encode(img: Image.Image, *, keep_png: bool) -> tuple[str, bytes]:
    # A screenshot (maybe with transparency) stays a PNG when that is small
    # enough; a photo, or a PNG that is still too big, becomes a JPEG.
    if keep_png:
        png = _save(
            img if img.mode in ("RGB", "RGBA", "L", "LA", "P") else img.convert("RGBA"), "PNG"
        )
        if len(png) <= MAX_IMAGE_BYTES:
            return "image/png", png
    rgb = _flatten(img)
    jpeg = b""
    for quality in _JPEG_QUALITIES:
        jpeg = _save(rgb, "JPEG", quality=quality)
        if len(jpeg) <= MAX_IMAGE_BYTES:
            break
    return "image/jpeg", jpeg


def _flatten(img: Image.Image) -> Image.Image:
    """``img`` in RGB, its transparent pixels on white (JPEG has no alpha)."""
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        background = Image.new("RGB", rgba.size, "white")
        background.paste(rgba, mask=rgba.getchannel("A"))
        return background
    return img if img.mode == "RGB" else img.convert("RGB")


def _save(img: Image.Image, fmt: str, **options: int) -> bytes:
    out = io.BytesIO()
    img.save(out, fmt, optimize=True, **options)
    return out.getvalue()


def _read_cache(sha256: str) -> tuple[str, bytes] | None:
    for ext, mime in _MIME_BY_EXTENSION.items():
        try:
            return mime, sidecar_path(sha256, f"{_CACHE_SUFFIX}.{ext}").read_bytes()
        except FileNotFoundError:
            continue
        except OSError:
            logger.warning("Unreadable downscaled image for %s", sha256, exc_info=True)
    return None
