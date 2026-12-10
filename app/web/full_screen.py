"""Status › Full screen (operator 2026-12-10): boards of boxes on a screen on the wall.

A **board** has a name and a grid of **boxes** (4 columns, packed densely). A box is ¼ to full wide and low,
medium or high, and shows one thing: the printers, a clock, the queue, a camera, a message... The boards are stored
in the app (settings key ``fullscreen.boards``) and shared by every screen; operators and administrators change
them. Each screen keeps which boards it shows, in what order and how many seconds each, in its own browser
(localStorage ``pf-fs``). Full screen is started from its button on Status.

Adding a box type, an option or a tile field is one entry (the extension point; docs/features/tiles-and-control.md,
"Full screen"):

1. A box type: a ``BoxType`` in ``BOXES`` below, with its texts in ``en.json`` (``fs.box.<id>`` and
   ``fs.box.<id>.about``), the palette group, an icon and, if it belongs to a feature, the feature's name. Then, in
   a script loaded on Status, ``window.pfFsPanels[<id>] = { create: () => ({ mount, update, unmount }) }``.
   ``mount(el, box, S)`` draws into ``el``; ``update(ids, keys)`` follows the tiles; ``unmount()`` stops every timer
   and listener the box started. A box that needs data from the server names its parts in ``needs`` (see
   ``board_data``); the board asks for them once for all its boxes, and passes the answer to ``data(d)``.
2. An option: an ``Opt`` in the box type's ``opts``. Its kind picks the control in the box editor (segmented
   buttons, a dropdown, a toggle, check chips, a number), its group the fold it is in. It is cleaned by
   ``clean_box`` here and by fullscreen.js from the same list, so nothing else needs to change.
3. A tile field of the Printers box: one more toggle in ``TILE_FIELDS`` and its drawing in fullscreen.js
   (``FIELD_HTML``).
"""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple


@dataclass(frozen=True)
class Limits:
    default: int
    low: int
    high: int


# Seconds a board is shown before the next, seconds per row or rack in the Printers box's "one at a time", the
# minutes ahead Finishing soon and Starting soon look, and the length of a message.
SCENE_SECONDS = Limits(20, 5, 3600)
TURN_SECONDS = Limits(10, 5, 600)
SOON_MINUTES = Limits(30, 5, 720)
START_MINUTES = Limits(60, 5, 720)
MESSAGE_MAX = 280


@dataclass(frozen=True)
class Opt:
    """One setting of a box. ``kind``: seg (one of a few values), pick (one of many, from ``source``), toggle,
    chips (several from ``source``), number (``limits``). ``when`` = (other key, value): shown and kept only then.
    The labels are ``fs.o.<key>``, and for seg values ``fs.o.<key>.<value>``."""
    key: str
    kind: str
    group: str
    default: Any = None
    values: Tuple[str, ...] = ()
    source: str = ""
    limits: Optional[Limits] = None
    when: Optional[Tuple[str, str]] = None


# The extra fields a printer tile can show; off on the Printers box, some on for One printer, large.
TILE_FIELDS: Tuple[str, ...] = ("temps", "nozzle", "wifi", "camera", "picture", "next", "project", "layer")
STATES: Tuple[str, ...] = ("print", "pause", "idle", "off")


def _fields(on: Iterable[str] = ()) -> List[Opt]:
    return [Opt("f_" + f, "toggle", "shows", default=f in on) for f in TILE_FIELDS]


_PRINTER_FILTERS: List[Opt] = [
    Opt("states", "chips", "filter", default=[], source="states"),
    Opt("attn", "toggle", "filter", default=False),
    Opt("models", "chips", "filter", default=[], source="models"),
    Opt("materials", "chips", "filter", default=[], source="materials"),
    Opt("nozzles", "chips", "filter", default=[], source="nozzles"),
    Opt("project", "pick", "filter", default="", source="projects"),
]


@dataclass(frozen=True)
class BoxType:
    id: str
    group: str                     # the palette's heading: printers, work, projects, figures, other
    icon: str                      # a name in the app's icon set (_icons.html)
    w: int = 2                     # the size it is dropped at: quarters wide, and low / mid / high
    h: str = "mid"
    feature: Optional[str] = None  # offered only while this feature is on
    jobs: bool = False             # needs the job system
    needs: Tuple[str, ...] = ()    # parts of board_data it reads
    opts: List[Opt] = field(default_factory=list)


GROUPS: Tuple[str, ...] = ("printers", "work", "projects", "figures", "other")

