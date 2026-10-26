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

DITHER_RGB_FS = "rgb_fs"  # 순수 RGB 6색 + 표준 Floyd–Steinberg (샘플 결과 이미지를 분석해 맞춘 방식)
DITHER_COMMERCIAL = "commercial"  # 상용 액자식 5단계 파이프라인 (아래 COMMERCIAL_*). 보정 슬라이더는 쓰지 않는다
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

# commercial 모드: 톤 매핑 → 색역·채도 → 노이즈 억제 + 샤프닝 → 지각 색 매칭 → 제한된 Atkinson 확산 (TRD §5.3).
# 값은 샘플 사진 한 장으로 단계별 변형을 비교해 정했다.
COMMERCIAL_CLIP = 1.0  # 명도 히스토그램 양끝 1% 를 잘라 패널의 좁은 명암비를 다 쓴다
COMMERCIAL_SHADOW = 0.92  # 명도 지수. 1 보다 작으면 암부가 올라간다
COMMERCIAL_CONTRAST = 0.35  # 중간톤 S 커브 세기
COMMERCIAL_VIBRANCE = 0.6  # 채도가 낮은 픽셀일수록 더 올린다 (이미 진한 색은 덜 올림)
COMMERCIAL_DENOISE_SIGMA = 0.8  # 평탄한 영역의 미세 노이즈를 눌러 디더링 색점으로 번지는 것을 막는다
COMMERCIAL_EDGE_GRAD = 14.0  # 이 값 이상의 국소 기울기는 윤곽선으로 보고 스무딩하지 않는다
COMMERCIAL_USM = (1.6, 120)  # 반경, 퍼센트
COMMERCIAL_SPREAD = 1.2  # Atkinson 6칸에 각각 오차 × 1.2/8 (전체 0.9. 순수 Atkinson 은 0.75)
COMMERCIAL_MAX_ERROR = 100.0  # 한 픽셀이 넘기는 채널별 오차 상한 (팔레트 밖 색에서 오차 폭주 방지)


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
    dither: str = DITHER_COMMERCIAL  # 기본. 보정 슬라이더 값은 이 방식에서 쓰이지 않는다
    rect: tuple[int, int, int, int] | None = None  # 사진을 놓을 영역 (x, y, w, h). 바깥은 흰색. 없으면 전체 화면


def center_crop(width: int, height: int, ratio: float | None = None) -> Crop:
    """원본에서 ratio(가로/세로, 기본 3:5)로 가장 크게 잘라낸 중앙 영역."""
    target = ratio or LOGICAL_W / LOGICAL_H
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


def _luma(a: np.ndarray) -> np.ndarray:
    return 0.2126 * a[..., 0] + 0.7152 * a[..., 1] + 0.0722 * a[..., 2]


def _gauss(a: np.ndarray, sigma: float) -> np.ndarray:
    """가우시안 블러 (float 배열 H×W×C, 가장자리 반사)."""
    r = int(3 * sigma + 1)
    k = np.exp(-0.5 * (np.arange(-r, r + 1) / sigma) ** 2)
    k /= k.sum()
    h, w = a.shape[0], a.shape[1]
    p = np.pad(a, ((r, r), (0, 0), (0, 0)), mode="reflect")
    t = sum(k[i] * p[i : i + h] for i in range(2 * r + 1))
    p = np.pad(t, ((0, 0), (r, r), (0, 0)), mode="reflect")
    return sum(k[i] * p[:, i : i + w] for i in range(2 * r + 1))


def _lab_to_rgb(lab: np.ndarray) -> np.ndarray:
    fy = (lab[..., 0] + 16) / 116
    f = np.stack([fy + lab[..., 1] / 500, fy, fy - lab[..., 2] / 200], -1)
    xyz = np.where(f**3 > 0.008856, f**3, (f - 16 / 116) / 7.787) * np.array([0.95047, 1.0, 1.08883])
    m = np.array([[0.4124, 0.3576, 0.1805], [0.2126, 0.7152, 0.0722], [0.0193, 0.1192, 0.9505]])
    lin = np.clip(xyz @ np.linalg.inv(m).T, 0.0, 1.0)
    return 255 * np.where(lin <= 0.0031308, 12.92 * lin, 1.055 * np.power(lin, 1 / 2.4) - 0.055)


