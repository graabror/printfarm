"""Settings › Printers › Print labels (docs/features/printer-labels.md): labels to stick on the printers, with the
name, the model, the place in the rack, the nozzle and a QR code that opens the printer in printfarm.

For administrators, like the rest of Settings › Printers. The choices (fields, size, text size, cut lines) are
kept in the settings table and are the same for everyone; which printers, how many copies and where on the sheet
to start are in the address, so a link prints the same labels again. The QR codes are drawn here (app/qr.py) and
lead to the address in "Address in QR codes", the same setting the Stock labels use.

A label is built from the printer's configuration and its rack and row. The configuration holds no access code or
password (only a reference to the stored secret), so neither can reach the page.
"""
from __future__ import annotations

import zlib
from datetime import date
from typing import Any, Callable, Dict, List
from urllib.parse import quote, urlencode

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from app import qr
from app.auth import csrf_ok, now_iso
from app.domain import printer_labels as pl
from app.i18n import Msg, Translator
from app.models import VENDOR_NAMES
from app.web.flash import set_flash

BASE_KEY = "stock.label_base"  # "Address in QR codes": one setting for the Stock and the printer labels


def register(app: FastAPI, *, db: Any, manager: Any, racks: Any, require: Callable[..., Any],
             render: Callable[..., HTMLResponse], forbidden: Callable[[], Exception], tr: Translator,
             lang_of: Callable[[Request], str], audit: Callable[..., None], farm_name: Callable[[], str],
             base_ok: Callable[[str], bool]) -> None:

    def setting(key: str, default: str = "") -> str:
        r = db.one("SELECT value FROM settings WHERE key = ?", (key,))
        return r["value"] if r is not None else default

    def save_setting(key: str, value: str, user: str) -> None:
        db.execute("INSERT INTO settings (key, value, updated_at, updated_by) VALUES (?,?,?,?) "
                   "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at, "
                   "updated_by = excluded.updated_by", (key, value, now_iso(), user))

    def choices() -> pl.Choices:
        return pl.load_choices(setting(pl.SETTING_KEY))

    def base_url(request: Request) -> str:
        b = setting(BASE_KEY).strip().rstrip("/")
        return b if b else str(request.base_url).rstrip("/")

    def printers(lang: str) -> List[Dict[str, Any]]:
        """Every printer the app watches, in the racks' order (rack, level, position), then those with no rack by
        name. Read from the configurations: no query per printer."""
        rack_list = racks.list()
        order = {r.id: i for i, r in enumerate(rack_list)}
        rack_by = {r.id: r for r in rack_list}
        row_names = {w.id: w.name for w in racks.rows()} if racks.rows_on() else {}
        out = []
        for cfg in manager.configs.values():
            rack = rack_by.get(cfg.rack_id) if cfg.rack_id else None
            out.append({"cfg": cfg, "rack": rack, "rack_index": order.get(cfg.rack_id, 0), "row_name": row_names.get(rack.row_id) if rack and rack.row_id else None,
                        "sort": (order.get(cfg.rack_id, 10 ** 6) if cfg.rack_id else 10 ** 6, cfg.level or 0,
                                 cfg.position or 10 ** 6, cfg.name.lower())})
        out.sort(key=lambda x: x["sort"])
        return out

    def band_of(p: Dict[str, Any], mode: str, models: List[str]) -> int:
        """The band's colour, 1–6, or 0 for none: per rack in the racks' order (as on the Status page; a printer
        in no rack gets none), or per model in the order of the models' names."""
        if mode == "rack" and p["rack"] is not None:
            return p["rack_index"] % 6 + 1
        if mode == "model":
            return models.index(p["cfg"].model) % 6 + 1
        return 0

    def nozzle_text(pid: str, lang: str) -> str:
        """The nozzle as the printer reports it: "0.4 mm", or per side on a printer with two ("L 0.4 mm · R 0.6
        mm"). Empty when the printer has not said (not connected since the start)."""
        try:
            snap = manager.snapshot(pid)
        except KeyError:
            return ""
        noz = snap.get("nozzles")
        if noz.known and noz.value:
            parts = []
            # Left before right, as they stand when you face the printer.
            for n in sorted(noz.value, key=lambda n: {"left": 0, "right": 1}.get(n.get("side"), 2)
                            if isinstance(n, dict) else 3):
                d = n.get("diameter") if isinstance(n, dict) else None
                if isinstance(d, (int, float)):
                    side = n.get("side")
                    mm = tr.t("plabels.mm", lang, n=f"{d:g}")
                    parts.append(f"{tr.t('plabels.side.' + side, lang)} {mm}" if side in ("left", "right") else mm)
            if parts:
                return " · ".join(parts)
        d = snap.get("nozzle_diameter")
        if d.known and isinstance(d.value, (int, float)):
            return tr.t("plabels.mm", lang, n=f"{d.value:g}")
        return ""

    def label_of(p: Dict[str, Any], c: pl.Choices, base: str, lang: str, today: str, farm: str,
                 models: List[str]) -> Dict[str, Any]:
        cfg, rack = p["cfg"], p["rack"]
        place = []
        if rack is not None:
            place.append(rack.name)
        if p["row_name"]:
            place.append(tr.t("plabels.row", lang, name=p["row_name"]))
        if rack is not None and cfg.level:
            place.append(tr.t("plabels.level", lang, n=cfg.level))
        if rack is not None and cfg.position:
            place.append(tr.t("plabels.pos", lang, n=cfg.position))
        serial = " · ".join(x for x in ((tr.t("plabels.sn", lang, sn=cfg.serial) if cfg.serial else ""),
                                        cfg.host or "") if x)
        values = {
            "farm": farm, "short": cfg.short_name or "", "name": cfg.name,
            "model": f"{VENDOR_NAMES.get(cfg.vendor, cfg.vendor)} {cfg.model}".strip(),
            "place": " · ".join(place), "nozzle": nozzle_text(cfg.id, lang),
            "read_only": tr.t("plabels.read_only_line", lang) if cfg.read_only else "",
            "serial": serial, "help": tr.t("plabels.help_line", lang),
            "date": tr.t("plabels.date_line", lang, date=today),
        }
        keep = pl.fitted(c.fields, c.layout, c.text, has=[k for k, v in values.items() if v])
        url = f"{base}/?printer={quote(cfg.id, safe='')}"
        return {"id": cfg.id, "keep": keep, "v": values, "band": band_of(p, c.band, models),
                "qr": qr.svg(url, label=cfg.name) if "qr" in keep else "", "url": url}

    def chosen(qp: Any, all_p: List[Dict[str, Any]]) -> tuple:
        """(which, the printers): "all", "rack:<id>", "row:<id>" or "some" (the ticked ids in ``p``)."""
        pick = str(qp.get("pick") or "all")
        ids = [str(x) for x in qp.getlist("p")][:pl.MAX_LABELS]
        if ids and pick == "all" and "pick" not in qp:
            pick = "some"  # a link from one printer's page or the list's selection
        if pick.startswith("rack:"):
            rid = pick[5:]
            return pick, [p for p in all_p if p["rack"] is not None and p["rack"].id == rid]
        if pick.startswith("row:"):
            wid = pick[4:]
            return pick, [p for p in all_p if p["rack"] is not None and p["rack"].row_id == wid]
        if pick == "some":
            want = set(ids)
            return pick, [p for p in all_p if p["cfg"].id in want]
        return "all", all_p

    def int_of(v: Any, default: int, lo: int, hi: int) -> int:
        try:
            return max(lo, min(hi, int(str(v))))
        except (TypeError, ValueError):
            return default

    @app.get("/admin/printer-labels", response_class=HTMLResponse)
    async def printer_labels(request: Request) -> HTMLResponse:
        s = require(request, "admin")
        lang = lang_of(request)
        qp = request.query_params
        c = choices()
        all_p = printers(lang)
        pick, picked = chosen(qp, all_p)
        copies = int_of(qp.get("n"), 1, 1, pl.MAX_COPIES)
        start = int_of(qp.get("start"), 1, 1, c.layout.per_page)
        base = base_url(request)
        today = date.today().isoformat()
        farm = farm_name()
        models = sorted({p["cfg"].model for p in all_p}, key=str.lower)
        labels = [label_of(p, c, base, lang, today, farm, models) for p in picked[:pl.MAX_LABELS]]
        pages = pl.sheets(labels, c.layout, copies, start)
        count = sum(1 for page in pages for x in page if x is not None)
        rack_list = [r for r in racks.list() if any(p["rack"] is not None and p["rack"].id == r.id for p in all_p)]
        rows = racks.rows() if racks.rows_on() else []
        keep = [("pick", pick), ("n", str(copies)), ("start", str(start))] + \
            ([("p", p["cfg"].id) for p in picked] if pick == "some" else [])
        return render(request, "printer_labels.html", s, c=c, pages=pages, count=count, all_p=all_p,
                      picked={p["cfg"].id for p in picked}, pick=pick, copies=copies, start=start,
                      racks_list=rack_list, rows_list=rows, presets=pl.PRESETS, fields=pl.FIELD_KEYS,
                      text_sizes=tuple(pl.TEXT_SIZES), bands=pl.BANDS, base=base, base_set=setting(BASE_KEY), keep=keep,
                      more=len(picked) * copies > pl.MAX_LABELS, max_copies=pl.MAX_COPIES,
                      css_v=zlib.crc32(c.to_json().encode()), limits=pl.LIMITS,
                      single=c.layout.single, per_page=c.layout.per_page)

    @app.get("/admin/printer-labels.css")
    async def printer_labels_css(request: Request) -> Response:
        """The page and label size for the saved choices. From the server, because the page may not carry styles
        of its own (CSP); only numbers from the checked layout reach it."""
        require(request, "admin")
        c = choices()
        return Response(pl.page_css(c.layout, c.text, c.cut, pl.under_lines(c.fields, c.layout, c.text)),
                        media_type="text/css",
                        headers={"Cache-Control": "no-store"})

    def failed(request: Request, back: str, key: str) -> Response:
        return set_flash(RedirectResponse(back, status_code=303),
                         Msg("flash.plabels_error", error=tr.t(key, lang_of(request))))

    @app.post("/admin/printer-labels")
    async def printer_labels_save(request: Request) -> Response:
        """Saves the fields, the size, the text size and the cut lines (and, when it changed, the address in the QR
        codes), then shows the labels again for the same printers."""
        s = require(request, "admin")
        form = await request.form()
        if not csrf_ok(s.csrf, str(form.get("csrf", ""))):
            raise forbidden()
        keep = [(k, str(v)) for k, v in form.multi_items() if k in ("pick", "n", "start", "p")]
        back = "/admin/printer-labels" + ("?" + urlencode(keep) if keep else "")
        try:
            c = pl.choices_from_form(form, [str(v) for v in form.getlist("f")])
        except pl.LabelError as exc:
            return failed(request, back, exc.key)
        old = setting(pl.SETTING_KEY)
        save_setting(pl.SETTING_KEY, c.to_json(), s.user.username)
        if "base" in form:
            base = str(form.get("base") or "").strip().rstrip("/")
            old_base = setting(BASE_KEY)
            if base != old_base:
                if base and not base_ok(base):
                    return failed(request, back, "stock.err.label_base")
                save_setting(BASE_KEY, base, s.user.username)
                audit(request, s, "stock_label_base_changed", BASE_KEY,
                      f"{old_base or '(this address)'} -> {base or '(this address)'}")
        if c.to_json() != old:
            audit(request, s, "printer_labels_saved", "", c.to_json())
        return RedirectResponse(back, status_code=303)
