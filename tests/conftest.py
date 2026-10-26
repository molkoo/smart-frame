import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import db
from app.config import get_settings
from app.security import hash_password, login_limiter

PASSWORD = "test-password"


@pytest.fixture
def settings_env(tmp_path, monkeypatch):
    """임시 데이터 폴더 + 테스트용 설정. 환경변수가 .env 보다 우선한다."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("ADMIN_PASSWORD_HASH", hash_password(PASSWORD))
    monkeypatch.setenv("SESSION_SECRET", "test-secret")
    monkeypatch.setenv("LOGIN_FAIL_DELAY_SEC", "0")
    monkeypatch.setenv("MAX_UPLOAD_MB", "1")
    monkeypatch.setenv("FRAME_MM", "")  # 기존 테스트는 매트·날씨 없는 전체 화면 3:5 기준
    monkeypatch.setenv("WEATHER_ENABLED", "false")
    get_settings.cache_clear()
    db.reset_engine()
    login_limiter.reset()
    yield tmp_path
    db.reset_engine()
    get_settings.cache_clear()


@pytest.fixture
def client(settings_env):
    from app.main import app

    with TestClient(app) as c:
        yield c


@pytest.fixture
def admin(client):
    r = client.post("/api/v1/auth/login", json={"password": PASSWORD})
    assert r.status_code == 200
    return client


def make_image(size=(900, 600), color=(200, 120, 90), fmt="PNG") -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, fmt)
    return buf.getvalue()


@pytest.fixture
def upload(admin):
    def _upload(data: bytes | None = None, name="a.png", **form):
        data = data if data is not None else make_image()
        return admin.post("/api/v1/photos", files=[("files", (name, data, "image/png"))], data=form)

    return _upload
