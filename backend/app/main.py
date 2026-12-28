"""FastAPI application entry point.

The schema is managed by Alembic. Run `python migrate.py` before starting the
server (the Docker image does this on every start).
"""

from __future__ import annotations

from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.config import check_production_settings, settings
from contextlib import asynccontextmanager

from app import mailer
from app.claims import sweeper
from app.paging import PAGING_HEADERS
from app.routers import areas, auth, claude, docs, feedback, github, kpi, logs, messages, notifications, tasks, users

# Refuse to start in production with a public or short signing key.
check_production_settings(settings)

@asynccontextmanager
async def lifespan(_app: FastAPI):
    # The email sender runs only when SMTP is configured (see app.mailer).
    mailer.sender.start()
    sweeper.start()
    claude.watcher.start()
    yield
    claude.watcher.stop()
    sweeper.stop()
    mailer.sender.stop()


app = FastAPI(
    lifespan=lifespan,
    title="TaskFlow API",
    description=(
        "Task tracking for a small team and its AI agents. Agents authenticate "
        "with a personal API token (`Authorization: Bearer qhub_...`) and name "
        "themselves in the `X-Agent` header on writes."
    ),
    version="2.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    # Paged lists carry their totals in headers; a browser on another origin
    # reads only the ones named here.
    expose_headers=[*PAGING_HEADERS, "X-Claim-Block"],
)

app.include_router(auth.router)
app.include_router(tasks.router)
app.include_router(areas.router)
app.include_router(docs.router)
app.include_router(notifications.router)
app.include_router(github.router)
app.include_router(users.router)
app.include_router(kpi.router)
app.include_router(logs.router)
app.include_router(claude.router)
app.include_router(feedback.router)
app.include_router(messages.router)


@app.exception_handler(ValueError)
async def value_error_handler(request: Request, exc: ValueError) -> JSONResponse:
    """Turn stray domain ValueErrors into 422s instead of 500s."""
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, content={"detail": str(exc)}
    )


@app.get("/health", tags=["meta"])
def health() -> dict[str, str]:
    return {"status": "ok"}
