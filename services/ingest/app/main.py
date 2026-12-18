import logging
import os
import threading
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, ValidationError
from starlette.concurrency import run_in_threadpool

from .events import Event
from .pipeline import Pipeline
from .silver import SilverWriter
from .sot_client import SotClient
from .store import S3Store

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("ingest")

store = S3Store(
    os.environ.get("S3_ENDPOINT", "http://localhost:9000"),
    os.environ.get("S3_ACCESS_KEY", "pocadmin"),
    os.environ.get("S3_SECRET_KEY", "pocsecret123"),
    os.environ.get("S3_BUCKET", "mgp-events"),
)
pipeline = Pipeline(
    store,
    SilverWriter(store),
    SotClient(os.environ.get("SOT_URL", "http://localhost:8001")),
)
FLUSH_SECONDS = float(os.environ.get("FLUSH_SECONDS", "10"))


def background(stop: threading.Event) -> None:
    while not stop.wait(FLUSH_SECONDS):
        for task in (pipeline.silver.flush, pipeline.retry_pending):
            try:
                task()
            except Exception:
                log.exception("background task failed")


@asynccontextmanager
async def lifespan(_: FastAPI):
    store.ensure_bucket()
    log.info("recovered %s events into silver", pipeline.recover_silver())
    stop = threading.Event()
    thread = threading.Thread(target=background, args=(stop,), daemon=True)
    thread.start()
    yield
    stop.set()
    thread.join()
    pipeline.silver.flush()


app = FastAPI(title="MGP Ingest", lifespan=lifespan)


@app.exception_handler(httpx.HTTPError)
async def sot_unavailable(_: Request, exc: httpx.HTTPError):
    from fastapi.responses import JSONResponse

    return JSONResponse({"detail": f"Source of Truth API unavailable: {exc}"}, status_code=502)


@app.get("/health")
def health():
    return {"ok": True}


@app.post("/webhooks/mgp", status_code=202)
async def webhook(request: Request):
    payload = await request.body()
    try:
        event = Event.model_validate_json(payload)
    except ValidationError as exc:
        raise HTTPException(422, exc.errors(include_url=False, include_context=False, include_input=False))
    return await run_in_threadpool(pipeline.ingest, event, payload)


@app.get("/events")
def events(limit: int = 30):
    return pipeline.recent_events(min(max(limit, 1), 200))


@app.get("/catalog")
def catalog():
    return pipeline.catalog()


@app.get("/stats")
def stats():
    return {
        "raw_events": len(store.list("raw/")),
        "parquet_files": len(store.list("silver/")),
        "pending_forward": len(store.list("pending/")),
    }


class BackfillRequest(BaseModel):
    section: str
    attribute_paths: list[str] | None = None
    dry_run: bool = False


@app.post("/backfill")
def backfill(body: BackfillRequest):
    try:
        return pipeline.backfill(body.section, body.attribute_paths, body.dry_run)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
