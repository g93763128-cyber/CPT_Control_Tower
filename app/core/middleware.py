"""Request correlation and baseline HTTP security headers."""
import uuid
import os
import re
from fastapi import Request
from fastapi.responses import JSONResponse
from app.core.logging_config import logger

async def request_safety_middleware(request: Request, call_next):
    request_id = re.sub(r'[^A-Za-z0-9._-]', '', request.headers.get('X-Request-ID', '').strip())[:100] or uuid.uuid4().hex
    request.state.request_id = request_id
    try:
        response = await call_next(request)
    except Exception:
        logger.exception('Unhandled request failure request_id=%s method=%s path=%s', request_id, request.method, request.url.path)
        response = JSONResponse({'detail':'An unexpected server error occurred.','request_id':request_id}, status_code=500)
    response.headers['X-Request-ID'] = request_id
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['X-Frame-Options'] = 'DENY'
    response.headers['Referrer-Policy'] = 'strict-origin-when-cross-origin'
    response.headers['Content-Security-Policy'] = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'"
    if os.getenv('JSW_COOKIE_SECURE', '1').strip().lower() in {'1', 'true', 'yes', 'on'}:
        response.headers['Strict-Transport-Security'] = 'max-age=31536000; includeSubDomains'
    if request.url.path.startswith('/api/') or request.url.path == '/' or request.url.path.startswith('/static/'):
        response.headers['Cache-Control'] = 'private, no-store'
    return response