BOXES: List[BoxType] = [
    BoxType("printers", "printers", "grid", w=4, h="high", opts=[
        Opt("scope", "seg", "which", default="farm", values=("farm", "rows", "racks")),
        Opt("rows", "chips", "which", default=[], source="rows", when=("scope", "rows")),
        Opt("racks", "chips", "which", default=[], source="racks", when=("scope", "racks")),
        Opt("size", "seg", "view", default="fit", values=("fit", "S", "M", "L")),
        Opt("sort", "seg", "view", default="rack", values=("rack", "state", "finish")),
        Opt("show", "seg", "view", default="all", values=("all", "turn")),
        Opt("every", "number", "view", default=TURN_SECONDS.default, limits=TURN_SECONDS, when=("show", "turn")),
    ] + _fields() + _PRINTER_FILTERS),
    BoxType("printer", "printers", "printer", w=2, h="high", opts=[
        Opt("printer", "pick", "which", default="", source="printers"),
    ] + _fields(("temps", "nozzle", "picture", "project", "layer", "next"))),
    BoxType("camera", "printers", "camera", w=2, h="mid", feature="camera", opts=[
        Opt("mode", "seg", "which", default="grid", values=("grid", "one")),
        Opt("printer", "pick", "which", default="", source="cameras", when=("mode", "one")),
        Opt("cams", "chips", "which", default=[], source="cameras", when=("mode", "grid")),
    ]),
    BoxType("attention", "work", "alert", w=2, h="mid"),
    BoxType("starting", "work", "play", w=2, h="mid", jobs=True, needs=("queue",), opts=[
        Opt("minutes", "number", "view", default=START_MINUTES.default, limits=START_MINUTES)]),
    BoxType("queue", "work", "list", w=2, h="mid", jobs=True, needs=("queue",)),
    BoxType("nextfree", "work", "check", w=1, h="low"),
    BoxType("soon", "work", "hourglass", w=2, h="mid", opts=[
        Opt("minutes", "number", "view", default=SOON_MINUTES.default, limits=SOON_MINUTES),
        Opt("plates", "toggle", "view", default=True)]),
    BoxType("events", "work", "history", w=2, h="mid", needs=("events",)),
    BoxType("projects", "projects", "layers", w=4, h="mid", feature="projects", jobs=True, needs=("projects",), opts=[
        Opt("every", "number", "view", default=15, limits=TURN_SECONDS)]),
    BoxType("project", "projects", "flag", w=2, h="mid", feature="projects", jobs=True, needs=("projects",), opts=[
        Opt("project", "pick", "which", default="", source="projects")]),
    BoxType("figures", "figures", "gauge", w=4, h="low", needs=("today",)),
    BoxType("stats", "figures", "chart", w=2, h="low", feature="stats", needs=("stats",), opts=[
        Opt("period", "seg", "view", default="today", values=("today", "week", "month"))]),
    BoxType("failed", "figures", "x", w=2, h="mid", needs=("failed",)),
    BoxType("clock", "figures", "clock", w=1, h="low"),
    BoxType("map", "other", "map", w=2, h="mid", feature="floor_map"),
    BoxType("message", "other", "message", w=4, h="low", needs=("messages",), opts=[
        Opt("msg", "text", "general", default="")]),
]
BY_ID: Dict[str, BoxType] = {b.id: b for b in BOXES}


def box_types(feature_on: Callable[[str], bool], has_jobs: bool) -> List[BoxType]:
    """The box types this installation offers now. A feature the installation does not know counts as off;
    "camera" is the camera tiles feature or any printer with a camera (passed in as a feature)."""
    def on(name: str) -> bool:
        try:
            return bool(feature_on(name))
        except KeyError:
            return False
    return [b for b in BOXES if (b.feature is None or on(b.feature)) and (has_jobs or not b.jobs)]



# --- cleaning ---------------------------------------------------------------------------------------------------
BOARDS_KEY = "fullscreen.boards"
MESSAGES_KEY = "fullscreen.messages"
MAX_BOARDS, MAX_BOXES, NAME_MAX, LIST_MAX = 20, 24, 40, 100
# The stored boards go into every Status page and are read by every screen, so they have a hard size: the cleaned
# list at most BOARDS_MAX_BYTES as JSON (refused with 413 above it), and a request body at most BODY_MAX before it is
# parsed (security review 2026-12-10, M1). A farm's real boards are a few kilobytes.
BOARDS_MAX_BYTES = 256 * 1024
BODY_MAX = 1 << 20
MESSAGE_BODY_MAX = 16 << 10
# The one rule for a chosen value (security review 2026-12-10, M1): a value from a fixed set (the states) must be in
# that set; any other (a model, material, nozzle, row, rack, printer or project, which the farm may not have right
# now, e.g. a printer that is offline) must be a short token: 1 to 40 characters, no control characters and none of
# < > " ' `. The page escapes it as well.
_TOKEN = re.compile(r"^[^\x00-\x1f\x7f<>\"'`]{1,40}$")
FIXED_SOURCES: Dict[str, Tuple[str, ...]] = {"states": STATES}


