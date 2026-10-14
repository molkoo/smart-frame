"""크롭 → 리사이즈 → 보정 → 6색 디더링 → 회전 → 4bpp 패킹 (TRD §5.3)."""

import io
from dataclasses import dataclass

import numpy as np
from numba import njit
from PIL import Image, ImageEnhance, ImageFilter

from . import palette

LOGICAL_W, LOGICAL_H = 480, 800  # 세로 거치 기준
NATIVE_W, NATIVE_H = 800, 480  # 패널 네이티브
FRAME_BYTES = NATIVE_W * NATIVE_H // 2  # 192,000

DITHER_RGB_FS = "rgb_fs"  # 기본. 순수 RGB 6색 + 표준 Floyd–Steinberg (샘플 결과 이미지를 분석해 맞춘 방식)
DITHER_FS = "floyd_steinberg"  # 기존 Lab 공간의 부드러운 오차 확산 (실측 근사 팔레트)
DITHER_NONE = "none"
# rgb_fs 입력에서 이 값 미만의 채널은 0 으로 본다. 어두운 빨강의 초록처럼 0 에 가까운 양수 채널은 검정/빨강을
# 고를 때마다 오차가 쌓여 흰색·노랑·초록 점으로 터지는데, 샘플 결과 이미지에는 그런 점이 없다.
# 샘플 한 장에서 점이 2.7% → 0.6% 로 줄고 파란 점(7.9%)은 유지되는 값으로 정했다 (10~16 에서 비슷).
RGB_FS_DEADZONE = 12
LAB_LO = np.array([0, -128, -128], np.float32)
LAB_HI = np.array([100, 127, 127], np.float32)
# 샘플 사진 5종 비교에서 고른 기본값. 1.0/1.0 은 순수 Floyd–Steinberg(색 점 노이즈 많음)
DIFFUSE_STRENGTH = 0.9  # 전체 오차 확산 비율. 낮추면 노이즈↓ 계조↓
DIFFUSE_CHROMA = 0.5  # a, b(색 성분) 오차 배율. 낮추면 색 점↓, 단 베이지 벽이 회녹색으로 치우칠 수 있음
DIFFUSE_CLAMP = 50.0  # Lab 오차 제한. 샘플 사진 비교에서 25보다 50이 톤 재현이 좋았음


@dataclass
class Crop:
    """정규화 좌표 (0~1). 기본은 3:5 비율 중앙 크롭이 되도록 호출 측에서 계산."""

    x: float
    y: float
    w: float
    h: float


@dataclass
class RenderParams:
    crop: Crop | None = None
    brightness: float = 1.0
    contrast: float = 1.0
    saturation: float = 1.2
    gamma: float = 1.0
    clarity: float = 0.0  # 국소 대비(%). 0이면 끔
    sharpen: float = 0.0  # 윤곽 선명화(%). 0이면 끔
    dither: str = DITHER_RGB_FS


def center_crop(width: int, height: int) -> Crop:
    """원본에서 3:5 비율로 가장 크게 잘라낸 중앙 영역."""
    target = LOGICAL_W / LOGICAL_H
    if width / height > target:  # 가로가 넓음 → 좌우를 자름
        w = height * target / width
        return Crop((1 - w) / 2, 0.0, w, 1.0)
    h = width / target / height  # 세로가 김 → 위아래를 자름
    return Crop(0.0, (1 - h) / 2, 1.0, h)


def _apply_crop(img: Image.Image, crop: Crop) -> Image.Image:
    box = (
        round(crop.x * img.width),
        round(crop.y * img.height),
        round((crop.x + crop.w) * img.width),
        round((crop.y + crop.h) * img.height),
    )
    return img.crop(box)


def _adjust(img: Image.Image, p: RenderParams) -> Image.Image:
    if p.brightness != 1.0:
        img = ImageEnhance.Brightness(img).enhance(p.brightness)
    if p.contrast != 1.0:
        img = ImageEnhance.Contrast(img).enhance(p.contrast)
    if p.saturation != 1.0:
        img = ImageEnhance.Color(img).enhance(p.saturation)
    if p.gamma != 1.0:
        lut = [round(255 * (i / 255) ** (1 / p.gamma)) for i in range(256)]
        img = img.point(lut * 3)
    # 디더링 전에 디테일을 키워 둬야 6색 변환 후에도 윤곽·질감이 남는다
    if p.clarity > 0:
        img = img.filter(ImageFilter.UnsharpMask(radius=25, percent=round(p.clarity), threshold=0))
    if p.sharpen > 0:
        img = img.filter(ImageFilter.UnsharpMask(radius=1.2, percent=round(p.sharpen), threshold=2))
    return img


