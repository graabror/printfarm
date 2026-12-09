"""Runs OrcaSlicer (or Bambu Studio, the same command line) for one slice job.

The command line is described in OrcaSlicer's wiki (cli_actions, cli_mode). We give complete profiles
(flattened in profiles.py), let the slicer arrange and orient the model, and read ``result.json`` for errors.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from printfarm_slicer.jobs import SliceJob
from printfarm_slicer.profiles import ProfileError, ProfileIndex

log = logging.getLogger(__name__)
TIMEOUT_S = 15 * 60
# The settings of a process profile chosen for a project part that move to another printer type's own process
# profile (the app's docs/features/projects.md, "Slicer settings"). Speeds, accelerations, line widths and
# anything else tied to the printer or nozzle stay the type's own.
TRANSFER = ("layer_height", "wall_loops", "top_shell_layers", "bottom_shell_layers", "top_shell_thickness",
            "bottom_shell_thickness", "sparse_infill_density", "sparse_infill_pattern", "enable_support",
            "support_type", "support_style", "support_threshold_angle", "support_on_build_plate_only",
            "brim_type", "seam_position", "ironing_type")
PROJECT_TIMEOUT_S = 120  # writing a project without slicing takes seconds

# Known errors from the slicer → a short code the app translates, so that the operator gets an explanation and
# not a log dump. The texts are in OrcaSlicer's list of command line errors (cli_errors in src/OrcaSlicer.cpp,
# v2.5.2), which are written to result.json (only on Linux) and stderr. The first match wins, so the specific
# ones come before the general ones.
ERROR_HINTS = (
    ("not compatible with the plate type", "plate_type"),
    ("does not support filament", "plate_type"),
    ("slicing time of a certain plate exceeds", "too_complex"),
    ("triangle count of single plate exceeds", "too_complex"),
    ("out of memory", "too_complex"),
    ("over the boundary of the heated bed", "partly_outside"),
    ("bed size is smaller than the bed size", "too_large"),
    ("no object is fully inside the print volume", "not_inside"),
    ("nothing to slice", "not_inside"),
    ("auto-arranging", "arrange_failed"),
    ("auto-orienting", "orient_failed"),
    ("object conflicts were detected", "collision"),
    ("spiral vase", "spiral_vase"),
    ("unsupported 3mf version", "file_version"),
    ("input model file to the slicer can not be parsed", "model_unreadable"),
    ("not compatible with the 3mf", "printer_incompatible"),
    ("not compatible with the process preset", "printer_incompatible"),
    ("selected printer is not supported", "printer_incompatible"),
    ("incorrect slicing parameters", "invalid_settings"),
    ("temperature difference of the filaments", "invalid_settings"),
    ("outside", "too_large"),
    ("no object", "empty_model"),
    ("unable to open", "write_failed"),
)
# General messages where the actual reason is only in the log (stderr), for example from Print::validate.
GENERIC = ("incorrect slicing parameters", "failed slicing the model")


def _num(v: Any) -> Optional[float]:
    v = v[0] if isinstance(v, list) and v else v
    try:
        return float(str(v).strip().rstrip("%"))
    except (TypeError, ValueError):
        return None


def transfer(chosen: Dict[str, Any], process: Dict[str, Any], machine: Dict[str, Any]) -> Dict[str, Any]:
    """Carry the ``TRANSFER`` settings of ``chosen`` over to ``process`` (changed in place). The layer height is
    kept within what the printer's nozzle allows (``min_layer_height`` / ``max_layer_height``). Returns what
    was changed, for the file's slicing info."""
    moved: Dict[str, Any] = {}
    for key in TRANSFER:
        if key in chosen and chosen[key] != process.get(key):
            process[key] = chosen[key]
            moved[key] = chosen[key]
    lh = _num(process.get("layer_height"))
    lo, hi = _num(machine.get("min_layer_height")), _num(machine.get("max_layer_height"))
    if lh is not None and "layer_height" in moved:
        fit = min(max(lh, lo if lo else lh), hi if hi else lh)
        if fit != lh:
            process["layer_height"] = moved["layer_height"] = f"{fit:g}"
    return moved


