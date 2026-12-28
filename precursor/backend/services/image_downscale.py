"""Shrink an image attachment to what every model provider takes.

GitHub Copilot refuses an image of ~3 MB and over with a 413, and a phone photo
is 3-8 MB at 4000+ px, while models look at ~1500 px anyway. The browser
downscales photos before upload (``frontend/src/lib/imageDownscale.ts``); this
is the guard for images that don't come through it: a plugin's or an API
client's upload, or one stored before the browser did.

The outcome is cached beside the blob, since history hydration replays every
past image on every turn: the smaller copy (``<sha256>.model-v1.jpg`` or
``.png``), or an empty ``<sha256>.model-v1.keep`` when the original is sent (it
fits, or can't be decoded). Warm it off the event loop with
:func:`warm_model_image`.
"""

from __future__ import annotations

import io
import logging
import threading
from collections import OrderedDict

from PIL import Image, ImageOps

from precursor.backend.services.blob_store import blob_path, read_blob, sidecar_path, write_sidecar

logger = logging.getLogger(__name__)

MAX_IMAGE_SIDE = 2048
# Under Copilot's 3 MB (3,145,728) even once base64-encoded; the browser aims
# at the same size.
MAX_IMAGE_BYTES = int(2.25 * 1024 * 1024)
# Images this small are sent as they are, without being decoded.
SMALL_IMAGE_BYTES = 512 * 1024
# Decoding more pixels than this (after a JPEG's reduced decode) would take
# hundreds of MB; such an image is sent as it is.
MAX_DECODE_PIXELS = 50_000_000
_JPEG_QUALITIES = (85, 75, 60)

# Bump when the output changes, to invalidate the cached copies.
_CACHE_SUFFIX = "model-v1"
_KEEP = "keep"
_EXTENSIONS = {"image/png": "png", "image/jpeg": "jpg"}
_MIME_BY_EXTENSION = {ext: mime for mime, ext in _EXTENSIONS.items()}

# What warm-up computed but did not store on disk (the write failed, or a
# one-off failure not to remember), handed to the next model_image of that
# blob so hydration, on the event loop, doesn't redo the work. Taken once: the
# next turn's warm-up tries again.
_UNSTORED: OrderedDict[str, tuple[str, bytes] | str] = OrderedDict()
_UNSTORED_MAX = 16
_unstored_lock = threading.Lock()


def model_image(sha256: str, mime: str) -> tuple[str, bytes]:
    """The ``(mime, bytes)`` to send a model for the stored image ``sha256``.

    The original when it is small enough or can't be decoded; else a copy at
    most :data:`MAX_IMAGE_SIDE` px on its long side and about
    :data:`MAX_IMAGE_BYTES`. Blocking (file I/O, and the first time a decode
    and resize). Raises ``FileNotFoundError`` for a missing blob.
    """
    if blob_path(sha256).stat().st_size > SMALL_IMAGE_BYTES:
        cached = _take_unstored(sha256) or _read_cache(sha256)
        if cached is None:
            cached, _stored = _compute(sha256)
        if isinstance(cached, tuple):
            return cached
    return mime, read_blob(sha256)


def warm_model_image(sha256: str) -> None:
    """Compute (and cache) what :func:`model_image` sends, ahead of the turn."""
    try:
        if blob_path(sha256).stat().st_size <= SMALL_IMAGE_BYTES or _read_cache(sha256):
            return
        result, stored = _compute(sha256)
    except FileNotFoundError:
        return
    if not stored:
        with _unstored_lock:
            _UNSTORED[sha256] = result
            while len(_UNSTORED) > _UNSTORED_MAX:
                _UNSTORED.popitem(last=False)


def _take_unstored(sha256: str) -> tuple[str, bytes] | str | None:
    with _unstored_lock:
        return _UNSTORED.pop(sha256, None)


