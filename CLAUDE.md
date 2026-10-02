# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

FastAPI server for an ESP32-S3 e-paper photo frame (GooDisplay GDEP073E01, 7.3" Spectra 6, 6 colors, 800×480 native, **mounted portrait**). The owner uploads photos in a web admin UI; the server crops/enhances/dithers them to the 6-color palette and serves the panel-ready bytes at a fixed URL that the ESP32 polls. Firmware is a **separate project** — this repo only owns the HTTP contract. `docs/TRD.md` (Korean) is the design spec; §7 is the device contract.

Status: M1–M4 done (imaging, DB/auth/photo+device APIs, web UI, device frame endpoint with photo selection). M5 (NAS deployment) is partly done: `Dockerfile` + `docker-compose.yml` build and run on the dev PC (linux/amd64; target NAS is a UGREEN DXP2800 = Intel N100, also x86-64), and the proxy-related app code is tested. Not yet done: actual NAS deployment and bind-mount permissions there. The owner sets up Nginx Proxy Manager (HTTPS, domain) themselves — there is no Caddy. Not implemented from the TRD: manual "show this photo next" (`Device.pinned_photo_id` column exists but nothing reads or sets it), display history UI, per-device rotation.

## Commands

Windows + PowerShell, venv at `.venv` (Python 3.14). Call the venv's executables directly:

```powershell
.\.venv\Scripts\fastapi.exe dev                      # dev server on :8000, /docs enabled when ENV=development
.\.venv\Scripts\python.exe -m pytest -q              # all tests
.\.venv\Scripts\python.exe -m pytest tests\test_photos.py::test_render_saves_frame -q   # one test
.\.venv\Scripts\python.exe -m app.cli hash-password  # prints ADMIN_PASSWORD_HASH='…' for .env (interactive: run via `! ` prefix)
.\.venv\Scripts\python.exe -m app.cli create-device 거실액자   # registers a device, prints its token once
```

`docker-compose.yml` is **NAS-only** (UGREEN DXP2800), written in the same style as the owner's other NAS compose files: image pulled from Docker Hub (`parktaeyoul/smart-frame:latest`, built and pushed from the dev PC with `docker build -t … .` + `docker push`), absolute `/volume1/docker/smart_frame/...` paths, its own `app-network` bridge, no `user:` (runs as root), healthcheck via python (no curl in the image), `memory: 1G`. The port is fixed to **8800** inside and outside the container; Nginx Proxy Manager (set up by the owner) forwards to `<NAS IP>:8800`, it is *not* on the same Docker network. `1G` is measured, not a guess: a 48 MP iPhone HEIC upload is OOM-killed at 512M and passes at 768M (HEIC/PNG/WebP decode at full resolution; JPEG is decoded at reduced size via `Image.draft` in `services/photos.ingest`). Check `FORWARDED_ALLOW_IPS` (default `172.16.0.0/12`) against the client IPs in `docker logs smart-frame` after the first access through NPM. On the dev PC use `fastapi dev` (port 8000); to try the compose locally, copy it and replace the `/volume1/...` paths and tag the local image with the Docker Hub name.

No linter/formatter is configured. `requirements.txt` is hand-curated (not a full freeze) — keep `fastapi[standard]` (Jinja2, python-multipart come from it) and note `pillow-heif` is listed with a hyphen though `pip freeze` prints it with an underscore.

PowerShell gotcha: multi-line `python -c "…"` with quotes/braces breaks; write a script file instead.

## Architecture

**Two coordinate spaces.** Photos are edited/dithered in *logical* 480×800 (portrait). `imaging.pack_frame` rotates 90°/270° (`ROTATION` setting) into the panel's *native* 800×480, maps palette indices to panel color codes (`palette.CODES` = 0,1,2,3,5,6 — **assumed, not yet verified on hardware**, TRD O1/O2), and packs 4bpp (high nibble = left pixel) = exactly 192,000 bytes. The color-bar test pattern (`imaging.colorbar_indices`) exists to verify codes/orientation on the real panel.

**Render pipeline** (`services/imaging.py`, orchestrated by `services/photos.py`): crop (normalized 0–1, must be 3:5 within 2%) → resize 480×800 → tone adjust (brightness/contrast/saturation/gamma) → clarity (large-radius unsharp) + sharpen → Lab-space serpentine Floyd–Steinberg (Numba `_diffuse`) → pack. The dither constants (`DIFFUSE_STRENGTH=0.9`, `DIFFUSE_CHROMA=0.5`, `DIFFUSE_CLAMP=50`) and sharpening defaults were chosen by visual comparison on a sample photo; Atkinson was tried and rejected. The default palette RGBs are approximate real Spectra 6 values (override with `DITHER_PALETTE`), not pure RGB. `docs/TRD.md` was brought in line with the code at v0.4 (its appendix A lists what changed); if code and TRD diverge again, update the TRD. First render after process start pays Numba JIT cost.

**Photo lifecycle.** Upload (`ingest`) validates by magic bytes (JPEG/MPO/PNG/WebP/HEIC; HEIC via `pillow-heif`, which already applies EXIF rotation), writes an EXIF-stripped ≤2000px `work/` JPEG + thumbnail, creates a `draft` row with a center 3:5 crop. All previews and renders read the **work** image, never the original. `PUT …/render` writes `rendered/{id}.bin` + `.png`, sets `etag = sha256(frame)[:16]`, status `ready`. **The `.bin` is packed with the global `ROTATION` at render time** — changing `ROTATION` requires re-rendering every photo (TRD's per-device rotation was dropped; single device assumed). Files live under `DATA_DIR` (`originals/ work/ thumbs/ rendered/` + `smart_frame.db`), always named by server-generated `uuid7` ids, never user filenames.

**Device endpoint** (`routers/device.py` → `services/picker.py`, `services/schedule.py`). Each `GET /api/v1/device/frame` call advances to the next photo — random, no repeats until every enabled+ready photo has been shown (cycle tracked by `ServeLog` rows since `Device.cycle_started_at`; a new cycle never starts with the previous photo). Calls within `MIN_ADVANCE_SEC` (600s) of the last serve return the *same* photo and write no log row (retry guard; set `MIN_ADVANCE_SEC=0` when testing rotation by hand). Responses: `200` + 192,000B, `304` if `If-None-Match` equals the photo's etag, `204` if nothing to show; always `X-Server-Time`, `X-Sleep-Seconds` (time to the next configured refresh time, KST, with the "woke up ≤20 min early → skip to the following slot" rule), `X-Photo-Id`. The device's `If-None-Match` is stored as `displayed_etag`. `Device.test_pattern` makes it serve the color bar instead of photos. Needs the `tzdata` package on Windows/slim Docker for `ZoneInfo`.

**Auth is two separate mechanisms.** Admin: signed session cookie (`SessionMiddleware`; `Secure` in production unless `SESSION_COOKIE_SECURE=false` — over plain HTTP the browser drops it and login appears to loop; `127.0.0.1`/`localhost` are exempt in Chrome/Edge so this does not reproduce on the dev PC, use the PC's LAN IP; `static/js/login.js` explains it on the login page), single argon2 password from `ADMIN_PASSWORD_HASH`, per-IP in-memory login lockout, and an Origin/Referer hostname check on all unsafe methods (`security.require_admin` / `AdminOnly`). Device: `Authorization: Bearer <token>`, only the SHA-256 is stored (`require_device`). `/api/v1/device/*` is LAN-only: a request carrying `X-Forwarded-For` (i.e. one that came through the reverse proxy) gets a 404 even with a valid token (`DEVICE_LAN_ONLY`, `security.reject_proxied`). The Origin check compares **hostnames only** (plus `PUBLIC_BASE_URL`'s host), because nginx strips the port from `Host` while browsers send it in `Origin`. All API errors are `ApiError` → `{"error": {"code", "message"}}` (`errors.py`); the frontend's `api()` helper relies on that shape.

**Settings.** `config.get_settings()` is `lru_cache`d; env vars override `.env`. `main.py` reads settings once at import (session secret, `ENV`-dependent docs/https_only) while routes use `Depends(get_settings)`. Tests therefore set env vars and call `get_settings.cache_clear()` + `db.reset_engine()` (see `tests/conftest.py`, fixtures `client`, `admin`, `upload`). SQLite runs WAL with a single worker; endpoints that do CPU work are plain `def` so they run in the threadpool. Datetimes are stored naive UTC; the JS appends `Z` and formats as KST.

**Frontend.** No build step: Jinja2 templates + vanilla JS + vendored Cropper.js in `app/static/` (no CDN, no inline scripts, so a `'self'` CSP can be added at the proxy). Slider ranges/defaults in `static/js/edit.js` must stay in sync with `RenderIn` in `schemas.py`. Page routes (`routers/pages.py`) redirect to `/login` when there is no session; data comes from the JSON APIs.
