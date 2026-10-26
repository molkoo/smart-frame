"""날씨·미세먼지 조회 (Open-Meteo, API 키 불필요). 결과는 메모리에 캐시하고, 실패하면 이전 값을 그대로 쓴다.

미세먼지는 관측소 실측이 아니라 Open-Meteo 의 대기질 모델 값이다. 등급은 한국 환경부 기준(PM10 30/80/150, PM2.5 15/35/75).
"""

import logging
import threading
import time
from dataclasses import dataclass
from datetime import datetime

import httpx

from ..config import Settings

log = logging.getLogger(__name__)

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
AIR_URL = "https://air-quality-api.open-meteo.com/v1/air-quality"
TIMEOUT_SEC = 4.0
RETRY_AFTER_FAIL_SEC = 300  # 실패하면 이 시간 동안은 다시 시도하지 않는다 (기기 호출이 막히지 않게)
MAX_STALE_SEC = 6 * 3600  # 이보다 오래된 값은 버린다 (틀린 날씨를 보여 주느니 띠를 비운다)

GRADE_NAMES = ["좋음", "보통", "나쁨", "매우나쁨"]
PM10_CUTS = [30, 80, 150]
PM25_CUTS = [15, 35, 75]

# WMO 날씨 코드 → (한글 상태, 아이콘 종류)
_WMO = {
    0: ("맑음", "clear"), 1: ("대체로 맑음", "clear"), 2: ("구름 조금", "partly"), 3: ("흐림", "cloud"),
    45: ("안개", "fog"), 48: ("안개", "fog"),
    51: ("이슬비", "rain"), 53: ("이슬비", "rain"), 55: ("이슬비", "rain"), 56: ("언 이슬비", "rain"), 57: ("언 이슬비", "rain"),
    61: ("비", "rain"), 63: ("비", "rain"), 65: ("강한 비", "rain"), 66: ("언 비", "rain"), 67: ("언 비", "rain"),
    71: ("눈", "snow"), 73: ("눈", "snow"), 75: ("강한 눈", "snow"), 77: ("싸락눈", "snow"),
    80: ("소나기", "rain"), 81: ("소나기", "rain"), 82: ("강한 소나기", "rain"),
    85: ("눈 소나기", "snow"), 86: ("눈 소나기", "snow"),
    95: ("뇌우", "storm"), 96: ("뇌우", "storm"), 99: ("뇌우", "storm"),
}


def grade(value: float, cuts: list[int]) -> int:
    """0 좋음 … 3 매우나쁨."""
    return next((i for i, c in enumerate(cuts) if value <= c), len(cuts))


@dataclass(frozen=True)
class WeatherData:
    temp: int
    lo: int
    hi: int
    cond: str
    icon: str  # clear partly cloud fog rain snow storm
    pm10: int | None
    pm25: int | None
    when: str  # "YYYY/MM/DD HH:00 기준"

    def key(self) -> str:
        """띠 그림이 달라지는 값들. ETag 계산에 쓴다."""
        return f"{self.temp}|{self.lo}|{self.hi}|{self.icon}|{self.cond}|{self.pm10}|{self.pm25}|{self.when}"


def parse(forecast: dict, air: dict | None) -> WeatherData:
    cur = forecast["current"]
    daily = forecast["daily"]
    cond, icon = _WMO.get(int(cur["weather_code"]), ("", "cloud"))
    obs = datetime.fromisoformat(cur["time"])  # 요청한 timezone 의 현지 시각
    pm10 = pm25 = None
    if air and air.get("current"):
        a = air["current"]
        pm10 = None if a.get("pm10") is None else round(a["pm10"])
        pm25 = None if a.get("pm2_5") is None else round(a["pm2_5"])
    return WeatherData(
        temp=round(cur["temperature_2m"]),
        lo=round(daily["temperature_2m_min"][0]),
        hi=round(daily["temperature_2m_max"][0]),
        cond=cond, icon=icon, pm10=pm10, pm25=pm25,
        when=obs.strftime("%Y/%m/%d %H:00 기준"),
    )


def fetch(settings: Settings) -> WeatherData:
    """공공데이터포털 키가 있으면 기상청 + 에어코리아, 없으면 Open-Meteo."""
    if settings.data_go_kr_key.strip():
        from . import publicdata

        return publicdata.fetch(settings)
    return fetch_open_meteo(settings)


def fetch_open_meteo(settings: Settings) -> WeatherData:
    loc = {"latitude": settings.weather_lat, "longitude": settings.weather_lon, "timezone": settings.tz}
    with httpx.Client(timeout=TIMEOUT_SEC) as c:
        fc = c.get(FORECAST_URL, params={
            **loc, "forecast_days": 1,
            "current": "temperature_2m,weather_code",
            "daily": "temperature_2m_max,temperature_2m_min",
        })
        fc.raise_for_status()
        air = None
        try:  # 미세먼지만 실패해도 날씨는 보여 준다
            ar = c.get(AIR_URL, params={**loc, "current": "pm10,pm2_5"})
            ar.raise_for_status()
            air = ar.json()
        except (httpx.HTTPError, ValueError) as e:
            log.warning("air quality fetch failed: %s", e)
    return parse(fc.json(), air)


_lock = threading.Lock()
_cache: dict = {"data": None, "at": 0.0, "failed_at": 0.0}


def reset_cache() -> None:
    _cache.update(data=None, at=0.0, failed_at=0.0)


def get_weather(settings: Settings) -> WeatherData | None:
    """캐시된 날씨. 오래됐으면 새로 받고, 실패하면 이전 값(너무 오래되지 않았다면)을 돌려준다."""
    if not settings.weather_enabled:
        return None
    now = time.monotonic()
    with _lock:
        fresh = _cache["data"] is not None and now - _cache["at"] < settings.weather_refresh_min * 60
        backoff = now - _cache["failed_at"] < RETRY_AFTER_FAIL_SEC and _cache["failed_at"] > 0
        if not fresh and not backoff:
            try:
                _cache.update(data=fetch(settings), at=now)
            except (httpx.HTTPError, OSError, ValueError, KeyError, IndexError) as e:
                log.warning("weather fetch failed: %s", e)
                _cache["failed_at"] = now
        if _cache["data"] is not None and now - _cache["at"] > MAX_STALE_SEC:
            _cache["data"] = None
        return _cache["data"]
