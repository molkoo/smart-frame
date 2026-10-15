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
    """이전 방식(Lab, 실측 근사 팔레트): 팔레트 색을 넣으면 그 색 하나로 나온다."""
    for i, rgb in enumerate(palette.DEFAULT_RGB):
        img = Image.new("RGB", (300, 500), rgb)
        idx = imaging.render_indices(
            img, imaging.RenderParams(contrast=1.0, saturation=1.0, dither=imaging.DITHER_FS)
        )
        assert idx.shape == (imaging.LOGICAL_H, imaging.LOGICAL_W)
        assert set(np.unique(idx).tolist()) == {i}


def test_rgb_fs_pure_palette_colors_map_to_themselves():
    """기본 방식(rgb_fs): 순수 RGB 6색을 넣으면 각각 그 색의 인덱스 하나로 나온다."""
    assert imaging.RenderParams().dither == imaging.DITHER_COMMERCIAL  # 기본 방식
    for i, rgb in enumerate(palette.PURE_RGB):
        img = Image.new("RGB", (300, 500), rgb)
        idx = imaging.render_indices(img, imaging.RenderParams(saturation=1.0, dither=imaging.DITHER_RGB_FS))
        assert set(np.unique(idx).tolist()) == {i}, palette.NAMES[i]


def _reference_floyd_steinberg(img: np.ndarray, pal: np.ndarray) -> np.ndarray:
    """교과서적인 Floyd–Steinberg 를 순수 파이썬으로 따로 구현한 기준. 래스터 스캔, 7/3/5/1 ÷ 16, 유클리드 RGB."""
    h, w, _ = img.shape
    buf = img.astype(float).copy()
    out = np.zeros((h, w), dtype=np.uint8)
    for y in range(h):
        for x in range(w):
            px = np.clip(buf[y, x], 0, 255)
            k = int(np.argmin(((pal - px) ** 2).sum(axis=1)))  # 동률이면 앞쪽 색
            out[y, x] = k
            err = px - pal[k]
            if x + 1 < w:
                buf[y, x + 1] += err * 7 / 16
            if y + 1 < h:
                if x > 0:
                    buf[y + 1, x - 1] += err * 3 / 16
                buf[y + 1, x] += err * 5 / 16
                if x + 1 < w:
                    buf[y + 1, x + 1] += err * 1 / 16
    return out


def test_rgb_fs_matches_textbook_floyd_steinberg():
    rng = np.random.default_rng(7)
    img = rng.integers(0, 256, (24, 31, 3), dtype=np.uint8)
    got = imaging.quantize(Image.fromarray(img), dither=imaging.DITHER_RGB_FS)
    # 입력 전처리는 데드존 하나뿐이다 (RGB_FS_DEADZONE 미만의 채널값 → 0). 그 뒤는 교과서적인 FS 와 같아야 한다
    dz = np.where(img < imaging.RGB_FS_DEADZONE, 0, img)
    expected = _reference_floyd_steinberg(dz, palette.PURE_RGB_ARRAY)
    assert np.array_equal(got, expected)


def _reference_commercial(img: np.ndarray, pal: np.ndarray, spread: float, max_err: float) -> np.ndarray:
    """commercial 의 디더링을 순수 파이썬으로 따로 구현한 기준 (Redmean 거리, 오차 제한, Atkinson 6칸 × spread/8)."""
    h, w, _ = img.shape
    buf = img.astype(np.float64).copy()
    out = np.zeros((h, w), dtype=np.uint8)
    unit = spread / 8.0
    for y in range(h):
        for x in range(w):
            px = np.clip(buf[y, x], 0, 255)
            best, bd = 0, 1e30
            for i, p in enumerate(pal):
                rm = (px[0] + p[0]) * 0.5
                d = (2 + rm / 256) * (px[0] - p[0]) ** 2 + 4 * (px[1] - p[1]) ** 2 + (2 + (255 - rm) / 256) * (px[2] - p[2]) ** 2
                if d < bd:
                    bd, best = d, i
            out[y, x] = best
            err = np.clip(px - pal[best], -max_err, max_err) * unit
            for dx, dy in ((1, 0), (2, 0), (-1, 1), (0, 1), (1, 1), (0, 2)):
                xx, yy = x + dx, y + dy
                if 0 <= xx < w and yy < h:
                    buf[yy, xx] += err
    return out


def test_commercial_matches_reference_implementation():
    rng = np.random.default_rng(5)
    img = rng.integers(0, 256, (20, 27, 3), dtype=np.uint8)
    got = imaging.quantize(Image.fromarray(img), dither=imaging.DITHER_COMMERCIAL)
    pal = np.array(palette.CALIBRATED_RGB, dtype=np.float64)
    expected = _reference_commercial(img, pal, imaging.COMMERCIAL_SPREAD, imaging.COMMERCIAL_MAX_ERROR)
    assert np.array_equal(got, expected)


