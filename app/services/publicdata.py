"""공공데이터포털 조회: 기상청 단기예보 + 한국환경공단 에어코리아 대기오염정보.

서비스 키 하나를 두 서비스가 같이 쓴다 (둘 다 활용 신청 필요, 측정소 자동 선택은 '측정소정보'도 신청).
날씨는 초단기실황(현재 기온·강수), 초단기예보(하늘 상태·낙뢰), 단기예보(오늘 최저·최고)를 병렬로 받는다.
미세먼지는 측정소 실시간 측정값이다. 한 부분이 실패해도 날씨의 기온·상태만 있으면 띠는 그려진다.
"""

import logging
import math
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from functools import lru_cache
from urllib.parse import unquote
from zoneinfo import ZoneInfo

import httpx

from ..config import Settings

log = logging.getLogger(__name__)

KMA = "https://apis.data.go.kr/1360000/VilageFcstInfoService_2.0"
AIR = "https://apis.data.go.kr/B552584/ArpltnInforInqireSvc"
STATIONS = "https://apis.data.go.kr/B552584/MsrstnInfoInqireSvc/getMsrstnList"
TIMEOUT_SEC = 4.0

# 강수 형태(PTY) → (상태, 아이콘)
PTY = {1: ("비", "rain"), 2: ("비/눈", "rain"), 3: ("눈", "snow"), 5: ("빗방울", "rain"), 6: ("빗방울/눈날림", "rain"), 7: ("눈날림", "snow")}
# 하늘 상태(SKY) → (상태, 아이콘)
SKY = {1: ("맑음", "clear"), 3: ("구름 많음", "partly"), 4: ("흐림", "cloud")}


def service_key(settings: Settings) -> str:
    """포털에서 복사한 Encoding 키(%2F …)든 Decoding 키든 받는다. httpx 가 다시 인코딩하므로 풀어서 쓴다."""
    return unquote(settings.data_go_kr_key.strip())


def to_grid(lat: float, lon: float) -> tuple[int, int]:
    """위경도 → 기상청 격자 (nx, ny). 기상청 공개 람베르트 정각원추 변환식."""
    re, grid = 6371.00877, 5.0
    slat1, slat2, olon, olat = (math.radians(v) for v in (30.0, 60.0, 126.0, 38.0))
    re /= grid
    sn = math.log(math.cos(slat1) / math.cos(slat2)) / math.log(
        math.tan(math.pi * 0.25 + slat2 * 0.5) / math.tan(math.pi * 0.25 + slat1 * 0.5)
    )
    sf = math.tan(math.pi * 0.25 + slat1 * 0.5) ** sn * math.cos(slat1) / sn
    ro = re * sf / math.tan(math.pi * 0.25 + olat * 0.5) ** sn
    ra = re * sf / math.tan(math.pi * 0.25 + math.radians(lat) * 0.5) ** sn
    theta = math.radians(lon) - olon
    theta = (theta + math.pi) % (2 * math.pi) - math.pi
    theta *= sn
    return int(ra * math.sin(theta) + 43 + 0.5), int(ro - ra * math.cos(theta) + 136 + 0.5)


def _items(r: httpx.Response) -> list[dict]:
    """공공데이터포털 JSON 응답에서 item 목록. 오류 응답(키 오류, 한도 초과 등)이면 예외."""
    r.raise_for_status()
    body = r.json()["response"]
    code = body["header"].get("resultCode", "00") if "header" in body else "00"
    if code not in ("00", "0"):
        raise ValueError(f"{body['header'].get('resultMsg')} ({code})")
    items = body["body"].get("items") or []
    return items["item"] if isinstance(items, dict) else items


def _get(c: httpx.Client, url: str, key: str, **params) -> list[dict]:
    try:
        return _items(c.get(url, params={"serviceKey": key, "dataType": "JSON", "returnType": "json", **params}))
    except httpx.HTTPStatusError as e:  # 기본 메시지에는 서비스 키가 든 주소가 들어 있어 로그에 남기지 않는다
        raise ValueError(f"HTTP {e.response.status_code} {url.rsplit('/', 1)[-1]}") from None


def _num(v) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):  # '-' (점검·교정 중) 같은 값
        return None


# ── 기상청 ────────────────────────────────────────────────────
def _ncst_base(now: datetime) -> datetime:
    """초단기실황은 매시 정각 자료가 10분 뒤에 나온다."""
    return (now - timedelta(minutes=10)).replace(minute=0, second=0, microsecond=0)


def _ufcst_base(now: datetime) -> datetime:
    """초단기예보는 매시 30분 자료가 45분 뒤에 나온다."""
    return (now - timedelta(minutes=45)).replace(minute=30, second=0, microsecond=0)


def _vilage_base(now: datetime) -> datetime:
    """오늘 최저·최고가 모두 든 가장 최근 발표: 02시 자료(02:10 이후), 그 전에는 어제 23시 자료."""
    if now.hour * 60 + now.minute >= 2 * 60 + 10:
        return now.replace(hour=2, minute=0, second=0, microsecond=0)
    return (now - timedelta(days=1)).replace(hour=23, minute=0, second=0, microsecond=0)


