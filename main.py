# main.py
# Disaster Relief Coordination System - Main Application

from contextlib import asynccontextmanager
import logging
import os
from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.exceptions import HTTPException as StarletteHTTPException

from deps import get_current_user

# Import all member routers
from routers.auth_router import router as auth_router, sanitize_local_next_path as _sanitize_local_next_path
from routers.items_router import router as items_router
from routers.camps_router import router as camps_router
from routers.requests_router import router as requests_router
from routers.priority_router import router as priority_router
from routers.hubs_router import router as hubs_router
from routers.stock_router import router as stock_router
from routers.allocation_router import router as allocation_router
from routers.donors_router import router as donors_router
from routers.forecast_router import router as forecast_router
from routers.dashboard_router import router as dashboard_router
from routers.approvals_router import router as approvals_router
from routers.automation_router import (
    router as automation_router,
    shutdown_scheduler,
    start_scheduler,
)

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Start the 6 AM daily draft scheduler on startup and shut it down cleanly on exit."""
    if os.getenv("DISABLE_SCHEDULER", "").strip().lower() in ("1", "true", "yes"):
        logger.info("Scheduler disabled by DISABLE_SCHEDULER")
        yield
        return

    try:
        start_scheduler()
    except Exception:
        logger.exception("Failed to start daily draft scheduler; continuing startup.")
    try:
        yield
    finally:
        shutdown_scheduler()


app = FastAPI(
    title="Priority-Based Disaster Relief Allocation Platform",
    description="Emergency relief coordination system for Kerala disaster response.",
    version="1.0.0",
    lifespan=lifespan,
)

_BASE_DIR = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(_BASE_DIR / "templates"))


def _wants_html_response(request: Request) -> bool:
    """Return True when the client explicitly prefers HTML over JSON."""
    if request.query_params.get("format") == "json":
        return False
    content_type = request.headers.get("content-type", "").lower()
    if "application/json" in content_type:
        return False
    accept = request.headers.get("accept", "").lower()
    return "text/html" in accept and "application/json" not in accept


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    """Redirect HTML 401 to /login, render error.html for HTML 403/404, and keep JSON for APIs."""
    if exc.status_code == status.HTTP_401_UNAUTHORIZED and _wants_html_response(request):
        raw_next = request.url.path + (f"?{request.url.query}" if request.url.query else "")
        safe_next = _sanitize_local_next_path(raw_next)
        encoded_next = quote(safe_next, safe="/")
        return RedirectResponse(
            url=f"/login?next={encoded_next}&expired=1",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    if exc.status_code in (status.HTTP_403_FORBIDDEN, status.HTTP_404_NOT_FOUND) and _wants_html_response(request):
        try:
            current_user = get_current_user(request)
        except Exception:
            current_user = None
        title = "Access Denied" if exc.status_code == status.HTTP_403_FORBIDDEN else "Page Not Found"
        return templates.TemplateResponse(
            request=request,
            name="error.html",
            context={
                "request": request,
                "status_code": exc.status_code,
                "title": title,
                "detail": exc.detail if isinstance(exc.detail, str) else "",
                "current_user": current_user,
                "user": current_user,
            },
            status_code=exc.status_code,
            headers=getattr(exc, "headers", None),
        )
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.detail},
        headers=getattr(exc, "headers", None),
    )

# Mount all application routers
app.include_router(auth_router)
app.include_router(items_router)
app.include_router(camps_router)
app.include_router(requests_router)
app.include_router(priority_router)
app.include_router(hubs_router)
app.include_router(stock_router)
app.include_router(allocation_router)
app.include_router(donors_router)
app.include_router(forecast_router)
app.include_router(dashboard_router)
app.include_router(approvals_router)
app.include_router(automation_router)

# Mount static assets if directory exists
_static_dir = Path(__file__).resolve().parent / "static"
if _static_dir.is_dir():
    app.mount("/static", StaticFiles(directory=str(_static_dir)), name="static")


@app.get("/health")
def health_check():
    """Health check endpoint specified in DisasterRelief Team Guide Section 10."""
    return {"status": "ok"}


@app.get("/")
def root():
    """Redirect root to relief camps dashboard."""
    return RedirectResponse(url="/camps")
