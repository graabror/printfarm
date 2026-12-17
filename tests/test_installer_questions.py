"""The questions of the Linux installer and the stick makers, run for real at a keyboard (operator 2026-12-16): one
question for the add-ons, y or n for every yes or no, another port when the port is taken, and words a person reads."""
from __future__ import annotations

import hashlib
import os
import pty
import re
import select
import subprocess
import time
from pathlib import Path

import pytest

USB = Path(__file__).resolve().parent.parent / "packaging" / "usb"
LINUX = (USB / "install-linux.sh").read_text(encoding="utf-8")
SAY = ("note() { printf '    %s\\n' \"$*\"; }\nstep() { printf '\\n==> %s\\n' \"$*\"; }\n"
       "fail() { printf 'STOP: %s\\n' \"$@\"; exit 1; }\n")


def at_keyboard(script: str, answers: list[str], path: str = "/usr/bin:/bin") -> str:
    """Runs the script with a terminal of its own, types the answers, and returns what the person sees."""
    pid, fd = pty.fork()
    if pid == 0:
        os.execve("/bin/sh", ["sh", "-c", script], {"PATH": path, "TMPDIR": "/tmp"})
    os.write(fd, "".join(a + "\n" for a in answers).encode())
    out, until = b"", time.time() + 30
    while time.time() < until:
        if not select.select([fd], [], [], 0.5)[0]:
            continue
        try:
            part = os.read(fd, 65536)
        except OSError:  # Linux says so when the other end is closed
            break
        if not part:
            break
        out += part
    else:
        os.kill(pid, 9)
    os.waitpid(pid, 0)
    os.close(fd)
    return out.decode().replace("\r\n", "\n")


def _function(name: str, text: str = LINUX) -> str:
    start = re.search(rf"^ *{name}\(\) {{", text, re.M).start()
    line = text[start:text.index("\n", start)]
    indent = line[:len(line) - len(line.lstrip())]
    return line + "\n" if line.rstrip().split("  #")[0].endswith("}") else text[start:text.index(f"\n{indent}}}\n", start)] + f"\n{indent}}}\n"


def addons(tmp: Path, answers: list[str] | None, *, stick=(), damaged=False, **v) -> str:
    """The installer's add-ons and the list on "Ready to install". answers=None: no keyboard."""
    a = LINUX.index("  # --- the add-ons (operator")
    part = LINUX[a:LINUX.index('  if [ "$MODE" = check ]; then', a)]
    here = tmp / "stick"
    (here / "third-party").mkdir(parents=True)
    (here / "slicer").mkdir()
    app = b"orca"
    if "slicer" in stick:
        tar = here / "slicer" / "printfarm-slicer-1.2-amd64.tar"
        tar.write_bytes(b"image")
        tar.with_suffix(".txt").write_text("SHA256: " + hashlib.sha256(b"other" if damaged else b"image").hexdigest() + " x\n")
        (here / "third-party" / "Orca.AppImage").write_bytes(app)
    if "orca" in stick:
        (here / "third-party" / "orcaslicer-amd64.tar").write_bytes(b"full")
        (here / "third-party" / "orcaslicer-amd64.txt").write_text("SHA256: " + hashlib.sha256(b"full").hexdigest() + " x\n")
    if "camera" in stick:
        (here / "third-party" / "ffmpeg" / "amd64").mkdir(parents=True)
        (here / "third-party" / "ffmpeg" / "amd64" / "ff.tar.xz").write_bytes(b"x")
    (tmp / "slicer.txt").write_text("SLICER_IMAGE=ghcr.io/x/printfarm-slicer:1.2\nSLICER_IMAGE_ID_amd64=sha256:1\n"
                                    f"APPIMAGE_amd64=Orca.AppImage 4 {hashlib.sha256(app).hexdigest()}\n")
    bins = tmp / "bin"
    bins.mkdir()
    (bins / "sha256sum").write_text('#!/bin/sh\nexec python3 -c "import hashlib,sys;print(hashlib.sha256(open(sys.argv[1],\'rb\').read()).hexdigest(), sys.argv[1])" "$1"\n')
    (bins / "sha256sum").chmod(0o755)
    names = {"ASKING": "no" if answers is None else "yes", "OFFLINE": "no", "YES": "", "MODE": "install", "WITH": "",
             "WITHOUT": "", "ARCH": "amd64", "KIND": "PC (amd64)", "HERE": here, "BUNDLE": "", "TAG": "1.0.21", "DDIR": "/opt/x",
             "BUNDLE_FROM": "stick" if stick else "net", "DOCKER_FROM": "stick" if stick else "net", "HOST_PORT": "8000",
             "STICK_SLICING": "yes" if "slicer" in stick else "no", "MOVE": "no", "NEED_KB": "500000",
             "FREE_KB": "90000000", "MEM_KB": "8000000", "FFMPEG_TXT": "", **v}
    ff = ("FFMPEG_VERSION=9.1\nFFMPEG_RELEASE=https://x/\nFFMPEG_amd64=ff.tar.xz 60000000 " + "a" * 64 + " " + "b" * 64)
    script = ("set -u\n" + SAY + "".join(f"{k}='{x}'\n" for k, x in names.items()) + f"FFMPEG_TXT='{ff}'\n"
              + "".join(_function(f) for f in ("addon_choice", "from_where", "gb", "cam_lock", "yesno"))
              + f"sltxt() {{ sed -n \"s/^$1=//p\" '{tmp}/slicer.txt'; }}\nslicer_is_pinned() {{ return 0; }}\n"
              + part + 'echo "GOT $SLICER $ORCA $CAMERA"\n')
    path = f"{bins}:{os.environ['PATH']}"
    if answers is None:
        r = subprocess.run(["sh", "-c", script], env={"PATH": path}, capture_output=True, text=True, stdin=subprocess.DEVNULL)
        return r.stdout + r.stderr
    return at_keyboard(script, answers, path)


