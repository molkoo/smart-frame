"""매트 창 배치 + 날씨 띠 (layout / weather / weatherstrip / 기기 응답 합성)."""

from dataclasses import replace

import numpy as np
import pytest
from PIL import Image

from app.config import Settings, get_settings
from app.services import imaging, layout, palette, weather, weatherstrip

from .conftest import make_image
from .test_device import add_ready_photo, auth, device_client, make_device

WHITE = palette.NAMES.index("white")

FAKE = weather.WeatherData(temp=18, lo=9, hi=21, cond="맑음", icon="clear", pm10=32, pm25=14, when="2026/10/23 14:00 기준")


def cfg(**kw) -> Settings:
    base = dict(frame_mm="127x177.8", mat_mm=20.0, weather_enabled=True, weather_area_mm=25.0)
    return Settings(_env_file=None, **{**base, **kw})


# ── 배치 ──────────────────────────────────────────────────────
def test_layout_5x7_with_20mm_mat_and_weather():
    lay = layout.compute(cfg())
    assert lay.window[2:] == (426, 675)  # 86.9 x 137.7 mm
    x, y, w, h = lay.window
    assert (x, y) == ((480 - 426) // 2, (800 - 675) // 2)
    sx, sy, sw, sh = lay.strip
    assert (sx, sw, sh) == (x, 426, 123)  # 25mm
    px, py, pw, ph = lay.photo
    assert py == y and ph + layout.STRIP_GAP + sh == h  # 사진 + 여백 + 날씨 = 창
    assert abs(pw / ph - 3 / 4) < 0.01
    assert px >= x and px + pw <= x + w  # 사진은 창 안


def test_layout_without_mat_or_weather_is_full_panel():
    lay = layout.compute(cfg(frame_mm="", weather_enabled=False))
    assert lay.window == lay.photo == (0, 0, 480, 800) and lay.strip is None
    assert abs(lay.photo_ratio - 0.6) < 1e-9


def test_layout_weather_without_room_is_dropped():
    lay = layout.compute(cfg(weather_area_mm=200.0))
    assert lay.strip is None and lay.photo == lay.window


# ── 렌더: 영역 밖은 흰색 ──────────────────────────────────────
@pytest.mark.parametrize("dither", [imaging.DITHER_COMMERCIAL, imaging.DITHER_RGB_FS])
def test_render_rect_pads_white(dither):
    rng = np.random.default_rng(1)
    img = Image.fromarray(rng.integers(0, 256, (500, 400, 3), dtype=np.uint8))
    rect = layout.compute(cfg()).photo
    idx = imaging.render_indices(img, imaging.RenderParams(dither=dither, rect=rect))
    assert idx.shape == (800, 480)
    x, y, w, h = rect
    mask = np.ones(idx.shape, bool)
    mask[y : y + h, x : x + w] = False
    assert (idx[mask] == WHITE).all()
    assert len(np.unique(idx[~mask])) > 2


# ── 날씨 해석 ─────────────────────────────────────────────────
def test_grade_boundaries_follow_korean_standard():
    assert [weather.grade(v, weather.PM10_CUTS) for v in (30, 31, 80, 81, 150, 151)] == [0, 1, 1, 2, 2, 3]
    assert [weather.grade(v, weather.PM25_CUTS) for v in (15, 16, 35, 36, 75, 76)] == [0, 1, 1, 2, 2, 3]


def test_parse_open_meteo_response():
    fc = {
        "current": {"time": "2026-10-26T11:00", "temperature_2m": 16.6, "weather_code": 3},
        "daily": {"temperature_2m_max": [19.2], "temperature_2m_min": [13.5]},
    }
    air = {"current": {"pm10": 20.5, "pm2_5": 16.4}}
    d = weather.parse(fc, air)
    assert (d.temp, d.lo, d.hi, d.cond, d.icon, d.pm10, d.pm25) == (17, 14, 19, "흐림", "cloud", 20, 16)
    assert d.when == "2026/10/26 11:00 기준"
    assert weather.parse(fc, None).pm10 is None  # 대기질 실패해도 날씨는 나온다


def test_get_weather_caches_and_survives_failure(monkeypatch):
    weather.reset_cache()
    calls = []

    def fake_fetch(_s):
        calls.append(1)
        if len(calls) > 1:
            raise OSError("down")
        return FAKE

    monkeypatch.setattr(weather, "fetch", fake_fetch)
    s = cfg(weather_refresh_min=0)  # 항상 오래된 것으로 취급
    assert weather.get_weather(s) == FAKE
    assert weather.get_weather(s) == FAKE  # 실패해도 이전 값 유지
    assert weather.get_weather(s) == FAKE and len(calls) == 2  # 실패 직후에는 재시도하지 않는다
    assert weather.get_weather(cfg(weather_enabled=False)) is None
    weather.reset_cache()


# ── 띠 그리기 ─────────────────────────────────────────────────
@pytest.mark.parametrize("icon", ["clear", "partly", "cloud", "fog", "rain", "snow", "storm"])
def test_strip_draws_every_icon_in_six_colors(icon):
    idx = weatherstrip.render(replace(FAKE, icon=icon), 426, 123)
    assert idx.shape == (123, 426) and idx.max() < 6
    assert (idx != WHITE).mean() > 0.05  # 뭔가 그려졌다


def test_strip_handles_missing_dust_and_worst_grade():
    weatherstrip.render(replace(FAKE, pm10=None, pm25=None), 426, 123)
    idx = weatherstrip.render(replace(FAKE, pm10=200, pm25=90), 426, 123)
    assert palette.NAMES.index("red") in np.unique(idx)  # 매우나쁨은 빨강


def test_compose_only_changes_strip():
    s = cfg()
    layer = np.full((800, 480), 3, np.uint8)
    from app.services import photos

    out = photos.compose(s, layer, FAKE)
    x, y, w, h = layout.compute(s).strip
    keep = np.ones(out.shape, bool)
    keep[y : y + h, x : x + w] = False
    assert (out[keep] == 3).all() and (out[~keep] != 3).any()
    assert photos.compose(s, layer, None) is layer  # 날씨 값이 없으면 그대로


# ── 기기 응답 ─────────────────────────────────────────────────
@pytest.fixture
def mat_env(settings_env, monkeypatch):
    monkeypatch.setenv("FRAME_MM", "127x177.8")
    monkeypatch.setenv("WEATHER_ENABLED", "true")
    weather.reset_cache()
    state = {"data": FAKE}
    monkeypatch.setattr(weather, "fetch", lambda _s: state["data"])
    get_settings.cache_clear()
    yield state
    weather.reset_cache()
    get_settings.cache_clear()


def test_device_frame_gets_current_weather_strip(mat_env, admin, client, settings_env):
    photo = add_ready_photo(admin)
    assert photo["crop_ratio"] == pytest.approx(layout.compute(cfg()).photo_ratio)
    assert (settings_env / "rendered" / f"{photo['id']}.idx.npz").exists()
    token = make_device(admin)["token"]
    anon = device_client(client)

    r = anon.get("/api/v1/device/frame", headers=auth(token))
    assert r.status_code == 200 and len(r.content) == 192_000
    again = anon.get("/api/v1/device/frame", headers=auth(token, **{"If-None-Match": r.headers["etag"]}))
    assert again.status_code == 304  # 같은 사진 + 같은 날씨 → 갱신 생략

    weather.reset_cache()
    mat_env["data"] = replace(FAKE, temp=5, when="2026/10/23 15:00 기준")  # 날씨가 바뀜
    new = anon.get("/api/v1/device/frame", headers=auth(token, **{"If-None-Match": r.headers["etag"]}))
    assert new.status_code == 200 and new.headers["etag"] != r.headers["etag"] and new.content != r.content


def test_device_frame_without_weather_serves_stored_frame(mat_env, admin, client):
    add_ready_photo(admin)
    token = make_device(admin)["token"]
    mat_env["data"] = None
    weather.reset_cache()

    def boom(_s):
        raise OSError("offline")

    weather.fetch = boom  # monkeypatch 가 되돌려 준다
    r = device_client(client).get("/api/v1/device/frame", headers=auth(token))
    assert r.status_code == 200 and len(r.content) == 192_000


def test_crop_ratio_is_enforced_with_mat(mat_env, admin):
    p = admin.post("/api/v1/photos", files=[("files", ("a.png", make_image(), "image/png"))]).json()[0]
    ok = admin.put(f"/api/v1/photos/{p['id']}/render", json={"crop": p["crop"]})
    assert ok.status_code == 200
    bad = admin.put(f"/api/v1/photos/{p['id']}/render", json={"crop": {"x": 0.1, "y": 0.0, "w": 0.6, "h": 1.0}})
    assert bad.status_code == 400


# ── 공공데이터포털 (기상청 + 에어코리아) ───────────────────────
def _mock_client(handler) -> "httpx.Client":
    import httpx

    return httpx.Client(transport=httpx.MockTransport(handler))


def _ok(items):
    import httpx

    return httpx.Response(200, json={"response": {"header": {"resultCode": "00"}, "body": {"items": items}}})


def test_kma_grid_matches_known_cities():
    from app.services import publicdata

    assert publicdata.to_grid(37.5665, 126.9780) == (60, 127)  # 서울시청
    assert publicdata.to_grid(35.1796, 129.0756) == (98, 76)  # 부산


def test_service_key_accepts_encoded_form():
    from app.services import publicdata

    assert publicdata.service_key(cfg(data_go_kr_key=" ab%2Fc%3D%3D ")) == "ab/c=="


def test_kma_base_times():
    from datetime import datetime

    from app.services import publicdata as p

    n = datetime(2026, 10, 26, 13, 5)
    assert p._ncst_base(n) == datetime(2026, 10, 26, 12, 0)  # 13:10 이전엔 12시 자료
    assert p._ufcst_base(n) == datetime(2026, 10, 26, 12, 30)
    assert p._vilage_base(n) == datetime(2026, 10, 26, 2, 0)
    assert p._vilage_base(datetime(2026, 10, 26, 1, 0)) == datetime(2026, 10, 25, 23, 0)


@pytest.mark.parametrize(
    "kma,expect",
    [
        ({"pty": 0, "sky": 1}, ("맑음", "clear")),
        ({"pty": 0, "sky": 3}, ("구름 많음", "partly")),
        ({"pty": 0, "sky": 4}, ("흐림", "cloud")),
        ({"pty": 0, "sky": 4, "lgt": True}, ("뇌우", "storm")),
        ({"pty": 1, "sky": 4}, ("비", "rain")),
        ({"pty": 3, "sky": 4}, ("눈", "snow")),
        ({"pty": 0}, ("", "cloud")),  # 초단기예보를 못 받았을 때
    ],
)
def test_kma_condition_mapping(kma, expect):
    from datetime import datetime

    from app.services import publicdata

    d = publicdata.build({"temp": 18.6, "when": datetime(2026, 10, 26, 13), "TMN": 12.0, "TMX": 22.0, **kma}, {"pm10": 20, "pm25": None})
    assert (d.cond, d.icon) == expect
    assert (d.temp, d.lo, d.hi, d.pm10, d.pm25, d.when) == (19, 12, 22, 20, None, "2026/10/26 13:00 기준")


def test_kma_build_without_minmax_uses_current_temp():
    from datetime import datetime

    from app.services import publicdata

    d = publicdata.build({"temp": 5.2, "pty": 0, "sky": 1, "when": datetime(2026, 1, 1, 7), "TMX": 3.0}, None)
    assert (d.lo, d.hi, d.pm10) == (5, 5, None)  # 최고가 현재보다 낮게 오면 현재 기온으로 맞춘다


def test_air_takes_latest_valid_value_per_field():
    from app.services import publicdata

    items = [{"pm10Value": "-", "pm25Value": "9"}, {"pm10Value": "21", "pm25Value": "7"}]
    assert publicdata.fetch_air(_mock_client(lambda r: _ok(items)), "k", "당동") == {"pm10": 21, "pm25": 9}


def test_nearest_station_by_coordinates(monkeypatch):
    from app.services import publicdata

    st = (("먼곳", 35.1, 129.0), ("당동", 37.35, 126.95), ("종로구", 37.57, 127.0))
    monkeypatch.setattr(publicdata, "_all_stations", lambda key: st)
    assert publicdata.nearest_station("k", 37.3447, 126.9683) == "당동"
    assert publicdata.station_name(cfg(air_station="산본동")) == "산본동"  # 이름을 직접 주면 그대로


def test_api_error_does_not_leak_service_key():
    import httpx

    from app.services import publicdata

    c = _mock_client(lambda r: httpx.Response(403, json={}))
    with pytest.raises(ValueError) as e:
        publicdata.fetch_air(c, "SECRET-KEY", "당동")
    assert "SECRET-KEY" not in str(e.value) and "403" in str(e.value)


def test_fetch_uses_public_data_only_with_key(monkeypatch):
    from app.services import publicdata

    monkeypatch.setattr(weather, "fetch_open_meteo", lambda s: "open-meteo")
    monkeypatch.setattr(publicdata, "fetch", lambda s: "kma")
    assert weather.fetch(cfg()) == "open-meteo"
    assert weather.fetch(cfg(data_go_kr_key="k")) == "kma"
