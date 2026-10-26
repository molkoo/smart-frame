"""업로드 수집(ingest)과 렌더. 렌더·미리보기는 모두 편집용 축소본에서 수행한다 (TRD §5.3)."""

import hashlib
import io
import math

import numpy as np

from pillow_heif import register_heif_opener
from PIL import Image, ImageOps, UnidentifiedImageError
from sqlalchemy.orm import Session

from ..config import Settings
from ..errors import ApiError
from ..models import Photo, new_id
from ..schemas import RenderIn
from . import imaging, layout, palette, storage, weather, weatherstrip

register_heif_opener()  # 아이폰 HEIC/HEIF. 디코딩 시 EXIF 회전이 이미 적용되므로 exif_transpose 와 겹쳐도 안전

# Pillow 가 인식한 포맷 이름 → 원본 보관 확장자. 아이폰 JPEG 는 MPO 로 인식되는 경우가 있다.
ALLOWED_FORMATS = {"JPEG": ".jpg", "MPO": ".jpg", "PNG": ".png", "WEBP": ".webp", "HEIF": ".heic"}
THUMB_EDGE = 360
CROP_RATIO_TOLERANCE = 0.02  # 사진 영역(매트 창 안, 기본 3:5) 비율 허용 오차 (좌표 반올림 흡수)


def _to_rgb(im: Image.Image) -> Image.Image:
    if im.mode in ("RGBA", "LA", "PA") or "transparency" in im.info:
        rgba = im.convert("RGBA")
        bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        bg.alpha_composite(rgba)
        return bg.convert("RGB")
    return im.convert("RGB")


def _jpeg(im: Image.Image, quality: int) -> bytes:
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=quality)  # EXIF 는 넘기지 않으므로 GPS 등이 제거된다
    return buf.getvalue()


def ingest(settings: Settings, db: Session, filename: str, data: bytes) -> Photo:
    """검증 → 축소본/썸네일 생성 → draft Photo 저장."""
    try:
        im = Image.open(io.BytesIO(data))
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
        raise ApiError(415, "UNSUPPORTED_FORMAT", "not a supported image") from None
    if im.format not in ALLOWED_FORMATS:
        raise ApiError(415, "UNSUPPORTED_FORMAT", "only JPEG, PNG, WebP and HEIC are supported")
    if im.width * im.height > settings.max_image_pixels:
        raise ApiError(413, "IMAGE_TOO_LARGE", "image has too many pixels")
    ext = ALLOWED_FORMATS[im.format]
    # 편집용 축소본은 긴 변 work_max_edge 면 되므로 JPEG 는 처음부터 줄여서 디코딩한다 (DCT 스케일링).
    # 풀 해상도로 디코딩하면 50MP 사진에서 수백 MB 가 필요하다.
    if im.format in ("JPEG", "MPO") and max(im.size) > settings.work_max_edge:
        f = settings.work_max_edge / max(im.size)
        im.draft("RGB", (math.ceil(im.width * f), math.ceil(im.height * f)))
    try:
        img = _to_rgb(ImageOps.exif_transpose(im))
    except (OSError, SyntaxError, Image.DecompressionBombError):
        raise ApiError(415, "UNSUPPORTED_FORMAT", "image could not be decoded") from None

    work = img  # 복사하지 않는다: img 는 이후 쓰지 않으므로 제자리에서 줄인다 (풀 해상도 복사본 하나 절약)
    work.thumbnail((settings.work_max_edge, settings.work_max_edge), Image.Resampling.LANCZOS)
    thumb = work.copy()
    thumb.thumbnail((THUMB_EDGE, THUMB_EDGE), Image.Resampling.LANCZOS)

    photo_id = new_id()
    crop = imaging.center_crop(work.width, work.height, layout.compute(settings).photo_ratio)
    photo = Photo(
        id=photo_id,
        original_filename=(filename or "photo")[:255],
        src_width=work.width,
        src_height=work.height,
        crop_x=crop.x, crop_y=crop.y, crop_w=crop.w, crop_h=crop.h,
    )
    storage.ensure_dirs(settings)
    try:
        storage.write_atomic(storage.photo_path(settings, "work", photo_id), _jpeg(work, 90))
        storage.write_atomic(storage.photo_path(settings, "thumb", photo_id), _jpeg(thumb, 80))
        if settings.keep_originals:
            storage.write_atomic(storage.original_path(settings, photo_id, ext), data)
        db.add(photo)
        db.commit()
    except Exception:
        db.rollback()
        storage.remove_photo_files(settings, photo_id)
        raise
    return photo


