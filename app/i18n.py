"""Translations: English first, Norwegian and Ukrainian as additions, with overrides from the administration.

- Texts are in ``app/web/i18n/<language>.json`` (flat keys, for example ``"job.state.UPLOADED"``).
- Overrides are stored in the table ``translation_overrides`` and win over the files.
- If a text is missing in the chosen language, English is used; if it is missing there too, the key is shown.
- The domain code makes ``Msg`` (key + parameters) instead of finished text. The message is stored as JSON
  and translated only when it is shown, so that the same history can be shown in all languages.
"""
from __future__ import annotations

import json
import math
import string
import threading
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple, Union

# Norwegian was dropped (operator 2026-12-18): a device or setting that still says "nb" gets the default (pick_lang).
LANGS: Dict[str, str] = {"en": "English", "uk": "Українська"}
DEFAULT_LANG = "en"
I18N_DIR = Path(__file__).resolve().parent / "web" / "i18n"


class Msg:
    """A translatable message. ``str(msg)`` gives English text (logs, tests, exceptions)."""

    __slots__ = ("key", "params")

    def __init__(self, key: str, **params: Any) -> None:
        self.key = key
        self.params = params

    def to_json(self) -> str:
        return json.dumps({"k": self.key, "p": self.params}, ensure_ascii=False, default=str)

    @staticmethod
    def parse(stored: Optional[str]) -> Union["Msg", str, None]:
        """Read a stored message. Older rows have plain text, which is returned unchanged."""
        if not stored:
            return None
        if stored.startswith('{"k":'):
            try:
                d = json.loads(stored)
                return Msg(d["k"], **(d.get("p") or {}))
            except (ValueError, KeyError, TypeError):
                return stored
        return stored

    def __str__(self) -> str:
        return default_translator().text(self, DEFAULT_LANG)

    def __repr__(self) -> str:  # pragma: no cover
        return f"Msg({self.key!r}, {self.params!r})"

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Msg) and other.key == self.key and other.params == self.params

    def __hash__(self) -> int:
        return hash((self.key, tuple(sorted(self.params.items()))))


def plural_category(lang: str, n: Any) -> str:
    """The CLDR plural category of a count: "one" or "other" in English; "one", "few", "many" or "other" in
    Ukrainian (1, 21 → one; 2–4, 22 → few; 0, 5–20, 25, 111 → many; a fraction such as 2.5 → other)."""
    if isinstance(n, bool):
        n = int(n)
    if isinstance(n, int):  # exact digits for any size of count
        whole, i = True, abs(n)
    else:
        try:
            x = float(n)
        except (TypeError, ValueError, OverflowError):
            return "other"
        if not math.isfinite(x):
            return "other"
        whole, i = x == int(x), abs(int(x))
    if lang == "uk":
        if not whole:
            return "other"
        if i % 10 == 1 and i % 100 != 11:
            return "one"
        if 2 <= i % 10 <= 4 and not 12 <= i % 100 <= 14:
            return "few"
        return "many"
    return "one" if whole and i == 1 else "other"


PLURAL = ".#"  # a key ending in ".#" picks "<stem>.<category>" by the count in the parameter n (stock units)


class _SafeDict(dict):
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


def _format(template: str, params: Mapping[str, Any], lang: str, tr: "Translator") -> str:
    if not params:
        return template
    # Parameters that are themselves messages (for example a cause) are translated in the same language.
    resolved = {k: tr.text(v, lang) if isinstance(v, Msg) or (isinstance(v, str) and v.startswith('{"k":')) else v
                for k, v in params.items()}
    try:
        return string.Formatter().vformat(template, (), _SafeDict(resolved))
    except (ValueError, IndexError):
        return template


