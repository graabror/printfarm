"""System profiles from the slicer (OrcaSlicer, and Bambu Studio with the same format), flattened into complete
JSON files.

The profiles are in ``<resources>/profiles/<Vendor>/{machine,process,filament}/**.json``. They inherit from
each other (``inherits``) and can include templates (``include``). The command line needs complete profiles,
so we merge the chain ourselves: the parent first, then the child. We only read the data, we use no code from
the slicer.
"""
from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

log = logging.getLogger(__name__)

KINDS = ("machine", "process", "filament")
DROP = ("inherits", "include", "instantiation")


class ProfileError(Exception):
    """The message is a short code the app translates (profile_missing, profile_cycle)."""


class ProfileIndex:
    def __init__(self, roots: Iterable[Path], vendors: Optional[Iterable[str]] = None) -> None:
        """``roots``: folders with vendor folders (system profiles first, then uploaded ones, which override).
        """
        self.by_name: Dict[str, Dict[str, Any]] = {}
        self.kind_of: Dict[str, str] = {}
        self.vendor_of: Dict[str, str] = {}
        wanted = {v.lower() for v in vendors} if vendors else None
        for root in roots:
            root = Path(root)
            if not root.is_dir():
                continue
            for vdir in sorted(p for p in root.iterdir() if p.is_dir()):
                if wanted and vdir.name.lower() not in wanted:
                    continue
                for kind in KINDS:
                    for f in sorted((vdir / kind).rglob("*.json")) if (vdir / kind).is_dir() else ():
                        try:
                            data = json.loads(f.read_text(encoding="utf-8"))
                        except (OSError, ValueError):
                            log.warning("Profile could not be read: %s", f)
                            continue
                        if not isinstance(data, dict) or not data.get("name"):
                            continue  # not a profile (filament_id_map.json, support_recommended_params.json …)
                        name = data["name"]
                        self.by_name[name] = data
                        self.kind_of[name] = kind
                        self.vendor_of[name] = vdir.name

    # --- oppslag --------------------------------------------------------------------------------
    def names(self, kind: str, *, printer: Optional[str] = None) -> List[str]:
        """Profiles that can be chosen (instantiation = true). With ``printer``: only those that fit that
        printer.
        """
        out = []
        for name, data in self.by_name.items():
            if self.kind_of[name] != kind or str(data.get("instantiation", "true")).lower() != "true":
                continue
            if printer and kind != "machine":
                compat = self._compatible(name)
                if compat and printer not in compat:
                    continue
            out.append(name)
        return sorted(out)

    def _compatible(self, name: str) -> List[str]:
        seen = set()
        while name and name not in seen:
            seen.add(name)
            data = self.by_name.get(name) or {}
            if data.get("compatible_printers"):
                return list(data["compatible_printers"])
            name = data.get("inherits") or ""
        return []

    def resolve(self, name: str, kind: Optional[str] = None) -> Dict[str, Any]:
        """A complete profile: the inheritance chain merged, templates included, and internal keys removed."""
        if name not in self.by_name or (kind and self.kind_of[name] != kind):
            raise ProfileError("profile_missing")
        merged = self._merge(name, [])
        for k in DROP:
            merged.pop(k, None)
        merged["name"] = name
        merged["from"] = "system"
        return merged

    def _merge(self, name: str, chain: List[str]) -> Dict[str, Any]:
        if name in chain:
            raise ProfileError("profile_cycle")
        data = self.by_name.get(name)
        if data is None:
            raise ProfileError("profile_missing")
        out: Dict[str, Any] = {}
        parent = data.get("inherits")
        if parent:
            out.update(self._merge(parent, chain + [name]))
        for inc in _as_list(data.get("include")):
            if inc in self.by_name:
                out.update({k: v for k, v in self._merge(inc, chain + [name]).items() if k not in ("name", "type")})
        out.update({k: v for k, v in data.items() if k not in ("include",)})
        return out

    def model_id(self, printer_model: Optional[str]) -> Optional[str]:
        """The model code (for example C12 for "Bambu Lab P1S") from the machine model profile."""
        data = self.by_name.get(printer_model or "")
        return str(data["model_id"]) if data and data.get("type") == "machine_model" and data.get("model_id") else None

    def checksum(self, name: str) -> str:
        return hashlib.sha256(json.dumps(self.resolve(name), sort_keys=True).encode()).hexdigest()[:16]


def _as_list(v: Any) -> List[str]:
    if v is None:
        return []
    if isinstance(v, list):
        return [str(x) for x in v]
    s = str(v).strip()
    if s.startswith("["):
        try:
            return [str(x) for x in json.loads(s.replace("'", '"'))]
        except ValueError:
            return []
    return [s] if s else []
