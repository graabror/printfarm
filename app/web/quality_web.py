"""Print quality on the pages (docs/features/slicing.md, "Print quality"): what each choice resolves to per printer
type, and the profiles that fit a type, for Projects, the slice form on a file and Settings › Slicing.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, Iterable, List, Optional

from app.domain import quality
from app.domain.slicing import defaults_for, load_defaults, pick_printer

Tx = Callable[..., str]  # tx(key, **kw): the text in the page's language


def additions_text(res: quality.Resolution, tx: Tx) -> str:
    """What the app puts on top of the profile: "at least 4 walls · at least 25 % infill"."""
    return " · ".join(tx(f"quality.add.{k}", v=(f"{v:g}" if isinstance(v, float) else v))
                      for k, v in quality.summary(res))


def resolution_text(res: quality.Resolution, tx: Tx) -> str:
    if not res.profile:
        return tx("quality.none")
    extra = additions_text(res, tx)
    return res.profile + (f" + {extra}" if extra else "")


async def type_options(sl: Any, types: Iterable[Dict[str, Any]], tx: Tx) -> List[Dict[str, Any]]:
    """Per printer type ({"label", "key", "model", "nozzle"}): the process profiles made for it ("own") and the
    rest ("other", behind "Show all"), what each print quality resolves to, and the type's default. Raises
    httpx errors when the slicing service does not answer."""
    machines = await sl.client.profiles("machine")
    defaults = load_defaults(sl.db)
    out = []
    for t in types:
        model, nozzle = t["model"], float(t["nozzle"])
        vendor = sl.vendor_of(model) or ""
        printer = pick_printer(machines, vendor, model, nozzle)
        names = await sl.client.profiles("process", printer) if printer else []
        own = quality.own_processes(names, model, nozzle)
        d = defaults_for(defaults, model, nozzle)
        dq = quality.clean_intent(d.get("quality")) or "standard"
        exact = d.get("process") if d.get("process") in names else None
        res = {i: resolution_text(quality.resolve(names, model, nozzle, i), tx) for i in quality.INTENTS}
        out.append({**t, "printer": printer, "names": names, "own": own,
                    "other": [n for n in names if n not in own], "res": res, "default_quality": dq,
                    "default_exact": exact, "default_text": exact or res[dq]})
    return out


def form_intent(form: Any) -> Optional[str]:
    return quality.clean_intent(form.get("quality"))
