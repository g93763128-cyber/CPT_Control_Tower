"""Login page routes for the JSW Supply PR-to-PO Control Tower.

The visual page is kept as a static template so branding/layout can be updated
without touching authentication or dashboard business logic. Credential
verification remains owned by the authentication API.
"""
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

router = APIRouter(tags=["login-page"])
BASE_DIR = Path(__file__).resolve().parents[2]
LOGIN_HTML = BASE_DIR / "app" / "static" / "login_preview.html"


@router.get("/login", include_in_schema=False)
def login_page():
    """Serve the standalone JSW-branded sign-in page."""
    if not LOGIN_HTML.is_file():
        raise HTTPException(status_code=503, detail="Login page asset is missing")
    return FileResponse(
        LOGIN_HTML,
        media_type="text/html",
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
            "Pragma": "no-cache",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "same-origin",
        },
    )
