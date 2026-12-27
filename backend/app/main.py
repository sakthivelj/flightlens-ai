"""The REST API. Interactive documentation is at /api/docs."""
import asyncio
import contextlib
import ipaddress
import logging
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import polars as pl
from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from starlette.background import BackgroundTask
from starlette.datastructures import UploadFile

from . import __version__, privacy, report, series, store
from .parsers import LogError, detect
from .rules import catalogue

MAX_UPLOAD_MB = int(os.environ.get("MAX_UPLOAD_MB", "200"))
ANALYSIS_TIMEOUT_S = int(os.environ.get("ANALYSIS_TIMEOUT_S", "300"))
UPLOADS_PER_HOUR = int(os.environ.get("UPLOADS_PER_HOUR", "30"))
PROXY_HOPS = int(os.environ.get("PROXY_HOPS", "0"))  # proxies in front of the API that set X-Forwarded-For
MAX_QUEUE = int(os.environ.get("MAX_QUEUE", "20"))  # uploads waiting for analysis
log = logging.getLogger("uvicorn.error")

# ponytail: one in-process queue. Move to a shared queue when more than one API server is needed.
pool = ThreadPoolExecutor(int(os.environ.get("ANALYSIS_WORKERS", "1")))


def process(id: str) -> None:
    folder = store.folder(id)
    if not store.get(id) or not (folder / "upload").exists():
        store.set_status(id, "failed", "The upload was lost before it could be analysed. Please upload it again.")
        return
    store.set_status(id, "processing")
    try:
        p = subprocess.run([sys.executable, "-m", "app.worker", str(folder)], capture_output=True, encoding="utf-8",
                           errors="replace", timeout=ANALYSIS_TIMEOUT_S, cwd=Path(__file__).parent.parent)
        if p.returncode == 0:
            store.set_status(id, "done")
        elif p.returncode == 2:
            store.set_status(id, "failed", p.stdout.strip())
        else:
            log.error("analysis of %s failed:\n%s", id, p.stderr[-4000:])
            store.set_status(id, "failed", "The analysis stopped unexpectedly. This log may use a layout that is not supported yet.")
    except subprocess.TimeoutExpired:
        store.set_status(id, "failed", f"The analysis took longer than {ANALYSIS_TIMEOUT_S} seconds and was stopped.")
    except Exception:
        log.exception("analysis of %s failed", id)
        store.set_status(id, "failed", "The analysis could not be started.")
    finally:
        (folder / "upload").unlink(missing_ok=True)  # the raw log is not kept
        if not store.get(id):  # deleted while it was running
            store.delete(id)


async def housekeeping() -> None:
    while True:
        with contextlib.suppress(Exception):
            await asyncio.to_thread(store.purge)
        await asyncio.sleep(3600)


@contextlib.asynccontextmanager
async def lifespan(_: FastAPI):
    store.init()
    for id in store.unfinished():  # continue after a restart
        pool.submit(process, id)
    task = asyncio.create_task(housekeeping())
    yield
    task.cancel()


app = FastAPI(title="FlightLens AI API", version=__version__, lifespan=lifespan, docs_url="/api/docs",
              openapi_url="/api/openapi.json", redoc_url=None,
              description="Upload an ArduPilot DataFlash log, then poll the flight until its status is `done`. "
                          "A flight can be opened by anyone who knows its id, so treat ids as secrets.")
app.add_middleware(GZipMiddleware, minimum_size=2000)

_recent: dict[str, deque] = defaultdict(deque)


def _limited(ip: str) -> bool:
    now = time.monotonic()
    if len(_recent) > 10_000:
        for k in [k for k, q in _recent.items() if not q or now - q[-1] > 3600]:
            del _recent[k]
    q = _recent[ip]
    while q and now - q[0] > 3600:
        q.popleft()
    if len(q) >= UPLOADS_PER_HOUR:
        return True
    q.append(now)
    return False


@app.middleware("http")
async def guard(request: Request, call_next):
    """Refuse oversized or too frequent uploads before their body is read."""
    if request.method == "POST":
        size = request.headers.get("content-length", "")
        if not size.isdigit():
            return JSONResponse({"detail": "The upload must state its size."}, 411)
        if int(size) > (MAX_UPLOAD_MB << 20) + 65536:
            return JSONResponse({"detail": f"The file is larger than the {MAX_UPLOAD_MB} MB limit."}, 413)
        ip = request.client.host if request.client else "?"
        # Count from the right: a client can put anything it likes on the left.
        chain = [x.strip() for x in request.headers.get("x-forwarded-for", "").split(",") if x.strip()]
        if PROXY_HOPS and len(chain) >= PROXY_HOPS:
            ip = chain[-PROXY_HOPS]
        with contextlib.suppress(ValueError):  # one IPv6 customer owns at least a /64
            if ipaddress.ip_address(ip).version == 6:
                ip = str(ipaddress.ip_network(f"{ip}/64", strict=False))
        if await asyncio.to_thread(lambda: len(store.unfinished())) >= MAX_QUEUE:
            return JSONResponse({"detail": "The server is busy with other logs. Please try again in a few minutes."}, 503)
        if _limited(ip):
            return JSONResponse({"detail": "Too many uploads. Please try again in an hour."}, 429)
    response = await call_next(request)
    response.headers.setdefault("Cache-Control", "no-store")
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


def _flight(id: str) -> dict:
    row = store.get(id)
    if row is None:
        raise HTTPException(404, "This flight does not exist, has expired or was deleted.")
    return row


