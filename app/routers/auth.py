import time

from fastapi import APIRouter, Depends, Request

from ..errors import ApiError
from ..schemas import LoginIn
from ..security import (
    SettingsDep, check_origin, client_ip, login_limiter, require_admin, verify_password,
)

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


@router.post("/login")
def login(body: LoginIn, request: Request, settings: SettingsDep):
    check_origin(request)
    ip = client_ip(request)
    login_limiter.check(ip)
    if not settings.admin_password_hash:
        raise ApiError(503, "LOGIN_DISABLED", "ADMIN_PASSWORD_HASH is not configured")
    if not verify_password(settings.admin_password_hash, body.password):
        login_limiter.fail(ip, settings)
        time.sleep(settings.login_fail_delay_sec)
        raise ApiError(401, "INVALID_CREDENTIALS", "wrong password")
    login_limiter.success(ip)
    request.session.clear()
    request.session["admin"] = True
    return {"ok": True}


@router.post("/logout")
def logout(request: Request):
    check_origin(request)
    request.session.clear()
    return {"ok": True}


@router.get("/me", dependencies=[Depends(require_admin)])
def me():
    return {"admin": True}
