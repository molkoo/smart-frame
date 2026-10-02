from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates

from ..db import DbSession
from ..models import Photo
from ..security import SettingsDep

templates = Jinja2Templates(directory=Path(__file__).resolve().parent.parent / "templates")
router = APIRouter(include_in_schema=False)


def _logged_in(request: Request) -> bool:
    return bool(request.session.get("admin"))


@router.get("/login")
def login_page(request: Request):
    if _logged_in(request):
        return RedirectResponse("/", status_code=303)
    return templates.TemplateResponse(request, "login.html")


@router.get("/")
def gallery(request: Request):
    if not _logged_in(request):
        return RedirectResponse("/login", status_code=303)
    return templates.TemplateResponse(request, "gallery.html", {"active": "photos"})


@router.get("/photos/{photo_id}/edit")
def edit(request: Request, photo_id: str, db: DbSession):
    if not _logged_in(request):
        return RedirectResponse("/login", status_code=303)
    if db.get(Photo, photo_id) is None:
        return RedirectResponse("/", status_code=303)
    return templates.TemplateResponse(request, "edit.html", {"active": "photos", "photo_id": photo_id})


@router.get("/device")
def device_page(request: Request, settings: SettingsDep):
    if not _logged_in(request):
        return RedirectResponse("/login", status_code=303)
    frame_url = settings.lan_base_url.rstrip("/") + "/api/v1/device/frame"
    return templates.TemplateResponse(request, "device.html", {"active": "device", "frame_url": frame_url})