def shrink_image(data: bytes) -> tuple[str, bytes] | None:
    """A smaller ``(mime, bytes)`` copy of the image ``data``, or ``None`` when
    it already fits or can't be shrunk (HEIC, SVG, corrupt, too many pixels)."""
    try:
        with Image.open(io.BytesIO(data)) as img:
            width, height = img.size
            if max(width, height) <= MAX_IMAGE_SIDE and len(data) <= MAX_IMAGE_BYTES:
                return None
            keep_png = img.format in ("PNG", "GIF")
            # A JPEG decodes straight at a fraction of its size: much faster.
            img.draft(None, _fit(width, height))
            if img.size[0] * img.size[1] > MAX_DECODE_PIXELS:
                logger.warning(
                    "Image of %dx%d px is too large to downscale; sending it as is", *img.size
                )
                return None
            # The first frame of an animation, the right way up.
            frame = _eight_bit(ImageOps.exif_transpose(img))
            if "transparency" in frame.info:
                # A palette or a PNG colour key (tRNS): real alpha, so the
                # resize blends edges and a JPEG can put them on white.
                frame = frame.convert("RGBA")
            frame.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE), Image.Resampling.LANCZOS)
            return _encode(frame, keep_png=keep_png)
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        # Bad image data: the same every time, so the caller may remember it.
        logger.warning("Could not downscale an image attachment; sending it as is", exc_info=True)
        return None


def _compute(sha256: str) -> tuple[tuple[str, bytes] | str, bool]:
    """What to send for ``sha256``, and whether that is now cached on disk."""
    data = read_blob(sha256)
    try:
        shrunk = shrink_image(data)
    except Exception:
        # A turn must never fail on an image, but a one-off failure (out of
        # memory with several turns decoding) is not remembered: next turn retries.
        logger.warning("Could not downscale image %s; sending it as is", sha256, exc_info=True)
        return _KEEP, False
    suffix = f"{_CACHE_SUFFIX}.{_EXTENSIONS[shrunk[0]] if shrunk else _KEEP}"
    try:
        write_sidecar(sha256, suffix, shrunk[1] if shrunk else b"")
    except OSError:
        logger.warning("Could not cache the model's copy of image %s", sha256, exc_info=True)
        return shrunk or _KEEP, False
    return shrunk or _KEEP, True


def _read_cache(sha256: str) -> tuple[str, bytes] | str | None:
    """The cached copy, :data:`_KEEP` for "send the original", or ``None``."""
    if sidecar_path(sha256, f"{_CACHE_SUFFIX}.{_KEEP}").exists():
        return _KEEP
    for ext, mime in _MIME_BY_EXTENSION.items():
        try:
            return mime, sidecar_path(sha256, f"{_CACHE_SUFFIX}.{ext}").read_bytes()
        except FileNotFoundError:
            continue
        except OSError:
            logger.warning("Unreadable cached copy of image %s", sha256, exc_info=True)
    return None


def _fit(width: int, height: int) -> tuple[int, int]:
    scale = min(1.0, MAX_IMAGE_SIDE / max(width, height))
    return max(1, round(width * scale)), max(1, round(height * scale))


def _eight_bit(img: Image.Image) -> Image.Image:
    """A 16- or 32-bit grayscale image scaled to 8 bits (a plain convert clips it)."""
    if img.mode.startswith("I"):
        return img.convert("I").point(lambda v: v * (1 / 256)).convert("L")
    return img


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
    if img.mode in ("RGBA", "LA") or "transparency" in img.info:
        rgba = img.convert("RGBA")
        background = Image.new("RGB", rgba.size, "white")
        background.paste(rgba, mask=rgba.getchannel("A"))
        return background
    return img if img.mode == "RGB" else img.convert("RGB")


def _save(img: Image.Image, fmt: str, **options: int) -> bytes:
    out = io.BytesIO()
    img.save(out, fmt, optimize=True, **options)
    return out.getvalue()
