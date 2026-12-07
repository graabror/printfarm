"""The model image in the pages outside the status wall (review 2026-11-25, finding 26).

The same route as on the wall (wall.js modelVisual): an image supplied by the operator for enclosed Bambu
models and CORE One, otherwise our own line drawing per form family on the same tinted surface. The paths are
the same as FORM_PATHS in wall.js.
"""
from __future__ import annotations

from typing import Optional

from markupsafe import Markup, escape

from app.models import BY_MODEL, form_family, model_photo

FORM_PATHS = {
    "enclosed": '<rect x="4" y="3" width="16" height="18" rx="2"/><rect x="7" y="6" width="10" height="9" rx="1"/><path d="M8 18h8"/>',
    "prusa-enclosed": '<rect x="4" y="3" width="16" height="18" rx="2"/><path d="M12 3v18M14.5 10v4"/><path d="M7 17h3"/>',
    "open": '<path d="M4 21V4h16v17M4 8h16"/><rect x="10" y="8" width="4" height="3"/><path d="M7 17h10"/>',
    "bedslinger": '<path d="M6 20V3M6 5h13"/><rect x="12" y="5" width="4" height="4"/><path d="M9 17h11M4 20h16"/>',
}
SIZES = (20, 24, 28, 32, 48)


def model_mark(model: Optional[str], vendor: Optional[str] = None, px: int = 28, cls: str = "") -> Markup:
    model = model or ""
    if vendor is None:
        prof = BY_MODEL.get(model)
        vendor = prof.vendor if prof else ""
    px = px if px in SIZES else 28
    photo = model_photo(vendor, model)
    if photo:
        inner = f'<img alt="" loading="lazy" src="{escape(photo)}">'
    else:
        d = FORM_PATHS.get(form_family(vendor, model), FORM_PATHS["enclosed"])
        s = round(px * 0.7)
        inner = (f'<svg class="ico mm-line" aria-hidden="true" width="{s}" height="{s}" viewBox="0 0 24 24" fill="none" '
                 f'stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">{d}</svg>')
    return Markup(f'<span class="mbadge {escape(cls)}" data-px="{px}">{inner}</span>')