def _done(id: str) -> dict:
    row = _flight(id)
    if row["status"] != "done":
        raise HTTPException(409, "This flight has not been analysed." if row["status"] == "failed" else "The analysis is not finished yet.")
    return row


@app.post("/api/flights", status_code=202, openapi_extra={"requestBody": {"required": True, "content": {"multipart/form-data": {
    "schema": {"type": "object", "required": ["file"], "properties": {"file": {"type": "string", "format": "binary"}}}}}}})
async def upload(request: Request) -> dict:
    """Upload one log as the form field `file`. The type is decided from its content, not its name."""
    # Text fields would be held in memory, so only one file and nothing else is accepted.
    async with request.form(max_files=1, max_fields=0) as form:
        file = form.get("file")
        if not isinstance(file, UploadFile):
            raise HTTPException(400, "Send the log as the form field 'file'.")
        return await asyncio.to_thread(_accept, file)


def _accept(file: UploadFile) -> dict:
    try:
        detect(file.file.read(65536))
    except LogError as e:
        raise HTTPException(400, str(e)) from None
    file.file.seek(0)
    name = re.sub(r"[\x00-\x1f\x7f]", "", (file.filename or "flight").replace("\\", "/").rsplit("/", 1)[-1])[:150] or "flight"
    id = store.create(name, file.size or 0)
    try:
        with open(store.folder(id) / "upload", "wb") as f:
            while chunk := file.file.read(1 << 20):
                f.write(chunk)
    except OSError:
        store.delete(id)
        raise HTTPException(507, "The server has no space left for this upload.") from None
    pool.submit(process, id)
    return _flight(id) | {"analysis": None}


@app.get("/api/flights/{id}")
def flight(id: str) -> dict:
    row = _flight(id)
    return row | {"analysis": store.analysis(id) if row["status"] == "done" else None}


@app.delete("/api/flights/{id}", status_code=204)
def delete(id: str) -> None:
    """Permanently delete a flight and everything derived from it."""
    _flight(id)
    store.delete(id)


def _names(names: str) -> list[str]:
    return list(dict.fromkeys(n for n in names.split(",") if n))[:40]


@app.get("/api/flights/{id}/series")
def flight_series(id: str, names: str, t0: float | None = None, t1: float | None = None,
                  points: int = Query(2000, ge=10, le=20000)) -> dict:
    """Time series for charts. `names` is a comma-separated list of channel names."""
    _done(id)
    data = series.read(store.folder(id), _names(names), t0, t1)
    out = {}
    for n, (t, v) in data.items():
        tt, vv = series.reduce(t, v, points, even=n.startswith("xy_"))
        out[n] = {"t": tt, "v": vv}
    return out


_heavy = threading.BoundedSemaphore(2)


@contextlib.contextmanager
def _slot():
    """Exports are the only slow requests. Two at a time, so they cannot starve the rest of the API."""
    if not _heavy.acquire(timeout=10):
        raise HTTPException(503, "The server is busy with other exports. Please try again in a moment.")
    try:
        yield
    finally:
        _heavy.release()


def _name(filename: str, ext: str) -> str:
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", privacy.scrub_name(filename.rsplit(".", 1)[0])) or "flight"
    return f"{stem}_flightlens.{ext}"


def _download(content: bytes | str, media: str, filename: str, ext: str) -> Response:
    return Response(content, media_type=media, headers={"Content-Disposition": f'attachment; filename="{_name(filename, ext)}"'})


@app.get("/api/flights/{id}/report.pdf")
def report_pdf(id: str, coords: bool = False) -> Response:
    """PDF report. Real coordinates are left out unless `coords=1`."""
    row = _done(id)
    with _slot():
        return _download(report.build(row, store.analysis(id), store.folder(id), coords), "application/pdf", row["filename"], "pdf")


@app.get("/api/flights/{id}/export.json")
def export_json(id: str, coords: bool = False) -> Response:
    row = _done(id)
    with _slot():
        a = store.analysis(id)
        body = {"filename": row["filename"] if coords else privacy.scrub_name(row["filename"]), "size_bytes": row["size_bytes"],
                "created_at": row["created_at"], "analysis": a if coords else privacy.anonymise(a)}
        return _download(JSONResponse(body).body, "application/json", row["filename"], "json")


@app.get("/api/flights/{id}/export.csv")
def export_csv(id: str, names: str = "") -> Response:
    """Full-rate channels in long form: channel, time in seconds, value. Contains no coordinates."""
    row = _done(id)
    q = pl.scan_parquet(store.folder(id) / "series.parquet").filter(~pl.col("channel").str.starts_with("xy_"))
    if wanted := _names(names):
        q = q.filter(pl.col("channel").is_in(wanted))
    # Through a file, not memory: a long log can give hundreds of megabytes.
    fd, tmp = tempfile.mkstemp(suffix=".csv")
    os.close(fd)
    try:
        with _slot():
            q.rename({"t": "time_s", "v": "value"}).sink_csv(tmp)
    except BaseException:
        os.unlink(tmp)
        raise
    return FileResponse(tmp, media_type="text/csv", filename=_name(row["filename"], "csv"), background=BackgroundTask(os.unlink, tmp))


@app.get("/api/rules")
def rules() -> list[dict]:
    """Every diagnostic rule with its version, inputs and documentation."""
    return catalogue()


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok", "version": __version__}
