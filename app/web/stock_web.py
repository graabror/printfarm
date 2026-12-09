"""Stock (docs/features/stock.md, L1): the "Stock" page with filament per location.

Everyone logged in can see the stock. Operators can add, edit, move and take out. Only the administrator can
delete a location, and only when it is empty. The forms send back to the list with the same filter (``back``),
and each change gives a message with "Undo".
"""
from __future__ import annotations

import csv
import io
import json
from datetime import date, datetime, time as dtime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import urlencode

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from app.auth import csrf_ok
from app.domain.stock import (REASONS, StockError, StockRepo, iter_ids, parse_filament, parse_part,
                               parse_qty)
from app.i18n import Msg, Translator
from app.web.flash import set_flash

# Common filament colours in the form (the colour picker takes the rest). The key is the text key for the
# name.
PALETTE = (("black", "#111111"), ("white", "#f4f4f4"), ("grey", "#8a9099"), ("red", "#d7261e"),
           ("orange", "#f07c1b"), ("yellow", "#f2c418"), ("green", "#2f9e44"), ("blue", "#2a5bd7"),
           ("purple", "#7b3fc4"), ("pink", "#e85d9c"), ("brown", "#7a4a24"), ("natural", "#e9e2cf"))


def _json(data: Any) -> str:
    """JSON that can stand in <script type="application/json"> without a name with "</script>" breaking out.
    """
    return json.dumps(data).replace("<", "\\u003c")


def _cell(value: Any) -> str:
    """A cell in CSV. Text that starts with = + - @ (or tab/CR) gets an apostrophe in front, so spreadsheets do
    not run it
        as a formula (CSV injection). Numbers are written as numbers.
    """
    if value is None:
        return ""
    if isinstance(value, (int, float)):
        return str(value)
    v = str(value)
    return "'" + v if v[:1] in ("=", "+", "-", "@", "\t", "\r") else v


def _csv(rows: List[List[Any]], name: str) -> Response:
    """Semicolon and BOM, so Excel with Norwegian or Ukrainian settings opens the file correctly."""
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";", lineterminator="\r\n")
    for r in rows:
        w.writerow([_cell(c) for c in r])
    return Response("\ufeff" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})


def _local(iso: str) -> str:
    """Time in local time with 24 h (the operator wants the 24-hour clock everywhere)."""
    try:
        return datetime.fromisoformat(iso).astimezone().strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return iso


def _back(value: Any) -> str:
    v = str(value or "")
    return v if v == "/stock" or v.startswith("/stock?") else "/stock"


SHOW = 200  # lines of the stock list drawn at a time

