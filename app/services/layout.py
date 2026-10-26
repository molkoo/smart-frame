"""화면 배치: 매트가 가리지 않는 '보이는 창' 안에 사진(위)과 날씨 띠(아래)를 놓는다. 모두 논리 480×800 픽셀."""

from dataclasses import dataclass

from ..config import Settings

LOGICAL_W, LOGICAL_H = 480, 800
PANEL_MM = (97.92, 163.2)  # GDEP073E01 유효 표시 영역 (세로 거치 기준 가로 x 세로)
PITCH_MM = PANEL_MM[0] / LOGICAL_W  # 픽셀 피치 0.204mm
STRIP_GAP = 10  # 사진과 날씨 띠 사이 여백(px)
PHOTO_RATIO = 3 / 4  # 날씨가 있을 때 사진 가로:세로 (창보다 좁으면 가운데, 좌우는 흰색)
MIN_PHOTO_H = 200  # 사진이 이보다 작아질 만큼 날씨 띠가 크면 날씨를 끈다

Rect = tuple[int, int, int, int]  # x, y, w, h


@dataclass(frozen=True)
class Layout:
    window: Rect  # 매트 개구부 (보이는 영역)
    photo: Rect
    strip: Rect | None  # 날씨 띠. 없으면 None

    @property
    def photo_ratio(self) -> float:
        return self.photo[2] / self.photo[3]


def _parse_mm(spec: str) -> tuple[float, float] | None:
    try:
        w, h = (float(v) for v in spec.lower().replace("×", "x").split("x"))
    except ValueError:
        return None
    return (w, h) if w > 0 and h > 0 else None


def compute(settings: Settings) -> Layout:
    frame = _parse_mm(settings.frame_mm)
    if frame is None:  # 매트 없음: 패널 전체
        ww, wh = LOGICAL_W, LOGICAL_H
    else:
        ww = round((frame[0] - 2 * settings.mat_mm) / PITCH_MM)
        wh = round((frame[1] - 2 * settings.mat_mm) / PITCH_MM)
        ww, wh = min(max(ww, 100), LOGICAL_W), min(max(wh, 100), LOGICAL_H)
    wx, wy = (LOGICAL_W - ww) // 2, (LOGICAL_H - wh) // 2
    window = (wx, wy, ww, wh)

    sh = round(settings.weather_area_mm / PITCH_MM)
    if settings.weather_enabled and wh - sh - STRIP_GAP >= MIN_PHOTO_H:
        ph = wh - sh - STRIP_GAP
        pw = min(ww, round(ph * PHOTO_RATIO))
        photo = (wx + (ww - pw) // 2, wy, pw, ph)
        return Layout(window, photo, (wx, wy + ph + STRIP_GAP, ww, sh))
    return Layout(window, window, None)