def commercial_prepare(img: Image.Image, rgb: list[tuple[int, int, int]] | None = None) -> np.ndarray:
    """commercial 의 1~3단계 + 색역 매핑. 크롭·리사이즈를 마친 이미지 → 팔레트 범위에 맞춘 RGB float 배열.

    1. 명도 기준 히스토그램 클리핑 (채널 비율 유지)
    2. 암부 올림 + 중간톤 S 커브 (명도에만 적용)
    3. 바이브런스 채도: 채도가 낮을수록 더 올린다
    4. 평탄한 영역만 약하게 스무딩해 노이즈를 누르고 언샤프 마스크로 윤곽을 세운다
    5. 명도를 팔레트의 검정~흰색 범위로 압축 (색상·채도는 유지). 패널이 낼 수 있는 범위 안에서 계조를 재현하게 한다
    """
    a = np.asarray(img.convert("RGB"), dtype=np.float64)
    y = _luma(a)
    lo, hi = np.percentile(y, [COMMERCIAL_CLIP, 100 - COMMERCIAL_CLIP])
    a = np.clip((a - lo) / max(hi - lo, 1.0) * 255.0, 0.0, 255.0)

    y = _luma(a) / 255.0 + 1e-6
    t = np.clip(y**COMMERCIAL_SHADOW, 0.0, 1.0)
    s = np.clip(t + COMMERCIAL_CONTRAST * t * (1 - t) * (2 * t - 1), 0.0, 1.0)
    a = np.clip(a * (s / y)[..., None], 0.0, 255.0)

    mx, mn = a.max(axis=-1), a.min(axis=-1)
    sat = np.where(mx > 0, (mx - mn) / np.maximum(mx, 1e-9), 0.0)
    g = _luma(a)[..., None]
    a = np.clip(g + (a - g) * (1 + COMMERCIAL_VIBRANCE * (1 - sat))[..., None], 0.0, 255.0)

    yl = _luma(a)
    grad = np.abs(np.diff(yl, axis=0, prepend=yl[:1])) + np.abs(np.diff(yl, axis=1, prepend=yl[:, :1]))
    flat = np.clip(1.0 - _gauss(grad[..., None], 1.0) / COMMERCIAL_EDGE_GRAD, 0.0, 1.0)
    a = a * (1 - flat) + _gauss(a, COMMERCIAL_DENOISE_SIGMA) * flat
    radius, percent = COMMERCIAL_USM
    a = np.clip(a + (a - _gauss(a, radius)) * percent / 100.0, 0.0, 255.0)

    pal = np.array(commercial_palette(rgb), dtype=np.float64)
    l_black = float(_rgb_to_lab(pal[palette.NAMES.index("black")])[0])
    l_white = float(_rgb_to_lab(pal[palette.NAMES.index("white")])[0])
    lab = _rgb_to_lab(a).astype(np.float64)
    lab[..., 0] = l_black + lab[..., 0] / 100.0 * (l_white - l_black)
    return np.clip(_lab_to_rgb(lab), 0.0, 255.0)