def register(app: FastAPI, *, db: Any, require: Callable[..., Any], render: Callable[..., HTMLResponse],
             forbidden: Callable[[], Exception], tr: Translator, lang_of: Callable[[Request], str],
             audit: Callable[..., None], models: Callable[[], List[str]] = lambda: []) -> StockRepo:
    stock = StockRepo(db)

    async def form_of(request: Request, role: str = "operator") -> tuple:
        s = require(request, role)
        form = await request.form()
        if not csrf_ok(s.csrf, str(form.get("csrf", ""))):
            raise forbidden()
        return s, form

    def done(back: str, msg: Msg, move: Optional[int] = None) -> Response:
        return set_flash(RedirectResponse(back, status_code=303), msg, undo_stock=move)

    def failed(request: Request, back: str, exc: StockError) -> Response:
        return set_flash(RedirectResponse(back, status_code=303),
                         Msg("flash.stock_error", error=tr.text(exc.msg, lang_of(request))))

    def filters(qp: Any) -> Dict[str, Any]:
        if qp.get("tab") == "parts":
            return {"tab": "parts", "q": qp.get("q", "").strip()[:100], "loc": iter_ids(qp.getlist("loc")),
                    "fits": qp.getlist("fits")[:50], "low": qp.get("low") == "1"}
        return {"tab": "filament", "q": qp.get("q", "").strip()[:100], "loc": iter_ids(qp.getlist("loc")),
                "material": qp.getlist("material")[:50], "maker": qp.getlist("maker")[:50],
                "color": qp.getlist("color")[:50], "low": qp.get("low") == "1"}

    def data_for(flt: Dict[str, Any]) -> Dict[str, Any]:
        if flt["tab"] == "parts":
            return stock.part_rows(q=flt["q"], locs=flt["loc"], fits=flt["fits"], low=flt["low"])
        return stock.rows(q=flt["q"], locs=flt["loc"], materials=flt["material"], makers=flt["maker"],
                          colors=flt["color"], low=flt["low"])

    # --- lista ----------------------------------------------------------------------------------
    @app.get("/stock", response_class=HTMLResponse)
    async def stock_page(request: Request) -> HTMLResponse:
        s = require(request)
        qp = request.query_params
        keep = [(k, v) for k, v in qp.multi_items() if k != "again" and not k.startswith("a_")]
        here = "/stock" + (("?" + urlencode(keep)) if keep else "")  # "back" without the filled-in values for "one more"
        common = dict(back=here, locations=stock.locations(), reasons=REASONS,
                      can_edit=s.user.has_role("operator"), can_admin=s.user.has_role("admin"))
        flt = filters(qp)
        data = data_for(flt)
        # The list draws SHOW lines at a time: every line carries its own buttons, and a stock of 1 500 items
        # in four places made a page of 9.5 MB (measured 2026-12-07). The sums and the filter counts are for
        # everything that matches; the CSV file has every line.
        try:
            show = max(SHOW, min(int(qp.get("show", SHOW)), 100000))
        except ValueError:
            show = SHOW
        lines = len(data["rows"])
        data["rows"] = data["rows"][:show]
        rest = [(k, v) for k, v in keep if k != "show"]
        common["shown"] = {"n": len(data["rows"]), "of": lines, "step": min(SHOW, lines - len(data["rows"])),
                           "more_url": "/stock?" + urlencode(rest + [("show", show + SHOW)]) + "#stockMore"}
        csv_url = "/stock/export.csv" + (("?" + urlencode(rest)) if rest else "")
        common["csv_url"] = csv_url
        if flt["tab"] == "parts":  # reservedeler (L2)
            again = {k: qp.get("a_" + k, "") for k in ("loc_id",)} if qp.get("again") else None
            farm = sorted(set(models()) | {e["value"] for e in data["facets"]["fits"]}, key=str.lower)
            return render(request, "stock.html", s, tab="parts", data=data, flt=flt, again=again, models=farm,
                          existing=_json(stock.existing_parts()), **common)
        again = {k: qp.get("a_" + k, "") for k in ("maker", "material", "spool_g", "loc_id")} if qp.get("again") else None
        return render(request, "stock.html", s, tab="filament", data=data, flt=flt, suggest=stock.suggestions(),
                      palette=PALETTE, spools=(250, 1000, 2000, 5000), existing=_json(stock.existing()),
                      again=again, **common)

    # --- filament -------------------------------------------------------------------------------
    @app.post("/stock/add")
    async def stock_add(request: Request) -> Response:
        s, form = await form_of(request)
        back = _back(form.get("back"))
        if form.get("kind") == "part":
            try:
                p = parse_part(form)
                qty = parse_qty(form.get("qty"), allow_zero=True)
                _, move, before = stock.add_part(s.user.username, p, form.get("loc_id"), qty)
            except StockError as exc:
                return failed(request, back, exc)
            if form.get("again") == "1":
                back += ("&" if "?" in back else "?") + urlencode({"again": "1", "a_loc_id": form.get("loc_id", "")})
            msg = Msg("flash.stock_added_more", item=p.text(), before=before, after=before + qty) if before else \
                Msg("flash.stock_added", item=p.text(), n=qty)
            return done(back, msg, move)
        try:
            f = parse_filament(form)
            qty = parse_qty(form.get("qty"), allow_zero=True)
            item, move, before = stock.add_filament(s.user.username, f, form.get("loc_id"), qty)
        except StockError as exc:
            return failed(request, back, exc)
        if form.get("again") == "1":
            sep = "&" if "?" in back else "?"
            back += sep + urlencode({"again": "1", "a_maker": f.maker, "a_material": f.material,
                                     "a_spool_g": f.spool_g, "a_loc_id": form.get("loc_id", "")})
        msg = Msg("flash.stock_added_more", item=f.text(), before=before, after=before + qty) if before else \
            Msg("flash.stock_added", item=f.text(), n=qty)
        return done(back, msg, move)

    @app.post("/stock/step")
    async def stock_step(request: Request) -> Response:
        s, form = await form_of(request)
        back = _back(form.get("back"))
        delta = 1 if form.get("d") == "1" else -1
        try:
            move = stock.step(s.user.username, form.get("item"), form.get("loc"), delta)
        except StockError as exc:
            return failed(request, back, exc)
        m = stock.get_move(move)
        n = stock.qty(int(m["item_id"]), int(m["to_loc"] or m["from_loc"]))
        key = "flash.stock_in" if delta > 0 else "flash.stock_out"
        if stock.kind_of(m["item_id"]) == "part":
            key += "_part"
        return done(back, Msg(key, item=m["item_text"], n=n), move)

    @app.post("/stock/edit")
    async def stock_edit(request: Request) -> Response:
        s, form = await form_of(request)
        back = _back(form.get("back"))
        try:
            if form.get("kind") == "part":
                f = parse_part(form)
                qty = parse_qty(form.get("qty"), allow_zero=True)
                stock.update_part(s.user.username, form.get("item"), f)
            else:
                f = parse_filament(form)
                qty = parse_qty(form.get("qty"), allow_zero=True)
                stock.update_filament(s.user.username, form.get("item"), f)
            move = stock.set_qty(s.user.username, form.get("item"), form.get("loc"), qty)
        except StockError as exc:
            return failed(request, back, exc)
        return done(back, Msg("flash.stock_saved", item=f.text()), move)

    @app.post("/stock/move")
    async def stock_move(request: Request) -> Response:
        s, form = await form_of(request)
        back = _back(form.get("back"))
        try:
            move = stock.move(s.user.username, form.get("item"), form.get("loc"), form.get("to"),
                              parse_qty(form.get("qty")))
        except StockError as exc:
            return failed(request, back, exc)
        m = stock.get_move(move)
        return done(back, Msg("flash.stock_moved", item=m["item_text"], n=m["qty"], src=m["from_name"],
                              dst=m["to_name"]), move)

    @app.post("/stock/out")
    async def stock_out(request: Request) -> Response:
        s, form = await form_of(request)
        back = _back(form.get("back"))
        try:
            move = stock.take_out(s.user.username, form.get("item"), form.get("loc"), parse_qty(form.get("qty")),
                                  str(form.get("reason", "used")))
        except StockError as exc:
            return failed(request, back, exc)
        m = stock.get_move(move)
        return done(back, Msg("flash.stock_taken", item=m["item_text"], n=m["qty"]), move)

    @app.post("/stock/remove")
    async def stock_remove(request: Request) -> Response:
        s, form = await form_of(request)
        back = _back(form.get("back"))
        try:
            stock.remove_row(form.get("item"), form.get("loc"))
        except StockError as exc:
            return failed(request, back, exc)
        return done(back, Msg("flash.stock_removed"))

    @app.post("/stock/undo")
    async def stock_undo(request: Request) -> Response:
        s, form = await form_of(request)
        back = _back(form.get("back"))
        try:
            made = db.one("SELECT created_at FROM users WHERE username = ?", (s.user.username,))
            stock.undo(s.user.username, form.get("move"), made["created_at"] if made else None)
        except StockError as exc:
            return failed(request, back, exc)
        return done(back, Msg("flash.stock_undone"))

    # --- lokasjoner -----------------------------------------------------------------------------
    @app.post("/stock/locations")
    async def stock_loc_add(request: Request) -> Response:
        s, form = await form_of(request)
        back = _back(form.get("back"))
        try:
            stock.add_location(form.get("name"))
        except StockError as exc:
            return failed(request, back, exc)
        audit(request, s, "stock_location_added", str(form.get("name", ""))[:40])
        return done(back, Msg("flash.stock_loc_added", name=str(form.get("name", "")).strip()[:40]))

    @app.post("/stock/locations/{loc_id}")
    async def stock_loc_rename(request: Request, loc_id: int) -> Response:
        s, form = await form_of(request)
        back = _back(form.get("back"))
        try:
            name = stock.rename_location(loc_id, form.get("name"))
        except StockError as exc:
            return failed(request, back, exc)
        audit(request, s, "stock_location_renamed", name)
        return done(back, Msg("flash.stock_loc_saved", name=name))

    @app.post("/stock/locations/{loc_id}/delete")
    async def stock_loc_delete(request: Request, loc_id: int) -> Response:
        s, form = await form_of(request, "admin")
        back = _back(form.get("back"))
        try:
            name = stock.delete_location(loc_id)
        except StockError as exc:
            return failed(request, back, exc)
        audit(request, s, "stock_location_deleted", name)
        return done(back, Msg("flash.stock_loc_deleted", name=name))

    # --- CSV (L3) -------------------------------------------------------------------------------
    def state_text(r: Dict[str, Any], lang: str) -> str:
        return "" if r["state"] == "ok" else tr.t("stock.low" if r["state"] == "low" else "stock.empty", lang)

    @app.get("/stock/export.csv")
    async def stock_export(request: Request) -> Response:
        """The holdings as the list shows them (the same tab and filter)."""
        require(request)
        lang = lang_of(request)
        T = lambda k: tr.t(k, lang)  # noqa: E731
        flt = filters(request.query_params)
        data = data_for(flt)
        stamp = datetime.now().strftime("%Y%m%d-%H%M")
        if flt["tab"] == "parts":
            rows: List[List[Any]] = [[T("stock.col.part"), T("stock.col.part_no"), T("stock.col.fits"),
                                      T("stock.note"), T("stock.col.location"), T("stock.col.qty"),
                                      T("stock.low_below"), T("stock.f.stock")]]
            for r in data["rows"]:
                rows.append([r["name"], r["part_no"] or "", ", ".join(r["fits"]) or T("stock.fits_all"),
                             r["note"] or "", r["loc_name"], r["qty"], r["low_below"], state_text(r, lang)])
            return _csv(rows, f"lager-reservedeler-{stamp}.csv")
        rows = [[T("stock.col.maker"), T("stock.col.material"), T("stock.col.color"), T("stock.csv.hex"),
                 T("stock.csv.spool_g"), T("stock.col.location"), T("stock.col.qty"), T("stock.csv.total_g"),
                 T("stock.low_below"), T("stock.f.stock")]]
        for r in data["rows"]:
            rows.append([r["maker"], r["material"], r["color_name"] or T("stock.unknown"), r["color_hex"] or "",
                         r["spool_g"], r["loc_name"], r["qty"], r["qty"] * (r["spool_g"] or 0), r["low_below"],
                         state_text(r, lang)])
        return _csv(rows, f"lager-filament-{stamp}.csv")

    # --- historikk ------------------------------------------------------------------------------
    def period(start: str, end: str) -> tuple:
        today = date.today()
        try:
            d0 = date.fromisoformat(start) if start else today - timedelta(days=30)
            d1 = date.fromisoformat(end) if end else today
        except ValueError:
            d0, d1 = today - timedelta(days=30), today

        def utc(d: date) -> str:  # local days, stored in UTC
            return datetime.combine(d, dtime.min).astimezone().astimezone(timezone.utc).isoformat(timespec="seconds")

        return d0, d1, utc(d0), utc(d1 + timedelta(days=1))

    @app.get("/stock/history", response_class=HTMLResponse)
    async def stock_history(request: Request, start: str = "", end: str = "") -> HTMLResponse:
        s = require(request)
        d0, d1, a, b = period(start, end)
        moves = stock.history(a, b, limit=1000)
        return render(request, "stock_history.html", s, moves=moves, start=d0.isoformat(), end=d1.isoformat(),
                      csv_url="/stock/history.csv?" + urlencode({"start": d0.isoformat(), "end": d1.isoformat()}))

    @app.get("/stock/history.csv")
    async def stock_history_csv(request: Request, start: str = "", end: str = "") -> Response:
        """All movements in the period (not only the latest 1000 that the page shows)."""
        require(request)
        lang = lang_of(request)
        T = lambda k: tr.t(k, lang)  # noqa: E731
        d0, d1, a, b = period(start, end)
        rows: List[List[Any]] = [[T("stock.h.time"), T("stock.h.who"), T("stock.h.what"), T("stock.reason"),
                                  T("stock.h.item"), T("stock.from"), T("stock.until"), T("stock.col.qty"),
                                  T("stock.undone")]]
        for m in reversed(stock.history(a, b, limit=100000)):
            rows.append([_local(m["at"]), m["user"], T("stock.kind." + m["kind"]),
                         T("stock.reason." + m["reason"]) if m["reason"] and m["kind"] == "out" else "",
                         m["item_text"], m["from_name"] or "", m["to_name"] or "", m["qty"],
                         T("stock.undone") if m["undone"] else ""])
        return _csv(rows, f"lager-historikk-{d0.isoformat()}-{d1.isoformat()}.csv")

    return stock

