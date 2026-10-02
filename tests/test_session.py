"""로그인 쿠키의 Secure 속성: HTTPS(프록시)로 들어온 요청에만 붙고, 내부망 HTTP 직접 접속에서는 붙지 않는다."""

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from app.session import AutoSecureSessionMiddleware, is_https

from .conftest import PASSWORD


def set_cookie(r) -> str:
    return r.headers["set-cookie"].lower()


def login(client, **headers):
    return client.post("/api/v1/auth/login", json={"password": PASSWORD}, headers=headers)


def cookie_of(r) -> str:
    """로그인 응답의 세션 쿠키를 'session=...' 로 뽑는다. Secure 쿠키는 http 테스트 클라이언트가 (브라우저처럼) 보내지 않으므로
    HTTPS 접속을 흉내 내려고 Cookie 헤더로 직접 실어 보낸다."""
    return r.headers["set-cookie"].split(";")[0]


def test_http_login_has_no_secure_flag_so_lan_login_works(client):
    """http://<NAS IP>:8800 으로 직접 접속: Secure 가 없어야 브라우저가 쿠키를 저장한다."""
    c = set_cookie(login(client))
    assert "httponly" in c and "samesite=lax" in c and "secure" not in c


def test_https_via_proxy_login_has_secure_flag(client):
    """NPM 을 거친 HTTPS 요청(X-Forwarded-Proto: https): Secure 가 붙어야 한다."""
    assert "secure" in set_cookie(login(client, **{"X-Forwarded-Proto": "https"}))
    assert "secure" in set_cookie(login(client, **{"X-Forwarded-Proto": "HTTPS, http"}))  # 프록시가 여러 단이어도 첫 값 기준
    assert "secure" not in set_cookie(login(client, **{"X-Forwarded-Proto": "http"}))


def test_session_works_across_both_kinds_of_requests(client):
    """어느 쪽에서 발급했든 같은 키로 서명되므로 서로의 쿠키를 읽을 수 있다 (두 경로를 섞어 써도 로그인 유지)."""
    secure_cookie = cookie_of(login(client, **{"X-Forwarded-Proto": "https"}))
    client.cookies.clear()
    plain_cookie = cookie_of(login(client))
    client.cookies.clear()
    https = {"X-Forwarded-Proto": "https"}
    assert client.get("/api/v1/auth/me", headers={"Cookie": secure_cookie}).status_code == 200  # HTTPS 쿠키로 HTTP 요청
    assert client.get("/api/v1/auth/me", headers={"Cookie": plain_cookie, **https}).status_code == 200  # HTTP 쿠키로 HTTPS 요청
    assert client.get("/api/v1/auth/me", headers={"Cookie": "session=forged"}).status_code == 401  # 위조된 쿠키는 거부


def test_logout_cookie_follows_the_same_rule(client):
    https = {"X-Forwarded-Proto": "https"}
    cookie = cookie_of(login(client, **https))
    client.cookies.clear()
    out = client.post("/api/v1/auth/logout", headers={"Cookie": cookie, **https})
    assert "secure" in set_cookie(out)  # HTTPS 에서 지우는 쿠키도 Secure
    client.cookies.clear()
    cookie = cookie_of(login(client))
    client.cookies.clear()
    assert "secure" not in set_cookie(client.post("/api/v1/auth/logout", headers={"Cookie": cookie}))


def make_app(secure):
    app = FastAPI()
    app.add_middleware(AutoSecureSessionMiddleware, secure=secure, secret_key="k", same_site="lax")

    @app.get("/set")
    def set_(request: Request):
        request.session["a"] = 1
        return {}

    return TestClient(app)


@pytest.mark.parametrize("secure,proto,expected", [
    (None, None, False), (None, "https", True),   # 기본(자동)
    (True, None, True), (True, "https", True),    # 항상 Secure
    (False, None, False), (False, "https", False),  # 항상 끔
])
def test_secure_modes(secure, proto, expected):
    r = make_app(secure).get("/set", headers={"X-Forwarded-Proto": proto} if proto else {})
    assert ("secure" in set_cookie(r)) is expected


def test_is_https_direct_scheme_and_header_spoofing_is_harmless():
    assert is_https({"scheme": "https", "headers": []}) is True
    assert is_https({"scheme": "http", "headers": [(b"x-forwarded-proto", b"https")]}) is True
    assert is_https({"scheme": "http", "headers": [(b"x-forwarded-proto", b"http")]}) is False
    assert is_https({"scheme": "http", "headers": []}) is False
