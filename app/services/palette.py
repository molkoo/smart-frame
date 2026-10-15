"""GDEP073E01 (Spectra 6) 팔레트. 인덱스는 이 파일 안의 순서(0~5), 코드는 패널에 보내는 니블 값."""

import numpy as np

# (이름, 패널 색상 코드, RGB)
# - 코드: GooDisplay 공식 ESP32 샘플(Display_EPD_W21.h 의 4비트 정의, Color_get())과 일치. 실물 패널 검증은 아직 (TRD §2.1, O1).
#   0x4 는 공식 샘플에 없다 (서드파티 드라이버의 Orange=0x04 는 7색 변형용이고 Spectra 6 은 주황을 쓰지 않는다). 0x7(Clean)도 보내지 않는다
# - RGB: E Ink Spectra 6 근사 실측값. 순수 RGB(255,0,0 등)보다 실제 패널 색에 가깝다.
#   패널을 직접 측정하면 DITHER_PALETTE 환경변수로 교체 (TRD O3)
COLORS: list[tuple[str, int, tuple[int, int, int]]] = [
    ("black", 0x0, (25, 30, 33)),
    ("white", 0x1, (232, 232, 232)),
    ("yellow", 0x2, (239, 222, 68)),
    ("red", 0x3, (178, 19, 24)),
    ("blue", 0x5, (33, 87, 186)),
    ("green", 0x6, (18, 95, 32)),
]

NAMES = [c[0] for c in COLORS]
CODES = [c[1] for c in COLORS]
DEFAULT_RGB = [c[2] for c in COLORS]

# commercial 모드의 판정·미리보기 팔레트 (COLORS 와 같은 순서: 검정, 흰색, 노랑, 빨강, 파랑, 초록).
# 화이트 앵커링: 실제 패널 보정 색(흰색 185,199,201 등)을 그대로 쓰면 밝은 영역에 흰색이 덜 찍혀 칙칙해지므로,
# 흰색을 255 로 올리고 나머지 색의 밝기도 같이 올린 스케일업 팔레트로 판정한다. 실제 패널 색과는 다르다.
CALIBRATED_RGB = [(25, 25, 30), (255, 255, 255), (245, 235, 40), (185, 45, 40), (45, 85, 195), (65, 135, 75)]

# 순수 RGB 팔레트 (COLORS 와 같은 순서: 검정, 흰색, 노랑, 빨강, 파랑, 초록). rgb_fs 디더링이 쓴다.
PURE_RGB = [(0, 0, 0), (255, 255, 255), (255, 255, 0), (255, 0, 0), (0, 0, 255), (0, 255, 0)]
PURE_RGB_ARRAY = np.array(PURE_RGB, dtype=np.float64)

# 인덱스 → 패널 코드 변환표
CODE_LUT = np.array(CODES, dtype=np.uint8)


def parse_palette(spec: str) -> list[tuple[int, int, int]]:
    """'r,g,b;r,g,b;...' 형식(.env)을 RGB 목록으로. 비어 있으면 기본값."""
    if not spec.strip():
        return list(DEFAULT_RGB)
    rgb = [tuple(int(v) for v in item.split(",")) for item in spec.split(";")]
    if len(rgb) != len(COLORS) or any(len(c) != 3 for c in rgb):
        raise ValueError(f"palette must have {len(COLORS)} r,g,b entries")
    return rgb
