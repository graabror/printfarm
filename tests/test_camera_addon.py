"""The camera add-on in the Linux installer and the stick maker (docs/features/camera-addon.md): the steps run on their
own with stand-ins for Docker and the downloads, and a small archive in the same form as ffmpeg's."""
from __future__ import annotations

import hashlib
import io
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

from tests.test_usb import USB, _fake_docker_source, _run_stick

NAME = "ffmpeg-n9.1-linuxarm64-lgpl-9.1.tar.xz"
PROGRAM = b"#!/bin/sh\necho ffmpeg version 9.1\n"
COMPOSE = "services:\n  printfarm:\n    image: printfarm:1.0.21\n    volumes:\n      - ./data:/data              # database\n"
SAY = ("note() { printf '    %s\\n' \"$*\"; }\nstep() { printf '==> %s\\n' \"$*\"; }\n"
       "fail() { printf 'STOP: %s\\n' \"$@\"; [ \"$CHANGED\" = no ] && echo 'Nothing has been changed.'; exit 1; }\n")


def _archive(path: Path, program: bytes = PROGRAM) -> bytes:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(path, "w:xz") as t:
        for name, data in (("LICENSE.txt", b"LGPL text"), ("bin/ffmpeg", program), ("bin/ffplay", b"no")):
            info = tarfile.TarInfo(f"{NAME[:-7]}/{name}")
            info.size = len(data)
            t.addfile(info, io.BytesIO(data))
    return path.read_bytes()


def _txt(data: bytes, release: str = "https://example.invalid/") -> str:
    return (f"FFMPEG_VERSION=9.1\nFFMPEG_RELEASE={release}\nFFMPEG_SOURCE=https://src\nFFMPEG_BUILD_SOURCE=https://b\n"
            f"FFMPEG_LICENCE=LGPL-3.0\nFFMPEG_arm64={NAME} {len(data)} {hashlib.sha256(data).hexdigest()} "
            f"{hashlib.sha256(PROGRAM).hexdigest()}")


def _bins(tmp: Path, knows: bool = True, runs: bool = True) -> Path:
    """docker: unpacking runs the installer's own Python lines, with this Python; the rest is only noted."""
    d = tmp / "bin"
    d.mkdir(parents=True, exist_ok=True)
    (d / "docker").write_text(f"""#!/bin/sh
echo "docker $*" >> "{tmp / 'calls'}"
case "$*" in
  *"import app.ffmpeg"*) exit {0 if knows else 1} ;;
  *ffmpeg.part*) exit {0 if runs else 126} ;;
  *python3*) while [ "$1" != -I ]; do shift; done; exec "{sys.executable}" "$@" ;;
esac
""")
    if shutil.which("sha256sum", path="/usr/bin:/bin") is None:
        (d / "sha256sum").write_text('#!/bin/sh\nshasum -a 256 "$@"\n')
    for f in d.iterdir():
        f.chmod(0o755)
    return d


def _helpers() -> str:
    s = (USB / "install-linux.sh").read_text()
    return s[s.index("from_where() {"):s.index("slicer_is_pinned() {")]


def _add(tmp: Path, *, stick=True, compose=COMPOSE, program=PROGRAM, offline="no", mode="install", txt=None, **bins):
    """--add camera, with /opt/printfarm-docker and the stick in temporary folders."""
    s = (USB / "install-linux.sh").read_text()
    fn = s[s.index("add_camera() {"):s.index("\n}\n", s.index("add_camera() {")) + 3]
    ddir, here, web = tmp / "opt", tmp / "stick", tmp / "web"
    for d in (ddir, here):
        d.mkdir(parents=True, exist_ok=True)
    if compose and not (ddir / "compose.yaml").exists():
        (ddir / "compose.yaml").write_text(compose)
    data = _archive(here / "third-party" / "ffmpeg" / "arm64" / NAME if stick else web / NAME, program)
    script = (SAY + "have_compose() { :; }\n" + _helpers() + fn.replace("/opt/printfarm-docker", str(ddir))
              + f"CHANGED=no OFFLINE={offline} MODE={mode} ARCH=arm64 FROM= SELF='{here}/x.sh'\n"
              + f"FFMPEG_TXT='{txt or _txt(data, f'file://{web}/')}'\nadd_camera\n")
    r = subprocess.run(["sh", "-c", script], env={"PATH": f"{_bins(tmp, **bins)}:/usr/bin:/bin"}, capture_output=True,
                       text=True, timeout=60)
    calls = tmp / "calls"
    return r, ddir, calls.read_text() if calls.exists() else ""