def params_of(photo: Photo) -> RenderIn:
    return RenderIn(
        crop={"x": photo.crop_x, "y": photo.crop_y, "w": photo.crop_w, "h": photo.crop_h},
        brightness=photo.brightness, contrast=photo.contrast, saturation=photo.saturation,
        gamma=photo.gamma, clarity=photo.clarity, sharpen=photo.sharpen, dither=photo.dither,
    )


def validate_crop(req: RenderIn, src_w: int, src_h: int, ratio: float) -> imaging.Crop:
    """요청 크롭을 검증한다. 없으면 사진 영역 비율의 중앙."""
    if req.crop is None:
        return imaging.center_crop(src_w, src_h, ratio)
    c = req.crop
    if c.x + c.w > 1 + 1e-6 or c.y + c.h > 1 + 1e-6:
        raise ApiError(400, "INVALID_CROP", "crop exceeds image bounds")
    actual = (c.w * src_w) / (c.h * src_h)
    if abs(actual - ratio) > CROP_RATIO_TOLERANCE:
        raise ApiError(400, "INVALID_CROP", f"crop ratio must be {ratio:.3f} (width/height)")
    return imaging.Crop(c.x, c.y, c.w, c.h)


def render(settings: Settings, photo: Photo, req: RenderIn):
    """work 이미지 → 6색 인덱스 (논리 480×800). 날씨 띠 자리는 비어 있다(흰색)."""
    work_file = storage.photo_path(settings, "work", photo.id)
    if not work_file.exists():
        raise ApiError(404, "NOT_FOUND", "photo files are missing")
    lay = layout.compute(settings)
    crop = validate_crop(req, photo.src_width, photo.src_height, lay.photo_ratio)
    params = imaging.RenderParams(
        crop=crop, brightness=req.brightness, contrast=req.contrast, saturation=req.saturation,
        gamma=req.gamma, clarity=req.clarity, sharpen=req.sharpen, dither=req.dither, rect=lay.photo,
    )
    with Image.open(work_file) as work:
        work.load()
        return imaging.render_indices(work, params, palette.parse_palette(settings.dither_palette))


def compose(settings: Settings, layer: np.ndarray, data: weather.WeatherData | None) -> np.ndarray:
    """사진 층 위에 날씨 띠를 얹는다. 띠가 없는 배치이거나 날씨 값이 없으면 그대로 돌려준다."""
    strip = layout.compute(settings).strip
    if strip is None or data is None:
        return layer
    x, y, w, h = strip
    out = layer.copy()
    out[y : y + h, x : x + w] = weatherstrip.render(data, w, h)
    return out


def compose_current(settings: Settings, layer: np.ndarray) -> np.ndarray:
    """지금 날씨로 만든 화면 (미리보기·저장용)."""
    return compose(settings, layer, weather.get_weather(settings))


def save_layer(settings: Settings, photo_id: str, layer: np.ndarray | None) -> None:
    """날씨 띠를 얹기 전 사진 층을 저장한다. 날씨 띠가 없는 배치이면 이전 파일도 지운다."""
    path = storage.photo_path(settings, "layer", photo_id)
    if layer is None:
        path.unlink(missing_ok=True)
        return
    buf = io.BytesIO()
    np.savez_compressed(buf, idx=layer)
    storage.write_atomic(path, buf.getvalue())


def load_layer(settings: Settings, photo_id: str) -> np.ndarray | None:
    path = storage.photo_path(settings, "layer", photo_id)
    if not path.exists():
        return None
    with np.load(path) as z:
        return z["idx"]


def save_render(settings: Settings, db: Session, photo: Photo, req: RenderIn) -> Photo:
    """최종 렌더를 저장하고 photo 를 ready 로 만든다."""
    layer = render(settings, photo, req)
    idx = compose_current(settings, layer)
    rgb = imaging.display_palette(req.dither, palette.parse_palette(settings.dither_palette))
    frame = imaging.pack_frame(idx, settings.rotation)
    storage.write_atomic(storage.photo_path(settings, "frame", photo.id), frame)
    storage.write_atomic(storage.photo_path(settings, "preview", photo.id), imaging.preview_png(idx, rgb))
    save_layer(settings, photo.id, layer if layout.compute(settings).strip else None)

    c = validate_crop(req, photo.src_width, photo.src_height, layout.compute(settings).photo_ratio)
    photo.crop_x, photo.crop_y, photo.crop_w, photo.crop_h = c.x, c.y, c.w, c.h
    photo.brightness, photo.contrast, photo.saturation, photo.gamma = (
        req.brightness, req.contrast, req.saturation, req.gamma,
    )
    photo.clarity, photo.sharpen, photo.dither = req.clarity, req.sharpen, req.dither
    photo.etag = hashlib.sha256(frame).hexdigest()[:16]
    photo.status = "ready"
    db.commit()
    return photo
