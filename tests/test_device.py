from fastapi.testclient import TestClient

from .conftest import make_image


def auth(token, **extra):
    return {"Authorization": f"Bearer {token}", **extra}


def make_device(admin, **patch):
    d = admin.post("/api/v1/devices", json={"name": "d"}).json()
    if patch:
        admin.patch(f"/api/v1/devices/{d['id']}", json=patch)
    return d


def device_client(client):
    return TestClient(client.app)  # 세션 쿠키가 없는 별도 클라이언트 (실제 ESP32 처럼)


def add_ready_photo(admin, color=(200, 120, 90)):
    r = admin.post("/api/v1/photos", files=[("files", ("a.png", make_image(color=color), "image/png"))], data={"auto_render": "true"})
    assert r.status_code == 201
    return r.json()[0]


# ── 디바이스/토큰 관리 ──────────────────────────────────────────
def test_device_crud(admin):
    dev = admin.post("/api/v1/devices", json={"name": "거실"}).json()
    assert dev["refresh_times"] == ["07:00", "18:00"] and len(dev["token"]) > 20

    listed = admin.get("/api/v1/devices").json()
    assert len(listed) == 1 and "token" not in listed[0] and "token_hash" not in listed[0]

    patched = admin.patch(f"/api/v1/devices/{dev['id']}", json={"refresh_times": ["18:00", "07:00", "07:00"]}).json()
    assert patched["refresh_times"] == ["07:00", "18:00"]
    assert admin.patch(f"/api/v1/devices/{dev['id']}", json={"refresh_times": ["25:00"]}).status_code == 422
    assert admin.patch("/api/v1/devices/nope", json={"name": "x"}).status_code == 404


def test_frame_requires_valid_token(admin, client):
    token = make_device(admin, test_pattern=True)["token"]
    anon = device_client(client)
    assert anon.get("/api/v1/device/frame").status_code == 401
    assert anon.get("/api/v1/device/frame", headers=auth("wrong")).status_code == 401
    assert anon.get("/api/v1/device/frame", headers=auth(token)).status_code == 200


def test_reissued_token_invalidates_old(admin, client):
    d = make_device(admin, test_pattern=True)
    new = admin.post(f"/api/v1/devices/{d['id']}/token").json()["token"]
    anon = device_client(client)
    assert anon.get("/api/v1/device/frame", headers=auth(d["token"])).status_code == 401
    assert anon.get("/api/v1/device/frame", headers=auth(new)).status_code == 200


def test_device_api_hidden_behind_reverse_proxy(admin, client, monkeypatch):
    token = make_device(admin, test_pattern=True)["token"]
    anon = device_client(client)
    via_proxy = auth(token, **{"X-Forwarded-For": "203.0.113.7"})
    r = anon.get("/api/v1/device/frame", headers=via_proxy)
    assert r.status_code == 404 and r.json()["error"]["code"] == "NOT_FOUND"  # 올바른 토큰이어도 숨긴다
    assert anon.get("/api/v1/device/frame", headers=auth(token)).status_code == 200  # LAN 직접 접속은 정상

    from app.config import get_settings

    monkeypatch.setenv("DEVICE_LAN_ONLY", "false")  # 필요하면 끌 수 있다
    get_settings.cache_clear()
    assert anon.get("/api/v1/device/frame", headers=via_proxy).status_code == 200


# ── 사진 제공 ───────────────────────────────────────────────────
def test_204_when_no_photos(admin, client):
    token = make_device(admin)["token"]
    r = device_client(client).get("/api/v1/device/frame", headers=auth(token))
    assert r.status_code == 204 and r.content == b""
    assert int(r.headers["x-sleep-seconds"]) >= 60  # 사진이 없어도 다음 시각은 안내


def test_200_serves_rendered_frame_with_headers(admin, client):
    photo = add_ready_photo(admin)
    token = make_device(admin)["token"]
    r = device_client(client).get("/api/v1/device/frame", headers=auth(token))
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/octet-stream"
    assert len(r.content) == 192_000 and r.headers["content-length"] == "192000"
    assert r.headers["etag"] == f'"{photo["etag"]}"'
    assert r.headers["x-photo-id"] == photo["id"]
    assert int(r.headers["x-server-time"]) > 1_700_000_000
    assert 60 <= int(r.headers["x-sleep-seconds"]) <= 24 * 3600 + 60
    # 서버가 저장한 frame.bin 과 바이트가 같아야 한다
    assert r.content == admin.get(f"/api/v1/photos/{photo['id']}/frame.bin").content


