from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from PIL import Image
from starlette.middleware.sessions import SessionMiddleware

from .config import get_settings
from .db import init_db
from .errors import ApiError, api_error_handler
from .routers import auth, device, devices, pages, photos
from .services import storage

settings = get_settings()


@asynccontextmanager
async def lifespan(app: FastAPI):
    s = get_settings()
    Image.MAX_IMAGE_PIXELS = s.max_image_pixels
    storage.ensure_dirs(s)
    init_db()
    yield


dev = settings.env == "development"
app = FastAPI(
    title="Smart Frame",
    lifespan=lifespan,
    docs_url="/docs" if dev else None,
    redoc_url=None,
    openapi_url="/openapi.json" if dev else None,
)

app.add_exception_handler(ApiError, api_error_handler)
app.add_middleware(
    SessionMiddleware,
    secret_key=settings.session_secret,
    max_age=settings.session_max_age_days * 86400,
    same_site="lax",
    https_only=settings.session_cookie_secure if settings.session_cookie_secure is not None else not dev,
)

app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")
app.include_router(pages.router)
app.include_router(auth.router)
app.include_router(photos.router)
app.include_router(devices.router)
app.include_router(device.router)


@app.get("/healthz")
async def healthz():
    return {"status": "ok"}
