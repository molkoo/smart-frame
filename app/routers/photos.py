from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from fastapi.responses import FileResponse, Response
from sqlalchemy import func, select

from ..config import get_settings
from ..db import DbSession
from ..errors import ApiError
from ..models import Photo
from ..schemas import CropIn, PhotoOut, PhotoPage, PhotoPatch, RenderIn
from ..security import AdminOnly, SettingsDep
from ..services import imaging, layout, palette, photos as photo_service, storage

router = APIRouter(prefix="/api/v1/photos", tags=["photos"], dependencies=[AdminOnly])


def to_out(p: Photo) -> PhotoOut:
    return PhotoOut(
        crop_ratio=layout.compute(get_settings()).photo_ratio,
        id=p.id, original_filename=p.original_filename, src_width=p.src_width, src_height=p.src_height,
        crop=CropIn(x=p.crop_x, y=p.crop_y, w=p.crop_w, h=p.crop_h),
        brightness=p.brightness, contrast=p.contrast, saturation=p.saturation, gamma=p.gamma,
        clarity=p.clarity, sharpen=p.sharpen, dither=p.dither, status=p.status, enabled=p.enabled,
        etag=p.etag, created_at=p.created_at, updated_at=p.updated_at,
    )


def get_photo(db, photo_id: str) -> Photo:
    photo = db.get(Photo, photo_id)
    if photo is None:
        raise ApiError(404, "NOT_FOUND", "photo not found")
    return photo


@router.post("", status_code=201)
def upload(
    files: Annotated[list[UploadFile], File()],
    db: DbSession,
    settings: SettingsDep,
    auto_render: Annotated[bool, Form()] = False,
) -> list[PhotoOut]:
    """여러 장 업로드. 하나라도 거부되면 전체를 만들지 않는다. auto_render=true 면 기본값으로 바로 ready."""
    limit = settings.max_upload_mb * 1024 * 1024
    blobs: list[tuple[str, bytes]] = []
    for f in files:
        data = f.file.read(limit + 1)
        if len(data) > limit:
            raise ApiError(413, "FILE_TOO_LARGE", f"file exceeds {settings.max_upload_mb}MB")
        blobs.append((f.filename or "photo", data))

    created: list[Photo] = []
    try:
        for name, data in blobs:
            created.append(photo_service.ingest(settings, db, name, data))
    except ApiError:
        for p in created:
            storage.remove_photo_files(settings, p.id)
            db.delete(p)
        db.commit()
        raise
    if auto_render:
        for p in created:
            photo_service.save_render(settings, db, p, photo_service.params_of(p))
    return [to_out(p) for p in created]


@router.get("")
def list_photos(
    db: DbSession,
    status: Annotated[str | None, Query(pattern="^(draft|ready)$")] = None,
    enabled: bool | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
) -> PhotoPage:
    q = select(Photo)
    if status:
        q = q.where(Photo.status == status)
    if enabled is not None:
        q = q.where(Photo.enabled == enabled)
    total = db.scalar(select(func.count()).select_from(q.subquery())) or 0
    rows = db.scalars(q.order_by(Photo.created_at.desc(), Photo.id.desc()).offset((page - 1) * page_size).limit(page_size))
    return PhotoPage(items=[to_out(p) for p in rows], total=total, page=page, page_size=page_size)


@router.get("/{photo_id}")
def get_one(photo_id: str, db: DbSession) -> PhotoOut:
    return to_out(get_photo(db, photo_id))


@router.post("/{photo_id}/preview")
def preview(photo_id: str, body: RenderIn, db: DbSession, settings: SettingsDep) -> Response:
    """저장하지 않고 480×800 6색 미리보기 PNG 를 반환한다."""
    photo = get_photo(db, photo_id)
    idx = photo_service.compose_current(settings, photo_service.render(settings, photo, body))
    rgb = imaging.display_palette(body.dither, palette.parse_palette(settings.dither_palette))
    png = imaging.preview_png(idx, rgb)
    return Response(png, media_type="image/png", headers={"Cache-Control": "no-store"})


@router.put("/{photo_id}/render")
def render_and_save(photo_id: str, body: RenderIn, db: DbSession, settings: SettingsDep) -> PhotoOut:
    photo = get_photo(db, photo_id)
    return to_out(photo_service.save_render(settings, db, photo, body))


@router.patch("/{photo_id}")
def patch(photo_id: str, body: PhotoPatch, db: DbSession) -> PhotoOut:
    photo = get_photo(db, photo_id)
    if body.enabled is not None:
        photo.enabled = body.enabled
    db.commit()
    return to_out(photo)


@router.delete("/{photo_id}", status_code=204)
def delete(photo_id: str, db: DbSession, settings: SettingsDep) -> Response:
    photo = get_photo(db, photo_id)
    db.delete(photo)  # serve_log 는 FK ON DELETE CASCADE
    db.commit()
    storage.remove_photo_files(settings, photo_id)
    return Response(status_code=204)


_FILES = {
    "work.jpg": ("work", "image/jpeg"),
    "thumb.jpg": ("thumb", "image/jpeg"),
    "preview.png": ("preview", "image/png"),
    "frame.bin": ("frame", "application/octet-stream"),
}


@router.get("/{photo_id}/{name}")
def get_file(photo_id: str, name: str, db: DbSession, settings: SettingsDep) -> FileResponse:
    if name not in _FILES:
        raise ApiError(404, "NOT_FOUND", "unknown file")
    get_photo(db, photo_id)
    kind, media = _FILES[name]
    path = storage.photo_path(settings, kind, photo_id)
    if not path.exists():
        raise ApiError(404, "NOT_FOUND", "file not available (photo not rendered yet?)")
    return FileResponse(path, media_type=media, headers={"Cache-Control": "private, max-age=0, must-revalidate"})