def _rgb_to_lab(rgb: np.ndarray) -> np.ndarray:
    """sRGB(0~255) → CIELAB (D65). 모양 (..., 3)."""
    c = np.asarray(rgb, np.float64) / 255.0
    lin = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    m = np.array([[0.4124, 0.3576, 0.1805], [0.2126, 0.7152, 0.0722], [0.0193, 0.1192, 0.9505]])
    xyz = lin @ m.T / np.array([0.95047, 1.0, 1.08883])
    f = np.where(xyz > 0.008856, np.cbrt(xyz), 7.787 * xyz + 16 / 116)
    lab = np.stack([116 * f[..., 1] - 16, 500 * (f[..., 0] - f[..., 1]), 200 * (f[..., 1] - f[..., 2])], -1)
    return lab.astype(np.float32)


@njit(cache=True)
def _diffuse_rgb(img, pal):
    """표준 Floyd–Steinberg: 모든 행을 왼쪽→오른쪽으로, sRGB 값 그대로 채널별 오차를 퍼뜨리고,
    가중치 없는 유클리드 RGB 거리로 가장 가까운 팔레트 색을 고른다 (7/16, 3/16, 5/16, 1/16).
    샘플 결과 이미지(순수 6색)를 분석해 정한 방식이다 (TRD §5.3)."""
    h, w, _ = img.shape
    buf = img.copy()
    out = np.zeros((h, w), np.uint8)
    n = pal.shape[0]
    for y in range(h):
        for x in range(w):
            r = min(max(buf[y, x, 0], 0.0), 255.0)
            g = min(max(buf[y, x, 1], 0.0), 255.0)
            b = min(max(buf[y, x, 2], 0.0), 255.0)
            best = 0
            bd = 1e30
            for i in range(n):
                dr = r - pal[i, 0]
                dg = g - pal[i, 1]
                db = b - pal[i, 2]
                d = dr * dr + dg * dg + db * db
                if d < bd:  # 같은 거리면 앞쪽 색(팔레트 순서)을 쓴다
                    bd = d
                    best = i
            out[y, x] = best
            er = r - pal[best, 0]
            eg = g - pal[best, 1]
            eb = b - pal[best, 2]
            if x + 1 < w:
                buf[y, x + 1, 0] += er * 7 / 16
                buf[y, x + 1, 1] += eg * 7 / 16
                buf[y, x + 1, 2] += eb * 7 / 16
            if y + 1 < h:
                if x > 0:
                    buf[y + 1, x - 1, 0] += er * 3 / 16
                    buf[y + 1, x - 1, 1] += eg * 3 / 16
                    buf[y + 1, x - 1, 2] += eb * 3 / 16
                buf[y + 1, x, 0] += er * 5 / 16
                buf[y + 1, x, 1] += eg * 5 / 16
                buf[y + 1, x, 2] += eb * 5 / 16
                if x + 1 < w:
                    buf[y + 1, x + 1, 0] += er * 1 / 16
                    buf[y + 1, x + 1, 1] += eg * 1 / 16
                    buf[y + 1, x + 1, 2] += eb * 1 / 16
    return out


@njit(cache=True)
def _diffuse(lab, pal, clamp, strength, chroma, lo, hi):
    """Lab 공간 Floyd–Steinberg (서펜타인). 오차는 ±clamp 로 제한해 팔레트 밖 색에서 오차가 폭주하지 않게 한다."""
    h, w, _ = lab.shape
    buf = lab.copy()
    out = np.zeros((h, w), np.uint8)
    n = pal.shape[0]
    err = np.empty(3, np.float32)
    for y in range(h):
        ltr = y % 2 == 0
        d = 1 if ltr else -1
        for step in range(w):
            x = step if ltr else w - 1 - step
            for k in range(3):  # 누적 오차로 Lab 범위를 벗어난 값을 되돌림
                buf[y, x, k] = min(max(buf[y, x, k], lo[k]), hi[k])
            best = 0
            bd = np.float32(1e30)
            for i in range(n):
                s = np.float32(0.0)
                for k in range(3):
                    t = buf[y, x, k] - pal[i, k]
                    s += t * t
                if s < bd:
                    bd = s
                    best = i
            out[y, x] = best
            for k in range(3):
                e = (buf[y, x, k] - pal[best, k]) * strength
                if k > 0:  # a, b(색 성분) 오차는 줄여서 색 점 노이즈를 억제
                    e *= chroma
                err[k] = min(max(e, -clamp), clamp)
            xn = x + d
            xp = x - d
            for k in range(3):
                if 0 <= xn < w:
                    buf[y, xn, k] += err[k] * 7 / 16
                if y + 1 < h:
                    if 0 <= xp < w:
                        buf[y + 1, xp, k] += err[k] * 3 / 16
                    buf[y + 1, x, k] += err[k] * 5 / 16
                    if 0 <= xn < w:
                        buf[y + 1, xn, k] += err[k] * 1 / 16
    return out