def test_commercial_palette_colors_and_extremes():
    for i, rgb in enumerate(palette.CALIBRATED_RGB):
        idx = imaging.quantize(Image.new("RGB", (30, 30), rgb), dither=imaging.DITHER_COMMERCIAL)
        assert set(np.unique(idx).tolist()) == {i}, palette.NAMES[i]
    white = imaging.quantize(Image.new("RGB", (30, 30), (255, 255, 255)), dither=imaging.DITHER_COMMERCIAL)
    assert set(np.unique(white).tolist()) == {palette.NAMES.index("white")}


def test_commercial_ignores_adjustment_sliders():
    rng = np.random.default_rng(9)
    img = Image.fromarray(rng.integers(0, 256, (200, 120, 3), dtype=np.uint8))
    a = imaging.render_indices(img, imaging.RenderParams(dither=imaging.DITHER_COMMERCIAL))
    b = imaging.render_indices(
        img, imaging.RenderParams(dither=imaging.DITHER_COMMERCIAL, brightness=1.4, contrast=1.8, saturation=0.3, gamma=1.6, clarity=150, sharpen=250)
    )
    assert np.array_equal(a, b)


def test_commercial_prepare_fits_palette_lightness_range():
    """색역 매핑 후 명도는 팔레트의 검정~흰색 범위 안에 있고, 무채색 계조의 순서는 유지된다."""
    ramp = np.tile(np.arange(0, 256, dtype=np.uint8)[None, :, None], (8, 1, 3))
    out = imaging.commercial_prepare(Image.fromarray(ramp))
    assert out.shape == (8, 256, 3) and out.min() >= 0 and out.max() <= 255
    lab = imaging._rgb_to_lab(out)
    l_black = float(imaging._rgb_to_lab(np.array(palette.CALIBRATED_RGB[0], float))[0])
    l_white = float(imaging._rgb_to_lab(np.array(palette.CALIBRATED_RGB[1], float))[0])
    assert l_white > 99  # 화이트 앵커링: 팔레트의 흰색은 255 근처
    assert lab[..., 0].min() >= l_black - 1.5 and lab[..., 0].max() <= l_white + 1.5
    assert np.all(np.diff(lab[0, :, 0]) >= -0.5)


def test_rgb_fs_deadzone_only_zeroes_small_channel_values():
    img = np.array([[[5, 11, 12], [13, 200, 0], [255, 100, 11]]], dtype=np.uint8)
    out = imaging.prepare_rgb_fs(Image.fromarray(img))
    assert out.tolist() == [[[0, 0, 12], [13, 200, 0], [255, 100, 0]]]


def test_rgb_fs_is_left_to_right_every_row():
    """서펜타인이 아니라 모든 행을 같은 방향으로 처리한다 (샘플 결과 이미지의 특징)."""
    row = np.full((1, 40, 3), (170, 160, 150), dtype=np.uint8)
    img = np.concatenate([row, row], axis=0)  # 두 행이 같은 입력
    out = imaging.quantize(Image.fromarray(img), dither=imaging.DITHER_RGB_FS)
    first = _reference_floyd_steinberg(img, palette.PURE_RGB_ARRAY)
    assert np.array_equal(out, first)
    # 서펜타인이라면 둘째 행은 오른쪽→왼쪽으로 처리되어 첫 행과 거울상 관계가 된다. 래스터면 아니다.
    assert not np.array_equal(out[1], out[0][::-1])


def test_rgb_fs_preserves_local_average_color():
    """오차 확산은 국소 평균 색을 보존한다 (밝기·색조가 틀어지지 않는다)."""
    img = Image.new("RGB", (120, 120), (170, 120, 90))
    idx = imaging.quantize(img, dither=imaging.DITHER_RGB_FS)
    mean = palette.PURE_RGB_ARRAY[idx].reshape(-1, 3).mean(axis=0)
    assert np.abs(mean - np.array([170, 120, 90])).max() < 4


def test_display_palette_follows_dither_mode():
    assert imaging.display_palette(imaging.DITHER_RGB_FS) == palette.PURE_RGB
    assert imaging.display_palette(imaging.DITHER_FS) == palette.DEFAULT_RGB
    assert imaging.display_palette(imaging.DITHER_COMMERCIAL) == palette.CALIBRATED_RGB
    custom = [(1, 2, 3)] * 6
    assert imaging.display_palette(imaging.DITHER_FS, custom) == custom
    assert imaging.display_palette(imaging.DITHER_RGB_FS, custom) == palette.PURE_RGB  # rgb_fs 는 설정 팔레트를 쓰지 않는다


def test_render_only_palette_indices_and_deterministic():
    rng = np.random.default_rng(0)
    img = Image.fromarray(rng.integers(0, 256, (600, 900, 3), dtype=np.uint8))
    a = imaging.render_indices(img)
    b = imaging.render_indices(img)
    assert a.max() < len(palette.COLORS)
    assert np.array_equal(a, b)


@pytest.mark.parametrize("dither", [imaging.DITHER_RGB_FS, imaging.DITHER_COMMERCIAL, imaging.DITHER_FS, imaging.DITHER_NONE])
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