# Settings the app may put on top of a process profile (print quality and "Adjust", docs/features/slicing.md).
# Key -> (type, lowest, highest). "brim" is on (1) or off (0) and sets brim_type.
ADJUST = {"layer_height": (float, 0.04, 1.0), "wall_loops": (int, 1, 20), "sparse_infill_density": (int, 0, 100),
          "enable_support": (int, 0, 1), "brim": (int, 0, 1)}


class AdjustError(ValueError):
    """The ``adjust`` field is not what the app sends."""


def parse_adjust(text: str) -> Dict[str, Dict[str, Any]]:
    """``{"set": {key: value}, "min": {key: value}}`` from the app, checked against ``ADJUST``. Anything else is
    refused, so a mistake never reaches the slicer as an unknown setting."""
    if not text:
        return {}
    try:
        data = json.loads(text)
    except ValueError:
        raise AdjustError("bad_adjust") from None
    if not isinstance(data, dict) or set(data) - {"set", "min"}:
        raise AdjustError("bad_adjust")
    out: Dict[str, Dict[str, Any]] = {}
    for part in ("set", "min"):
        vals = data.get(part) or {}
        if not isinstance(vals, dict):
            raise AdjustError("bad_adjust")
        for key, val in vals.items():
            if key not in ADJUST or (part == "min" and key not in ("wall_loops", "sparse_infill_density")) \
                    or isinstance(val, bool) or not isinstance(val, (int, float)):
                raise AdjustError("bad_adjust")
            kind, lo, hi = ADJUST[key]
            if not lo <= val <= hi:
                raise AdjustError("bad_adjust")
            out.setdefault(part, {})[key] = kind(val)
    return out


def apply_adjust(adj: Dict[str, Dict[str, Any]], process: Dict[str, Any], machine: Dict[str, Any]) -> Dict[str, Any]:
    """Put the app's settings on top of ``process`` (changed in place): "set" values as they are, "min" values only
    where the profile has less. The layer height is kept within what the nozzle allows (``min_layer_height`` /
    ``max_layer_height``). Returns what was changed, for the file's slicing info."""
    done: Dict[str, Any] = {}
    for key, val in (adj.get("set") or {}).items():
        if key == "brim":
            process["brim_type"] = done["brim_type"] = "outer_only" if val else "no_brim"
        elif key == "enable_support":
            process["enable_support"] = done["enable_support"] = "1" if val else "0"
        elif key == "sparse_infill_density":
            process[key] = done[key] = f"{val}%"
        else:
            process[key] = done[key] = f"{val:g}" if isinstance(val, float) else str(val)
    for key, val in (adj.get("min") or {}).items():
        have = _num(process.get(key))
        if have is None or have < val:
            process[key] = done[key] = f"{val}%" if key == "sparse_infill_density" else str(val)
    if "layer_height" in done:
        lh = _num(done["layer_height"])
        lo, hi = _num(machine.get("min_layer_height")), _num(machine.get("max_layer_height"))
        fit = min(max(lh, lo if lo else lh), hi if hi else lh)
        if fit != lh:
            process["layer_height"] = done["layer_height"] = f"{fit:g}"
    return done