def prepare_rgb_fs(img: Image.Image) -> np.ndarray:
    """rgb_fs 의 입력: RGB float 배열. 데드존(RGB_FS_DEADZONE) 미만의 채널값은 0 으로 만든다."""
    arr = np.asarray(img.convert("RGB"), dtype=np.float64).copy()
    arr[arr < RGB_FS_DEADZONE] = 0.0
    return arr


def quantize(
    img: Image.Image,
    rgb: list[tuple[int, int, int]] | None = None,
    dither: str = DITHER_FS,
    *,
    clamp: float = DIFFUSE_CLAMP,
    strength: float = DIFFUSE_STRENGTH,
    chroma: float = DIFFUSE_CHROMA,
) -> np.ndarray:
    """RGB 이미지 → 팔레트 인덱스(0~5) 배열 (H, W).

    rgb_fs: 순수 RGB 팔레트, sRGB 공간 표준 FS. 그 외: 거리·오차 확산 모두 Lab 공간(실측 근사 팔레트).
    """
    if dither == DITHER_RGB_FS:
        return _diffuse_rgb(prepare_rgb_fs(img), palette.PURE_RGB_ARRAY)
    rgb = rgb or palette.DEFAULT_RGB
    lab = _rgb_to_lab(np.asarray(img.convert("RGB")))
    pal = _rgb_to_lab(np.array(rgb))
    f32 = np.float32
    if dither != DITHER_FS:
        strength = 0.0
    return _diffuse(lab, pal, f32(clamp), f32(strength), f32(chroma), LAB_LO, LAB_HI)


def render_indices(
    src: Image.Image,
    params: RenderParams | None = None,
    rgb: list[tuple[int, int, int]] | None = None,
) -> np.ndarray:
    """원본(또는 축소본) → 논리 해상도(480×800) 6색 인덱스 배열."""
    p = params or RenderParams()
    img = src.convert("RGB")
    img = _apply_crop(img, p.crop or center_crop(img.width, img.height))
    img = img.resize((LOGICAL_W, LOGICAL_H), Image.Resampling.LANCZOS)
    img = _adjust(img, p)
    return quantize(img, rgb, p.dither)


def display_palette(dither: str, configured: list[tuple[int, int, int]] | None = None) -> list[tuple[int, int, int]]:
    """미리보기 PNG 에 쓸 색. 디더링에 쓴 팔레트와 같게 해서 결과를 있는 그대로 보여준다."""
    if dither == DITHER_RGB_FS:
        return list(palette.PURE_RGB)
    return configured or list(palette.DEFAULT_RGB)


def preview_png(idx: np.ndarray, rgb: list[tuple[int, int, int]] | None = None) -> bytes:
    """인덱스 배열 → 미리보기 PNG (실제 6색으로 칠한 RGB)."""
    lut = np.array(rgb or palette.DEFAULT_RGB, dtype=np.uint8)
    buf = io.BytesIO()
    Image.fromarray(lut[idx], "RGB").save(buf, "PNG")
    return buf.getvalue()


def pack_frame(idx: np.ndarray, rotation: int = 90) -> bytes:
    """논리 해상도 인덱스 → 패널 네이티브 4bpp (192,000B). 상위 니블 = 왼쪽 픽셀."""
    if idx.shape != (LOGICAL_H, LOGICAL_W):
        raise ValueError(f"expected {(LOGICAL_H, LOGICAL_W)}, got {idx.shape}")
    if rotation not in (90, 270):
        raise ValueError("rotation must be 90 or 270")
    native = np.rot90(idx, 1 if rotation == 90 else 3)  # (480, 800)
    codes = palette.CODE_LUT[native]
    packed = (codes[:, 0::2] << 4) | codes[:, 1::2]
    return np.ascontiguousarray(packed).tobytes()


def colorbar_indices() -> np.ndarray:
    """6색 가로 줄무늬 + 좌상단 마커. 색 코드·방향 하드웨어 검증용."""
    idx = np.zeros((LOGICAL_H, LOGICAL_W), dtype=np.uint8)
    n = len(palette.COLORS)
    for i in range(n):
        idx[i * LOGICAL_H // n : (i + 1) * LOGICAL_H // n, :] = i
    idx[:80, :80] = palette.NAMES.index("white")  # 첫 줄(검정) 위의 흰 정사각형
    return idx
