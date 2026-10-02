import hashlib
import secrets
import time
from typing import Annotated
from urllib.parse import urlsplit

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import Depends, Header, Request
from sqlalchemy import select

from .config import Settings, get_settings
from .db import DbSession
from .errors import ApiError
from .models import Device

_hasher = PasswordHasher()
_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


# ── 관리자 비밀번호 ────────────────────────────────────────────
def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


class LoginLimiter:
    """IP당 연속 실패 N회 → M분 잠금 (메모리, 단일 워커 전제)."""

    def __init__(self) -> None:
        self._state: dict[str, list[float]] = {}  # ip -> [실패 횟수, 잠금 해제 시각(monotonic)]

    def check(self, ip: str) -> None:
        _, locked_until = self._state.get(ip, [0, 0.0])
        remaining = locked_until - time.monotonic()
        if remaining > 0:
            raise ApiError(
                429, "TOO_MANY_ATTEMPTS", "too many failed logins",
                headers={"Retry-After": str(int(remaining) + 1)},
            )

    def fail(self, ip: str, settings: Settings) -> None:
        count, _ = self._state.get(ip, [0, 0.0])
        count += 1
        if count >= settings.login_max_failures:
            self._state[ip] = [0, time.monotonic() + settings.login_lock_minutes * 60]
        else:
            self._state[ip] = [count, 0.0]

    def success(self, ip: str) -> None:
        self._state.pop(ip, None)

    def reset(self) -> None:
        self._state.clear()


login_limiter = LoginLimiter()


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


# ── 관리자 세션 / CSRF ─────────────────────────────────────────
def check_origin(request: Request) -> None:
    """상태 변경 요청의 Origin/Referer 호스트가 요청 Host 와 같아야 한다."""
    if request.method in _SAFE_METHODS:
        return
    source = request.headers.get("origin") or request.headers.get("referer")
    if not source:
        return
    # 호스트 이름만 비교한다. 리버스 프록시(nginx $host)는 Host 에서 포트를 빼는데 브라우저의 Origin 에는
    # 비표준 외부 포트(예: :8443)가 붙으므로, netloc 을 그대로 비교하면 정상 요청이 403 이 된다.
    allowed = {_hostname(request.headers.get("host", "")), _hostname(get_settings().public_base_url)}
    if _hostname(source) not in allowed:
        raise ApiError(403, "BAD_ORIGIN", "cross-origin request rejected")


def _hostname(value: str) -> str:
    """'host:port' 또는 전체 URL 에서 소문자 호스트 이름만 뽑는다."""
    return (urlsplit(value if "//" in value else f"//{value}").hostname or "").lower()


def reject_proxied(request: Request, settings: Settings = Depends(get_settings)) -> None:
    """디바이스 API 는 LAN 직접 접속 전용. 리버스 프록시를 거친 요청(X-Forwarded-For 가 붙음)은 404 로 숨긴다."""
    if settings.device_lan_only and request.headers.get("x-forwarded-for"):
        raise ApiError(404, "NOT_FOUND", "not found")


def require_admin(request: Request) -> None:
    if not request.session.get("admin"):
        raise ApiError(401, "UNAUTHORIZED", "login required")
    check_origin(request)


AdminOnly = Depends(require_admin)


# ── 디바이스 토큰 ──────────────────────────────────────────────
def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def new_device_token() -> tuple[str, str]:
    """(평문 토큰, 저장용 해시). 평문은 발급 시 한 번만 보여준다."""
    token = secrets.token_urlsafe(32)
    return token, hash_token(token)


def require_device(
    db: DbSession,
    authorization: Annotated[str | None, Header()] = None,
) -> Device:
    token = (authorization or "").removeprefix("Bearer ").strip()
    device = db.scalar(select(Device).where(Device.token_hash == hash_token(token))) if token else None
    if device is None:
        raise ApiError(401, "UNAUTHORIZED", "invalid device token")
    return device


AuthedDevice = Annotated[Device, Depends(require_device)]
SettingsDep = Annotated[Settings, Depends(get_settings)]