class Translator:
    def __init__(self, db: Any = None, directory: Path = I18N_DIR) -> None:
        self.db = db
        self.directory = directory
        self._files: Dict[str, Dict[str, str]] = {}
        self._overrides: Dict[Tuple[str, str], str] = {}
        self._lock = threading.Lock()
        # Keys whose text comes from elsewhere (for example a printer error code's text in the error code
        # catalogue). The function gets the language and the parameters; None falls back to the template.
        self.dynamic: Dict[str, Callable[..., Optional[str]]] = {}
        self.version = 0  # goes up whenever a text may have changed, for those who keep something built from them
        self.reload()

    # --- lasting --------------------------------------------------------------
    def reload(self) -> None:
        files = {}
        for lang in LANGS:
            p = self.directory / f"{lang}.json"
            files[lang] = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
        with self._lock:
            self._files = files
        self.reload_overrides()

    def reload_overrides(self) -> None:
        ov: Dict[Tuple[str, str], str] = {}
        if self.db is not None:
            for r in self.db.all("SELECT lang, key, text FROM translation_overrides"):
                if r["lang"] in LANGS:  # an override in a dropped language ("nb", 2026-12-18) is ignored
                    ov[(r["lang"], r["key"])] = r["text"]
        with self._lock:
            self._overrides = ov
            self.version += 1

    # --- oppslag --------------------------------------------------------------
    def raw(self, key: str, lang: str) -> Optional[str]:
        with self._lock:
            for lg in (lang, DEFAULT_LANG):
                if (lg, key) in self._overrides:
                    return self._overrides[(lg, key)]
                if key in self._files.get(lg, {}):
                    return self._files[lg][key]
        return None

    def override(self, key: str, lang: str) -> Optional[str]:
        """The text saved for exactly this language under Settings, or None (no fallback to English or the file)."""
        with self._lock:
            return self._overrides.get((lang, key))

    def t(self, key: str, lang: str = DEFAULT_LANG, **params: Any) -> str:
        fn = self.dynamic.get(key)
        if fn is not None:
            try:
                text = fn(lang, **params)
            except Exception:  # a broken lookup must not break a page: use the template
                text = None
            if text:
                return text
        if key.endswith(PLURAL):
            stem = key[:-1]
            template = self.raw(stem + plural_category(lang, params.get("n")), lang) or self.raw(stem + "other", lang)
        else:
            template = self.raw(key, lang)
        return key if template is None else _format(template, params, lang, self)

    def text(self, value: Union[Msg, str, None], lang: str = DEFAULT_LANG) -> str:
        """Turn a message, stored message or plain text into display text."""
        if value is None:
            return ""
        if isinstance(value, Msg):
            return self.t(value.key, lang, **value.params)
        parsed = Msg.parse(value)
        return self.text(parsed, lang) if isinstance(parsed, Msg) else str(value)

    def bundle(self, lang: str, prefix: str = "") -> Dict[str, str]:
        """All texts (with overrides) for the browser. English fills the gaps."""
        with self._lock:
            out = dict(self._files.get(DEFAULT_LANG, {}))
            out.update(self._files.get(lang, {}))
            for (lg, key), text in self._overrides.items():
                if lg == DEFAULT_LANG and (lang, key) not in self._overrides:
                    out[key] = text
            for (lg, key), text in self._overrides.items():
                if lg == lang:
                    out[key] = text
        return {k: v for k, v in out.items() if k.startswith(prefix)}

    # --- administrasjon -------------------------------------------------------
    def keys(self) -> List[str]:
        with self._lock:
            return sorted(set().union(*(f.keys() for f in self._files.values())))

    def entries(self, lang: str) -> List[Dict[str, Any]]:
        out = []
        with self._lock:
            en, cur = self._files.get(DEFAULT_LANG, {}), self._files.get(lang, {})
            for key in sorted(set(en) | set(cur)):
                ov = self._overrides.get((lang, key))
                out.append({"key": key, "en": en.get(key), "default": cur.get(key), "override": ov,
                            "missing": key not in cur and ov is None})
        return out

    def set_override(self, lang: str, key: str, text: Optional[str], who: Optional[str], now: str) -> None:
        if lang not in LANGS:
            raise ValueError("Unknown language")
        if self.db is None:
            raise RuntimeError("No database")
        if text is None or text.strip() == "":
            self.db.execute("DELETE FROM translation_overrides WHERE lang = ? AND key = ?", (lang, key))
        else:
            self.db.execute(
                "INSERT INTO translation_overrides (lang, key, text, updated_at, updated_by) VALUES (?,?,?,?,?) "
                "ON CONFLICT(lang, key) DO UPDATE SET text = excluded.text, updated_at = excluded.updated_at, "
                "updated_by = excluded.updated_by",
                (lang, key, text, now, who),
            )
        self.reload_overrides()

    def missing(self, lang: str) -> List[str]:
        return [e["key"] for e in self.entries(lang) if e["missing"]]


_default: Optional[Translator] = None


def default_translator() -> Translator:
    """Translates without a database (the files alone). Used by ``str(Msg)``."""
    global _default
    if _default is None:
        _default = Translator(None)
    return _default


def pick_lang(*candidates: Optional[str]) -> str:
    for c in candidates:
        if c and c in LANGS:
            return c
    return DEFAULT_LANG