def commercial_palette(configured: list[tuple[int, int, int]] | None = None) -> list[tuple[int, int, int]]:
    """commercial 의 팔레트: DITHER_PALETTE 로 바꾸지 않았으면 패널 보정 색."""
    if not configured or list(configured) == palette.DEFAULT_RGB:
        return list(palette.CALIBRATED_RGB)
    return list(configured)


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
def _diffuse_commercial(img, pal, spread, max_error):
    """commercial 의 4~5단계: Redmean 지각 색차로 팔레트 색을 고르고, 채널별 오차를 ±max_error 로 제한한 뒤
    Atkinson 6칸(오른쪽 2, 아래 3, 그 아래 1)에 오차 × spread/8 씩 퍼뜨린다. 모든 행을 왼쪽→오른쪽으로 처리한다."""
    h, w, _ = img.shape
    buf = img.copy()
    out = np.zeros((h, w), np.uint8)
    n = pal.shape[0]
    unit = spread / 8.0
    for y in range(h):
        for x in range(w):
            r = min(max(buf[y, x, 0], 0.0), 255.0)
            g = min(max(buf[y, x, 1], 0.0), 255.0)
            b = min(max(buf[y, x, 2], 0.0), 255.0)
            best = 0
            bd = 1e30
            for i in range(n):
                rmean = (r + pal[i, 0]) * 0.5
                dr = r - pal[i, 0]
                dg = g - pal[i, 1]
                db = b - pal[i, 2]
                d = (2.0 + rmean / 256.0) * dr * dr + 4.0 * dg * dg + (2.0 + (255.0 - rmean) / 256.0) * db * db
                if d < bd:
                    bd = d
                    best = i
            out[y, x] = best
            e0 = min(max(r - pal[best, 0], -max_error), max_error) * unit
            e1 = min(max(g - pal[best, 1], -max_error), max_error) * unit
            e2 = min(max(b - pal[best, 2], -max_error), max_error) * unit
            for t in range(6):
                if t == 0:
                    xx, yy = x + 1, y
                elif t == 1:
                    xx, yy = x + 2, y
                elif t == 2:
                    xx, yy = x - 1, y + 1
                elif t == 3:
                    xx, yy = x, y + 1
                elif t == 4:
                    xx, yy = x + 1, y + 1
                else:
                    xx, yy = x, y + 2
                if 0 <= xx < w and yy < h:
                    buf[yy, xx, 0] += e0
                    buf[yy, xx, 1] += e1
                    buf[yy, xx, 2] += e2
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

    rgb_fs: 순수 RGB 팔레트, sRGB 공간 표준 FS. commercial: 보정 팔레트, Redmean 거리, 오차 제한 Atkinson(입력 전처리 commercial_prepare 는 render_indices 가 호출). 그 외: 거리·오차 확산 모두 Lab 공간(실측 근사 팔레트).
    """
    if dither == DITHER_RGB_FS:
        return _diffuse_rgb(prepare_rgb_fs(img), palette.PURE_RGB_ARRAY)
    if dither == DITHER_COMMERCIAL:  # 입력은 commercial_prepare 를 거친 이미지로 본다 (render_indices 가 처리)
        pal = np.array(commercial_palette(rgb), dtype=np.float64)
        return _diffuse_commercial(
            np.asarray(img.convert("RGB"), dtype=np.float64), pal, float(COMMERCIAL_SPREAD), float(COMMERCIAL_MAX_ERROR)
        )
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
    rx, ry, rw, rh = p.rect or (0, 0, LOGICAL_W, LOGICAL_H)
    img = _apply_crop(img, p.crop or center_crop(img.width, img.height, rw / rh))
    img = img.resize((rw, rh), Image.Resampling.LANCZOS)
    if p.dither == DITHER_COMMERCIAL:
        # 자체 파이프라인을 쓰고, 편집 화면의 보정 슬라이더(밝기·대비·채도·감마·입체감·선명도)는 무시한다
        prepared = commercial_prepare(img, rgb)
        idx = quantize(Image.fromarray(np.round(prepared).astype(np.uint8)), rgb, p.dither)
    else:
        idx = quantize(_adjust(img, p), rgb, p.dither)
    if (rw, rh) == (LOGICAL_W, LOGICAL_H):
        return idx
    # 영역 밖(매트 아래, 날씨 띠 자리)은 흰색
    full = np.full((LOGICAL_H, LOGICAL_W), palette.NAMES.index("white"), dtype=idx.dtype)
    full[ry : ry + rh, rx : rx + rw] = idx
    return full


def display_palette(dither: str, configured: list[tuple[int, int, int]] | None = None) -> list[tuple[int, int, int]]:
    """미리보기 PNG 에 쓸 색. 디더링에 쓴 팔레트와 같게 해서 결과를 있는 그대로 보여준다."""
    if dither == DITHER_RGB_FS:
        return list(palette.PURE_RGB)
    if dither == DITHER_COMMERCIAL:
        return commercial_palette(configured)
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
