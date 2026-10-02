"""요청별로 Secure 쿠키 여부를 정하는 세션 미들웨어.

Starlette 의 SessionMiddleware 는 Secure 속성을 시작할 때 한 번만 정한다. 그런데 이 서버는 두 방식으로 접속된다.
  - 외부: NPM(HTTPS) → 앱. 쿠키는 Secure 여야 한다.
  - 내부망: http://<NAS IP>:8800 으로 직접. Secure 쿠키는 HTTP 로는 브라우저가 저장하지 않아 로그인이 풀린다.
그래서 같은 키·같은 만료로 설정한 SessionMiddleware 를 Secure 있음/없음 두 개 만들고, 요청이 HTTPS 인지 보고 고른다.
두 인스턴스는 서명 방식이 같아서 어느 쪽이 발급한 쿠키든 읽을 수 있다.
"""

from starlette.middleware.sessions import SessionMiddleware
from starlette.types import ASGIApp, Receive, Scope, Send


def is_https(scope: Scope) -> bool:
    """직접 HTTPS 이거나, 리버스 프록시가 X-Forwarded-Proto: https 를 붙인 요청.

    프록시 신뢰 목록(FORWARDED_ALLOW_IPS)과 무관하게 헤더를 직접 본다. 이 값은 쿠키에 Secure 를 붙일지만 정하고,
    클라이언트가 위조해도 자기 쿠키의 속성만 바뀔 뿐이라 보안상 영향이 없다.
    """
    if scope.get("scheme") in ("https", "wss"):
        return True
    for name, value in scope.get("headers", []):
        if name == b"x-forwarded-proto":
            return value.split(b",")[0].strip().lower() == b"https"
    return False


class AutoSecureSessionMiddleware:
    """secure=None: 요청이 HTTPS 일 때만 Secure / True: 항상 / False: 항상 끔."""

    def __init__(self, app: ASGIApp, *, secure: bool | None = None, **session_kwargs) -> None:
        self.secure = secure
        self._with_secure = SessionMiddleware(app, https_only=True, **session_kwargs)
        self._without_secure = SessionMiddleware(app, https_only=False, **session_kwargs)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self._without_secure(scope, receive, send)
            return
        use_secure = self.secure if self.secure is not None else is_https(scope)
        await (self._with_secure if use_secure else self._without_secure)(scope, receive, send)
