"""Stock (docs/features/stock.md): the "Stock" page with filament, parts, consumables and tools per location.

Everyone logged in can see the stock. Operators can add, edit, move, take out, import, count and change Stock
settings. Only the administrator can delete a location, and only when it is empty. The forms send back to the
list with the same filter (``back``), and each change gives a message with "Undo".
"""
from __future__ import annotations

import csv
import io
import json
import re
from datetime import date, datetime, time as dtime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import urlencode

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from app import qr
from app.auth import csrf_ok, now_iso
from app.domain.stock import (CATEGORIES, OPTION_FIELDS, REASONS, StockError, StockRepo, category_of, iter_ids,
                               parse_filament, parse_part, parse_qty, qty_text, unit_forms)
from app.i18n import LANGS, Msg, Translator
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
    if v == "/stock" or v.startswith("/stock?"):
        return v
    if v.startswith("/stock/") and "//" not in v and "\\" not in v and ".." not in v:
        return v  # Stock settings, an item's page
    return "/stock"


SHOW = 200  # lines of the stock list drawn at a time
MAX_IMPORT_BYTES = 2 * 1024 * 1024
MAX_IMPORT_ROWS = 5000
# Stock settings (the settings table) and their defaults.
SETTINGS = {"stock.count_mode": "0", "stock.attention": "1", "stock.notify": "1", "stock.label_format": "a4",
            "stock.label_base": ""}
# Label formats: an A4 sheet (3 × 8 labels of 70 × 37 mm) or one label per page on a label printer (width × height).
LABEL_FORMATS = ("a4", "62x29", "54x25", "57x32", "50x30", "100x50")
# The CSV columns, in order, for each tab: (field, text key). The import reads the same headings in any of the
# app's languages; "total_g" and "state" are only for reading and are skipped by the import.
COLUMNS = {
    "filament": (("maker", "stock.col.maker"), ("material", "stock.col.material"), ("color_name", "stock.col.color"),
                 ("color_hex", "stock.csv.hex"), ("spool_g", "stock.csv.spool_g"), ("where", "stock.col.location"),
                 ("qty", "stock.col.qty"), ("total_g", "stock.csv.total_g"), ("low_below", "stock.low_below"),
                 ("order_up_to", "stock.order_up_to"), ("supplier", "stock.col.supplier"),
                 ("part_no", "stock.col.part_no"), ("price", "stock.price"), ("note", "stock.note"),
                 ("state", "stock.f.stock")),
    "parts": (("kind", "stock.col.kind"), ("name", "stock.col.part"), ("type", "stock.col.type"),
              ("fits", "stock.col.fits"), ("supplier", "stock.col.supplier"), ("part_no", "stock.col.part_no"),
              ("unit", "stock.unit"), ("price", "stock.price"), ("where", "stock.col.location"),
              ("qty", "stock.col.qty"), ("low_below", "stock.low_below"), ("order_up_to", "stock.order_up_to"),
              ("note", "stock.note"), ("state", "stock.f.stock")),
}
NEEDED = {"filament": ("maker", "material", "color_name", "spool_g", "where", "qty"),
          "parts": ("name", "where", "qty")}


def qr_base_ok(base: str, host_allowed: Callable[[str], bool]) -> bool:
    """"Address in QR codes" (the Stock and the printer labels): only an address of this app: http(s), a host the
    app answers to (access.host_allowed, so an IP, a local name or PRINTFARM_ALLOWED_HOSTS), an optional port and
    no path, query or user part. A QR label must never send whoever scans it to another site."""
    m = re.fullmatch(r"(https?)://([A-Za-z0-9.\-]+|\[[0-9A-Fa-f:.]+\])(:\d{1,5})?", base)
    if not m or len(base) > 200:
        return False
    if m.group(3) and not 0 < int(m.group(3)[1:]) < 65536:
        return False
    return bool(host_allowed(m.group(2) + (m.group(3) or "")))


def _uncell(v: str) -> str:
    """The opposite of ``_cell``: the apostrophe the export puts before = + - @ is taken away again."""
    v = v.strip()
    return v[1:] if len(v) > 1 and v[0] == "'" and v[1] in "=+-@\t\r" else v