ALL = ("slicer", "orca", "camera")


def test_enter_takes_the_recommended_add_ons_with_one_question(tmp_path):
    out = addons(tmp_path, [""], stick=ALL)
    assert "GOT yes no yes" in out, out
    assert out.count("Type the number") == 1 and "Type y or n" not in out and "Add-on 1 of 3" not in out
    assert "Automatic slicing: yes." in out and "The full OrcaSlicer in the browser: no." in out and "The camera: yes." in out
    assert "Automatic slicing: OK." in out and "- automatic slicing, from the USB stick" in out
    assert "Nothing is fetched from the internet." in out
    # what Enter leaves out is told, both where it is chosen and before the yes
    assert "(It is on the USB stick. To add it, choose 2.)" in out
    assert "Not added now: the full OrcaSlicer. Add later with: sudo sh printfarm-install-linux.sh --add orca\n" in out
    out = addons(tmp_path / "b", [""])
    assert "To add it, choose 2" not in out and "Not added now: the full OrcaSlicer." in out
    assert "Not added now" not in addons(tmp_path / "c", ["2", "y", "y", "y"], stick=ALL)


def test_let_me_choose_asks_the_three_with_y_and_n(tmp_path):
    out = addons(tmp_path, ["2", "n", "y", "N"], stick=ALL)
    assert "GOT no yes no" in out and out.count("Type y or n and press Enter") == 3, out
    # Enter alone is the recommended answer to each, and a number is not an answer to a yes or no
    out = addons(tmp_path / "b", ["2", "", "1", "", "YES"], stick=ALL)
    assert "GOT yes no yes" in out and out.count("Type y or n.\n") == 1, out


def test_nobody_waits_between_two_questions(tmp_path):
    out = addons(tmp_path, ["2", "y", "y", "y"], stick=ALL)
    assert out.index("Checking the add-ons on the USB stick") > out.index("Add-on 3 of 3"), out
    out = addons(tmp_path / "b", [""], stick=ALL, damaged=True)
    assert "STOP: slicer/printfarm-slicer-1.2-amd64.tar does not match its checksum" in out and "GOT" not in out


def test_the_recommended_choices_fit_the_machine(tmp_path):
    out = addons(tmp_path, [""], stick=ALL, MEM_KB=1000000)
    assert "GOT no no yes" in out and "Why not: it needs at least 2 GB of memory, and this machine has 1.0 GB." in out, out
    out = addons(tmp_path / "b", ["2", "", "", ""], stick=ALL, FREE_KB=1000000)
    assert "GOT no no yes" in out and "The default here is no: with it, printfarm needs about 2.9 GB free" in out, out
    # a stick without the add-ons, and no internet
    out = addons(tmp_path / "c", [""], stick=("nothing",), OFFLINE="yes")
    assert "GOT no no no" in out and out.count("It is not on the USB stick.") == 2 and "Add-ons: none." in out, out
    assert "Not added now: automatic slicing, the full OrcaSlicer, the camera. Add later with: sudo sh printfarm-install-linux.sh --add slicer (or: orca, camera)" in out


