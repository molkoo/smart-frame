from functools import lru_cache
from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    env: str = "development"
    tz: str = "Asia/Seoul"
    data_dir: Path = Path("./data")
    public_base_url: str = "http://localhost:8000"

    # 관리자 인증
    session_secret: str = "change-me"
    admin_password_hash: str = ""  # python -m app.cli hash-password
    session_max_age_days: int = 30
    # 로그인 쿠키의 Secure 속성.
    #   비움(기본): 요청별로 정한다 — HTTPS 로 들어온 요청(NPM, X-Forwarded-Proto: https)에만 Secure.
    #               그래서 외부 HTTPS 와 내부망 http://IP:8800 직접 접속에서 모두 로그인이 된다.
    #   true: 항상 Secure (HTTP 접속에서는 로그인이 풀린다)   /   false: 항상 끔 (HTTPS 에서도 Secure 없음, 비권장)
    session_cookie_secure: bool | None = None

    @field_validator("session_cookie_secure", mode="before")
    @classmethod
    def _empty_means_default(cls, v):
        """`.env` 에 `SESSION_COOKIE_SECURE=` 처럼 값을 비워 두면 '지정 안 함'(기본 동작)으로 본다."""
        return None if isinstance(v, str) and not v.strip() else v
    login_max_failures: int = 5
    login_lock_minutes: int = 15
    login_fail_delay_sec: float = 0.5

    # 업로드
    max_upload_mb: int = 30
    max_image_pixels: int = 60_000_000
    keep_originals: bool = True
    work_max_edge: int = 2000

    # 디스플레이
    rotation: int = 90  # 90 또는 270 (TRD O2, 거치 후 확정)
    # 액자(매트 포함) 바깥 크기 "가로x세로"(mm)와 매트가 사방에서 가리는 폭. 보이는 창 = 액자 - 2 × 매트, 화면 정중앙.
    # 5x7 inch = 127x177.8. frame_mm 를 비우면 매트 없음(패널 전체 3:5)
    frame_mm: str = "127x177.8"
    mat_mm: float = 20.0
    # 보이는 창 아래쪽에 날씨·미세먼지 띠를 붙인다 (Open-Meteo, 키 불필요). 높이는 mm
    weather_enabled: bool = True
    weather_area_mm: float = 25.0
    weather_lat: float = 37.5665  # 기본: 서울
    weather_lon: float = 126.9780
    weather_refresh_min: int = 30  # 이 시간마다 새로 받는다 (실패하면 이전 값 유지)
    # 공공데이터포털 서비스 키(기상청 단기예보 + 에어코리아 대기오염정보). 비우면 Open-Meteo 를 쓴다
    data_go_kr_key: str = ""
    # 에어코리아 측정소 이름. 비우면 WEATHER_LAT/LON 에서 가장 가까운 측정소(측정소정보 서비스 활용 신청 필요)
    air_station: str = ""
    dither_palette: str = ""  # 'r,g,b;...' 6개. 비우면 기본 팔레트 (실측값으로 교체)

    default_refresh_times: str = "07:00,18:00"

    # 관리 화면의 "액자 펌웨어에 넣을 주소" 안내용. NAS 의 LAN 주소와 포트(8800)에 맞춘다 (예: http://192.168.0.10:8800)
    lan_base_url: str = "http://<NAS의 IP>:8000"

    # 프록시(NPM 등)를 거쳐 온 요청은 디바이스 API 를 404 로 숨긴다. LAN 직접 접속만 허용
    device_lan_only: bool = True

    # 디바이스 응답 (TRD §5.6)
    min_advance_sec: int = 600  # 이 시간 안의 재호출은 같은 사진 (재시도 가드). 0 이면 호출마다 새 사진
    early_tolerance_sec: int = 1200  # 갱신 시각보다 이만큼 일찍 깨어도 그 시각 것으로 보고 다음 시각을 안내
    wake_margin_sec: int = 60
    min_sleep_sec: int = 60


@lru_cache
def get_settings() -> Settings:
    return Settings()