class OrcaRunner:
    def __init__(self, binary: Path, index: ProfileIndex, *, datadir: Path) -> None:
        self.binary = Path(binary)
        self.index = index
        self.datadir = Path(datadir)

    def version(self) -> Optional[str]:
        """The slicer's name and version from the first line of --help (for example "OrcaSlicer-2.5.2"). Read
        once.
        """
        if not hasattr(self, "_version"):
            self._version = os.environ.get("PRINTFARM_SLICER_VERSION")
            if not self._version and self.binary.exists():
                try:
                    import subprocess
                    out = subprocess.run([str(self.binary), "--help"], capture_output=True, text=True, timeout=30)
                    first = (out.stdout or out.stderr or "").splitlines()[0].strip().rstrip(":")
                    self._version = first or None
                except (OSError, subprocess.SubprocessError, IndexError):
                    self._version = None
        return self._version

    def command(self, job: SliceJob, model: Path, out: Path, files: Dict[str, Path], keep_project: bool) -> List[str]:
        cmd = [str(self.binary), "--datadir", str(self.datadir)]
        if keep_project:
            # 3MF from the slicer: process and object settings from the project, only the printer is changed.
            cmd += ["--load-settings", str(files["machine"])]
        else:
            # --allow-rotations: the arrangement can turn the model around Z, so that a long model that only
            # fits diagonally does not fail with "nothing to slice" (operator 2026-11-26). The flag takes no
            # value.
            cmd += ["--load-settings", f"{files['machine']};{files['process']}", "--arrange", "1", "--orient", "1",
                    "--allow-rotations"]
        cmd += ["--load-filaments", str(files["filament"]), "--slice", "0", "--allow-newer-file",
                "--outputdir", str(out.parent), "--export-3mf", out.name, str(model)]
        return cmd

    def project_command(self, model: Path, out: Path, files: Dict[str, Path], keep_project: bool) -> List[str]:
        """The same settings without slicing and without arranging: a project the user can open in OrcaSlicer,
        fix and slice (docs/design/manual-slicing.md, A1; tried against Orca 2.5.2 on 2026-12-06).
        """
        settings = str(files["machine"]) if keep_project or "process" not in files else \
            f"{files['machine']};{files['process']}"
        return [str(self.binary), "--datadir", str(self.datadir), "--load-settings", settings,
                "--load-filaments", str(files["filament"]), "--allow-newer-file",
                "--outputdir", str(out.parent), "--export-3mf", out.name, str(model)]

    async def _make_project(self, job: SliceJob, model: Path, files: Dict[str, Path], keep: bool) -> None:
        """After a failed slicing: keep a project file for download. Its own failure changes nothing."""
        pdir = job.workdir / "project"
        pdir.mkdir(exist_ok=True)
        out = pdir / (Path(job.request["model_name"]).stem.replace(".gcode", "") + ".3mf")
        try:
            proc = await asyncio.create_subprocess_exec(*self.project_command(model, out, files, keep), cwd=str(pdir),
                                                        stdout=asyncio.subprocess.DEVNULL,
                                                        stderr=asyncio.subprocess.DEVNULL)
            await asyncio.wait_for(proc.wait(), PROJECT_TIMEOUT_S)
        except (OSError, asyncio.TimeoutError):
            with contextlib.suppress(ProcessLookupError, UnboundLocalError):
                proc.kill()
            return
        if proc.returncode == 0 and out.exists() and out.stat().st_size > 0:
            job.project = out

    async def __call__(self, job: SliceJob) -> None:
        r = job.request
        try:
            machine = self.index.resolve(r["printer"], "machine")
            process = self.index.resolve(r["process"], "process") if r.get("process") else None
            filament = self.index.resolve(r["filament"], "filament")
        except ProfileError as exc:
            job.error = str(exc)
            return
        moved: Dict[str, Any] = {}
        if r.get("process_from"):
            try:
                chosen = self.index.resolve(r["process_from"], "process")
            except ProfileError:
                job.error = "process_from_missing"
                return
            if process is None:
                job.error = "no_process_profile"
                return
            moved = transfer(chosen, process, machine)
        adjusted: Optional[Dict[str, Any]] = None
        if r.get("adjust"):
            if process is None:
                job.error = "no_process_profile"
                return
            adjusted = apply_adjust(r["adjust"], process, machine)
        if process is not None and r.get("bed_type"):
            process["curr_bed_type"] = r["bed_type"]
        files = {}
        for kind, data in (("machine", machine), ("process", process), ("filament", filament)):
            if data is not None:
                files[kind] = job.workdir / f"{kind}.json"
                files[kind].write_text(json.dumps(data), encoding="utf-8")
        model = job.workdir / r["model_name"]
        keep = bool(r.get("keep_project")) and model.suffix.lower() == ".3mf"
        if not keep and "process" not in files:
            # Slicing from scratch needs a process profile; only a kept 3MF project brings its own.
            job.error = "no_process_profile"
            return
        outdir = job.workdir / "out"
        outdir.mkdir(exist_ok=True)
        out = outdir / (Path(r["model_name"]).stem.replace(".gcode", "") + ".gcode.3mf")
        cmd = self.command(job, model, out, files, keep)
        log.info("Slicer: %s", " ".join(cmd[:3]))
        proc = await asyncio.create_subprocess_exec(*cmd, cwd=str(outdir), stdout=asyncio.subprocess.PIPE,
                                                    stderr=asyncio.subprocess.STDOUT)
        try:
            output, _ = await asyncio.wait_for(proc.communicate(), TIMEOUT_S)
        except asyncio.TimeoutError:
            proc.kill()
            job.error = "timeout"
            return
        text = output.decode("utf-8", "replace")
        (job.workdir / "slicer.log").write_text(text, encoding="utf-8")
        result = _read_result(outdir / "result.json")
        job.info = {"slicer": self.version(), "printer": r["printer"], "process": r.get("process"), "filament": r["filament"],
                    "keep_project": keep, "return_code": proc.returncode,
                    **({"process_from": r["process_from"], "transferred": moved} if r.get("process_from") else {}),
                    **({"adjusted": adjusted} if adjusted is not None else {}),
                    "checksums": {k: self.index.checksum(v) for k, v in (("printer", r["printer"]),
                                  ("filament", r["filament"])) + ((("process", r["process"]),) if r.get("process") else ())}}
        if proc.returncode == 0 and r.get("output") == "gcode":
            # Prusa: plain or binary G-code (plate_1.gcode / plate_1.bgcode), not 3MF.
            for cand in sorted(outdir.glob("plate_*.bgcode")) + sorted(outdir.glob("plate_*.gcode")):
                if cand.stat().st_size > 0:
                    final = outdir / (out.name.replace(".gcode.3mf", "") + cand.suffix)
                    cand.rename(final)
                    job.result = final
                    return
        elif out.exists() and out.stat().st_size > 0 and proc.returncode == 0:
            model_id = self.index.model_id(machine.get("printer_model"))
            if model_id and _set_model_id(out, model_id):
                job.info["model_id_set"] = model_id
            job.result = out
            return
        message = (result or {}).get("error_string") or _last_error(text)
        job.error = _hint(message) or "slicer_failed"
        job.detail = _detail(message, text, job.workdir)
        await self._make_project(job, model, files, keep)


