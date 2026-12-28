"""OSPilot API application assembly.

Business logic lives in ``app.modules`` (one package per domain), cross-domain
orchestration in ``app.services``, cross-domain primitives in ``app.shared``
and external process adapters in ``app.infrastructure``.  This module only
builds the FastAPI application: middleware, exception handlers, the health
probe and router registration.

Routers are registered in the order their first route appeared in the former
single-file ``main.py`` so route matching is unchanged.
"""
import logging

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException as StarletteHTTPException

from .config import get_settings, validate_runtime_secrets
from .http_idempotency import IdempotencyMiddleware
from .modules.administration.router import router as administration_router
from .modules.appeals.router import router as appeals_router
from .modules.assignments.router import router as assignments_router
from .modules.auth.router import router as auth_router
from .modules.courses.router import router as courses_router
from .modules.exports.router import router as exports_router
from .modules.grading.router import router as grading_router
from .modules.invites.router import router as invites_router
from .modules.questions.router import router as questions_router
from .modules.sessions.router import router as sessions_router
from .modules.submissions.router import router as submissions_router
from .security import get_db, trusted_browser_origins
from .shared.problem import _problem_response

settings = get_settings()
validate_runtime_secrets(settings)
app = FastAPI(title="OSPilot API", version="1.5.2")
# Idempotency is added before CORS so CORS remains the outer middleware and
# replayed responses still carry the trusted-origin headers.
app.add_middleware(IdempotencyMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=sorted(trusted_browser_origins()),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

logger = logging.getLogger("ospilot.api")


@app.exception_handler(StarletteHTTPException)
async def http_exception_problem(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    return _problem_response(
        request,
        exc.status_code,
        exc.detail,
        headers=getattr(exc, "headers", None),
    )


@app.exception_handler(RequestValidationError)
async def validation_exception_problem(request: Request, exc: RequestValidationError) -> JSONResponse:
    # Do not echo raw validation input: some bodies contain passwords.  The
    # contract expects 400 for missing/invalid required request fields.
    return _problem_response(request, 400, "request validation failed", "validation_error")


@app.exception_handler(Exception)
async def unhandled_exception_problem(request: Request, exc: Exception) -> JSONResponse:
    logger.exception("unhandled API exception path=%s", request.url.path)
    return _problem_response(request, 500, "internal server error", "internal_error")


@app.get("/healthz")
@app.get("/api/v1/healthz")
def healthz(db: Session = Depends(get_db)) -> dict:
    db.execute(text("select 1"))
    return {"status": "ok"}


app.include_router(auth_router)
app.include_router(administration_router)
app.include_router(courses_router)
app.include_router(invites_router)
app.include_router(questions_router)
app.include_router(assignments_router)
app.include_router(sessions_router)
app.include_router(submissions_router)
app.include_router(grading_router)
app.include_router(appeals_router)
app.include_router(exports_router)
