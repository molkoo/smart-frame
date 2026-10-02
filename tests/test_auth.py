import pytest

from .conftest import PASSWORD


def test_admin_endpoints_require_login(client):
    for method, path in [("get", "/api/v1/photos"), ("get", "/api/v1/devices"), ("get", "/api/v1/auth/me")]:
        r = getattr(client, method)(path)
        assert r.status_code == 401
        assert r.json()["error"]["code"] == "UNAUTHORIZED"


def test_login_logout(client):
    assert client.post("/api/v1/auth/login", json={"password": "wrong"}).status_code == 401
    assert client.post("/api/v1/auth/login", json={"password": PASSWORD}).status_code == 200
    assert client.get("/api/v1/auth/me").status_code == 200
    client.post("/api/v1/auth/logout")
    assert client.get("/api/v1/auth/me").status_code == 401


def test_login_rate_limit(client):
    for _ in range(5):
        assert client.post("/api/v1/auth/login", json={"password": "wrong"}).status_code == 401
    r = client.post("/api/v1/auth/login", json={"password": PASSWORD})  # 올바른 비밀번호도 잠금 중엔 거부
    assert r.status_code == 429
    assert int(r.headers["retry-after"]) > 0


def test_login_disabled_without_hash(client, monkeypatch):
    from app.config import get_settings

    monkeypatch.setenv("ADMIN_PASSWORD_HASH", "")
    get_settings.cache_clear()
    assert client.post("/api/v1/auth/login", json={"password": "x"}).status_code == 503


def test_session_cookie_secure_follows_env_and_override():
    from app.config import Settings

    def secure(**kw):
        s = Settings(_env_file=None, **kw)
        dev = s.env == "development"
        return s.session_cookie_secure if s.session_cookie_secure is not None else not dev

    assert secure(env="development") is False
    assert secure(env="production") is True  # 운영 기본: HTTP 로 접속하면 로그인 쿠키가 저장되지 않는다
    assert secure(env="production", session_cookie_secure=False) is False  # LAN HTTP 관리용 예외
    assert secure(env="development", session_cookie_secure=True) is True


def test_env_example_is_loadable():
    """README 대로 `.env.example` 을 복사해 쓰면 앱이 시작돼야 한다 (빈 값 줄이 설정 파싱을 깨뜨린 적이 있다)."""
    from pathlib import Path

    from app.config import Settings

    s = Settings(_env_file=Path(__file__).resolve().parent.parent / ".env.example")
    assert s.session_cookie_secure is None  # 비워 둔 값은 '지정 안 함'
    assert s.rotation in (90, 270)


@pytest.mark.parametrize("raw,expected", [("", None), ("  ", None), ("false", False), ("true", True), ("0", False)])
def test_session_cookie_secure_accepts_blank_and_booleans(monkeypatch, raw, expected):
    from app.config import Settings

    monkeypatch.setenv("SESSION_COOKIE_SECURE", raw)
    assert Settings(_env_file=None).session_cookie_secure is expected


def test_login_page_explains_cookie_problem():
    """로그인 후 쿠키가 저장되지 않았을 때 원인을 알려주는 문구가 스크립트에 있어야 한다."""
    from pathlib import Path

    js = (Path(__file__).resolve().parent.parent / "app" / "static" / "js" / "login.js").read_text(encoding="utf-8")
    assert "SESSION_COOKIE_SECURE" in js and "/api/v1/auth/me" in js


def test_cross_origin_write_rejected(admin):
    r = admin.post("/api/v1/devices", json={"name": "x"}, headers={"Origin": "https://evil.example"})
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "BAD_ORIGIN"
    ok = admin.post("/api/v1/devices", json={"name": "x"}, headers={"Origin": "http://testserver"})
    assert ok.status_code == 201


def test_origin_check_ignores_port_behind_reverse_proxy(admin):
    """nginx 는 Host 에서 포트를 빼고 브라우저 Origin 에는 외부 포트가 붙는다. 같은 호스트면 통과해야 한다."""
    proxied = {"Host": "frame.example.com", "Origin": "https://frame.example.com:8443"}
    assert admin.post("/api/v1/devices", json={"name": "x"}, headers=proxied).status_code == 201
    # 호스트 이름이 다르면 포트가 같아도 거부 (하위 도메인·접미사 속임수 포함)
    for evil in ("https://evil.example:8443", "https://frame.example.com.evil.example", "https://xframe.example.com"):
        r = admin.post("/api/v1/devices", json={"name": "x"}, headers={"Host": "frame.example.com", "Origin": evil})
        assert r.status_code == 403, evil


def test_origin_check_accepts_public_base_url_host(admin, monkeypatch):
    from app.config import get_settings

    monkeypatch.setenv("PUBLIC_BASE_URL", "https://frame.example.com")
    get_settings.cache_clear()
    r = admin.post("/api/v1/devices", json={"name": "x"}, headers={"Origin": "https://frame.example.com"})
    assert r.status_code == 201  # 프록시가 Host 를 내부 주소로 바꿔 보내도 공개 도메인이면 통과