def test_options_still_answer_and_a_run_without_a_keyboard_asks_nothing(tmp_path):
    out = addons(tmp_path, ["", ""], stick=ALL, WITH=",orca")  # one is answered: the other two are asked
    assert "GOT yes yes yes" in out and "Use the recommended choices" not in out, out
    for i, (v, want) in enumerate([({}, "no no no"), ({"YES": "1"}, "yes no yes"), ({"WITH": ",orca"}, "no yes no"),
                                   ({"YES": "1", "WITHOUT": ",slicer"}, "no no yes")]):
        out = addons(tmp_path / str(i), None, **v)
        assert f"GOT {want}" in out and "Type " not in out, (v, out)
    assert "GOT yes no yes" in addons(tmp_path / "s", None, stick=ALL)  # the stick was made with them


def test_the_list_before_the_yes_is_in_words_a_person_reads(tmp_path):
    out = addons(tmp_path, ["2", "y", "y", "y"])
    ready = out[out.index("==> Ready to install"):]
    for line in ("Docker, which printfarm runs in, from the internet.", "- automatic slicing, from the internet",
                 "- the full OrcaSlicer (LinuxServer.io's image), from the internet", "- the camera (the program ffmpeg), from the internet"):
        assert line in ready, (line, ready)
    # the sources are named once, where what is fetched is listed, and not in the questions
    asked = out[:out.index("==> Ready to install")]
    for word in ("lscr.io", "ghcr.io", "ffmpeg", "(from: "):
        assert word not in asked, word
    assert all(w in ready for w in ("lscr.io", "ghcr.io", "ffmpeg (57 MB)")) and "from: net" not in LINUX


def port(tmp: Path, answers: list[str] | None, used: list[int], host_port=8000, attempt=0) -> str:
    a = LINUX.index("  # The port: a person is offered the next free one.")
    part = LINUX[a:LINUX.index("  # printfarm's image is about 60 MB packed", a)]
    bins = tmp / "bin"
    bins.mkdir(parents=True)
    (bins / "ss").write_text('#!/bin/sh\nfor p in ' + " ".join(map(str, used)) + '; do case "$*" in *":$p") echo LISTEN ;; esac; done\n')
    (bins / "ss").chmod(0o755)
    (bins / "docker").write_text(f'#!/bin/sh\ncase "$*" in *"publish={attempt} "*) echo abc ;; esac\n')
    (bins / "docker").chmod(0o755)
    script = ("set -u\n" + SAY + f"UNFINISHED={'yes' if attempt else 'no'}\n" + _function("attempt_port") + _function("port_used") + _function("free_port") + _function("yesno")
              + f"MOVE=no HOST_PORT={host_port} ASKING={'no' if answers is None else 'yes'}\n"
              + "PORT_BUSY=no; port_used \"$HOST_PORT\" && PORT_BUSY=yes\n" + part + 'echo "GOT $HOST_PORT"\n')
    path = f"{bins}:/usr/bin:/bin"
    if answers is None:
        return subprocess.run(["sh", "-c", script], env={"PATH": path}, capture_output=True, text=True).stdout
    return at_keyboard(script, answers, path)


def test_a_taken_port_gives_a_choice(tmp_path):
    out = port(tmp_path / "a", [""], [8000, 8001])
    assert "Use port 8002?" in out and "GOT 8002" in out, out
    out = port(tmp_path / "b", ["n"], [8000])
    assert "STOP: Port 8000 is already used by another program" in out and "--port 8001" in out and "GOT" not in out
    assert port(tmp_path / "c", [], [80]) == "GOT 8000\n"  # free: no question
    assert "GOT 8444" in port(tmp_path / "d", [""], [8442], 8442)  # 8443 is the full OrcaSlicer's
    # an unfinished attempt that holds 8001 itself is set up again there, not moved on to 8002
    assert "GOT 8001" in port(tmp_path / "e", [""], [8000, 8001], attempt=8001)


def test_a_taken_port_stops_a_run_without_a_keyboard(tmp_path):
    out = port(tmp_path, None, [8000])
    assert "STOP: Port 8000 is already used" in out and "GOT" not in out and "Type y" not in out


