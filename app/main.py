import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app import accounts, catalogue, checkout, genie, group_cart, tracking
from app.db import engine
from app.mcp_server import mcp_lifespan, mcp_route


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if os.environ.get("TWIGGY_MIGRATE_DIET") == "1":
        from app.migrate import upgrade_eggetarian

        await run_in_threadpool(upgrade_eggetarian)
    # Local setup is automatic. Hosted processes use the explicit setup command.
    if not os.environ.get("DATABASE_URL"):
        from app.setup_db import initialize_database

        initialize_database()
    async with mcp_lifespan(_app):
        yield


app = FastAPI(title="Twiggy Commerce API", version="0.2.0", lifespan=lifespan)
for module in (accounts, catalogue, checkout, genie, group_cart, tracking):
    app.include_router(module.router, prefix="/api")


@app.exception_handler(RequestValidationError)
async def validation_error(_request: Request, exc: RequestValidationError) -> JSONResponse:
    errors = [
        {"loc": error["loc"], "type": error["type"], "msg": error["msg"]} for error in exc.errors()
    ]
    return JSONResponse(status_code=422, content={"detail": errors})


@app.get("/health", tags=["Operations"])
def health():
    try:
        with Session(engine) as db:
            db.execute(select(catalogue.Restaurant.id).limit(1)).scalar_one()
    except (SQLAlchemyError, LookupError):
        return JSONResponse(status_code=503, content={"status": "unavailable"})
    return {"status": "ok"}


app.router.routes.append(mcp_route)
web_dist = Path(__file__).resolve().parents[1] / "web" / "dist"
if (web_dist / "index.html").is_file():
    app.mount("/", StaticFiles(directory=web_dist, html=True), name="web")