def fetch_kma(c: httpx.Client, key: str, nx: int, ny: int, now: datetime) -> dict:
    grid = {"nx": nx, "ny": ny, "pageNo": 1}
    nb, ub, vb = _ncst_base(now), _ufcst_base(now), _vilage_base(now)

    def ncst():
        return _get(c, f"{KMA}/getUltraSrtNcst", key, numOfRows=20, base_date=nb.strftime("%Y%m%d"), base_time=nb.strftime("%H00"), **grid)

    def ufcst():
        return _get(c, f"{KMA}/getUltraSrtFcst", key, numOfRows=60, base_date=ub.strftime("%Y%m%d"), base_time=ub.strftime("%H%M"), **grid)

    def vilage():
        return _get(c, f"{KMA}/getVilageFcst", key, numOfRows=1000, base_date=vb.strftime("%Y%m%d"), base_time=vb.strftime("%H00"), **grid)

    with ThreadPoolExecutor(3) as ex:
        f = [ex.submit(ncst), ex.submit(ufcst), ex.submit(vilage)]
    obs = {i["category"]: _num(i["obsrValue"]) for i in f[0].result()}  # 실황이 없으면 날씨 전체를 실패로 본다
    out = {"temp": obs.get("T1H"), "pty": int(obs.get("PTY") or 0), "when": nb}
    if out["temp"] is None:
        raise ValueError("초단기실황에 기온이 없다")
    try:
        first: dict[str, float | None] = {}
        for i in sorted(f[1].result(), key=lambda i: i["fcstDate"] + i["fcstTime"]):
            if i["fcstDate"] + i["fcstTime"] >= now.strftime("%Y%m%d%H00"):
                first.setdefault(i["category"], _num(i["fcstValue"]))
        out["sky"] = int(first["SKY"]) if first.get("SKY") is not None else None
        out["lgt"] = (first.get("LGT") or 0) > 0
    except (httpx.HTTPError, OSError, ValueError, KeyError) as e:
        log.warning("KMA ultra-short forecast failed: %s", e)
    try:
        today = now.strftime("%Y%m%d")
        for i in f[2].result():
            if i["fcstDate"] == today and i["category"] in ("TMN", "TMX"):
                out[i["category"]] = _num(i["fcstValue"])
    except (httpx.HTTPError, OSError, ValueError, KeyError) as e:
        log.warning("KMA short forecast failed: %s", e)
    return out


# ── 에어코리아 ────────────────────────────────────────────────
@lru_cache(maxsize=1)
def _all_stations(key: str) -> tuple[tuple[str, float, float], ...]:
    """(측정소 이름, 위도, 경도). 측정소정보 서비스에서 한 번만 받는다."""
    with httpx.Client(timeout=10.0) as c:
        items = _get(c, STATIONS, key, numOfRows=1000, pageNo=1)
    out = []
    for i in items:
        a, b = _num(i.get("dmX")), _num(i.get("dmY"))
        if a is None or b is None:
            continue
        lat, lon = (a, b) if a < b else (b, a)  # 위도(30대) < 경도(120대)라 순서가 뒤바뀌어도 맞춘다
        out.append((i["stationName"], lat, lon))
    return tuple(out)


def nearest_station(key: str, lat: float, lon: float) -> str:
    stations = _all_stations(key)
    if not stations:
        raise ValueError("측정소 목록이 비어 있다")
    k = math.cos(math.radians(lat))
    return min(stations, key=lambda s: (s[1] - lat) ** 2 + ((s[2] - lon) * k) ** 2)[0]


def station_name(settings: Settings) -> str:
    return settings.air_station.strip() or nearest_station(service_key(settings), settings.weather_lat, settings.weather_lon)


def fetch_air(c: httpx.Client, key: str, station: str) -> dict:
    items = _get(c, f"{AIR}/getMsrstnAcctoRltmMesureDnsty", key, numOfRows=6, pageNo=1, stationName=station, dataTerm="DAILY", ver="1.3")
    out = {}
    for field, name in (("pm10Value", "pm10"), ("pm25Value", "pm25")):  # 최신 순. 값이 비어 있으면 그 전 시각 값
        v = next((_num(i.get(field)) for i in items if _num(i.get(field)) is not None), None)
        out[name] = None if v is None else round(v)
    return out


# ── 합치기 ────────────────────────────────────────────────────
def build(kma: dict, air: dict | None):
    from .weather import WeatherData  # 순환 import 방지

    temp = round(kma["temp"])
    if kma["pty"] in PTY:
        cond, icon = PTY[kma["pty"]]
    elif kma.get("lgt"):
        cond, icon = "뇌우", "storm"
    else:
        cond, icon = SKY.get(kma.get("sky"), ("", "cloud"))
    lo = round(kma["TMN"]) if kma.get("TMN") is not None else temp
    hi = round(kma["TMX"]) if kma.get("TMX") is not None else temp
    air = air or {}
    return WeatherData(
        temp=temp, lo=min(lo, temp), hi=max(hi, temp), cond=cond, icon=icon,
        pm10=air.get("pm10"), pm25=air.get("pm25"),
        when=kma["when"].strftime("%Y/%m/%d %H:00 기준"),
    )


def fetch(settings: Settings):
    key = service_key(settings)
    now = datetime.now(ZoneInfo(settings.tz)).replace(tzinfo=None)
    nx, ny = to_grid(settings.weather_lat, settings.weather_lon)
    with httpx.Client(timeout=TIMEOUT_SEC) as c, ThreadPoolExecutor(2) as ex:
        kma = ex.submit(fetch_kma, c, key, nx, ny, now)
        air = ex.submit(lambda: fetch_air(c, key, station_name(settings)))
        try:  # 미세먼지만 실패해도 날씨는 보여 준다
            a = air.result()
        except (httpx.HTTPError, OSError, ValueError, KeyError) as e:
            log.warning("air quality fetch failed: %s", e)
            a = None
        return build(kma.result(), a)