class TooBig(ValueError):
    """The cleaned boards are over BOARDS_MAX_BYTES."""


WIDTHS = (1, 2, 3, 4)
HEIGHTS = ("low", "mid", "high")
_ID = re.compile(r"^[a-z0-9]{1,16}$")
DEFAULT_NAME = "fs.board.default"  # the default board's name, a text key until someone renames it


def _int(v: Any, lim: Limits) -> int:
    try:
        n = int(v)
    except (TypeError, ValueError):
        return lim.default
    return max(lim.low, min(lim.high, n))


def _clean_opt(o: Opt, v: Any) -> Any:
    if o.kind == "seg":
        return v if v in o.values else o.default
    if o.kind == "toggle":
        return v if isinstance(v, bool) else bool(o.default)
    if o.kind == "number":
        return _int(v, o.limits or Limits(o.default, o.default, o.default))
    if o.kind == "chips":
        if not isinstance(v, list):
            return []
        fixed = FIXED_SOURCES.get(o.source)
        out: List[str] = []
        for x in v[:LIST_MAX * 4]:
            if not isinstance(x, str) or x in out:
                continue
            if (x in fixed) if fixed is not None else bool(_TOKEN.match(x)):
                out.append(x)
            if len(out) >= LIST_MAX:
                break
        return out
    if o.kind in ("pick", "text"):
        if o.key == "msg":
            return v if isinstance(v, str) and _ID.match(v) else ""
        return v if isinstance(v, str) and _TOKEN.match(v) else ""
    return o.default


def clean_box(b: Any) -> Optional[Dict[str, Any]]:
    """One box, with only the values its type has. A box of a type this version does not know is dropped; a box
    of a type that is switched off now is kept (it shows again when the feature is back)."""
    if not isinstance(b, dict) or b.get("type") not in BY_ID:
        return None
    bt = BY_ID[b["type"]]
    out: Dict[str, Any] = {"type": bt.id, "w": b.get("w") if b.get("w") in WIDTHS else bt.w,
                           "h": b.get("h") if b.get("h") in HEIGHTS else bt.h}
    for o in bt.opts:
        out[o.key] = _clean_opt(o, b.get(o.key, o.default))
    return out


def default_boards() -> List[Dict[str, Any]]:
    return [{"id": "farm", "name": DEFAULT_NAME, "boxes": [
        clean_box({"type": "figures", "w": 3}), clean_box({"type": "clock"}), clean_box({"type": "printers"})]}]


def clean_name(v: Any) -> str:
    name = " ".join(str(v or "").split())[:NAME_MAX]
    return name


def clean_boards(raw: Any) -> List[Dict[str, Any]]:
    """The boards as sent by an editor or read back, cleaned value by value. Raises ValueError on a bad shape."""
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_BOARDS:
        raise ValueError("boards")
    out, seen = [], set()
    for b in raw:
        if not isinstance(b, dict):
            raise ValueError("board")
        bid, name = str(b.get("id", "")), clean_name(b.get("name"))
        if not _ID.match(bid) or bid in seen or not name:
            raise ValueError("board id or name")
        seen.add(bid)
        boxes = b.get("boxes") if isinstance(b.get("boxes"), list) else []
        out.append({"id": bid, "name": name, "boxes": [x for x in (clean_box(x) for x in boxes[:MAX_BOXES]) if x]})
    if len(json.dumps(out, ensure_ascii=False).encode("utf-8")) > BOARDS_MAX_BYTES:
        raise TooBig("boards")
    return out


def _setting(db: Any, key: str) -> Optional[str]:
    r = db.one("SELECT value FROM settings WHERE key = ?", (key,))
    return r["value"] if r else None


def load_boards(db: Any) -> List[Dict[str, Any]]:
    raw = _setting(db, BOARDS_KEY)
    if raw and len(raw) <= BODY_MAX:  # a value stored before the cap (or by hand) that is far too large is not read
        try:
            return clean_boards(json.loads(raw))
        except ValueError:
            pass
    return default_boards()