@pytest.mark.parametrize("busy,ours,deb,want", [
    (True, False, False, "in use by another program yes"), (False, False, False, "free no"),
    (True, True, False, "in use by the earlier attempt, which is set up again no"),
    (True, False, 7, "in use by the printfarm that is installed now no"), (True, False, 8, "in use by another program yes")])
def test_printfarm_itself_is_not_another_program(busy, ours, deb, want):
    a = LINUX.index("PORT_SEEN=free PORT_BUSY=no")
    part = LINUX[a:LINUX.index('if [ "$DEB_HERE" = yes ]; then PF_SEEN', a)]
    script = (f"port_used() {{ return {0 if busy else 1}; }}\ndocker() {{ {'echo abc' if ours else ':'}; }}\n"
              f"ss() {{ echo 'LISTEN users:((python,pid=7,fd=3))'; }}\nsystemctl() {{ echo {deb}; }}\n"
              f"HOST_PORT=8000 UNFINISHED=yes DEB_HERE={'yes' if deb else 'no'}\n{_function('attempt_port')}{_function('deb_port')}{part}\necho \"$PORT_SEEN $PORT_BUSY\"\n")
    assert subprocess.run(["sh", "-c", script], capture_output=True, text=True).stdout.strip() == want


@pytest.mark.parametrize("move,mode,stops,want", [("", "check", True, "stays as it is unless you choose to move it"),
                                                  ("yes", "check", False, ""), ("", "install", True, "printfarm stays as it is")])
def test_check_does_not_plan_a_docker_installation_over_the_deb(move, mode, stops, want):
    a = LINUX.index('MOVE=no\nif [ "$DEB_HERE" = yes ]; then')
    part = LINUX[a:LINUX.index('if [ "$WAY" = docker ]; then', a)]
    script = (f"set -u\n{SAY}DEB_HERE=yes HAVE_TTY=no MODE={mode} SELF=/x/printfarm-install-linux.sh PRINTFARM_INSTALL_MOVE={move}\n"
              f"{part}echo \"GOES ON $MOVE\"\n")
    r = subprocess.run(["sh", "-c", script], capture_output=True, text=True)
    assert r.returncode == 0 and not r.stderr and want in r.stdout and ("GOES ON" not in r.stdout) is stops, r.stdout + r.stderr


@pytest.mark.parametrize("on_stick", ["yes", "no"])
def test_the_last_screen_says_what_to_do_first_and_names_the_stick_only_when_there_is_one(on_stick):
    end = LINUX[LINUX.rindex('  echo "    Done! printfarm $TAG is running in Docker."'):LINUX.index("# The stick maker (packaging/usb/printfarm-stick.sh) follows")]
    script = (f"set -u\nON_STICK={on_stick} TAG=1.0.21 HOST_PORT=8001 LOGIN=remote ADMIN= ADMIN_OK=no RESTORED= SLICER=no CAMERA=no ORCA=no DDIR=/opt/x NO_NET=no "
              "ENVFILE=/opt/x/e ADMIN_CMD='x create-admin'\nshow_addresses() { echo \"ADDRESS $1\"; }\n"
              + _function("login_result") + _function("camera_result") + "if :; then\n" + end)
    r = subprocess.run(["sh", "-c", script], capture_output=True, text=True)
    out = r.stdout
    assert r.returncode == 0 and not r.stderr, r.stderr
    assert out.index("ADDRESS 8001") < out.index("Do this now: open the address above") < out.index("Login: only from outside") \
        < out.index("printfarm is in /opt/x")
    assert ("You can remove the USB stick now." in out) is (on_stick == "yes") and "Write down the address." in out


