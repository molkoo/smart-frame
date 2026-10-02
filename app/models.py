import uuid
from datetime import UTC, datetime

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base


def utcnow() -> datetime:
    """DB에는 naive UTC 로 저장한다 (TRD NFR-9)."""
    return datetime.now(UTC).replace(tzinfo=None)


def new_id() -> str:
    return uuid.uuid7().hex  # 시간순 정렬 가능


class Photo(Base):
    __tablename__ = "photos"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    original_filename: Mapped[str] = mapped_column(String(255))
    src_width: Mapped[int] = mapped_column(Integer)  # 편집용 축소본 크기
    src_height: Mapped[int] = mapped_column(Integer)

    crop_x: Mapped[float] = mapped_column(Float)
    crop_y: Mapped[float] = mapped_column(Float)
    crop_w: Mapped[float] = mapped_column(Float)
    crop_h: Mapped[float] = mapped_column(Float)
    brightness: Mapped[float] = mapped_column(Float, default=1.0)
    contrast: Mapped[float] = mapped_column(Float, default=1.05)
    saturation: Mapped[float] = mapped_column(Float, default=1.1)
    gamma: Mapped[float] = mapped_column(Float, default=1.0)
    clarity: Mapped[float] = mapped_column(Float, default=60.0)
    sharpen: Mapped[float] = mapped_column(Float, default=150.0)
    dither: Mapped[str] = mapped_column(String(32), default="floyd_steinberg")

    status: Mapped[str] = mapped_column(String(16), default="draft")  # draft / ready
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    etag: Mapped[str | None] = mapped_column(String(32), nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class Device(Base):
    __tablename__ = "devices"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(100))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    refresh_times: Mapped[list] = mapped_column(JSON, default=lambda: ["07:00", "18:00"])
    test_pattern: Mapped[bool] = mapped_column(Boolean, default=False)

    cycle_started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    pinned_photo_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    displayed_etag: Mapped[str | None] = mapped_column(String(32), nullable=True)
    battery_mv: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rssi: Mapped[int | None] = mapped_column(Integer, nullable=True)
    fw_version: Mapped[str | None] = mapped_column(String(32), nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ServeLog(Base):
    """디바이스에 사진을 내려준 기록 (재시도 가드 + 중복 회피 + 이력, TRD §5.6)."""

    __tablename__ = "serve_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    device_id: Mapped[str] = mapped_column(ForeignKey("devices.id", ondelete="CASCADE"), index=True)
    photo_id: Mapped[str] = mapped_column(ForeignKey("photos.id", ondelete="CASCADE"), index=True)
    served_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