def clean_message(v: Any) -> str:
    """A message is plain text: control characters out, spaces kept as they are written, cut at MESSAGE_MAX.
    The page escapes it when it draws it."""
    s = "".join(c for c in str(v or "") if c == "\n" or c >= " ")
    return s.strip()[:MESSAGE_MAX]


def load_messages(db: Any) -> Dict[str, str]:
    raw = _setting(db, MESSAGES_KEY)
    try:
        d = json.loads(raw) if raw else {}
    except ValueError:
        d = {}
    return {k: clean_message(v) for k, v in d.items() if isinstance(k, str) and _ID.match(k)} if isinstance(d, dict) else {}


def message_ids(boards: List[Dict[str, Any]]) -> List[str]:
    return [x["msg"] for b in boards for x in b["boxes"] if x["type"] == "message" and x.get("msg")]


# A message whose box an operator removes is kept, not deleted: only an administrator clears a text (quality review
# 2026-12-10, N2). A new Message box takes the latest kept text again; at most SPARE_MESSAGES are kept that way.
SPARE_MESSAGES = 10


def kept_messages(msgs: Dict[str, str], boards: List[Dict[str, Any]]) -> Dict[str, str]:
    """The messages to store after the boards changed: every one a board shows, and the latest SPARE_MESSAGES
    others with a text."""
    on = set(message_ids(boards))
    spare = [k for k, v in msgs.items() if k not in on and v][-SPARE_MESSAGES:]
    return {k: v for k, v in msgs.items() if k in on or k in spare}


def spare_messages(msgs: Dict[str, str], boards: List[Dict[str, Any]]) -> List[str]:
    """The kept texts no board shows now, latest first: a new Message box takes the first one."""
    on = set(message_ids(boards))
    return [k for k, v in reversed(list(msgs.items())) if k not in on and v]


# The folds of the box editor, in order; the first ones are open when it opens (operator 2026-12-10).
OPT_GROUPS: Tuple[str, ...] = ("general", "which", "view", "shows", "filter")
OPEN_GROUPS: Tuple[str, ...] = ("general", "which", "view")


def opt_view(o: Opt, tr: Callable[[str], str]) -> Dict[str, Any]:
    """An option as the page needs it: the rules, and its texts in the reader's language."""
    out = {k: v for k, v in asdict(o).items() if v not in (None, (), "")}
    out["label"] = tr(f"fs.o.{o.key}")
    if o.values:
        out["labels"] = {v: tr(f"fs.o.{o.key}.{v}") for v in o.values}
    return out


# --- the page ---------------------------------------------------------------------------------------------------
def page_config(feature_on: Callable[[str], bool], has_jobs: bool, tr: Callable[[str], str],
                boards: Optional[List[Dict[str, Any]]] = None, can_edit: bool = False,
                can_message: bool = False) -> Dict[str, object]:
    """What the page needs: the box types offered, with their names, help and options, the limits, the boards,
    and what this user may change."""
    offered = box_types(feature_on, has_jobs)
    return {
        "panels": [{"id": b.id, "label": tr(f"fs.box.{b.id}"), "about": tr(f"fs.box.{b.id}.about"), "group": b.group,
                    "icon": b.icon, "w": b.w, "h": b.h, "needs": list(b.needs),
                    "opts": [opt_view(o, tr) for o in b.opts]}
                   for b in offered],
        "opt_groups": [{"id": g, "label": tr(f"fs.og.{g}"), "open": g in OPEN_GROUPS} for g in OPT_GROUPS],
        "known": [b.id for b in BOXES],
        "groups": [{"id": g, "label": tr(f"fs.group.{g}")} for g in GROUPS if any(b.group == g for b in offered)],
        "states": [{"id": x, "label": tr(f"fs.state.{x}")} for x in STATES],
        "scene": asdict(SCENE_SECONDS), "turn": asdict(TURN_SECONDS), "soon": asdict(SOON_MINUTES),
        "message_max": MESSAGE_MAX,
        "boards": boards if boards is not None else default_boards(),
        "default_name": tr(DEFAULT_NAME),
        "can_edit": can_edit, "can_message": can_message,
    }


# --- what boxes read from the server -------------------------------------------------------------------------------
# One request per board on screen, every 30 s, for every box on it together (no polling per box or per printer):
# ``parts`` names what is wanted. The tiles themselves come from the live stream, as on Status.
PARTS = ("today", "stats", "failed", "events", "queue", "messages", "projects")
PERIODS = ("today", "week", "month")
