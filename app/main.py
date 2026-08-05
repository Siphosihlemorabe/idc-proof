from fastapi import FastAPI, Request
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles

from .config import BASE_DIR
from .db import init_db
from .routers import auth, exports, sessions, sign

init_db()

app = FastAPI(title="IDC proof of work", docs_url=None, redoc_url=None)
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")

app.include_router(auth.router)
app.include_router(sessions.router)
app.include_router(sign.router)
app.include_router(exports.router)


@app.exception_handler(303)
async def _see_other(request: Request, exc):
    """Auth redirects are raised as HTTPException(303) from dependencies."""
    location = getattr(exc, "headers", {}).get("Location", "/login")
    return RedirectResponse(location, status_code=303)


@app.middleware("http")
async def _security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    return response