def _read_result(path: Path) -> Optional[Dict[str, Any]]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _last_error(text: str) -> str:
    lines = [ln.strip() for ln in text.splitlines() if "error" in ln.lower()]
    return lines[-1] if lines else ""


def _detail(message: Optional[str], log_text: str, workdir: Path) -> str:
    """The slicer's own message to the operator: short, without paths from the job folder. If the message is
    general, the last
        line from the log is added, where Orca writes the actual reason.
    """
    message = (message or "").strip()
    if any(g in message.lower() for g in GENERIC):
        lines = [ln.strip() for ln in log_text.splitlines() if ln.strip()]
        extra = next((ln for ln in reversed(lines) if ln != message and not ln.lower().startswith("plate ")), "")
        if extra:
            message = f"{message} {extra}"
    return message.replace(str(workdir) + "/", "").replace(str(workdir), "")[:500]


def _hint(message: Optional[str]) -> Optional[str]:
    m = (message or "").lower()
    for needle, code in ERROR_HINTS:
        if needle.lower() in m:
            return code
    return None


def _set_model_id(path: Path, model_id: str) -> bool:
    """OrcaSlicer leaves "printer_model_id" empty in slice_info.config when the profiles are loaded from the
    command line
        (seen with 2.5.2). The printer and the app's profile check need it (P1S = C12). Set from the model profile.
        Only this metadata line is changed. The G-code and its checksum are untouched.
    """
    import re as _re
    import shutil as _shutil
    import zipfile as _zip
    with _zip.ZipFile(path) as z:
        if "Metadata/slice_info.config" not in z.namelist():
            return False
        info = z.read("Metadata/slice_info.config").decode("utf-8")
        if not _re.search(r'key="printer_model_id" value=""', info):
            return False
        tmp = path.with_suffix(".tmp")
        with _zip.ZipFile(tmp, "w", _zip.ZIP_DEFLATED) as out:
            for item in z.infolist():
                data = z.read(item.filename)
                if item.filename == "Metadata/slice_info.config":
                    data = info.replace('key="printer_model_id" value=""',
                                        f'key="printer_model_id" value="{model_id}"', 1).encode("utf-8")
                out.writestr(item, data)
    _shutil.move(str(tmp), str(path))
    return True
