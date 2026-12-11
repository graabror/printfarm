"""Files › TDP packages: import a TDP zip from TDP Builder (app/domain/tdp.py).

Part of the Quality records feature (the switch ``records`` hides it). Operators import; everyone signed in sees
the list. The page says which sliced files came in, the TDP decision for each and where they are in Files. A
Quality record of such a file is then downloaded as a zip ("Download folder (zip)") and read into TDP Builder.
"""
from __future__ import annotations

import asyncio
import shutil
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, List

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from starlette.datastructures import UploadFile

from app.auth import csrf_ok
from app.domain.tdp import TdpError, TdpService
from app.i18n import Translator

MAX_TDP_BYTES = 4 * 1024 ** 3


def register(app: FastAPI, *, tdp: TdpService, records: Any, require: Callable[..., Any],
             render: Callable[..., HTMLResponse], forbidden: Callable[[], Exception], tr: Translator,
             lang_of: Callable[[Request], str]) -> None:

    def page(request: Request, s: Any, *, result: Dict[str, Any] = None, error: str = "",
             status_code: int = 200) -> HTMLResponse:
        rows = tdp.packages()
        groups: Dict[str, Dict[str, Any]] = {}
        for r in rows:
            g = groups.setdefault(r["package_hash"], {"name": r["package_name"], "version": r["package_version"],
                                                      "hash": r["package_hash"], "imported_at": r["imported_at"],
                                                      "imported_by": r["imported_by"], "variants": []})
            r["qual"] = records.qualification(r["file_sha256"], None)
            r["records"] = records.list(sha256=r["file_sha256"], limit=5)
            g["variants"].append(r)
        resp = render(request, "files_tdp.html", s, groups=list(groups.values()), result=result, error=error)
        resp.status_code = status_code
        return resp

    @app.get("/files/tdp", response_class=HTMLResponse)
    async def tdp_page(request: Request) -> Response:
        s = require(request)
        return page(request, s)

    @app.post("/files/tdp/import")
    async def tdp_import(request: Request) -> Response:
        s = require(request, "operator")
        lang = lang_of(request)
        form = await request.form(max_files=1, max_fields=5)
        if not csrf_ok(s.csrf, str(form.get("csrf", ""))):
            raise forbidden()
        upload = form.get("file")
        if not isinstance(upload, UploadFile) or not upload.filename:
            return page(request, s, error=tr.t("tdp.err.choose", lang), status_code=400)
        tmpdir = Path(tempfile.mkdtemp(prefix="pf-tdp-up-", dir=str(tdp.archive.files_dir)))
        try:
            tmp = tmpdir / "package.zip"

            def receive() -> Dict[str, Any]:
                written = 0
                with open(tmp, "wb") as out:
                    while True:
                        chunk = upload.file.read(1024 * 1024)
                        if not chunk:
                            break
                        written += len(chunk)
                        if written > MAX_TDP_BYTES:
                            raise TdpError("tdp.err.too_large")
                        out.write(chunk)
                return tdp.import_zip(tmp, s.user.username)

            result = await asyncio.to_thread(receive)
        except TdpError as exc:
            return page(request, s, error=tr.t(exc.key, lang, **exc.params), status_code=400)
        except Exception as exc:  # noqa: BLE001  an archive error (type, size) is shown, not a 500
            msgs = getattr(exc, "messages", None)
            text = " ".join(tr.text(m, lang) for m in msgs) if msgs else str(exc)
            return page(request, s, error=tr.t("tdp.err.add", lang, error=text), status_code=400)
        finally:
            await upload.close()
            shutil.rmtree(tmpdir, ignore_errors=True)
        return page(request, s, result=result)
