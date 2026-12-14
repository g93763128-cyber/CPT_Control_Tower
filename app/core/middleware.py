"""Request correlation and baseline HTTP security headers."""
import uuid
from fastapi import Request
from fastapi.responses import JSONResponse
from app.core.logging_config import logger

async def request_safety_middleware(request: Request, call_next):
    request_id = request.headers.get('X-Request-ID', '').strip()[:100] or uuid.uuid4().hex
    request.state.request_id = request_id
    try:
        response = await call_next(request)
    except Exception:
        logger.exception('Unhandled request failure request_id=%s method=%s path=%s', request_id, request.method, request.url.path)
        response = JSONResponse({'detail':'An unexpected server error occurred.','request_id':request_id}, status_code=500)
    response.headers['X-Request-ID'] = request_id
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['X-Frame-Options'] = 'SAMEORIGIN'
    response.headers['Referrer-Policy'] = 'strict-origin-when-cross-origin'
    return response