def decode_csv(raw: bytes) -> tuple:
    """(text, note key or "") from an uploaded file. UTF-8 (with or without BOM) and UTF-16 with BOM are read as
    they are; anything else as Windows-1252, with a note to check the letters. An Excel or other binary file is
    refused."""
    if raw[:2] == b"PK" or raw[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        raise StockError(Msg("stock.err.import_excel"))
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        try:
            return raw.decode("utf-16"), ""
        except UnicodeDecodeError:
            raise StockError(Msg("stock.err.import_encoding")) from None
    if b"\x00" in raw:
        raise StockError(Msg("stock.err.import_encoding"))
    try:
        return raw.decode("utf-8-sig"), ""
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace"), "stock.import_cp1252"


def register(app: FastAPI, *, db: Any, require: Callable[..., Any], render: Callable[..., HTMLResponse],
             forbidden: Callable[[], Exception], tr: Translator, lang_of: Callable[[Request], str],
             audit: Callable[..., None], models: Callable[[], List[str]] = lambda: [],
             notify_low: Optional[Callable[[List[Dict[str, Any]]], None]] = None,
             host_allowed: Callable[[str], bool] = lambda host: False) -> StockRepo:
    stock = StockRepo(db)

    def setting(key: str) -> str:
        r = db.one("SELECT value FROM settings WHERE key = ?", (key,))
        return r["value"] if r is not None else SETTINGS[key]

    def save_setting(key: str, value: str, user: str) -> None:
        db.execute("INSERT INTO settings (key, value, updated_at, updated_by) VALUES (?,?,?,?) "
                   "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at, "
                   "updated_by = excluded.updated_by", (key, value, now_iso(), user))

    def counting() -> bool:
        return setting("stock.count_mode") == "1"

    # The names of the fixed kinds in every language (lower case) → their key, so "Forbruksvare" typed in a
    # Norwegian page and "Consumable" in an English CSV file both mean "consumable".
    def kind_labels() -> Dict[str, str]:
        return {tr.t("stock.cat." + k, lg).lower(): k for k in ("filament",) + CATEGORIES for lg in LANGS}

    def kind_text(cat: str, lang: str) -> str:
        return tr.t("stock.cat." + cat, lang) if cat in ("filament",) + CATEGORIES else cat

    def options_for(lang: str) -> Dict[str, Any]:
        o = stock.options()
        o["kind"] = [kind_text(v, lang) for v in o["kind"]]
        o["kind_part"] = [v for v in o["kind"] if v != kind_text("filament", lang)]
        o["unit"] = o["unit"] + [u for u in (tr.t("stock.unit." + k, lang) for k in ("pcs", "pack", "m", "l", "kg", "roll"))
                                 if u.lower() not in {x.lower() for x in o["unit"]}]
        return o

    async def form_of(request: Request, role: str = "operator") -> tuple:
        s = require(request, role)
        form = await request.form()
        if not csrf_ok(s.csrf, str(form.get("csrf", ""))):
            raise forbidden()
        return s, form

    def done(back: str, msg: Msg, move: Optional[int] = None) -> Response:
        went_low = stock.take_low()
        if went_low and notify_low is not None and setting("stock.notify") == "1":
            notify_low(went_low)
        return set_flash(RedirectResponse(back, status_code=303), msg, undo_stock=move)

    def failed(request: Request, back: str, exc: StockError) -> Response:
        return set_flash(RedirectResponse(back, status_code=303),
                         Msg("flash.stock_error", error=tr.text(exc.msg, lang_of(request))))

    def filters(qp: Any) -> Dict[str, Any]:
        item = qp.get("item", "")
        item_id = int(item) if item.isdigit() else None
        if qp.get("tab") == "parts":
            return {"tab": "parts", "q": qp.get("q", "").strip()[:100], "loc": iter_ids(qp.getlist("loc")),
                    "fits": qp.getlist("fits")[:50], "kind": qp.getlist("kind")[:50], "low": qp.get("low") == "1",
                    "item": item_id}
        return {"tab": "filament", "q": qp.get("q", "").strip()[:100], "loc": iter_ids(qp.getlist("loc")),
                "material": qp.getlist("material")[:50], "maker": qp.getlist("maker")[:50],
                "color": qp.getlist("color")[:50], "low": qp.get("low") == "1", "item": item_id}

    def data_for(flt: Dict[str, Any]) -> Dict[str, Any]:
        if flt["tab"] == "parts":
            return stock.part_rows(q=flt["q"], locs=flt["loc"], fits=flt["fits"], low=flt["low"], kinds=flt["kind"],
                                   item=flt["item"])
        return stock.rows(q=flt["q"], locs=flt["loc"], materials=flt["material"], makers=flt["maker"],
                          colors=flt["color"], low=flt["low"], item=flt["item"])

    def where_of(form: Any) -> Any:
        """The location in a form: the open "Where" field (a new name makes a new location) or the old loc_id."""
        name = str(form.get("where") or "").strip()
        if name:
            return stock.location_by_name(name, create=True)
        return form.get("loc_id")

    def parse_item(form: Any) -> Any:
        cat = category_of(form.get("kind") or "", kind_labels())
        if cat in ("", "filament"):
            return parse_filament(form)
        return parse_part(form, cat)

    # --- lista ----------------------------------------------------------------------------------
    @app.get("/stock", response_class=HTMLResponse)
    async def stock_page(request: Request) -> HTMLResponse:
        s = require(request)
        qp = request.query_params
        keep = [(k, v) for k, v in qp.multi_items() if k != "again" and not k.startswith("a_")]
        here = "/stock" + (("?" + urlencode(keep)) if keep else "")  # "back" without the filled-in values for "one more"
        lang = lang_of(request)
        locations = stock.locations()
        common = dict(back=here, locations=locations, reasons=REASONS,
                      locs_json=_json({l["name"].lower(): str(l["id"]) for l in locations}),
                      can_edit=s.user.has_role("operator"), can_admin=s.user.has_role("admin"),
                      options=_json(options_for(lang)), kind_text=lambda c: kind_text(c, lang),
                      remove_max=stock.REMOVE_MAX, counting=counting(), labels_url="/stock/labels" + (("?" + urlencode(
                          [(k, v) for k, v in keep if k != "show"])) if keep else ""))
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
        # The add form has both kinds of field (the Kind field switches between them)
        fits_used = stock.fits_models()
        common.update(palette=PALETTE, spools=(250, 1000, 2000, 5000),
                      models=sorted(set(models()) | fits_used, key=str.lower),
                      existing=_json({"filament": stock.existing(), "parts": stock.existing_parts(),
                                     "part_units": stock.existing_part_units(),
                                     # "2 метри → 5 метрів": the forms of the fixed units in the page's language
                                     "unit_forms": unit_forms(lang)}))
        if flt["tab"] == "parts":  # everything that is not filament
            again = {k: qp.get("a_" + k, "") for k in ("loc_id", "kind")} if qp.get("again") else None
            if again:
                again["where"] = next((l["name"] for l in locations if str(l["id"]) == again["loc_id"]), "")
            return render(request, "stock.html", s, tab="parts", data=data, flt=flt, again=again, **common)
        again = {k: qp.get("a_" + k, "") for k in ("maker", "material", "spool_g", "loc_id")} if qp.get("again") else None
        if again:
            again["where"] = next((l["name"] for l in locations if str(l["id"]) == again["loc_id"]), "")
        return render(request, "stock.html", s, tab="filament", data=data, flt=flt, again=again, **common)

    # --- filament -------------------------------------------------------------------------------
    @app.post("/stock/add")
    async def stock_add(request: Request) -> Response:
        s, form = await form_of(request)
        back = _back(form.get("back"))
        try:
            obj = parse_item(form)
            qty = parse_qty(form.get("qty"), allow_zero=True)
            loc = where_of(form)
            if hasattr(obj, "spool_g"):
                _, move, before = stock.add_filament(s.user.username, obj, loc, qty)
            else:
                item_id, move, before = stock.add_part(s.user.username, obj, loc, qty)
        except StockError as exc:
            return failed(request, back, exc)
        loc_id = stock.location_by_name(form.get("where")) if form.get("where") else form.get("loc_id", "")
        if form.get("again") == "1":
            sep = "&" if "?" in back else "?"
            if hasattr(obj, "spool_g"):
                back += sep + urlencode({"again": "1", "a_maker": obj.maker, "a_material": obj.material,
                                         "a_spool_g": obj.spool_g, "a_loc_id": loc_id or ""})
            else:
                back += sep + urlencode({"again": "1", "a_loc_id": loc_id or "", "a_kind": obj.category})
        if before and not hasattr(obj, "spool_g"):  # a part: "2 metres → 6 metres", in the stored row's unit
            unit = stock.item(item_id).get("unit")
            msg = Msg("flash.stock_added_more", item=obj.text(), before=qty_text(before, unit).to_json(),
                      after=qty_text(before + qty, unit).to_json())
        else:
            msg = Msg("flash.stock_added_more", item=obj.text(), before=before, after=before + qty) if before else \
            Msg("flash.stock_added", item=obj.text(), n=qty)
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
            # "now 5 metres": the unit as the row shows it (a nested message, translated with the flash)
            now = qty_text(n, stock.item(m["item_id"]).get("unit")).to_json()
            return done(back, Msg(key, item=m["item_text"], n=now), move)
        return done(back, Msg(key, item=m["item_text"], n=n), move)

    @app.post("/stock/edit")
    async def stock_edit(request: Request) -> Response:
        s, form = await form_of(request)
        back = _back(form.get("back"))
        try:
            if stock.kind_of(int(form.get("item") or 0) if str(form.get("item") or "").isdigit() else 0) == "part":
                cat = category_of(form.get("kind") or "part", kind_labels())
                f = parse_part(form, "part" if cat in ("", "filament") else cat)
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

    @app.post("/stock/remove-selected")
    async def stock_remove_selected(request: Request) -> Response:
        """Rows ticked in the list, removed together, also with stock left (feedback farm-50). One Undo, in History."""
        s, form = await form_of(request)
        back = _back(form.get("back"))
        rows = []
        for v in form.getlist("row")[:stock.REMOVE_MAX + 1]:
            item, _, loc = str(v).partition(":")
            rows.append((item, loc))
        try:
            bid, n, stocked = stock.remove_rows(s.user.username, rows)
        except StockError as exc:
            return failed(request, back, exc)
        audit(request, s, "stock_rows_removed", f"batch {bid}: {n} rows, {stocked} with stock")
        if not stocked:
            return done(back, Msg("flash.stock_rows_removed_empty", n=n))
        return done(back, Msg("flash.stock_rows_removed", n=n, stocked=stocked))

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
            stock.add_location(form.get("name"), form.get("area"))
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
            if "area" in form:
                stock.set_area(loc_id, form.get("area"))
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

    def csv_row(tab: str, r: Dict[str, Any], lang: str) -> List[Any]:
        T = lambda k: tr.t(k, lang)  # noqa: E731
        v = dict(r)
        v["where"] = r["loc_name"]
        v["state"] = state_text(r, lang)
        if tab == "parts":
            v["kind"] = kind_text(r["category"], lang)
            v["fits"] = ", ".join(r["fits"]) or T("stock.fits_all")
        else:
            v["color_name"] = r["color_name"] or T("stock.unknown")
            v["color_hex"] = r["color_hex"] or ""
            v["total_g"] = r["qty"] * (r["spool_g"] or 0)
        return [v.get(f) if v.get(f) is not None else "" for f, _ in COLUMNS[tab]]

    @app.get("/stock/export.csv")
    async def stock_export(request: Request) -> Response:
        """The holdings as the list shows them (the same tab and filter). The import reads the same columns."""
        require(request)
        lang = lang_of(request)
        flt = filters(request.query_params)
        data = data_for(flt)
        stamp = datetime.now().strftime("%Y%m%d-%H%M")
        tab = flt["tab"]
        rows: List[List[Any]] = [[tr.t(k, lang) for _, k in COLUMNS[tab]]]
        rows += [csv_row(tab, r, lang) for r in data["rows"]]
        return _csv(rows, f"lager-{'reservedeler' if tab == 'parts' else 'filament'}-{stamp}.csv")

    # --- historikk ------------------------------------------------------------------------------
    def move_kind(m: Dict[str, Any]) -> str:
        """"count" and "import" are corrections made by a count or an import (1.0.16)."""
        return m["reason"] if m["kind"] == "fix" and m["reason"] in ("count", "import") else m["kind"]

    app.state.stock_move_kind = move_kind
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
                      batches=stock.batches(), can_edit=s.user.has_role("operator"),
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
            rows.append([_local(m["at"]), m["user"], T("stock.kind." + move_kind(m)),
                         T("stock.reason." + m["reason"]) if m["reason"] and m["kind"] == "out" else "",
                         m["item_text"], m["from_name"] or "", m["to_name"] or "", m["qty"],
                         T("stock.undone") if m["undone"] else ""])
        return _csv(rows, f"lager-historikk-{d0.isoformat()}-{d1.isoformat()}.csv")

    @app.post("/stock/batches/{batch_id}/undo")
    async def stock_batch_undo(request: Request, batch_id: int) -> Response:
        s, form = await form_of(request)
        back = _back(form.get("back") or "/stock/history")
        try:
            b = stock.undo_batch(s.user.username, batch_id)
        except StockError as exc:
            return failed(request, back, exc)
        audit(request, s, "stock_batch_undone", f"{b['kind']} {batch_id}")
        return done(back, Msg("flash.stock_batch_undone." + b["kind"]))

    # --- one item: the page a label's QR code opens (1.0.16) ----------------------------------
    def tab_of(item: Dict[str, Any]) -> str:
        return "parts" if item["kind"] == "part" else "filament"

    @app.get("/stock/i/{item_id}", response_class=HTMLResponse)
    async def stock_item(request: Request, item_id: int) -> Response:
        s = require(request)
        try:
            item = stock.item(item_id)
        except StockError:
            return render(request, "stock_item.html", s, status_code=404, item=None, counting=False)
        lang = lang_of(request)
        list_url = "/stock?" + urlencode(([("tab", "parts")] if item["kind"] == "part" else []) + [("item", item["id"])])
        return render(request, "stock_item.html", s, item=item, list_url=list_url, back=f"/stock/i/{item['id']}",
                      kind=kind_text("filament" if item["kind"] == "filament" else (item["category"] or "part"), lang),
                      can_edit=s.user.has_role("operator"), counting=counting(),
                      labels_url="/stock/labels?" + urlencode(
                          ([("tab", "parts")] if item["kind"] == "part" else []) + [("item", item["id"])]))

    @app.post("/stock/i/{item_id}/count")
    async def stock_item_count(request: Request, item_id: int) -> Response:
        """Counting from an item's page (a label scanned with the phone's camera): the counts per location."""
        s, form = await form_of(request)
        back = f"/stock/i/{item_id}"
        if not counting():
            raise forbidden()
        try:
            item = stock.item(item_id)
            counts = []
            for lv in item["levels"]:
                v = str(form.get(f"c_{lv['loc_id']}") or "").strip()
                if v:
                    counts.append((item["id"], lv["loc_id"], parse_qty(v, allow_zero=True)))
            if not counts:
                raise StockError(Msg("stock.err.count_none"))
            _, changed = stock.save_count(s.user.username, counts, "item")
        except StockError as exc:
            return failed(request, back, exc)
        return done(back, Msg("flash.stock_counted", n=len(counts), changed=changed))

    # --- labels with a QR code (1.0.16) ------------------------------------------------------
    def base_url(request: Request) -> str:
        b = setting("stock.label_base").strip().rstrip("/")
        return b if b else str(request.base_url).rstrip("/")

    @app.get("/stock/labels", response_class=HTMLResponse)
    async def stock_labels(request: Request) -> HTMLResponse:
        """A sheet of labels for what the list shows (the same tab and filter), or for one item (``item``). The
        page prints itself with the browser's print; the QR code is drawn here, nothing comes from the internet."""
        s = require(request)
        qp = request.query_params
        flt = filters(qp)
        data = data_for(flt)
        fmt = qp.get("format") or setting("stock.label_format")
        if fmt not in LABEL_FORMATS:
            fmt = "a4"
        base = base_url(request)
        lang = lang_of(request)
        labels = []
        for r in data["rows"][:500]:
            url = f"{base}/stock/i/{r['item_id']}"
            if flt["tab"] == "parts":
                name = r["name"]
                sub = " · ".join(x for x in (kind_text(r["category"], lang) if r["category"] != "part" else "",
                                             r["type"] or "", r["part_no"] or "") if x)
            else:
                name = " ".join(x for x in (r["maker"], r["material"], r["color_name"]) if x)
                sub = " · ".join(x for x in (f"{r['spool_g'] / 1000:g} kg" if r["spool_g"] >= 1000 else
                                             f"{r['spool_g']} g", r["part_no"] or "") if x)
            labels.append({"name": name, "sub": sub, "where": r["loc_name"], "low": r["low_below"],
                           "code": f"S{r['item_id']}", "qr": qr.svg(url, label=name)})
        keep = [(k, v) for k, v in qp.multi_items() if k not in ("format", "show")]
        return render(request, "stock_labels.html", s, labels=labels, fmt=fmt, formats=LABEL_FORMATS,
                      more=len(data["rows"]) > 500, keep=keep, base=base,
                      back="/stock" + (("?" + urlencode(keep)) if keep else ""))

    @app.get("/stock/labels.css")
    async def stock_labels_css(request: Request, format: str = "a4") -> Response:
        """The page size for the label format. A style sheet from this server, because the page may not carry
        styles of its own (CSP)."""
        require(request)
        if format not in LABEL_FORMATS or format == "a4":
            css = ("@page { size: A4; margin: 10mm 0 0 0; }\n"
                   ".labels { grid-template-columns: repeat(3, 70mm); grid-auto-rows: 37mm; }\n"
                   ".label { width: 70mm; height: 37mm; }\n")
        else:
            w, h = format.split("x")
            css = (f"@page {{ size: {w}mm {h}mm; margin: 0; }}\n"
                   f".labels {{ grid-template-columns: {w}mm; grid-auto-rows: {h}mm; }}\n"
                   f".label {{ width: {w}mm; height: {h}mm; break-after: page; }}\n")
        return Response(css, media_type="text/css", headers={"Cache-Control": "no-store"})

    # --- CSV import (1.0.16) -----------------------------------------------------------------
    def header_map(tab: str) -> Dict[str, str]:
        """Heading text (lower case, any language) → field."""
        out: Dict[str, str] = {}
        for f, key in COLUMNS[tab]:
            for lg in LANGS:
                out[tr.t(key, lg).strip().lower()] = f
            out[f] = f
        return out

    def read_csv(text: str, lang: str) -> tuple:
        """(tab, [(line, fields)]) from the text of a CSV file with the export's headings."""
        lines = text.splitlines()
        if not lines or not lines[0].strip():
            raise StockError(Msg("stock.err.import_empty"))
        head = lines[0]
        delim = max((";", ",", "\t"), key=head.count)
        reader = csv.reader(io.StringIO(text), delimiter=delim)
        try:
            header = [_uncell(h).lower() for h in next(reader)]
        except (csv.Error, StopIteration):
            raise StockError(Msg("stock.err.import_format")) from None
        tab = ""
        for t in ("parts", "filament"):
            hm = header_map(t)
            fields = [hm.get(h, "") for h in header]
            if all(n in fields for n in NEEDED[t]):
                tab = t
                break
        if not tab:
            raise StockError(Msg("stock.err.import_columns"))
        labels = kind_labels()
        fits_all = {tr.t("stock.fits_all", lg).lower() for lg in LANGS}
        unknown = {tr.t("stock.unknown", lg).lower() for lg in LANGS}
        rows = []
        try:
            for cells in reader:
                if len(rows) >= MAX_IMPORT_ROWS:
                    raise StockError(Msg("stock.err.import_rows", n=MAX_IMPORT_ROWS))
                if not any(c.strip() for c in cells):
                    continue
                raw: Dict[str, Any] = {}
                for f, c in zip(fields, cells):
                    if f and f not in ("total_g", "state"):
                        raw[f] = _uncell(c)[:300]
                if "kind" in raw:
                    raw["category"] = category_of(raw.pop("kind"), labels) or "part"
                if "fits" in raw:
                    raw["fits"] = [] if raw["fits"].lower() in fits_all else [x.strip() for x in raw["fits"].split(",")
                                                                            if x.strip()]
                if tab == "filament" and raw.get("color_name", "").lower() in unknown:
                    raw["color_name"] = ""
                if tab == "filament" and "color_hex" in raw and not raw["color_hex"]:
                    raw["color_unknown"] = "1"
                if "price" in raw:
                    raw["price"] = raw["price"].replace(" ", "")
                rows.append((reader.line_num, raw))
        except csv.Error:
            raise StockError(Msg("stock.err.import_format")) from None
        if not rows:
            raise StockError(Msg("stock.err.import_empty"))
        return tab, rows

    @app.get("/stock/import", response_class=HTMLResponse)
    async def stock_import_page(request: Request) -> HTMLResponse:
        s = require(request, "operator")
        return render(request, "stock_import.html", s, plan=None, max_mb=MAX_IMPORT_BYTES // (1024 * 1024),
                      max_rows=MAX_IMPORT_ROWS)

    @app.post("/stock/import")
    async def stock_import_upload(request: Request) -> Response:
        s, form = await form_of(request)
        up = form.get("file")
        back = "/stock/import"
        try:
            if up is None or not hasattr(up, "read"):
                raise StockError(Msg("stock.err.import_empty"))
            raw = await up.read(MAX_IMPORT_BYTES + 1)
            if len(raw) > MAX_IMPORT_BYTES:
                raise StockError(Msg("stock.err.import_big", mb=MAX_IMPORT_BYTES // (1024 * 1024)))
            text, note = decode_csv(raw)
            tab, rows = read_csv(text, lang_of(request))
            batch = stock.stage_import(s.user.username, tab, rows, note)
        except StockError as exc:
            return failed(request, back, exc)
        return RedirectResponse(f"/stock/import/{batch}", status_code=303)

    @app.get("/stock/import/{batch_id}", response_class=HTMLResponse)
    async def stock_import_preview(request: Request, batch_id: int) -> Response:
        s = require(request, "operator")
        lang = lang_of(request)
        try:
            tab, rows, summary = stock.pending(s.user.username, batch_id)
        except StockError as exc:
            return failed(request, "/stock/import", exc)
        plan = stock.plan_import(tab, rows)
        n = {k: sum(1 for r in plan if r["status"] == k) for k in ("new", "changed", "same", "error")}
        for r in plan:
            if r["status"] == "error":
                r["error_text"] = tr.text(r["error"], lang)
            r["changes_text"] = ", ".join(tr.t(dict(COLUMNS[tab]).get(c, "stock.note") if c in dict(COLUMNS[tab])
                                               else {"category": "stock.col.kind", "color_hex": "stock.csv.hex"}.get(
                                                   c, "stock.note"), lang) for c in r.get("changes", []))
        order = {"error": 0, "new": 1, "changed": 2, "same": 3}
        plan.sort(key=lambda r: (order[r["status"]], r["line"]))
        return render(request, "stock_import.html", s, plan=plan, n=n, tab=tab, batch=batch_id,
                      note=summary.get("note") or "", max_mb=MAX_IMPORT_BYTES // (1024 * 1024),
                      max_rows=MAX_IMPORT_ROWS)

    @app.post("/stock/import/{batch_id}/save")
    async def stock_import_save(request: Request, batch_id: int) -> Response:
        s, form = await form_of(request)
        try:
            n = stock.apply_import(s.user.username, batch_id)
        except StockError as exc:
            return failed(request, "/stock/import", exc)
        audit(request, s, "stock_imported", str(batch_id), f"{n['new']} new, {n['changed']} changed")
        return done("/stock/history", Msg("flash.stock_imported", new=n["new"], changed=n["changed"],
                                          error=n["error"]))

    @app.post("/stock/import/{batch_id}/cancel")
    async def stock_import_cancel(request: Request, batch_id: int) -> Response:
        s, form = await form_of(request)
        try:
            stock.drop_pending(s.user.username, batch_id)
        except StockError:
            pass
        return done("/stock", Msg("flash.stock_import_cancelled"))

    # --- counting mode (1.0.16, a first version to try; off by default) ----------------------
    def count_scope(qp: Any) -> tuple:
        """(scope text for the history, location ids, area) from ?loc=… or ?area=… or ?all=1."""
        locs = iter_ids(qp.getlist("loc"))
        area = str(qp.get("area") or "").strip()[:40]
        if locs:
            names = [l["name"] for l in stock.locations() if str(l["id"]) in locs]
            return ", ".join(names), [int(x) for x in locs], ""
        if area:
            return area, [], area
        return "", [], ""

    @app.get("/stock/count", response_class=HTMLResponse)
    async def stock_count(request: Request) -> Response:
        s = require(request, "operator")
        if not counting():
            return RedirectResponse("/stock/settings#count", status_code=303)
        qp = request.query_params
        chosen = bool(qp.getlist("loc") or qp.get("area") or qp.get("all"))
        scope, locs, area = count_scope(qp)
        if chosen and not scope:
            scope = tr.t("stock.count_all", lang_of(request))
        rows = stock.count_rows(loc_ids=locs, area=area) if chosen else []
        return render(request, "stock_count.html", s, chosen=chosen, rows=rows, scope=scope, locations=stock.locations(),
                      areas=stock.areas(), step="count", query=urlencode(list(qp.multi_items())))

    def counted(form: Any) -> List[tuple]:
        out = []
        for k, v in form.multi_items():
            if k.startswith("c_") and str(v).strip():
                try:
                    _, item_id, loc_id = k.split("_")
                    out.append((int(item_id), int(loc_id), parse_qty(v, allow_zero=True)))
                except ValueError:
                    raise StockError(Msg("stock.err.qty")) from None
        return out

    @app.post("/stock/count/preview", response_class=HTMLResponse)
    async def stock_count_preview(request: Request) -> Response:
        s, form = await form_of(request)
        if not counting():
            raise forbidden()
        back = "/stock/count?" + str(form.get("query") or "")
        try:
            counts = counted(form)
            if not counts:
                raise StockError(Msg("stock.err.count_none"))
        except StockError as exc:
            return failed(request, _back(back), exc)
        rows = []
        for item_id, loc_id, qty in counts:
            try:
                it = stock.item(item_id)
            except StockError:
                continue
            have = stock.qty(item_id, loc_id)
            loc = next((lv for lv in it["levels"] if lv["loc_id"] == loc_id), None)
            rows.append({"item_id": item_id, "loc_id": loc_id, "text": it["text"],
                         "loc_name": loc["loc_name"] if loc else "?", "have": have, "counted": qty, "diff": qty - have})
        rows.sort(key=lambda r: (r["diff"] == 0, r["loc_name"].lower(), r["text"].lower()))
        return render(request, "stock_count.html", s, step="preview", rows=rows, scope=str(form.get("scope") or ""),
                      query=str(form.get("query") or ""), n_diff=sum(1 for r in rows if r["diff"]))

    @app.post("/stock/count/save")
    async def stock_count_save(request: Request) -> Response:
        s, form = await form_of(request)
        if not counting():
            raise forbidden()
        try:
            counts = counted(form)
            if not counts:
                raise StockError(Msg("stock.err.count_none"))
            _, changed = stock.save_count(s.user.username, counts, str(form.get("scope") or "")[:200])
        except StockError as exc:
            return failed(request, "/stock/count", exc)
        resp = done("/stock/history", Msg("flash.stock_counted", n=len(counts), changed=changed))
        return resp

    # --- Stock settings (1.0.16) -------------------------------------------------------------
    OPTION_TITLES = {"kind": "stock.col.kind", "type": "stock.col.type", "unit": "stock.unit",
                     "supplier": "stock.col.supplier", "maker": "stock.col.maker", "material": "stock.col.material",
                     "area": "stock.area"}

    @app.get("/stock/settings", response_class=HTMLResponse)
    async def stock_settings(request: Request) -> HTMLResponse:
        s = require(request, "operator")
        return render(request, "stock_settings.html", s, locations=stock.locations(), back="/stock/settings",
                      options=[(f, OPTION_TITLES[f], stock.option_rows(f)) for f in OPTION_FIELDS],
                      cfg={k: setting(k) for k in SETTINGS}, formats=LABEL_FORMATS,
                      can_admin=s.user.has_role("admin"), all_options=_json(options_for(lang_of(request))),
                      batches=stock.batches(5))

    def label_base_ok(base: str) -> bool:
        return qr_base_ok(base, host_allowed)

    @app.post("/stock/settings")
    async def stock_settings_save(request: Request) -> Response:
        s, form = await form_of(request)
        back = "/stock/settings#" + str(form.get("section") or "")[:20].strip("#")
        section = form.get("section")
        try:
            if section == "count":
                save_setting("stock.count_mode", "1" if form.get("count_mode") == "1" else "0", s.user.username)
            elif section == "warnings":
                save_setting("stock.attention", "1" if form.get("attention") == "1" else "0", s.user.username)
                save_setting("stock.notify", "1" if form.get("notify") == "1" else "0", s.user.username)
            elif section == "labels":
                # Admin only: the address goes into every printed QR code (security review 2026-12-09).
                if not s.user.has_role("admin"):
                    raise forbidden()
                fmt = str(form.get("label_format") or "a4")
                base = str(form.get("label_base") or "").strip().rstrip("/")
                if fmt not in LABEL_FORMATS:
                    raise StockError(Msg("stock.err.label_format"))
                if base and not label_base_ok(base):
                    raise StockError(Msg("stock.err.label_base"))
                old_base = setting("stock.label_base")
                save_setting("stock.label_format", fmt, s.user.username)
                save_setting("stock.label_base", base, s.user.username)
                if base != old_base:
                    audit(request, s, "stock_label_base_changed", "stock.label_base",
                          f"{old_base or '(this address)'} -> {base or '(this address)'}")
            else:
                raise StockError(Msg("stock.err.option"))
        except StockError as exc:
            return failed(request, back, exc)
        audit(request, s, "stock_settings_saved", str(section))
        return done(back, Msg("flash.stock_settings_saved"))

    @app.post("/stock/options/{field}/rename")
    async def stock_option_rename(request: Request, field: str) -> Response:
        s, form = await form_of(request)
        back = "/stock/settings#options"
        try:
            new = str(form.get("new") or "")
            if field == "kind":
                k = category_of(new, kind_labels())
                new = k if k in CATEGORIES else new
            n = stock.rename_option(field, form.get("old"), new)
        except StockError as exc:
            return failed(request, back, exc)
        audit(request, s, "stock_option_renamed", field, f"{str(form.get('old'))[:60]} -> {new[:60]}")
        return done(back, Msg("flash.stock_option_renamed", n=n))

    @app.post("/stock/options/{field}/remove")
    async def stock_option_remove(request: Request, field: str) -> Response:
        s, form = await form_of(request)
        back = "/stock/settings#options"
        try:
            stock.remove_option(field, form.get("value"))
        except StockError as exc:
            return failed(request, back, exc)
        return done(back, Msg("flash.stock_option_removed"))

    def attention_lines(lang: str) -> List[Dict[str, str]]:
        """For Attention: the items below their warn level, one line per tab (when the setting is on)."""
        if setting("stock.attention") != "1":
            return []
        low = stock.low_items()
        out = []
        for kind, href, key in (("filament", "/stock?low=1", "stock.attn.filament"),
                                ("part", "/stock?tab=parts&low=1", "stock.attn.parts")):
            items = [x for x in low if x["kind"] == kind]
            if items:
                names = ", ".join(x["text"] for x in items[:3]) + (" …" if len(items) > 3 else "")
                out.append({"text": tr.t(key, lang, n=len(items), names=names), "href": href})
        return out

    app.state.stock_attention = attention_lines
    return stock

