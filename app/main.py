"""FastAPI composition root. Domain compatibility is retained during migration."""
from app.legacy import app
from app.api.system import router as system_router
from app.auth.login_page import router as login_page_router
from app.core.middleware import request_safety_middleware

app.include_router(system_router)
app.include_router(login_page_router)
app.middleware('http')(request_safety_middleware)

__all__ = ['app']
