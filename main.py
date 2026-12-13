# main.py
# Disaster Relief Coordination System - Main Application

from pathlib import Path
from urllib.parse import quote, urlsplit

from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

# Import all member routers
from routers.auth_router import router as auth_router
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


app = FastAPI(
    title="Priority-Based Disaster Relief Allocation Platform",
    description="Emergency relief coordination system for Kerala disaster response.",
    version="1.0.0",
)


def _sanitize_local_next_path(raw_next: str) -> str:
    """Allow only safe local relative paths in `next`, defaulting to `/`."""
    if not raw_next or not raw_next.startswith("/"):
        return "/"
    if raw_next.startswith("//") or "\\" in raw_next or "\r" in raw_next or "\n" in raw_next:
        return "/"
    parsed = urlsplit(raw_next)
    if parsed.scheme or parsed.netloc:
        return "/"
    return raw_next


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
    """Redirect HTML 401 responses to /login?next=<local_path>&expired=1; keep 401 JSON for APIs."""
    if exc.status_code == status.HTTP_401_UNAUTHORIZED and _wants_html_response(request):
        raw_next = request.url.path + (f"?{request.url.query}" if request.url.query else "")
        safe_next = _sanitize_local_next_path(raw_next)
        encoded_next = quote(safe_next, safe="/")
        return RedirectResponse(
            url=f"/login?next={encoded_next}&expired=1",
            status_code=status.HTTP_303_SEE_OTHER,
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
