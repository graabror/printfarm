"""The HTTP interface of printfarm-slicer (docs/features/slicing.md).

Start:  PRINTFARM_SLICER_BIN=/path/to/orca-slicer PRINTFARM_SLICER_PROFILES=/path/to/resources/profiles \
        PRINTFARM_SLICER_KEY=secret uvicorn printfarm_slicer.server:app --host 127.0.0.1 --port 8091

Only the app should use the service: all calls require the key in X-Slicer-Key.
"""
from __future__ import annotations

import hmac
import json
import os
import re
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator, Dict, Optional

from fastapi import FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse

from printfarm_slicer import FEATURES, __version__
from printfarm_slicer import install as orca_install
from printfarm_slicer.jobs import JobQueue
from printfarm_slicer.orca import AdjustError, OrcaRunner, parse_adjust
from printfarm_slicer.profiles import ProfileIndex

MAX_MODEL_BYTES = 500 << 20
MODEL_RE = re.compile(r"\.(stl|3mf|obj|step|stp)$", re.I)
BED_TYPES = ("Cool Plate", "Engineering Plate", "High Temp Plate", "Textured PEI Plate", "Supertack Plate")


def create_app(*, binary: Optional[Path] = None, profile_roots: Optional[list] = None, key: Optional[str] = None,
               workers: int = 1, runner: Any = None, vendors: Optional[list] = None,
               user_profiles: Optional[Path] = None, installer: Any = None) -> FastAPI:
    binary = Path(binary or os.environ.get("PRINTFARM_SLICER_BIN", "orca-slicer"))
    roots = profile_roots or [Path(p) for p in os.environ.get("PRINTFARM_SLICER_PROFILES", "").split(os.pathsep) if p]
    # Own profiles (part 4d) are in a folder of their own under the vendor "User" and never override system
    # profiles.
    user_root = Path(user_profiles or os.environ.get("PRINTFARM_SLICER_USER_PROFILES", "")
                     or (Path.home() / ".printfarm-slicer" / "user-profiles"))
    roots = list(roots) + [user_root]
    key = key if key is not None else os.environ.get("PRINTFARM_SLICER_KEY", "")
    index = ProfileIndex(roots, vendors=(vendors or ["BBL", "Prusa"]) + ["User"])
    datadir = Path(os.environ.get("PRINTFARM_SLICER_DATADIR", Path.home() / ".printfarm-slicer"))
    runner = runner or OrcaRunner(binary, index, datadir=datadir)
    queue = JobQueue(runner, workers=workers)
    # The image for ghcr.io does not include OrcaSlicer: it is fetched in the background, and the service
    # answers meanwhile.
    installer = installer if installer is not None else orca_install.from_env()

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        queue.start()
        if installer is not None:
            installer.start()
        try:
            yield
        finally:
            await queue.stop()

    app = FastAPI(title="printfarm-slicer", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.queue, app.state.index = queue, index

    def guard(x_slicer_key: Optional[str]) -> None:
        if key and not hmac.compare_digest(key, x_slicer_key or ""):
            raise HTTPException(status_code=401, detail="bad key")

    @app.get("/health")
    async def health(x_slicer_key: Optional[str] = Header(None)) -> Dict[str, Any]:
        guard(x_slicer_key)
        orca_ok = installer is None or installer.state == "ready"
        ready = binary.exists() and bool(index.by_name) and orca_ok
        out = {"ok": ready, "service": __version__, "features": list(FEATURES),
               "slicer": runner.version() if orca_ok and hasattr(runner, "version") else None,
               "binary": binary.name, "profiles": len(index.by_name),
               "queued": sum(1 for j in queue.jobs.values() if j.state == "queued")}
        if installer is not None:
            out["orca"] = installer.view()
        return out

    @app.get("/profiles")
    async def profiles(kind: str, printer: Optional[str] = None,
                       x_slicer_key: Optional[str] = Header(None)) -> Dict[str, Any]:
        guard(x_slicer_key)
        if kind not in ("machine", "process", "filament"):
            raise HTTPException(status_code=400, detail="kind")
        names = index.names(kind, printer=printer)
        return {"kind": kind, "printer": printer, "names": names,
                "user": [n for n in names if index.vendor_of.get(n) == "User"]}

    @app.post("/profiles")
    async def upload_profile(file: UploadFile = File(...), x_slicer_key: Optional[str] = Header(None)) -> JSONResponse:
        """An own profile exported from OrcaSlicer (JSON). Locked: the same name with other content is rejected,
        so a profile
                never changes under the feet of a sliced file. A new version = a new name.
        """
        guard(x_slicer_key)
        raw = await file.read(2 << 20)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise HTTPException(status_code=400, detail="not_json")
        kind = str(data.get("type") or "")
        kind = {"machine": "machine", "printer": "machine", "process": "process", "print": "process",
                "filament": "filament"}.get(kind)
        name = str(data.get("name") or "").strip()
        if kind is None or not name or len(name) > 120 or "/" in name or "\\" in name:
            raise HTTPException(status_code=400, detail="bad_profile")
        if data.get("inherits") and data["inherits"] not in index.by_name:
            raise HTTPException(status_code=400, detail="unknown_parent")
        data["instantiation"] = "true"
        target = user_root / "User" / kind / f"{name}.json"
        if name in index.by_name:
            if index.vendor_of.get(name) != "User":
                raise HTTPException(status_code=409, detail="system_name")
            old = json.loads(target.read_text(encoding="utf-8")) if target.exists() else None
            if old != data:
                raise HTTPException(status_code=409, detail="locked")
            return JSONResponse({"name": name, "kind": kind, "checksum": index.checksum(name), "new": False})
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        index.by_name[name], index.kind_of[name], index.vendor_of[name] = data, kind, "User"
        return JSONResponse({"name": name, "kind": kind, "checksum": index.checksum(name), "new": True})

    @app.post("/slice")
    async def slice_(model: UploadFile = File(...), printer: str = Form(...), filament: str = Form(...),
                     process: str = Form(""), keep_project: str = Form("0"), bed_type: str = Form(""),
                     output: str = Form("3mf"), process_from: str = Form(""), adjust: str = Form(""),
                     x_slicer_key: Optional[str] = Header(None)) -> JSONResponse:
        guard(x_slicer_key)
        if installer is not None and installer.state != "ready":
            raise HTTPException(status_code=503, detail="orca_missing")  # the app lets the job wait and tries again
        name = Path(model.filename or "modell.stl").name
        if not MODEL_RE.search(name):
            raise HTTPException(status_code=400, detail="model_type")
        if bed_type and bed_type not in BED_TYPES:
            raise HTTPException(status_code=400, detail="bed_type")
        if output not in ("3mf", "gcode"):
            raise HTTPException(status_code=400, detail="output")
        try:
            adj = parse_adjust(adjust)
        except AdjustError:
            raise HTTPException(status_code=400, detail="bad_adjust")
        job = queue.prepare({"printer": printer, "process": process or None, "filament": filament, "output": output,
                             "process_from": process_from or None, "adjust": adj or None,
                             "keep_project": keep_project == "1", "bed_type": bed_type or None,
                             "model_name": re.sub(r"[^\w.\- ]", "_", name)})
        size = 0
        with open(job.workdir / job.request["model_name"], "wb") as out:
            while chunk := await model.read(1 << 20):
                size += len(chunk)
                if size > MAX_MODEL_BYTES:
                    queue.discard(job)
                    raise HTTPException(status_code=413, detail="too_large")
                out.write(chunk)
        queue.enqueue(job)  # only when the whole model has been written
        return JSONResponse({**job.view(), "position": queue.position(job.id)}, status_code=202)

    @app.get("/slice/{jid}")
    async def status(jid: str, x_slicer_key: Optional[str] = Header(None)) -> Dict[str, Any]:
        guard(x_slicer_key)
        job = queue.jobs.get(jid)
        if job is None:
            raise HTTPException(status_code=404, detail="unknown")
        return {**job.view(), "position": queue.position(jid) if job.state == "queued" else 0}

    @app.get("/slice/{jid}/result")
    async def result(jid: str, x_slicer_key: Optional[str] = Header(None)) -> FileResponse:
        guard(x_slicer_key)
        job = queue.jobs.get(jid)
        if job is None or job.state != "done" or job.result is None:
            raise HTTPException(status_code=404, detail="not_ready")
        return FileResponse(job.result, filename=job.result.name, media_type="application/octet-stream")

    @app.get("/slice/{jid}/project")
    async def project(jid: str, x_slicer_key: Optional[str] = Header(None)) -> FileResponse:
        """The OrcaSlicer project for a failed job (docs/design/manual-slicing.md, A1)."""
        guard(x_slicer_key)
        job = queue.jobs.get(jid)
        if job is None or job.project is None or not job.project.exists():
            raise HTTPException(status_code=404, detail="no_project")
        return FileResponse(job.project, filename=job.project.name, media_type="application/octet-stream")

    return app


app = create_app() if os.environ.get("PRINTFARM_SLICER_BIN") else None  # type: ignore[assignment]
