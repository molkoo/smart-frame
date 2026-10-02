from fastapi import APIRouter
from sqlalchemy import select

from ..db import DbSession
from ..errors import ApiError
from ..models import Device
from ..schemas import DeviceCreate, DeviceCreated, DeviceOut, DevicePatch
from ..security import AdminOnly, SettingsDep, new_device_token

router = APIRouter(prefix="/api/v1/devices", tags=["devices"], dependencies=[AdminOnly])


def to_out(d: Device) -> dict:
    return DeviceOut.model_validate(d, from_attributes=True).model_dump()


def get_device(db, device_id: str) -> Device:
    device = db.get(Device, device_id)
    if device is None:
        raise ApiError(404, "NOT_FOUND", "device not found")
    return device


@router.post("", status_code=201)
def create(body: DeviceCreate, db: DbSession, settings: SettingsDep) -> DeviceCreated:
    token, token_hash = new_device_token()
    device = Device(
        name=body.name,
        token_hash=token_hash,
        refresh_times=settings.default_refresh_times.split(","),
    )
    db.add(device)
    db.commit()
    return DeviceCreated(**to_out(device), token=token)


@router.get("")
def list_devices(db: DbSession) -> list[DeviceOut]:
    return [DeviceOut.model_validate(d, from_attributes=True) for d in db.scalars(select(Device).order_by(Device.created_at))]


@router.patch("/{device_id}")
def patch(device_id: str, body: DevicePatch, db: DbSession) -> DeviceOut:
    device = get_device(db, device_id)
    for field, value in body.model_dump(exclude_unset=True).items():
        if value is not None:
            setattr(device, field, value)
    db.commit()
    return DeviceOut.model_validate(device, from_attributes=True)


@router.post("/{device_id}/token")
def reissue_token(device_id: str, db: DbSession) -> dict:
    """토큰 재발급. 이전 토큰은 즉시 무효가 된다."""
    device = get_device(db, device_id)
    token, device.token_hash = new_device_token()
    db.commit()
    return {"token": token}
