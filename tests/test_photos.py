import io

from PIL import Image

from .conftest import make_image

BODY = {"brightness": 1.0, "contrast": 1.05, "saturation": 1.1, "gamma": 1.0, "dither": "floyd_steinberg"}


def test_upload_creates_draft(upload, settings_env):
    r = upload()
    assert r.status_code == 201
    [p] = r.json()
    assert p["status"] == "draft" and p["enabled"] is True and p["etag"] is None
    # 900x600 → 3:5 중앙 크롭: 가로 360px
    assert abs(p["crop"]["w"] * 900 / (p["crop"]["h"] * 600) - 0.6) < 1e-6
    for sub, ext in [("work", "jpg"), ("thumbs", "jpg"), ("originals", "png")]:
        assert (settings_env / sub / f"{p['id']}.{ext}").exists()


def test_upload_rejects_non_image_and_oversize(upload):
    r = upload(b"not an image at all")
    assert r.status_code == 415 and r.json()["error"]["code"] == "UNSUPPORTED_FORMAT"
    r = upload(b"\0" * (1024 * 1024 + 1))  # MAX_UPLOAD_MB=1
    assert r.status_code == 413


def test_upload_rejects_gif_format(upload):
    buf = io.BytesIO()
    Image.new("P", (10, 10)).save(buf, "GIF")
    assert upload(buf.getvalue()).status_code == 415


def test_failed_batch_creates_nothing(admin, settings_env):
    files = [("files", ("a.png", make_image(), "image/png")), ("files", ("b.txt", b"nope", "text/plain"))]
    assert admin.post("/api/v1/photos", files=files).status_code == 415
    assert admin.get("/api/v1/photos").json()["total"] == 0
    assert list((settings_env / "work").glob("*")) == []


def test_heic_upload_keeps_orientation(upload, settings_env):
    """아이폰 HEIC: Orientation=6 인 가로(400x200) 파일은 세로(200x400)로 열려야 한다."""
    import pillow_heif

    pillow_heif.register_heif_opener()
    exif = Image.Exif()
    exif[0x0112] = 6
    buf = io.BytesIO()
    Image.new("RGB", (400, 200), (200, 100, 50)).save(buf, "HEIF", exif=exif.tobytes())

    r = upload(buf.getvalue(), name="IMG_0001.HEIC")
    assert r.status_code == 201
    [p] = r.json()
    assert (p["src_width"], p["src_height"]) == (200, 400)
    assert (settings_env / "originals" / f"{p['id']}.heic").exists()
    assert upload(buf.getvalue(), name="x.heic", auto_render="true").json()[0]["status"] == "ready"


def test_mpo_jpeg_accepted(upload):
    buf = io.BytesIO()
    Image.new("RGB", (300, 200), (10, 20, 30)).save(buf, "MPO")
    assert upload(buf.getvalue(), name="IMG_0002.JPG").status_code == 201


def test_large_jpeg_is_reduced_to_work_size(upload, monkeypatch):
    """큰 JPEG 는 축소해서 디코딩하더라도 긴 변이 work_max_edge 이상이고, 3:5 크롭이 올바르다."""
    monkeypatch.setenv("WORK_MAX_EDGE", "500")
    from app.config import get_settings

    get_settings.cache_clear()
    [p] = upload(make_image((4000, 3000), fmt="JPEG")).json()
    assert max(p["src_width"], p["src_height"]) == 500
    assert abs(p["src_width"] / p["src_height"] - 4 / 3) < 0.01  # 비율 유지
    c = p["crop"]
    assert abs(c["w"] * p["src_width"] / (c["h"] * p["src_height"]) - 0.6) < 0.01


def test_exif_and_alpha_handled(upload):
    buf = io.BytesIO()
    Image.new("RGBA", (500, 800), (255, 0, 0, 0)).save(buf, "PNG")  # 완전 투명 → 흰 배경
    assert upload(buf.getvalue()).status_code == 201


def test_preview_returns_480x800_png(upload, admin):
    pid = upload().json()[0]["id"]
    r = admin.post(f"/api/v1/photos/{pid}/preview", json=BODY)
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    assert Image.open(io.BytesIO(r.content)).size == (480, 800)
    assert admin.get(f"/api/v1/photos/{pid}").json()["status"] == "draft"  # 저장되지 않음


def test_render_saves_frame(upload, admin, settings_env):
    pid = upload().json()[0]["id"]
    r = admin.put(f"/api/v1/photos/{pid}/render", json=BODY)
    assert r.status_code == 200
    p = r.json()
    assert p["status"] == "ready" and len(p["etag"]) == 16
    frame = admin.get(f"/api/v1/photos/{pid}/frame.bin")
    assert frame.status_code == 200 and len(frame.content) == 192_000
    assert admin.get(f"/api/v1/photos/{pid}/preview.png").status_code == 200
    # 같은 입력 → 같은 ETag, 다른 보정 → 다른 ETag
    again = admin.put(f"/api/v1/photos/{pid}/render", json=BODY).json()
    assert again["etag"] == p["etag"]
    changed = admin.put(f"/api/v1/photos/{pid}/render", json={**BODY, "saturation": 2.0}).json()
    assert changed["etag"] != p["etag"] and changed["saturation"] == 2.0


def test_custom_crop_and_validation(upload, admin):
    pid = upload(make_image((1000, 1000))).json()[0]["id"]
    ok = {**BODY, "crop": {"x": 0.1, "y": 0.0, "w": 0.6, "h": 1.0}}  # 600x1000 = 3:5
    assert admin.post(f"/api/v1/photos/{pid}/preview", json=ok).status_code == 200
    bad_ratio = {**BODY, "crop": {"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0}}
    r = admin.post(f"/api/v1/photos/{pid}/preview", json=bad_ratio)
    assert r.status_code == 400 and r.json()["error"]["code"] == "INVALID_CROP"
    out_of_bounds = {**BODY, "crop": {"x": 0.5, "y": 0.0, "w": 0.6, "h": 1.0}}
    assert admin.post(f"/api/v1/photos/{pid}/preview", json=out_of_bounds).status_code == 400
    assert admin.post(f"/api/v1/photos/{pid}/preview", json={**BODY, "saturation": 9}).status_code == 422


def test_frame_not_available_before_render(upload, admin):
    pid = upload().json()[0]["id"]
    assert admin.get(f"/api/v1/photos/{pid}/frame.bin").status_code == 404
    assert admin.get(f"/api/v1/photos/{pid}/unknown.txt").status_code == 404


def test_auto_render(upload):
    r = upload(auto_render="true")
    assert r.json()[0]["status"] == "ready"


def test_list_filter_patch_delete(upload, admin, settings_env):
    ids = [upload().json()[0]["id"] for _ in range(3)]
    admin.put(f"/api/v1/photos/{ids[0]}/render", json=BODY)
    page = admin.get("/api/v1/photos", params={"page_size": 2}).json()
    assert page["total"] == 3 and len(page["items"]) == 2
    assert admin.get("/api/v1/photos", params={"status": "ready"}).json()["total"] == 1

    assert admin.patch(f"/api/v1/photos/{ids[0]}", json={"enabled": False}).json()["enabled"] is False
    assert admin.get("/api/v1/photos", params={"enabled": "false"}).json()["total"] == 1

    assert admin.delete(f"/api/v1/photos/{ids[0]}").status_code == 204
    assert admin.get(f"/api/v1/photos/{ids[0]}").status_code == 404
    leftovers = [f for d in ("work", "thumbs", "rendered", "originals") for f in (settings_env / d).glob(f"{ids[0]}.*")]
    assert leftovers == []