@pytest.mark.parametrize("stick", [True, False])
def test_add_camera_puts_ffmpeg_beside_compose_and_restarts(tmp_path, stick):
    r, ddir, calls = _add(tmp_path, stick=stick)
    assert r.returncode == 0, r.stdout + r.stderr
    assert (ddir / "addons" / "ffmpeg").read_bytes() == PROGRAM
    assert (ddir / "addons" / "ffmpeg").stat().st_mode & 0o777 == 0o755
    assert (ddir / "addons" / "ffmpeg-LICENSE.txt").read_text() == "LGPL text"
    assert "https://src" in (ddir / "addons" / "ffmpeg-SOURCE-CODE.txt").read_text()
    # A compose.yaml from before 1.0.21 gets the line, once, in printfarm's own volumes
    compose = (ddir / "compose.yaml").read_text()
    assert compose == COMPOSE + "      - ./addons:/opt/addons:ro   # the camera add-on (ffmpeg)\n"
    assert "docker compose up -d --force-recreate --no-deps printfarm" in calls
    assert ("fetched from its release page" in r.stdout) is (not stick)
    (tmp_path / "calls").unlink()
    r, ddir, calls = _add(tmp_path, stick=stick)
    assert r.returncode == 0 and "added already" in r.stdout and "compose up" not in calls
    assert (ddir / "compose.yaml").read_text() == compose


def test_add_camera_refuses_and_changes_nothing(tmp_path):
    def same(ddir):
        return (ddir / "compose.yaml").read_text() == COMPOSE and not (ddir / "addons" / "ffmpeg").exists()
    good = _archive(tmp_path / "good" / NAME)
    cases = {
        "another archive": (dict(txt=_txt(b"other")), "does not match its checksum"),
        "another program": (dict(program=b"evil"), "the program in"),
        "does not run": (dict(runs=False), "does not run on this machine"),
        "older printfarm": (dict(knows=False), "from before 1.0.21"),
        "offline": (dict(stick=False, offline="yes"), "--offline was given"),
        "odd name": (dict(txt=_txt(good).replace(NAME, "../" + NAME)), "names no ffmpeg"),
    }
    for name, (kw, says) in cases.items():
        r, ddir, calls = _add(tmp_path / name.replace(" ", "-"), **kw)
        assert r.returncode == 1 and says in r.stdout and "Nothing has been changed." in r.stdout, (name, r.stdout)
        assert same(ddir) and "compose up" not in calls, name
        assert not (ddir / "addons" / "ffmpeg.part").exists(), name
    r, ddir, calls = _add(tmp_path / "check", mode="check")
    assert r.returncode == 0 and "Would add ffmpeg 9.1 (from the USB stick)" in r.stdout and same(ddir)


