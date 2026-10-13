import numpy as np
import pytest
from PIL import Image

from app.services import imaging, palette


def test_frame_size_and_codes():
    frame = imaging.pack_frame(imaging.colorbar_indices())
    assert len(frame) == imaging.FRAME_BYTES == 192_000
    arr = np.frombuffer(frame, dtype=np.uint8)
    nibbles = np.concatenate([arr >> 4, arr & 0xF])
    assert set(nibbles.tolist()) <= set(palette.CODES)


def test_high_nibble_is_left_pixel():
    # 회전 후 네이티브 (0,0),(0,1) 픽셀이 되는 논리 좌표에 서로 다른 색 배치
    native = np.zeros((imaging.NATIVE_H, imaging.NATIVE_W), dtype=np.uint8)
    native[0, 0], native[0, 1] = 2, 3  # yellow(0x2), red(0x3)
    logical = np.rot90(native, -1)  # rotation=90 의 역변환
    frame = imaging.pack_frame(np.ascontiguousarray(logical), rotation=90)
    assert frame[0] == 0x23


def test_rotation_90_vs_270_differ():
    idx = imaging.colorbar_indices()
    assert imaging.pack_frame(idx, 90) != imaging.pack_frame(idx, 270)


def test_invalid_args():
    idx = imaging.colorbar_indices()
    with pytest.raises(ValueError):
        imaging.pack_frame(idx, 180)
    with pytest.raises(ValueError):
        imaging.pack_frame(idx[:10])


def test_solid_color_maps_to_single_index():
    for i, rgb in enumerate(palette.DEFAULT_RGB):
        img = Image.new("RGB", (300, 500), rgb)
        idx = imaging.render_indices(img, imaging.RenderParams(brightness=1.0, contrast=1.0, saturation=1.0, gamma=1.0))
        assert idx.shape == (imaging.LOGICAL_H, imaging.LOGICAL_W)
        assert set(np.unique(idx).tolist()) == {i}


def test_render_only_palette_indices_and_deterministic():
    rng = np.random.default_rng(0)
    img = Image.fromarray(rng.integers(0, 256, (600, 900, 3), dtype=np.uint8))
    a = imaging.render_indices(img)
    b = imaging.render_indices(img)
    assert a.max() < len(palette.COLORS)
    assert np.array_equal(a, b)


@pytest.mark.parametrize("dither", [imaging.DITHER_FS, imaging.DITHER_NONE])
def test_dither_modes_valid(dither):
    rng = np.random.default_rng(1)
    img = Image.fromarray(rng.integers(0, 256, (400, 300, 3), dtype=np.uint8))
    idx = imaging.render_indices(img, imaging.RenderParams(dither=dither))
    assert idx.shape == (imaging.LOGICAL_H, imaging.LOGICAL_W)
    assert idx.max() < len(palette.COLORS)


def test_center_crop_ratio():
    for w, h in [(4000, 3000), (3000, 4000), (480, 800)]:
        c = imaging.center_crop(w, h)
        assert c.w * w / (c.h * h) == pytest.approx(3 / 5, rel=1e-3)
        assert 0 <= c.x and c.x + c.w <= 1 + 1e-9
        assert 0 <= c.y and c.y + c.h <= 1 + 1e-9


def test_preview_png_is_480x800():
    from io import BytesIO

    png = imaging.preview_png(imaging.colorbar_indices())
    assert Image.open(BytesIO(png)).size == (imaging.LOGICAL_W, imaging.LOGICAL_H)


def test_parse_palette():
    assert palette.parse_palette("") == palette.DEFAULT_RGB
    with pytest.raises(ValueError):
        palette.parse_palette("0,0,0;1,1,1")
