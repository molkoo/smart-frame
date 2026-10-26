"""날씨 띠를 6색 인덱스 배열로 그린다. 글자는 안티앨리어싱 없이(1비트) 그려 작은 크기에서도 또렷하게 한다.

색은 palette.CALIBRATED_RGB 의 6색만 쓰고 디더링하지 않는다 (평평한 색이어야 글자가 깨끗하다).
폰트: Pretendard (SIL OFL 1.1), app/assets/fonts.
"""

from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from . import palette, weather

FONT_DIR = Path(__file__).resolve().parent.parent / "assets" / "fonts"
BLACK, WHITE, YELLOW, RED, BLUE, GREEN = (tuple(c) for c in palette.CALIBRATED_RGB)
GRADE_COLORS = [BLUE, GREEN, YELLOW, RED]  # 좋음 보통 나쁨 매우나쁨


@lru_cache(maxsize=32)
def _font(bold: bool, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONT_DIR / ("PretendardBold.otf" if bold else "PretendardRegular.otf")), size)


def _sun(d, cx, cy, r, ray=(7, 16)):
    for k in range(8):
        a = k * np.pi / 4
        d.line([(cx + np.cos(a) * (r + ray[0]), cy + np.sin(a) * (r + ray[0])), (cx + np.cos(a) * (r + ray[1]), cy + np.sin(a) * (r + ray[1]))], fill=YELLOW, width=5)
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=YELLOW, outline=BLACK, width=3)


def _cloud(d, x, y, s=1.0):
    for a, b, c, e in [(0, 18, 40, 52), (18, 0, 62, 44), (44, 10, 84, 52)]:
        d.ellipse([x + a * s, y + b * s, x + c * s, y + e * s], fill=WHITE, outline=BLACK, width=3)
    d.rectangle([x + 20 * s, y + 24 * s, x + 66 * s, y + 52 * s], fill=WHITE)
    d.line([(x + 20 * s, y + 51 * s), (x + 66 * s, y + 51 * s)], fill=BLACK, width=3)


def _icon(d, kind: str, x: int, y: int) -> None:
    """x, y: 아이콘 영역 왼쪽 위 (약 84×72)."""
    if kind == "clear":
        _sun(d, x + 40, y + 36, 22)
    elif kind == "partly":
        _sun(d, x + 34, y + 32, 15, ray=(5, 12))  # 광선이 띠 위쪽에서 잘리지 않게 아래로 내리고 짧게
        _cloud(d, x + 8, y + 30, 0.8)  # 오른쪽의 큰 기온 글자와 겹치지 않게 작게
    elif kind == "cloud":
        _cloud(d, x, y + 10, 1.0)
    elif kind == "fog":
        _cloud(d, x, y, 0.9)
        for i in range(3):
            d.line([(x + 4, y + 52 + i * 8), (x + 72, y + 52 + i * 8)], fill=BLACK, width=3)
    elif kind in ("rain", "storm"):
        _cloud(d, x, y, 0.95)
        if kind == "storm":
            d.polygon([(x + 40, y + 46), (x + 28, y + 64), (x + 38, y + 64), (x + 32, y + 78), (x + 52, y + 56), (x + 42, y + 56), (x + 48, y + 46)], fill=YELLOW, outline=BLACK)
        else:
            for i in range(4):
                bx = x + 14 + i * 17
                d.line([(bx + 4, y + 52), (bx - 3, y + 68)], fill=BLUE, width=4)
    elif kind == "snow":
        _cloud(d, x, y, 0.95)
        for i in range(4):
            bx, by = x + 12 + i * 17, y + 60 + (i % 2) * 7
            d.ellipse([bx - 3, by - 3, bx + 3, by + 3], fill=BLUE)


def _grade_name(level: int) -> str:
    return weather.GRADE_NAMES[level]


def draw(w: weather.WeatherData, width: int, height: int) -> Image.Image:
    im = Image.new("RGB", (width, height), WHITE)
    d = ImageDraw.Draw(im)
    d.fontmode = "1"
    # 왼쪽: 아이콘 + 큰 기온 + 상태/최저·최고
    _icon(d, w.icon, 12, 2)
    d.text((100, 0), f"{w.temp}°", font=_font(True, 66), fill=BLACK)
    d.text((12, 90), f"{w.cond}   {w.lo}° / {w.hi}°", font=_font(True, 17), fill=BLACK, anchor="lm")
    d.line([(212, 12), (212, 100)], fill=BLACK, width=2)
    # 오른쪽: 미세먼지 2줄 — 항목 / 수치(등급 색) / 등급 글자 / 4단계 게이지
    rx = 226
    seg = (width - 12 - rx - 3 * 4) // 4
    rows = [("미세먼지", w.pm10, weather.PM10_CUTS), ("초미세먼지", w.pm25, weather.PM25_CUTS)]
    for i, (label, v, cuts) in enumerate(rows):
        y = 10 + i * 46
        d.text((rx, y + 15), label, font=_font(True, 14), fill=BLACK, anchor="lm")
        if v is None:
            d.text((rx + 76, y + 15), "-", font=_font(True, 28), fill=BLACK, anchor="lm")
            level, color = -1, BLACK
        else:
            level = weather.grade(v, cuts)
            color = GRADE_COLORS[level]
            d.text((rx + 76, y + 15), f"{v}", font=_font(True, 28), fill=color, anchor="lm")
            vw = d.textlength(f"{v}", font=_font(True, 28))
            name = _grade_name(level)
            nf = _font(True, 18 if len(name) <= 2 else 14)
            name_x = width - 12 - d.textlength(name, font=nf)
            unit_x = rx + 76 + vw + 2
            unit_w = d.textlength("㎍/㎥", font=_font(False, 10))
            if unit_x + unit_w + 4 <= name_x:  # 자리가 모자라면(예: 세 자리 + 매우나쁨) 단위를 뺀다
                d.text((unit_x, y + 20), "㎍/㎥", font=_font(False, 10), fill=BLACK, anchor="lm")
            d.text((width - 12, y + 15), name, font=nf, fill=color, anchor="rm")
        for k in range(4):  # 현재 등급까지 칠한 4칸 게이지
            x0 = rx + k * (seg + 4)
            if k <= level:
                d.rectangle([x0, y + 33, x0 + seg, y + 37], fill=color)
            else:
                d.rectangle([x0, y + 33, x0 + seg, y + 37], fill=WHITE, outline=BLACK, width=1)
    d.text((width // 2, height - 8), w.when, font=_font(True, 13), fill=BLACK, anchor="mm")
    return im


def to_indices(im: Image.Image) -> np.ndarray:
    """RGB 그림 → 6색 인덱스 (가장 가까운 색)."""
    a = np.asarray(im, np.int32)[:, :, None, :]
    p = np.array(palette.CALIBRATED_RGB, np.int32)[None, None, :, :]
    return np.argmin(((a - p) ** 2).sum(-1), axis=2).astype(np.uint8)


def render(w: weather.WeatherData, width: int, height: int) -> np.ndarray:
    return to_indices(draw(w, width, height))
