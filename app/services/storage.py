"""파일 경로와 저장. 경로는 항상 서버가 만든 photo_id 로만 만든다 (TRD §6.4)."""

import os
from pathlib import Path

from ..config import Settings

_KINDS = {
    "work": ("work", ".jpg"),  # 편집용 축소본
    "thumb": ("thumbs", ".jpg"),
    "frame": ("rendered", ".bin"),  # 패널용 raw
    "preview": ("rendered", ".png"),  # 6색 미리보기
    "layer": ("rendered", ".idx.npz"),  # 날씨 띠를 얹기 전 6색 인덱스(480×800). 없으면 띠 없이 .bin 그대로 서빙
}


def ensure_dirs(settings: Settings) -> None:
    for sub in ("originals", "work", "thumbs", "rendered"):
        (settings.data_dir / sub).mkdir(parents=True, exist_ok=True)


def photo_path(settings: Settings, kind: str, photo_id: str) -> Path:
    sub, ext = _KINDS[kind]
    return settings.data_dir / sub / f"{photo_id}{ext}"


def original_path(settings: Settings, photo_id: str, ext: str) -> Path:
    return settings.data_dir / "originals" / f"{photo_id}{ext}"


def write_atomic(path: Path, data: bytes) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def remove_photo_files(settings: Settings, photo_id: str) -> None:
    for kind in _KINDS:
        photo_path(settings, kind, photo_id).unlink(missing_ok=True)
    for f in (settings.data_dir / "originals").glob(f"{photo_id}.*"):
        f.unlink(missing_ok=True)
