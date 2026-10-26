import re
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator


class LoginIn(BaseModel):
    password: str


class CropIn(BaseModel):
    x: float = Field(ge=0, le=1)
    y: float = Field(ge=0, le=1)
    w: float = Field(gt=0, le=1)
    h: float = Field(gt=0, le=1)


class RenderIn(BaseModel):
    """미리보기/최종 렌더 공통 요청. 값 범위는 TRD §5.3."""

    crop: CropIn | None = None  # 없으면 중앙 3:5 크롭
    brightness: float = Field(1.0, ge=0.5, le=1.5)
    contrast: float = Field(1.0, ge=0.5, le=2.0)
    saturation: float = Field(1.2, ge=0.0, le=2.5)
    gamma: float = Field(1.0, ge=0.5, le=2.0)
    clarity: float = Field(0.0, ge=0, le=200)
    sharpen: float = Field(0.0, ge=0, le=300)
    # rgb_fs: 순수 RGB 6색 + 표준 Floyd–Steinberg(기본), commercial: 상용 액자식 파이프라인(슬라이더 무시), floyd_steinberg: Lab 공간 부드러운 확산(기존), none: 확산 없음
    dither: Literal["commercial", "rgb_fs", "floyd_steinberg", "none"] = "commercial"


class PhotoOut(BaseModel):
    id: str
    original_filename: str
    src_width: int
    src_height: int
    crop: CropIn
    crop_ratio: float  # 크롭 영역의 가로/세로 (사진 영역 비율)
    brightness: float
    contrast: float
    saturation: float
    gamma: float
    clarity: float
    sharpen: float
    dither: str
    status: str
    enabled: bool
    etag: str | None
    created_at: datetime
    updated_at: datetime


class PhotoPage(BaseModel):
    items: list[PhotoOut]
    total: int
    page: int
    page_size: int


class PhotoPatch(BaseModel):
    enabled: bool | None = None


_HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


class DeviceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class DevicePatch(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=100)
    refresh_times: list[str] | None = None
    test_pattern: bool | None = None

    @field_validator("refresh_times")
    @classmethod
    def _check_times(cls, v: list[str] | None) -> list[str] | None:
        if v is None:
            return v
        if not v or any(not _HHMM.match(t) for t in v):
            raise ValueError("refresh_times must be a non-empty list of HH:MM")
        return sorted(set(v))


class DeviceOut(BaseModel):
    id: str
    name: str
    refresh_times: list[str]
    test_pattern: bool
    last_seen_at: datetime | None
    displayed_etag: str | None
    battery_mv: int | None
    rssi: int | None
    fw_version: str | None
    created_at: datetime


class DeviceCreated(DeviceOut):
    token: str  # 발급 시 한 번만 반환
