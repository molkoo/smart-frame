import hashlib
from datetime import UTC, datetime
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Header, Request, Response

from ..db import DbSession
from ..errors import ApiError
from ..models import utcnow
from ..security import AuthedDevice, SettingsDep, reject_proxied
from ..services import imaging, photos as photo_service, picker, schedule, storage, weather

router = APIRouter(prefix="/api/v1/device", tags=["device"], dependencies=[Depends(reject_proxied)])


def _etag_value(header: str | None) -> str | None:
    """If-None-Match 에서 따옴표와 W/ 를 벗긴 값."""
    if not header:
        return None
    return header.strip().removeprefix("W/").strip('"') or None


@router.get("/frame")
def get_frame(
    request: Request,
    device: AuthedDevice,
    db: DbSession,
    settings: SettingsDep,
    x_battery_mv: Annotated[int | None, Header()] = None,
    x_rssi: Annotated[int | None, Header()] = None,
    x_fw_version: Annotated[str | None, Header()] = None,
) -> Response:
    """디바이스가 호출할 때마다 패널용 192,000B 를 내려준다. 표시 중인 것과 같으면 304, 사진이 없으면 204."""
    now_aware = datetime.now(UTC)
    now = utcnow()
    client_etag = _etag_value(request.headers.get("if-none-match"))

    device.last_seen_at = now
    if client_etag is not None:
        device.displayed_etag = client_etag
    if x_battery_mv is not None:
        device.battery_mv = x_battery_mv
    if x_rssi is not None:
        device.rssi = x_rssi
    if x_fw_version is not None:
        device.fw_version = x_fw_version[:32]

    headers = {
        "X-Server-Time": str(int(now_aware.timestamp())),
        "X-Sleep-Seconds": str(
            schedule.next_sleep_seconds(
                now_aware, device.refresh_times, ZoneInfo(settings.tz),
                early_tolerance_sec=settings.early_tolerance_sec,
                wake_margin_sec=settings.wake_margin_sec,
                min_sleep_sec=settings.min_sleep_sec,
            )
        ),
    }

    body: bytes | None
    layer = data = None
    if device.test_pattern:
        body = imaging.pack_frame(imaging.colorbar_indices(), settings.rotation)
        etag = hashlib.sha256(body).hexdigest()[:16]
        photo_id = "test-pattern"
    else:
        photo = picker.serve_next(db, device, now, settings.min_advance_sec)
        if photo is None:
            db.commit()
            return Response(status_code=204, headers=headers)
        etag, photo_id, body = photo.etag, photo.id, None
        # 날씨 띠가 있는 사진(사진 층이 저장돼 있음)은 호출 시점의 날씨로 띠를 새로 그린다.
        # 날씨 값이 바뀌면 ETag 도 바뀌어 기기가 화면을 다시 그리고, 같으면 304 로 갱신을 건너뛴다.
        layer = photo_service.load_layer(settings, photo.id)
        if layer is not None:
            data = weather.get_weather(settings)
            if data is not None:
                etag = hashlib.sha256(f"{photo.etag}|{data.key()}".encode()).hexdigest()[:16]
    db.commit()

    headers["ETag"] = f'"{etag}"'
    headers["X-Photo-Id"] = photo_id
    if client_etag == etag:
        return Response(status_code=304, headers=headers)

    if body is None and data is not None:
        body = imaging.pack_frame(photo_service.compose(settings, layer, data), settings.rotation)
    if body is None:
        path = storage.photo_path(settings, "frame", photo_id)
        if not path.exists():
            raise ApiError(500, "FRAME_MISSING", "rendered frame file is missing")
        body = path.read_bytes()
    return Response(content=body, media_type="application/octet-stream", headers=headers)
