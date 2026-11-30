"""Image normalization: EXIF orientation, RGB JPEG, downscale, strip metadata."""

from __future__ import annotations

import base64
import io
from dataclasses import dataclass

from PIL import Image, ImageOps, UnidentifiedImageError

try:  # HEIC/HEIF support
    from pillow_heif import register_heif_opener

    register_heif_opener()
except ImportError:  # pragma: no cover
    pass

# Guard against decompression bombs (~100 MP covers any phone/DSLR image).
Image.MAX_IMAGE_PIXELS = 120_000_000


class ImageError(ValueError):
    """Raised when bytes cannot be decoded as a supported image."""


@dataclass(frozen=True)
class NormalizedImage:
    data: bytes
    width: int
    height: int
    original_width: int
    original_height: int
    original_format: str

    @property
    def data_url(self) -> str:
        return "data:image/jpeg;base64," + base64.b64encode(self.data).decode("ascii")


def normalize_image(raw: bytes, *, max_edge: int = 1600, quality: int = 85) -> NormalizedImage:
    """Decode ``raw`` (JPEG/PNG/WebP/GIF/HEIC/...) and return a metadata-free RGB JPEG.

    Steps: apply EXIF orientation, take first frame, flatten alpha onto white, convert to RGB,
    downscale so the long edge is <= ``max_edge`` (never upscale), re-encode as JPEG.
    """
    try:
        img = Image.open(io.BytesIO(raw))
        fmt = (img.format or "unknown").upper()
        img.seek(0)
        img.load()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError, EOFError) as e:
        raise ImageError(f"unsupported or corrupt image: {e}") from e

    img = ImageOps.exif_transpose(img)
    orig_w, orig_h = img.size

    if img.mode in ("RGBA", "LA", "PA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        bg = Image.new("RGB", rgba.size, (255, 255, 255))
        bg.paste(rgba, mask=rgba.getchannel("A"))
        img = bg
    elif img.mode != "RGB":
        img = img.convert("RGB")

    long_edge = max(img.size)
    if long_edge > max_edge:
        scale = max_edge / long_edge
        new_size = (max(1, round(img.width * scale)), max(1, round(img.height * scale)))
        img = img.resize(new_size, Image.Resampling.LANCZOS)

    out = io.BytesIO()
    # No exif/icc/xmp passed -> metadata stripped.
    img.save(out, format="JPEG", quality=quality, optimize=True, progressive=True)
    return NormalizedImage(
        data=out.getvalue(),
        width=img.width,
        height=img.height,
        original_width=orig_w,
        original_height=orig_h,
        original_format=fmt,
    )