def test_304_when_client_already_shows_it(admin, client):
    photo = add_ready_photo(admin)
    token = make_device(admin)["token"]
    anon = device_client(client)
    for inm in (f'"{photo["etag"]}"', photo["etag"], f'W/"{photo["etag"]}"'):
        r = anon.get("/api/v1/device/frame", headers=auth(token, **{"If-None-Match": inm}))
        assert r.status_code == 304 and r.content == b""
        assert r.headers["etag"] == f'"{photo["etag"]}"' and "x-sleep-seconds" in r.headers
    r = anon.get("/api/v1/device/frame", headers=auth(token, **{"If-None-Match": '"stale"'}))
    assert r.status_code == 200 and len(r.content) == 192_000


def test_retry_guard_then_rotation(admin, client, monkeypatch):
    photos = [add_ready_photo(admin, color=(40 * i + 20, 90, 160)) for i in range(3)]
    token = make_device(admin)["token"]
    anon = device_client(client)

    first = anon.get("/api/v1/device/frame", headers=auth(token)).headers["x-photo-id"]
    again = anon.get("/api/v1/device/frame", headers=auth(token)).headers["x-photo-id"]
    assert first == again  # 10분 안 재호출 → 같은 사진

    monkeypatch.setenv("MIN_ADVANCE_SEC", "0")
    from app.config import get_settings
    get_settings.cache_clear()
    seen = [anon.get("/api/v1/device/frame", headers=auth(token)).headers["x-photo-id"] for _ in range(2)]
    assert {first, *seen} == {p["id"] for p in photos}  # 3장이 한 바퀴에 한 번씩


def test_disabled_and_deleted_photos_are_skipped(admin, client, monkeypatch):
    keep = add_ready_photo(admin)
    hidden = add_ready_photo(admin, color=(10, 10, 10))
    gone = add_ready_photo(admin, color=(250, 250, 250))
    admin.patch(f"/api/v1/photos/{hidden['id']}", json={"enabled": False})
    admin.delete(f"/api/v1/photos/{gone['id']}")
    monkeypatch.setenv("MIN_ADVANCE_SEC", "0")
    from app.config import get_settings
    get_settings.cache_clear()
    token = make_device(admin)["token"]
    ids = {device_client(client).get("/api/v1/device/frame", headers=auth(token)).headers["x-photo-id"] for _ in range(4)}
    assert ids == {keep["id"]}


def test_reedited_photo_gets_new_etag_and_resends(admin, client):
    photo = add_ready_photo(admin)
    token = make_device(admin)["token"]
    anon = device_client(client)
    old = anon.get("/api/v1/device/frame", headers=auth(token)).headers["etag"]
    admin.put(f"/api/v1/photos/{photo['id']}/render", json={"saturation": 2.0, "dither": "rgb_fs"})
    r = anon.get("/api/v1/device/frame", headers=auth(token, **{"If-None-Match": old}))
    assert r.status_code == 200 and r.headers["etag"] != old  # 가드 시간 안이어도 같은 사진의 새 렌더가 내려간다


# ── 테스트 패턴 / 텔레메트리 ────────────────────────────────────
def test_test_pattern_mode(admin, client):
    add_ready_photo(admin)
    token = make_device(admin, test_pattern=True)["token"]
    anon = device_client(client)
    r = anon.get("/api/v1/device/frame", headers=auth(token))
    assert r.status_code == 200 and len(r.content) == 192_000 and r.headers["x-photo-id"] == "test-pattern"
    again = anon.get("/api/v1/device/frame", headers=auth(token, **{"If-None-Match": r.headers["etag"]}))
    assert again.status_code == 304  # 컬러바도 ETag 로 중복 전송을 피한다


def test_telemetry_and_displayed_etag_recorded(admin, client):
    add_ready_photo(admin)
    d = make_device(admin)
    device_client(client).get(
        "/api/v1/device/frame",
        headers=auth(d["token"], **{"X-Battery-Mv": "3987", "X-Rssi": "-61", "X-Fw-Version": "1.0.2", "If-None-Match": '"abc123"'}),
    )
    [seen] = admin.get("/api/v1/devices").json()
    assert (seen["battery_mv"], seen["rssi"], seen["fw_version"]) == (3987, -61, "1.0.2")
    assert seen["displayed_etag"] == "abc123" and seen["last_seen_at"] is not None


def test_missing_frame_file_is_reported(admin, client, settings_env):
    photo = add_ready_photo(admin)
    (settings_env / "rendered" / f"{photo['id']}.bin").unlink()
    token = make_device(admin)["token"]
    r = device_client(client).get("/api/v1/device/frame", headers=auth(token))
    assert r.status_code == 500 and r.json()["error"]["code"] == "FRAME_MISSING"
