from .conftest import make_image


def test_pages_redirect_to_login_when_anonymous(client):
    for path in ["/", "/device", "/photos/abc/edit"]:
        r = client.get(path, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/login"
    assert client.get("/login").status_code == 200


def test_pages_render_when_logged_in(admin, upload):
    for path in ["/", "/device"]:
        r = admin.get(path)
        assert r.status_code == 200 and "text/html" in r.headers["content-type"]
    assert admin.get("/login", follow_redirects=False).status_code == 303

    pid = upload(make_image()).json()[0]["id"]
    r = admin.get(f"/photos/{pid}/edit")
    assert r.status_code == 200 and f'data-photo-id="{pid}"' in r.text


def test_device_page_shows_lan_frame_url(admin, monkeypatch):
    from app.config import get_settings

    assert 'data-frame-url="http://&lt;NAS의 IP&gt;:8000/api/v1/device/frame"' in admin.get("/device").text
    monkeypatch.setenv("LAN_BASE_URL", "http://192.168.0.10:8800/")  # 끝의 슬래시는 정리된다
    get_settings.cache_clear()
    assert 'data-frame-url="http://192.168.0.10:8800/api/v1/device/frame"' in admin.get("/device").text


def test_edit_unknown_photo_redirects_home(admin):
    r = admin.get("/photos/nope/edit", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/"


def test_static_assets_served(client):
    for path in ["/static/css/app.css", "/static/js/app.js", "/static/vendor/cropper.min.js"]:
        assert client.get(path).status_code == 200