@pytest.mark.parametrize("name", ["install-linux.sh", "installer.sh"])
def test_a_machine_without_a_network_gets_no_docker_address(tmp_path, name):
    """The Pi pack's rehearsal 2026-12-16: the last screen gave http://172.17.0.1:8000, Docker's own address."""
    s = (USB / name).read_text(encoding="utf-8")
    ip = "echo '3: docker0    inet 172.17.0.1/16 scope global docker0'; echo '4: br-f6976a9bc578    inet 172.18.0.1/16 scope global br-f6976a9bc578'; echo '5: podman0    inet 10.88.0.1/16 scope global podman0'"
    fakes = {"hostname": '[ "$1" = -I ] && echo "172.17.0.1 172.18.0.1" || echo printfarm', "systemctl": "exit 0"}
    for k, v in fakes.items():
        (tmp_path / k).write_text(f"#!/bin/sh\n{v}\n")
        (tmp_path / k).chmod(0o755)

    def screen(extra="", port=8000):
        (tmp_path / "ip").write_text(f"#!/bin/sh\n{ip}\n{extra}\n")
        (tmp_path / "ip").chmod(0o755)
        script = f"set -u\nSYSTEMD=yes\nanswers() {{ return 0; }}\n{_function('show_addresses', s)}show_addresses {port}\necho \"NO_NET $NO_NET\"\n"
        r = subprocess.run(["sh", "-c", script], capture_output=True, text=True, env={"PATH": f"{tmp_path}:{os.environ['PATH']}"})
        assert r.returncode == 0 and not r.stderr, r.stderr
        return r.stdout

    out = screen()
    assert "This machine is not connected to a network" in out and "NO_NET yes" in out, out
    assert "http://172." not in out and "Confirmed" not in out and "http://192.168.1.50:8000" in out and "http://printfarm.local:8000" in out
    assert "http://printfarm.local " in screen(port=80)
    out = screen("echo '2: eth0    inet 192.168.1.7/24 scope global eth0'")
    assert "http://192.168.1.7:8000" in out and "172." not in out and "NO_NET no" in out and "not connected" not in out
    for bridge in ("br-lan", "br0", "br-f6976a"):  # a bridge that is not Docker's can be the machine's real network
        out = screen(f"echo '2: {bridge}    inet 192.168.1.8/24 scope global {bridge}'")
        assert "http://192.168.1.8:8000" in out and "172." not in out and "10.88" not in out, (bridge, out)


def test_without_a_network_the_last_lines_point_at_no_address_above():
    out = subprocess.run(["sh", "-c", "set -u\nNO_NET=yes LOGIN=remote ADMIN= ADMIN_OK=no RESTORED= ENVFILE=/e ADMIN_CMD='x create-admin'\n"
                          + _function("login_result") + "login_result"], capture_output=True, text=True).stdout
    assert "as soon as the address opens" in out and "address above" not in out


def stick_maker(tmp: Path, answers: list[str], **v) -> str:
    """The stick maker's questions, from the first to the choice of stick."""
    s = (USB / "printfarm-stick.sh").read_text(encoding="utf-8")
    part = s[s.index("# --- which machines, and the add-ons"):s.index("# --- where to write")]
    script = ("set -eu\n" + SAY + _function("ask", s) + _function("yesno", s) + "TTY=yes\n"
              + "".join(f"{k}={x}\n" for k, x in v.items()) + part
              + 'echo "GOT ${PRINTFARM_STICK_SYSTEM:-all} $PRINTFARM_STICK_SLICER $PRINTFARM_STICK_ORCA $PRINTFARM_STICK_CAMERA"\n')
    return at_keyboard(script, answers)


def test_the_stick_maker_asks_the_same_way(tmp_path):
    out = stick_maker(tmp_path, ["", ""])
    assert "GOT all yes no yes" in out and out.count("Type the number") == 2 and "Type y or n" not in out, out
    out = stick_maker(tmp_path, ["", "2", "n", "y", ""])
    assert "GOT all no yes yes" in out and out.count("Type y or n and press Enter") == 3, out
    out = stick_maker(tmp_path, ["", "", ""], PRINTFARM_STICK_ORCA="yes")
    assert "GOT all yes yes yes" in out and "Use the recommended choices" not in out, out


def test_the_windows_stick_maker_has_the_same_questions():
    """Read, not run: there is no PowerShell where the tests run."""
    sh = (USB / "printfarm-stick.sh").read_text(encoding="utf-8")
    ps = (USB / "printfarm-stick.ps1").read_text(encoding="utf-8")
    part = sh[sh.index('  step "Add-ons"'):sh.index("# --- where to write")]
    texts = re.findall(r'^ *(?:note|step) "(.*)"$', part, re.M)
    assert len(texts) > 15
    for t in texts:
        assert "'" + t.replace("'", "''") + "'" in ps, t
    for line in ("if ((Ask 2 1) -eq 1) { $Slicer = 'yes'; $Orca = 'no'; $Camera = 'yes' }", "$Slicer = AskYesNo 'y'",
                 "$Orca = AskYesNo 'n'", "$Camera = AskYesNo 'y'"):
        assert line in ps, line