def _question(tmp: Path, *, stick, **v) -> str:
    """The installer's add-on 3 on its own: prints CAMERA, where from, and what is fetched."""
    s = (USB / "install-linux.sh").read_text()
    a, b = s.index("  # The camera (docs/features/camera-addon.md)"), s.index('    step "Add-on 3 of 3: the camera"')
    part = (s[a:s.index("  # One question for all three", a)] + s[b:s.index("\n  fi\n\n  # The full OrcaSlicer only where it fits", b) + 1]
            + "\n".join(x for x in s.splitlines() if 'netfetch "The camera add-on' in x) + "\n")
    here = tmp / "stick"
    data = _archive(here / "third-party" / "ffmpeg" / "arm64" / NAME)
    if not stick:
        (here / "third-party" / "ffmpeg" / "arm64" / NAME).unlink()
    names = {"ASKING": "no", "OFFLINE": "no", "YES": "", "MODE": "install", "ANSWERED": "", "KEY": "yes", **v}
    script = (SAY + _helpers() + "".join(f"{k}='{x}'\n" for k, x in names.items())
              + f"CHANGED=no ARCH=arm64 BUNDLE= HERE='{here}'\nFFMPEG_TXT='{_txt(data)}'\n"
              + 'addon_choice() { echo "$ANSWERED"; }\nyesno() { ANSWER=$KEY; }\nnetfetch() { echo "FETCH $1"; }\n'
              + part + 'echo "CAMERA=$CAMERA FROM=$CAM_FROM"\n')
    r = subprocess.run(["sh", "-c", script], env={"PATH": "/usr/bin:/bin"}, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout


@pytest.mark.parametrize("stick,given,want,fetched", [
    (True, dict(ASKING="yes"), "CAMERA=yes FROM=stick", False),
    (False, dict(ASKING="yes"), "CAMERA=yes FROM=net", True),
    (False, dict(ASKING="yes", KEY="no"), "CAMERA=no FROM=net", False),
    (True, {}, "CAMERA=yes FROM=stick", False),            # no keyboard: the stick was made with it
    (False, {}, "CAMERA=no FROM=net", False),              # no keyboard, no answer: nothing is fetched
    (False, dict(YES="1"), "CAMERA=yes FROM=net", True),   # --yes: the default, and what it needs
    (False, dict(ANSWERED="yes"), "CAMERA=yes FROM=net", True),
    (True, dict(ANSWERED="no", ASKING="yes"), "CAMERA=no FROM=stick", False),
    (False, dict(OFFLINE="yes", ANSWERED="yes"), "CAMERA=failed FROM=", False),  # never stops the installation
])
def test_the_installers_camera_question(tmp_path, stick, given, want, fetched):
    out = _question(tmp_path, stick=stick, **given)
    assert want in out and ("FETCH The camera add-on" in out) is fetched, out


def test_yes_gives_automatic_slicing_its_default_too():
    """--help: "--yes answers every question with its default, and fetches what that needs"."""
    s = (USB / "install-linux.sh").read_text()
    assert '[ "$MODE" != check ] && [ -z "$YES" ] && ASKING=yes' in s
    part = s[s.index('      if [ -z "$SLICER" ] && [ "$ASKING" = yes ]; then'):]
    part = part[:part.index("\n      fi\n") + 10]
    for yes, default, want in (("1", "yes", "yes"), ("1", "no", "no"), ("", "yes", "no")):
        r = subprocess.run(["sh", "-c", f"note() {{ :; }}\nSLICER= ASKING=no YES={yes} SL_DEF={default} SL_FROM=net MODE=install\n{part}\necho $SLICER"],
                           capture_output=True, text=True)
        assert r.stdout.strip() == want, (yes, default, r.stdout, r.stderr)


def test_a_failed_camera_never_stops_the_installation():
    s = (USB / "install-linux.sh").read_text()
    part = s[s.index('  if [ "$CAMERA" = yes ]; then\n    if [ "$CAM_FROM" = stick ]'):s.index("  # --- the move: everything in Docker is in place")]
    assert "fail " not in part and "CAMERA=failed" in part and "fail " not in _helpers()
    assert s.count("\n    camera_result\n") + s.count("\n  camera_result\n") == 2  # both last screens


def test_the_stick_maker_brings_ffmpeg_checked_and_with_its_licence(tmp_path):
    source, release, folder = tmp_path / "source", tmp_path / "release", tmp_path / "stick"
    _fake_docker_source(source, "ubuntu", "noble", "arm64", ["5:29.10.1-1~ubuntu.24.04~noble"])
    data = _archive(release / NAME)
    bundle = folder / "printfarm-docker-9.9.9"
    bundle.mkdir(parents=True)
    (bundle / "SHA256SUMS").write_text("")
    (bundle / "printfarm-9.9.9-arm64.tar").write_bytes(b"x")
    (bundle / "ffmpeg.txt").write_text(_txt(data) + "\n")
    (folder / "printfarm-install-linux.sh").write_text("#!/bin/sh\n")
    (folder / "printfarm-stick.sh").write_bytes((USB / "printfarm-stick.sh").read_bytes())
    env = dict(PRINTFARM_STICK_SYSTEM="ubuntu-24.04", PRINTFARM_STICK_ARCH="arm64",
               PRINTFARM_STICK_FFMPEG_RELEASE=f"file://{release}/")
    out = folder / "third-party" / "ffmpeg" / "arm64"
    r = _run_stick(folder, source, **env, PRINTFARM_STICK_CAMERA="no")
    assert r.returncode == 0 and not out.exists(), r.stdout + r.stderr
    r = _run_stick(folder, source, **env)  # the default is with
    assert r.returncode == 0, r.stdout + r.stderr
    assert (out / NAME).read_bytes() == data and "https://src" in (out / "SOURCE-CODE.txt").read_text()
    assert (out / "LICENSE.txt").exists() == ("beside this file" in (out / "SOURCE-CODE.txt").read_text())
    r = _run_stick(folder, source, **env)
    assert r.returncode == 0 and "ffmpeg for arm64: already here" in r.stdout
    # Another file than the locked one is refused, and not kept
    (out / NAME).unlink()
    (release / NAME).write_bytes(b"something else")
    r = _run_stick(folder, source, **env)
    assert r.returncode == 1 and "does not match the checksum in ffmpeg.txt" in r.stderr and not (out / NAME).exists()
    # A failed download is told as one (macOS 27's curl --retry hides it)
    (release / NAME).unlink()
    r = _run_stick(folder, source, **env)
    assert r.returncode == 1 and "Stopped: the download stopped" in r.stderr and NAME in r.log and "curl" not in r.stderr


def test_compose_is_whole_or_untouched(tmp_path):
    """Kvalitet L1 (2026-12-16): a write that fails left compose.yaml empty."""
    f = tmp_path / "compose.yaml"
    f.write_text(COMPOSE)
    f.chmod(0o640)
    bins = _bins(tmp_path)

    def mount():
        r = subprocess.run(["sh", "-c", _helpers() + f'cam_mount "{f}"; echo "rc=$? $CAM_WHY"'], capture_output=True, text=True,
                           env={"PATH": f"{bins}:/usr/bin:/bin"})
        assert not (tmp_path / "compose.yaml.part").exists()
        return r.stdout
    for name in ("awk", "mv"):
        (bins / name).write_text("#!/bin/sh\nexit 1\n")
        (bins / name).chmod(0o755)
        out = mount()
        assert "rc=1" in out and "could not be written" in out and f.read_text() == COMPOSE, name
        (bins / name).unlink()
    assert "rc=0" in mount() and "./addons:/opt/addons:ro" in f.read_text() and f.stat().st_mode & 0o777 == 0o640
    f.write_text("services:\n")
    assert "has no line for printfarm's data folder" in mount() and f.read_text() == "services:\n"


def test_the_folders_ffmpeg_txt_is_checked_before_it_is_read():
    """Kvalitet L3: as slicer.txt, it must be the one the folder's SHA256SUMS lists."""
    s = (USB / "install-linux.sh").read_text()
    check = s[s.index("  check_bundle() {"):s.index("  check_sum() {")]
    assert '[ ! -f "$BUNDLE/ffmpeg.txt" ] || check_sum ffmpeg.txt' in check
    assert s.index('[ "$BUNDLE_FROM" = net ] || check_bundle') < s.index('FFMPEG_TXT=$(cat "$BUNDLE/ffmpeg.txt")')
