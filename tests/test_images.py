import base64
import io

import pytest
from PIL import Image

from tests.conftest import make_jpeg
from wfph_mcp.images import ImageError, normalize_image


def _open(data: bytes) -> Image.Image:
    return Image.open(io.BytesIO(data))


def test_downscales_long_edge_and_keeps_aspect():
    out = normalize_image(make_jpeg(4000, 3000), max_edge=1600, quality=85)
    assert (out.width, out.height) == (1600, 1200)
    assert (out.original_width, out.original_height) == (4000, 3000)
    assert _open(out.data).size == (1600, 1200)


def test_never_upscales():
    out = normalize_image(make_jpeg(800, 600), max_edge=1600)
    assert (out.width, out.height) == (800, 600)


def test_exif_orientation_applied_and_metadata_stripped():
    # Orientation 6 = rotate 90 CW: stored 400x300 landscape displays as 300x400 portrait.
    out = normalize_image(make_jpeg(400, 300, orientation=6), max_edge=1600)
    assert (out.width, out.height) == (300, 400)
    img = _open(out.data)
    assert img.format == "JPEG"
    assert not img.getexif()
    assert "icc_profile" not in img.info


def test_png_with_alpha_flattened_to_rgb_jpeg():
    src = Image.new("RGBA", (100, 50), (255, 0, 0, 0))
    buf = io.BytesIO()
    src.save(buf, format="PNG")
    out = normalize_image(buf.getvalue())
    img = _open(out.data)
    assert img.mode == "RGB" and img.format == "JPEG"
    assert out.original_format == "PNG"
    r, g, b = img.getpixel((50, 25))
    assert r > 240 and g > 240 and b > 240  # transparent -> white


@pytest.mark.parametrize("fmt", ["WEBP", "GIF"])
def test_other_formats(fmt):
    buf = io.BytesIO()
    Image.new("RGB", (3000, 1000), (10, 200, 10)).save(buf, format=fmt)
    out = normalize_image(buf.getvalue(), max_edge=1500)
    assert (out.width, out.height) == (1500, 500)
    assert out.original_format == fmt


def test_heic_supported():
    pillow_heif = pytest.importorskip("pillow_heif")
    buf = io.BytesIO()
    try:
        Image.new("RGB", (2000, 1000), (50, 50, 50)).save(buf, format="HEIF")
    except Exception as e:  # encoder may be unavailable on some platforms
        pytest.skip(f"HEIF encoder unavailable: {e}")
    assert pillow_heif
    out = normalize_image(buf.getvalue(), max_edge=1000)
    assert (out.width, out.height) == (1000, 500)


def test_data_url():
    out = normalize_image(make_jpeg(10, 10))
    assert out.data_url.startswith("data:image/jpeg;base64,")
    assert base64.b64decode(out.data_url.split(",", 1)[1]) == out.data


def test_corrupt_raises():
    with pytest.raises(ImageError):
        normalize_image(b"not an image")
