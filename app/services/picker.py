"""디바이스에 내려줄 사진 선택 (TRD §5.6). 호출 1회 = 다음 사진, 단 재시도 가드 안에서는 같은 사진."""

import random
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Device, Photo, ServeLog


def _servable(db: Session) -> list[Photo]:
    return list(db.scalars(select(Photo).where(Photo.status == "ready", Photo.enabled.is_(True))))


def pick_photo(db: Session, device: Device, now: datetime) -> Photo | None:
    """랜덤 + 중복 회피. 현재 사이클에서 아직 안 나온 사진 중 하나를 고르고, 다 나왔으면 새 사이클을 시작한다."""
    ready = _servable(db)
    if not ready:
        return None

    shown_q = select(ServeLog.photo_id).where(ServeLog.device_id == device.id)
    if device.cycle_started_at is not None:
        shown_q = shown_q.where(ServeLog.served_at >= device.cycle_started_at)
    shown = set(db.scalars(shown_q))

    candidates = [p for p in ready if p.id not in shown]
    if not candidates:  # 한 바퀴 끝 → 새 사이클. 직전 사진이 연달아 나오지 않게 제외 (1장뿐이면 그대로)
        device.cycle_started_at = now
        last_id = db.scalar(
            select(ServeLog.photo_id).where(ServeLog.device_id == device.id).order_by(ServeLog.id.desc()).limit(1)
        )
        candidates = [p for p in ready if p.id != last_id] or ready
    return random.choice(candidates)


def serve_next(db: Session, device: Device, now: datetime, min_advance_sec: int) -> Photo | None:
    """이번 호출에 내려줄 사진. 없으면 None."""
    last = db.scalars(
        select(ServeLog).where(ServeLog.device_id == device.id).order_by(ServeLog.id.desc()).limit(1)
    ).first()
    if last is not None and now - last.served_at < timedelta(seconds=min_advance_sec):
        photo = db.get(Photo, last.photo_id)
        if photo is not None and photo.status == "ready" and photo.enabled:
            return photo  # 재시도 가드: 같은 사진, 기록은 추가하지 않는다

    photo = pick_photo(db, device, now)
    if photo is not None:
        db.add(ServeLog(device_id=device.id, photo_id=photo.id, served_at=now))
    return photo
