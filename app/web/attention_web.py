"""Attention › Projects: each item as a card like a printer's (feedback round 2026-12-09, item 1).

A card has the name it is about (the project, or the printer), a short state, and the one button that fixes it:
Add a file, Set verdicts, or the printer's own panel on Status. The lines come from
``ProjectService.attention_items()``, which also gives where each one is fixed.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, Iterable, List, Tuple

from app.i18n import Msg

# message key → (what the card is named after, the short state's key, the button's key)
CARDS: Dict[str, Tuple[str, str, str]] = {
    "project.attn.no_file": ("project", "project.attn.card.no_file", "project.attn.fix.add_file"),
    "project.attn.no_verdict": ("project", "project.attn.card.no_verdict", "project.attn.fix.set_verdicts"),
    "project.attn.end_unseen": ("printer", "project.attn.card.end_unseen", "project.attn.fix.show_printer"),
    "project.attn.cannot_start": ("printer", "project.attn.card.cannot_start", "project.attn.fix.show_printer"),
}
# A line of a kind this page does not know yet: the project's page fixes it.
FALLBACK = ("project", "", "project.attn.fix.open_project")


def project_cards(items: Iterable[Tuple[Msg, str]], tr: Any, lang: str,
                  dec: Callable[[Any, str], str]) -> List[Dict[str, Any]]:
    """The cards, in the order of the lines. ``dec`` writes the printer types with the language's decimal sign."""
    out: List[Dict[str, Any]] = []
    for m, href in items:
        about, state_key, fix_key = CARDS.get(m.key, FALLBACK)
        p = dict(m.params)
        if "types" in p:
            p["types"] = dec(p["types"], lang)
        if "reason" in p:
            p["reason"] = tr.text(Msg.parse(p["reason"]), lang)
        name = str(p.get(about) or p.get("project") or p.get("printer") or "")
        state = tr.t(state_key, lang, **p) if state_key else tr.text(Msg(m.key, **p), lang)
        out.append({"name": name, "sub": str(p.get("part") or ""), "state": state,
                    "fix": tr.t(fix_key, lang), "href": href, "kind": m.key.rsplit(".", 1)[-1]})
    return out
