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
             "FREE_KB": "90000000", "MEM_KB": "8000000", "FFMPEG_TXT": "",
             "ORCA_ROOM_KB": re.search(r"^ORCA_ROOM_KB=(\d+)$", LINUX, re.M).group(1), **v}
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
    assert out.count("Type a number and press Enter") == 1 and "Type y or n" not in out and "Add-on 1 of 3" not in out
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
    end = LINUX[LINUX.rindex('  echo "    printfarm $TAG is running in Docker."'):LINUX.index("# The stick maker (packaging/usb/printfarm-stick.sh) follows")]
    script = (f"set -u\nON_STICK={on_stick} TAG=1.0.21 HOST_PORT=8001 LOGIN=off ADMIN= ADMIN_OK=no RESTORED= SLICER=no CAMERA=no ORCA=no DDIR=/opt/x NO_NET=no "
              "ENVFILE=/opt/x/e ADMIN_CMD='x create-admin'\nshow_addresses() { echo \"ADDRESS $1\"; }\n"
              + _function("login_result") + _function("camera_result") + "if :; then\n" + end)
    r = subprocess.run(["sh", "-c", script], capture_output=True, text=True)
    out = r.stdout
    assert r.returncode == 0 and not r.stderr, r.stderr
    assert out.index("ADDRESS 8001") < out.index("Open the address above in a browser and create the first administrator now.") < out.index("On the local network: No login, full access. Outside: Blocked.") \
        < out.index("printfarm is in /opt/x")
    assert ("You can remove the USB stick now." in out) is (on_stick == "yes") and "Write down the address." in out


@pytest.mark.parametrize("name", ["install-linux.sh", "installer.sh"])
def test_a_machine_without_a_network_gets_no_docker_address(tmp_path, name):
    """The Pi pack's rehearsal 2026-12-16: the last screen gave http://172.17.0.1:8000, Docker's own address."""
    s = (USB / name).read_text(encoding="utf-8")
    ip = "echo '3: docker0    inet 172.17.0.1/16 scope global docker0'; echo '4: br-f6976a9bc578    inet 172.18.0.1/16 scope global br-f6976a9bc578'; echo '5: podman0    inet 10.88.0.1/16 scope global podman0'"
    fakes = {"hostname": '[ "$1" = -I ] && echo "172.17.0.1 172.18.0.1" || echo printfarm', "systemctl": "exit 0",
             "getent": "exit 2", "avahi-resolve": "exit 1"}  # never the real network's names
    for k, v in fakes.items():
        (tmp_path / k).write_text(f"#!/bin/sh\n{v}\n")
        (tmp_path / k).chmod(0o755)

    def screen(extra="", port=8000):
        (tmp_path / "ip").write_text(f"#!/bin/sh\n{ip}\n{extra}\n")
        (tmp_path / "ip").chmod(0o755)
        script = f"set -u\nSYSTEMD=yes\nanswers() {{ return 0; }}\n{_function('mdns_lookup', s)}{_function('mdns_name', s)}{_function('show_addresses', s)}show_addresses {port}\necho \"NO_NET $NO_NET\"\n"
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
    out = subprocess.run(["sh", "-c", "set -u\nNO_NET=yes LOGIN=off ADMIN= ADMIN_OK=no RESTORED= ENVFILE=/e ADMIN_CMD='x create-admin'\n"
                          + _function("login_result") + "login_result"], capture_output=True, text=True).stdout
    assert "as soon as the address opens" in out and "address above" not in out


STICK = (USB / "printfarm-stick.sh").read_text(encoding="utf-8")
# The stick maker's own words go to the screen with say, the details to the log (operator 2026-12-18).
STICK_SAY = ("say() { printf '%s\\n' \"$*\"; }\nnote() { :; }\nlog() { :; }\nstep() { :; }\nprogress_end() { :; }\n"
             "fail() { printf 'Stopped: %s\\n' \"$@\"; exit 1; }\nexec 3<&0\n")


def stick_maker(tmp: Path, answers: list[str], **v) -> str:
    """The stick maker's questions, from the first to the choice of stick."""
    part = STICK[STICK.index("# --- which computer, and the add-ons"):STICK.index("# --- where to write")]
    script = ("set -eu\n" + STICK_SAY + _function("ask", STICK) + _function("yesno", STICK) + "TTY=yes\nDOCKER_GUIDE=x\n"
              + "".join(f"{k}={x}\n" for k, x in v.items()) + part
              + 'echo "GOT ${PRINTFARM_STICK_SYSTEM:-all} ${PRINTFARM_STICK_ARCH:-both} $PRINTFARM_STICK_SLICER '
                '$PRINTFARM_STICK_ORCA $PRINTFARM_STICK_CAMERA DD=${PRINTFARM_STICK_DOCKER_DESKTOP:-} DESK=${PRINTFARM_STICK_DESKTOP:-}"\n')
    return at_keyboard(script, answers)


def test_the_stick_maker_asks_two_questions_with_clear_defaults(tmp_path):
    """Operator 2026-12-18: Enter twice gives any Linux computer and the add-ons as listed (slicing and camera yes,
    OrcaSlicer no). A Mac or a Windows PC with Docker Desktop is the third choice."""
    out = stick_maker(tmp_path, ["", ""])
    assert "GOT all both yes no yes" in out and out.count("Type a number and press Enter, or press Enter for 1.") == 2, out
    assert "Which computer will run printfarm?" in out
    assert "1) Any computer: Linux, a Mac or a Windows PC (recommended)" in out
    assert "3) A Mac or a Windows PC with Docker Desktop" in out and "Docker Desktop must be installed there first." in out
    assert "  yes  Automatic slicing" in out and "  yes  Camera add-on" in out and "  no   OrcaSlicer in the browser" in out
    assert "1) Yes, as listed (recommended)" in out and "Type y or n" not in out
    for word in ("amd64", "arm64", "24.04", "Debian 12", "SHA256", "ghcr"):
        assert word not in out, word


@pytest.mark.parametrize("kind,want", [("1", "ubuntu amd64"), ("2", "debian amd64"), ("3", "pios both"),
                                       ("4", "all arm64")])
def test_linux_one_kind_has_four_plain_choices(tmp_path, kind, want):
    out = stick_maker(tmp_path, ["2", kind, ""])
    assert f"GOT {want} yes no yes" in out, out
    assert "3) A Raspberry Pi 4 or 5 with Raspberry Pi OS" in out and "Press Enter to go back." in out


def test_enter_at_one_kind_goes_back_to_the_first_question(tmp_path):
    out = stick_maker(tmp_path, ["2", "", "", ""])
    assert "GOT all both yes no yes" in out and out.count("Which computer will run printfarm?") == 2, out


def test_change_the_list_asks_each_add_on_with_y_and_n(tmp_path):
    out = stick_maker(tmp_path, ["", "2", "n", "", "y"])
    assert "GOT all both no yes yes" in out, out
    assert out.count("Type y or n and press Enter, or press Enter for yes.") == 2
    assert out.count("Type y or n and press Enter, or press Enter for no.") == 1
    out = stick_maker(tmp_path / "b", ["", "", ""], PRINTFARM_STICK_ORCA="yes")  # one answered: the other two asked
    assert "GOT all both yes yes yes" in out and "Yes, as listed" not in out, out


def test_a_mac_or_a_windows_pc_is_the_third_choice(tmp_path):
    """Operator 2026-12-18: choice 3 gives a stick for Docker Desktop, with the same add-ons and defaults as Linux
    (slicing and camera yes, OrcaSlicer in the browser no), then asks whether to bring Docker Desktop's installer
    (default no, with Docker's licence terms). Operator 2026-12-20: it first asks which Mac or Windows PC, and Docker
    Desktop's installer is then for that one; only "not sure" asks again."""
    out = stick_maker(tmp_path, ["3", "4", "", ""])
    assert "GOT desktop both yes no yes" in out and "DD=no DESK=any" in out, out
    assert "1) A Mac with an Apple chip (M1 or newer)" in out and "4) Not sure, or more than one" in out
    assert "  yes  Camera add-on" in out and "  no   OrcaSlicer in the browser" in out
    assert out.index("Add-ons. The stick will bring:") < out.index("Put the Docker Desktop installer on the stick?")
    assert "Docker's own terms say who may use it for free and who needs a" in out and "https://www.docker.com/legal/docker-subscription-service-agreement/" in out
    assert "250" not in out  # no summary of Docker's terms that sounds complete
    assert "Type y or n and press Enter, or press Enter for no." in out and "Which kind?" not in out
    out = stick_maker(tmp_path / "b", ["3", "3", "", "y"])
    assert "DD=windows DESK=windows" in out and "Which computer will run Docker Desktop?" not in out, out
    out = stick_maker(tmp_path / "c", ["3", "1", "", "y"])
    assert "DD=mac-arm64 DESK=mac-arm64" in out, out
    out = stick_maker(tmp_path / "e", ["3", "4", "", "y", "3"])
    assert "DD=windows DESK=any" in out and "Which computer will run Docker Desktop?" in out, out
    out = stick_maker(tmp_path / "f", ["3", "", "", ""])  # Enter goes back to the first question
    assert out.count("Which computer will run printfarm?") == 2 and "GOT all both" in out, out
    # change the list: each asked as on Linux, and OrcaSlicer's memory need under Docker Desktop said
    out = stick_maker(tmp_path / "d", ["3", "2", "2", "n", "", "y", ""])
    assert "GOT desktop both no yes yes" in out, out
    assert "On a Mac or a Windows PC it needs about 4 GB of memory for Docker Desktop." in out


def _stick_fn(names: tuple) -> str:
    return "".join(_function(n, STICK) for n in names)


PICK = ("removable", "gb_of", "vol_line", "mac_volume", "mac_fs", "mac_whole_of", "mac_disk_volumes", "mac_safe_disk", "pick_stick",
        "stick_readable")
# A Mac with stand-ins for diskutil, df, sleep and uname. $STORE is the physical store of the stick's volume: disk4s2
# is on the USB stick (disk4), disk0s2 on the Mac's own disk (which holds /), disk5s2 on a built-in card reader.
# diskutil info <id> and diskutil list <disk> answer from files in $DISKS (pick() writes them; a test may change them).
# The stick's Volume UUID comes from $UUID; with $NEWUUID set it changes at each look, as if the stick were swapped.
FAKE_DISKUTIL = r'''case "$1" in
  eraseDisk) echo "$*" >> "$CALLS"; mv "$VOLROOT/MY STICK" "$VOLROOT/PRINTFARM"; echo ExFAT > "$FS"; exit 0 ;;
  list) cat "$DISKS/$2.list" 2>/dev/null; exit 0 ;;
esac
case "$2" in
  /) printf "APFS Physical Store:  disk0s2\n" ;;
  "$VOLROOT"/*) u=$(cat "$UUID"); [ -z "${NEWUUID:-}" ] || echo "$u-x" > "$UUID"
    printf "Removable Media:  Removable\nProtocol:  USB\nFile System Personality:  %s\nAPFS Physical Store:  %s\nVolume UUID:  %s\n" "$(cat "$FS")" "$STORE" "$u" ;;
  *) cat "$DISKS/$2" 2>/dev/null || exit 1 ;;
esac
'''
DISKS = {
    "disk0s2": "Part of Whole:  disk0\n",
    # The APFS container's store, as the real diskutil gives it: no file system, and the container it holds
    "disk4s2": "Part of Whole:  disk4\nVolume Name:  Not applicable (no file system)\nPartition Type:  Apple_APFS\n"
               "APFS Container:  disk6\n",
    "disk5s2": "Part of Whole:  disk5\n",
    "disk0": "Removable Media:  Fixed\nInternal:  Yes\nDisk Size:  500.0 GB (500000000000 Bytes)\n",
    "disk4": "Device / Media Name:  SanDisk Ultra\nRemovable Media:  Removable\nProtocol:  USB\nInternal:  No\n"
             "Disk Size:  31.0 GB (31004295168 Bytes)\n",
    "disk5": "Removable Media:  Removable\nProtocol:  Secure Digital\nInternal:  Yes\nDisk Size:  64.0 GB (64000000000 Bytes)\n",
    # The stick as the real diskutil lists it (Kvalitet 2026-12-18): the physical disk with EFI and the APFS
    # container's store only; the container's volumes only under its own, synthesized disk
    "disk4.list": ("/dev/disk4 (external, physical):\n   #:   TYPE NAME   SIZE   IDENTIFIER\n"
                   "   0:   GUID_partition_scheme   *31.0 GB   disk4\n   1:   EFI EFI   209.7 MB   disk4s1\n"
                   "   2:   Apple_APFS Container disk6   30.8 GB   disk4s2\n"),
    "disk6.list": ("/dev/disk6 (synthesized):\n   #:   TYPE NAME   SIZE   IDENTIFIER\n"
                   "   0:   APFS Container Scheme -   +30.8 GB   disk6\n   Physical Store disk4s2\n"
                   "   1:   APFS Volume MY STICK   1.0 MB   disk6s1\n"),
    "disk4s1": "Volume Name:  EFI\nPartition Type:  EFI\nFile System Personality:  MS-DOS FAT32\n",
    "disk6s1": "Volume Name:  MY STICK\nFile System Personality:  APFS\nMount Point:  @VOLROOT@/MY STICK\n",
}
FAKE_MAC = {
    "uname": "echo Darwin\n",
    "df": 'printf "Filesystem 1024-blocks Used Available Capacity Mounted on\\n/dev/disk4s1 31000000 1 30000000 1%% %s\\n" "$2"\n',
    "sleep": '[ -n "${APPEAR:-}" ] && mkdir -p "$VOLROOT/$APPEAR" && echo ExFAT > "$FS"\nexit 0\n',
    "diskutil": FAKE_DISKUTIL,
}


def pick(tmp: Path, answers: list[str], *, fs="APFS", store="disk4s2", sticks=("MY STICK",), appear="", disks=None,
         newuuid="") -> tuple:
    """pick_stick at a keyboard, on a Mac with stand-ins: what the person sees (ending with the folder chosen), and
    diskutil's eraseDisk calls."""
    vols, tool, bins = tmp / "Volumes", tmp / "Downloads", tmp / "bin"
    for d in (vols, tool, bins):
        d.mkdir(parents=True, exist_ok=True)
    for name in sticks:
        (vols / name).mkdir(exist_ok=True)
    for name, body in FAKE_MAC.items():
        (bins / name).write_text("#!/bin/sh\n" + body)
        (bins / name).chmod(0o755)
    (tmp / "fs").write_text(fs + "\n")
    (tmp / "uuid").write_text("1111-2222\n")
    (tmp / "disks").mkdir()
    for name, text in {**DISKS, **(disks or {})}.items():
        (tmp / "disks" / name).write_text(text.replace("@VOLROOT@", str(vols)))
    script = ("set -eu\n" + STICK_SAY + _function("ask", STICK) + _function("yesno", STICK) + _stick_fn(PICK)
              + f"TTY=yes\nWORK0='{tmp}'\nTOOLDIR='{tool}'\nLOG=/dev/null\nexport VOLROOT='{vols}' FS='{tmp / 'fs'}' "
              f"CALLS='{tmp / 'calls'}' STORE={store} APPEAR='{appear}' DISKS='{tmp / 'disks'}' UUID='{tmp / 'uuid'}' "
              f"NEWUUID='{newuuid}'\npick_stick\necho \"DEST=$DEST\"\n")
    out = at_keyboard(script, answers, path=f"{bins}:/usr/bin:/bin")
    calls = (tmp / "calls").read_text() if (tmp / "calls").exists() else ""
    return out, calls


def test_a_stick_formatted_for_macs_only_is_formatted_only_when_asked(tmp_path):
    """Operator 2026-12-18: the stick maker offers to format a stick the Linux computer cannot read, with its name
    and size, default no; y formats the whole USB disk as exFAT named PRINTFARM, and the stick is used."""
    out, calls = pick(tmp_path / "y", ["", "y"])
    assert "The Linux computer cannot read MY STICK: it is formatted for Macs only." in out, out
    assert ("Erase the whole stick containing MY STICK (31.0 GB) and format it as exFAT named PRINTFARM? Type y or n and press Enter, "
            "or press Enter for no.") in out
    assert calls == "eraseDisk ExFAT PRINTFARM MBR disk4\n" and "Using PRINTFARM." in out
    assert "Formatting erases all data on disk4 (SanDisk Ultra, 31.0 GB), including MY STICK." in out
    assert out.rstrip().endswith(f"DEST={tmp_path / 'y' / 'Volumes' / 'PRINTFARM'}"), out
    # Enter alone is no: nothing is formatted, it says how, and waits; 0 writes to the folder instead
    out, calls = pick(tmp_path / "n", ["", "", "0"])
    assert calls == "" and "Open Disk Utility" in out and "Then press Enter here to look again." in out
    assert out.rstrip().endswith(f"DEST={tmp_path / 'n' / 'Downloads'}"), out


@pytest.mark.parametrize("store", ["disk0s2", "disk5s2"])
def test_the_computers_own_disk_is_never_offered_for_formatting(tmp_path, store):
    """The disk the Mac runs from (disk0, which holds /), and a disk that says it is internal (a built-in card
    reader), are never offered: only how to do it in Disk Utility."""
    out, calls = pick(tmp_path, ["", "0"], store=store)
    assert calls == "" and "Format MY STICK" not in out and "Open Disk Utility" in out, out


USB_SSD = ("Device / Media Name:  Samsung T7\nRemovable Media:  Fixed\nProtocol:  USB\nInternal:  No\n"
           "Disk Size:  2.0 TB (2000398934016 Bytes)\n")
TWO_VOLUMES = DISKS["disk6.list"] + "   2:   APFS Volume Photos   900.0 GB   disk6s2\n"


@pytest.mark.parametrize("case", ["ssd", "two", "small-two", "timemachine", "timemachine-role", "big-unknown", "none",
                                  "system"])
def test_a_usb_disk_that_is_not_a_plain_stick_is_never_offered_for_formatting(tmp_path, case):
    """Kvalitet 2026-12-18: eraseDisk erases the whole disk, so a USB SSD (over 256 GB and not removable), a disk with
    more than one volume, and a Time Machine disk are never offered: only how to do it in Disk Utility."""
    disks = {
        "ssd": {"disk4": USB_SSD, "disk6.list": TWO_VOLUMES,
                "disk6s2": "Volume Name:  Photos\nFile System Personality:  APFS\n"},
        "two": {"disk6.list": TWO_VOLUMES, "disk6s2": "Volume Name:  Photos\nFile System Personality:  APFS\n"},
        "small-two": {"disk4": DISKS["disk4"].replace("Removable Media:  Removable", "Removable Media:  Fixed"),
                      "disk6.list": TWO_VOLUMES, "disk6s2": "Volume Name:  Photos\nFile System Personality:  APFS\n"},
        "timemachine": {},
        "timemachine-role": {"disk6s1": DISKS["disk6s1"] + "APFS Volume Role:  Backup\n"},
        "big-unknown": {"disk4": USB_SSD.replace(" (2000398934016 Bytes)", "")},
        "none": {"disk6.list": DISKS["disk6.list"].replace("   1:   APFS Volume MY STICK   1.0 MB   disk6s1\n", "")},
        # an APFS container with a system volume and its Data volume: more than one
        "system": {"disk6.list": DISKS["disk6.list"] + "   2:   APFS Volume Data   20.0 GB   disk6s5\n",
                   "disk6s5": "Volume Name:  Data\nFile System Personality:  APFS\n"},
    }[case]
    if case == "timemachine":
        (tmp_path / "Volumes" / "MY STICK" / "Backups.backupdb").mkdir(parents=True)
    out, calls = pick(tmp_path, ["", "0"], disks=disks)
    assert calls == "" and "Format MY STICK" not in out and "Open Disk Utility" in out, out


def test_the_reason_a_disk_is_not_offered_is_logged():
    """The reasons, by mac_safe_disk alone: no volume, and more than one, named."""
    sh = STICK
    safe = _function("mac_safe_disk", sh)
    assert 'MS_WHY="no volume found on the disk"' in safe and 'MS_WHY="the disk holds more than one volume: ' in safe
    vols = _function("mac_disk_volumes", sh)
    assert "APFS Container:" in vols and 'diskutil list "$MV_C"' in vols
    # The names, with no comma at the end (Kvalitet nit): WHOLE_VOLS ends with a line break
    import re
    import subprocess
    expr = re.search(r'MS_WHY="the disk holds more than one volume: (\$\(.*\))"; return 1', safe).group(1)
    out = subprocess.run(["sh", "-c", "WHOLE_VOLS='disk6s1 MY STICK\ndisk6s2 Photos\n'\nprintf '%s' \"" + expr + "\""],
                         capture_output=True, text=True).stdout
    assert out == "MY STICK, Photos", out


def test_a_230_gb_usb_stick_with_one_volume_is_still_offered(tmp_path):
    """The operator's own stick: a 230.9 GB Kingston that says Fixed, on USB, with one volume."""
    kingston = ("Device / Media Name:  Kingston DataTraveler Max\nRemovable Media:  Fixed\nProtocol:  USB\n"
                "Internal:  No\nDisk Size:  230.9 GB (230897418240 Bytes)\n")
    out, calls = pick(tmp_path, ["", "y"], disks={"disk4": kingston})
    assert "Formatting erases all data on disk4 (Kingston DataTraveler Max, 230.9 GB)" in out, out
    assert calls == "eraseDisk ExFAT PRINTFARM MBR disk4\n"


def test_a_stick_swapped_while_the_question_waits_is_not_formatted(tmp_path):
    """Kvalitet 2026-12-18: right after yes it looks again, and formats only the same disk with the same volume."""
    out, calls = pick(tmp_path, ["", "y", "", "", "0"], newuuid="1")
    assert calls == "" and "The selected stick changed. Nothing was formatted." in out, out


def test_a_stick_that_linux_reads_is_used_as_it_is(tmp_path):
    out, calls = pick(tmp_path, [""], fs="ExFAT")
    assert calls == "" and "cannot read" not in out and out.rstrip().endswith("Volumes/MY STICK"), out


def test_without_a_stick_it_waits_for_one(tmp_path):
    """Operator 2026-12-18: no stick in: it waits, looks again on Enter, or writes to its folder on 0."""
    out, _ = pick(tmp_path / "wait", ["", ""], sticks=(), appear="NEW STICK", fs="ExFAT")
    assert "No USB stick found." in out and "Put a USB stick in now (at least 4 GB), and press Enter." in out, out
    assert "Looking again" in out and "1) NEW STICK" in out and out.rstrip().endswith("Volumes/NEW STICK")
    out, _ = pick(tmp_path / "folder", ["0"], sticks=())
    assert out.rstrip().endswith(f"DEST={tmp_path / 'folder' / 'Downloads'}"), out


def _getsum(tmp: Path, answers: list[str], bad: int, mode: str, tty="yes") -> str:
    """getsum with a curl stand-in whose first <bad> answers fail (mode "fail") or bring a damaged file ("damaged")."""
    bins = tmp / "bin"
    bins.mkdir(parents=True)
    (bins / "curl").write_text(
        '#!/bin/sh\nn=$(cat "$COUNT" 2>/dev/null || echo 0); n=$((n + 1)); echo $n > "$COUNT"\n'
        'while [ $# -gt 0 ]; do [ "$1" = -o ] && out=$2; shift; done\n'
        f'if [ "$n" -le {bad} ]; then [ {mode} = damaged ] && echo wrong > "$out" && exit 0; exit 7; fi\n'
        'printf right > "$out"\n')
    (bins / "sleep").write_text("#!/bin/sh\nexit 0\n")
    for f in bins.iterdir():
        f.chmod(0o755)
    want = hashlib.sha256(b"right").hexdigest()
    sha = 'sha() { shasum -a 256 "$1" | cut -d" " -f1; }\n'
    script = ("set -eu\n" + STICK_SAY + sha + _stick_fn(("tries", "dl", "site", "get", "getsum"))
              + f"TTY={tty}\nSHOW=no\nLOG=/dev/null\nexport COUNT='{tmp / 'count'}'\n"
              + f"getsum https://download.docker.com/x '{tmp / 'f'}' {want} && echo RC=0 || echo RC=$?\n")
    return at_keyboard(script, answers, path=f"{bins}:/usr/bin:/bin")


def test_a_download_that_stops_goes_on_after_enter(tmp_path):
    """Operator 2026-12-18: at the keyboard a download that stops (after three tries) waits for Enter and goes on."""
    out = _getsum(tmp_path / "a", [""], 3, "fail")
    assert "The download stopped: this computer lost the internet, or Docker's website did not answer." in out, out
    assert "Files already fetched are kept. Check the connection, and press Enter to go on." in out and "RC=0" in out
    out = _getsum(tmp_path / "b", [], 3, "fail", tty="no")  # nobody at the keyboard: it stops
    assert "RC=1" in out and "The download stopped" not in out, out


def test_a_damaged_file_is_fetched_again_after_enter(tmp_path):
    out = _getsum(tmp_path / "a", [""], 1, "damaged")
    assert "A downloaded file failed its check and was discarded." in out and "RC=0" in out, out
    assert (tmp_path / "a" / "f").read_text() == "right" and not (tmp_path / "a" / "f.part").exists()
    out = _getsum(tmp_path / "b", [], 1, "damaged", tty="no")
    assert "RC=2" in out and not (tmp_path / "b" / "f").exists(), out


def test_the_progress_line():
    """One line with the share, the amount and the time left, and what is fetched now; every 10 % in a log."""
    fn = _stick_fn(("progress_start", "progress_end", "progress"))
    at = "SHOW=yes\nP_TOTAL=0 P_DONE=0 P_T0=0 P_LABEL= P_DRAWN=no P_STEP=-1 P_LAST=0\n"
    script = (fn + at + "progress_start 2254857830 Docker\nP_T0=$(( $(date +%s) - 120 ))\nprogress 1181116006 force\n"
              "progress_end\n")
    out = subprocess.run(["sh", "-c", script], capture_output=True, text=True).stdout
    assert "52 %   1.1 of 2.1 GB   about 2 min left" in out and "Now: Docker" in out, out
    assert "█" * 10 + "░" in out
    script = (fn + at.replace("SHOW=yes", "SHOW=no") + "progress_start 1000 Docker\n"
              "for d in 50 120 250 260 999 1000; do progress $d; done\n")
    out = subprocess.run(["sh", "-c", script], capture_output=True, text=True).stdout
    assert [line.split("%")[0].strip() for line in out.splitlines()] == ["0", "10", "20", "90", "100"], out


def test_the_windows_stick_maker_has_the_same_questions():
    """Read, not run: there is no PowerShell where the tests run."""
    ps = (USB / "printfarm-stick.ps1").read_text(encoding="utf-8")
    part = STICK[STICK.index("# --- which computer, and the add-ons"):STICK.index("# --- where to write")]
    texts = re.findall(r'^ *say "(.*)"$', part, re.M)
    assert len(texts) > 20
    for t in texts:
        assert "Say '" + t.replace("'", "''") + "'" in ps, t
    for line in ("if ((Ask 2 1) -eq 1) { $Slicer = 'yes'; $Orca = 'no'; $Camera = 'yes' }",
                 "$Slicer = AskYesNo 'y' 'Include automatic slicing on the stick?'", "$Orca = AskYesNo 'n' 'Include OrcaSlicer in the browser on the stick?'",
                 "$Camera = AskYesNo 'y' 'Include the camera add-on?'",
                 "$Desktop = @('', 'mac-arm64', 'mac-amd64', 'windows', 'any')[[int]$w]",
                 "$ddYes = (AskYesNo 'n' 'Put the Docker Desktop installer on the stick?') -eq 'yes'",
                 "if ($ddYes -and $Desktop -and $Desktop -ne 'any') { $DockerDesktop = $Desktop; $ddYes = $false }"):
        assert line in ps, line


# --- formatting on Linux (operator 2026-12-18): stand-ins for lsblk, udevadm, findmnt, sudo and udisksctl ------------
LPICK = PICK + ("unx", "linux_disk_of", "lsb", "linux_safe_disk", "linux_unusable", "linux_tool", "linux_offer", "linux_by_hand")
# lsblk answers from files in $BLK: disks (every disk), removable (RM TYPE MOUNTPOINT of mounted volumes), tree.<dev>
# (a disk and its partitions) and <dev>.<COLUMN>, one value, escaped as lsblk -r does.
FAKE_LINUX = {
    "uname": "echo Linux\n",
    "lsblk": r'''cols= dev= tree=yes prev=
for a; do case "$a" in /dev/*) dev=$a ;; -*d*) tree=no ;; esac; case "$prev" in -*o) cols=$a ;; esac; prev=$a; done
if [ -z "$dev" ]; then case "$cols" in NAME) cat "$BLK/disks" ;; *) cat "$BLK/removable" ;; esac; exit 0; fi
b=${dev##*/}
if [ "$tree" = yes ]; then cat "$BLK/tree.$b" 2>/dev/null; exit 0; fi
[ -f "$BLK/$b.$cols" ] && cat "$BLK/$b.$cols"; echo
''',
    "udevadm": r'''case "$*" in *--name=*) d=${*##*--name=}; f="$BLK/${d##*/}.udev"; cat "$f" 2>/dev/null
  [ -z "${NEWID:-}" ] || sed -i.bak 's/^ID_SERIAL=\(.*\)$/ID_SERIAL=\1x/' "$f" ;; esac
exit 0
''',
    "findmnt": r'''t=; c=; prev=; for a; do case "$prev" in --target) t=$a ;; -nro) c=$a ;; esac; prev=$a; done
awk -v t="$t" -v c="$c" -F '|' '$1 == t { print (c == "TARGET" ? $1 : $2) }' "$BLK/mounts"
''',
    # sudo only notes what it would run, and the stick then holds one exFAT partition
    "sudo": r'''{ printf 'sudo'; printf ' %s' "$@"; echo; } | tr '\n' ' ' >> "$CALLS"; echo >> "$CALLS"
printf '/dev/sdb\n/dev/sdb1\n' > "$BLK/tree.sdb"; echo part > "$BLK/sdb1.TYPE"; echo exfat > "$BLK/sdb1.FSTYPE"
rm -f "$BLK/sdb2.TYPE"; exit 0
''',
    "udisksctl": r'''echo "udisksctl $*" >> "$CALLS"; mkdir -p "$MEDIA/PRINTFARM"; echo "1 part $MEDIA/PRINTFARM" >> "$BLK/removable"
''',
    "mkfs.exfat": "exit 0\n",
    "sfdisk": "exit 0\n",
    "sleep": "exit 0\n",
    "df": 'printf "Filesystem 1024-blocks Used Available Capacity Mounted on\\n/dev/sdb1 31000000 1 30000000 1%% %s\\n" "$2"\n',
}
# A Mac-formatted stick as Linux sees it: EFI, and an APFS partition Linux does not mount
LDEV = {
    "sdb": {"TYPE": "disk", "RM": "1", "SIZE": "31004295168", "TRAN": "usb", "MODEL": r"SanDisk\x20Ultra"},
    "sdb1": {"TYPE": "part", "PKNAME": "/dev/sdb", "FSTYPE": "vfat", "LABEL": "EFI", "PARTTYPE": "c12a7328-f81f-11d2-ba4b-00a0c93ec93b"},
    "sdb2": {"TYPE": "part", "PKNAME": "/dev/sdb", "FSTYPE": "apfs", "LABEL": r"MY\x20STICK"},
    "sda": {"TYPE": "disk", "RM": "0", "SIZE": "500000000000", "TRAN": "nvme"},
    "sda1": {"TYPE": "part", "FSTYPE": "ext4", "MOUNTPOINT": "/"},
}
LTREE = {"sdb": ["/dev/sdb", "/dev/sdb1", "/dev/sdb2"], "sda": ["/dev/sda", "/dev/sda1"]}


def test_unx_decodes_what_lsblk_escapes_on_every_sh():
    """lsblk -r writes a space as \\x20. printf '%b' decodes that in bash and on macOS, but not in dash, the sh of
    Debian and Ubuntu (the public CI found it: a stick named "MY STICK" was taken as read-only there). unx is awk."""
    fn = _stick_fn(("unx",))
    for sh in [s for s in ("/bin/sh", "/bin/dash", "/bin/bash") if Path(s).exists()]:
        script = fn + r"""unx 'MY\x20STICK'; unx 'a\x5cb'; unx 'no\xzz'; unx '\xc3\xa6rlig'; unx '/media/u/MY\x20STICK'"""
        out = subprocess.run([sh, "-c", script], capture_output=True).stdout.decode()
        assert out.splitlines() == ["MY STICK", "a\\b", "no\\xzz", "\u00e6rlig", "/media/u/MY STICK"], (sh, out)
        # a control character stays escaped, so one value is one line (Kvalitet N)
        out = subprocess.run([sh, "-c", fn + r"unx 'x\x0a/'; unx 'a\x09b\x7fc\x1F'"], capture_output=True).stdout.decode()
        assert out.splitlines() == ["x\\x0a/", "a\\x09b\\x7fc\\x1F"], (sh, out)


def test_unx_writes_one_byte_for_each_escape_under_gawk_in_a_utf8_locale(tmp_path):
    """gawk in a UTF-8 locale writes %c of 195 as two bytes (Kvalitet L): unx runs awk with LC_ALL=C."""
    import shutil
    gawk = shutil.which("gawk")
    if not gawk:
        pytest.skip("gawk is not installed here")
    bins = tmp_path / "bin"
    bins.mkdir()
    (bins / "awk").symlink_to(gawk)
    out = subprocess.run(["sh", "-c", _stick_fn(("unx",)) + r"unx '\xc3\xa6rlig'"], capture_output=True,
                         env={"PATH": f"{bins}:/usr/bin:/bin", "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"}).stdout
    assert out == "ærlig\n".encode(), out


def lpick(tmp: Path, answers: list[str], *, dev=None, tree=None, mounted="", newid="", no_mkfs=False,
          udev="DEVNAME=/dev/sdb\nID_SERIAL=SanDisk_Ultra_4C530001\n", tail='pick_stick\necho "DEST=$DEST"\n') -> tuple:
    """pick_stick at a keyboard on Linux with stand-ins: the screen, and what sudo and udisksctl were asked to do."""
    blk, tool, bins, media = tmp / "blk", tmp / "Downloads", tmp / "bin", tmp / "media"
    for d in (blk, tool, bins, media):
        d.mkdir(parents=True, exist_ok=True)
    for name, body in FAKE_LINUX.items():
        if no_mkfs and name == "mkfs.exfat":
            continue
        (bins / name).write_text("#!/bin/sh\n" + body)
        (bins / name).chmod(0o755)
    devs = {k: dict(v) for k, v in LDEV.items()}
    for k, v in (dev or {}).items():
        devs.setdefault(k, {}).update(v)
    for name, cols in devs.items():
        for col, value in cols.items():
            if value is not None:
                (blk / f"{name}.{col}").write_text(value + "\n")
    for name, parts in {**LTREE, **(tree or {})}.items():
        (blk / f"tree.{name}").write_text("".join(p + "\n" for p in parts))
    (blk / "disks").write_text("/dev/sda\n/dev/sdb\n")
    (blk / "sdb.udev").write_text(udev)
    removable, mounts = "", ""
    if mounted:  # the stick's volume mounted read-write, as the desktop does it with hfsplus
        (media / mounted).mkdir()
        removable = "1 part " + str(media / mounted).replace(" ", r"\x20") + "\n"
        mounts = f"{media / mounted}|/dev/sdb2\n"
    (blk / "removable").write_text(removable)
    (blk / "mounts").write_text(mounts)
    script = ("set -eu\n" + STICK_SAY + _function("ask", STICK) + _function("yesno", STICK) + _stick_fn(LPICK)
              + f"TTY=yes\nWORK0='{tmp}'\nTOOLDIR='{tool}'\nLOG=/dev/null\nLINUX_MAX=256000000000\n"
              f"export BLK='{blk}' CALLS='{tmp / 'calls'}' MEDIA='{media}' NEWID='{newid}'\n" + tail)
    out = at_keyboard(script, answers, path=f"{bins}:/usr/bin:/bin")
    calls = (tmp / "calls").read_text() if (tmp / "calls").exists() else ""
    return out, calls


def test_on_linux_a_stick_formatted_for_macs_is_formatted_only_when_asked(tmp_path):
    """Operator 2026-12-18: on Linux, the stick Linux cannot read is offered for formatting, with every partition
    named, default no. y unmounts nothing (nothing is mounted), makes one exFAT partition named PRINTFARM through
    sudo, and the stick is used."""
    out, calls = lpick(tmp_path / "y", ["y"])
    assert "The Linux printfarm machine cannot read this stick in its current format: /dev/sdb." in out, out
    assert "Formatting erases everything on this USB stick: /dev/sdb (SanDisk Ultra, 31.0 GB). Contents:" in out
    assert "  /dev/sdb1   vfat   EFI" in out and "  /dev/sdb2   apfs   MY STICK" in out
    assert "Erase the whole stick and format it as exFAT named PRINTFARM? Type y or n and press Enter, or press Enter for no." in out
    sudo = calls.splitlines()[0]
    assert sudo.startswith("sudo sh -c ") and sudo.rstrip().endswith(
        f"printfarm-format /dev/sdb /dev/sdb1 {tmp_path / 'y' / 'bin' / 'mkfs.exfat'} {tmp_path / 'y' / 'bin' / 'sfdisk'}")
    assert "label: dos" in sudo and "-n PRINTFARM" in sudo and "--wipe always" in sudo
    assert "udisksctl mount --no-user-interaction -b /dev/sdb1" in calls and "Using PRINTFARM." in out
    assert out.rstrip().endswith(f"DEST={tmp_path / 'y' / 'media' / 'PRINTFARM'}"), out
    # Enter alone is no: nothing is run, it says how to do it by hand, and 0 writes to the folder instead
    out, calls = lpick(tmp_path / "n", ["", "0"])
    assert calls == "" and "In Disks, check the stick's name and size, then choose Format Disk." in out and out.count("Then press Enter here to look again.") == 1
    assert out.rstrip().endswith(f"DEST={tmp_path / 'n' / 'Downloads'}"), out


def test_on_linux_a_mounted_mac_stick_is_unmounted_before_it_is_formatted(tmp_path):
    out, calls = lpick(tmp_path, ["", "y"], mounted="MY STICK",
                       dev={"sdb2": {"FSTYPE": "hfsplus", "MOUNTPOINT": r"/media/u/MY\x20STICK"}})
    assert "The Linux computer cannot read MY STICK: it is formatted for Macs only." in out, out
    assert calls.splitlines()[0].rstrip().endswith("sfdisk /dev/sdb2"), calls
    assert "Using PRINTFARM." in out


@pytest.mark.parametrize("case", ["system", "swap", "two", "big", "sata", "lvm", "noserial", "readable"])
def test_on_linux_only_a_plain_stick_is_offered_for_formatting(tmp_path, case):
    """Never the disk with / or /boot or swap, never more than one volume with data, never a USB disk over 256 GB,
    never a fixed disk, never an encrypted or LVM volume, never one without a serial, never one Linux can read."""
    dev, tree = {
        "system": ({"sdb2": {"MOUNTPOINT": "/boot"}}, None),
        "swap": ({"sdb2": {"MOUNTPOINT": "[SWAP]"}}, None),
        "two": ({"sdb3": {"TYPE": "part", "FSTYPE": "hfsplus", "LABEL": "Photos"}},
                {"sdb": ["/dev/sdb", "/dev/sdb1", "/dev/sdb2", "/dev/sdb3"]}),
        "big": ({"sdb": {"RM": "0", "SIZE": "500107862016"}}, None),
        "sata": ({"sdb": {"RM": "0", "TRAN": "sata"}}, None),
        "lvm": ({"sdb2-crypt": {"TYPE": "crypt"}}, {"sdb": ["/dev/sdb", "/dev/sdb1", "/dev/sdb2", "/dev/sdb2-crypt"]}),
        "noserial": ({}, None),
        "readable": ({"sdb2": {"FSTYPE": "ext4"}}, None),
    }[case]
    out, calls = lpick(tmp_path, ["0"], dev=dev, tree=tree, **({"udev": "DEVNAME=/dev/sdb\n"} if case == "noserial" else {}))
    assert calls == "" and "Format it now" not in out and "No USB stick found." in out, out


def test_on_linux_a_missing_mkfs_exfat_is_said_and_nothing_is_fetched(tmp_path):
    out, calls = lpick(tmp_path, ["0"], no_mkfs=True)
    assert calls == "" and "the program mkfs.exfat is missing. It comes with the package exfatprogs" in out, out
    assert "Nothing was fetched or changed." in out and "Format it now" not in out


def test_on_linux_a_stick_swapped_while_the_question_waits_is_not_formatted(tmp_path):
    out, calls = lpick(tmp_path, ["y", "", "0"], newid="yes")
    assert "The selected stick changed. Nothing was formatted. Check which stick is connected." in out, out
    assert calls == "" and out.rstrip().endswith(f"DEST={tmp_path / 'Downloads'}")


@pytest.mark.parametrize("fs", ["crypto_LUKS", "LVM2_member", "linux_raid_member", "BitLocker", "btrfs", "swap", "xfs",
                                "zfs_member", "vfat", "ext4"])
def test_on_linux_only_a_mac_stick_or_one_with_no_file_system_is_offered(tmp_path, fs):
    """Kvalitet 2026-12-18: an allow-list. A locked encrypted container, LVM, RAID, swap or any file system but a
    Mac's may hold data this tool cannot see: never offered, with its name in the reason."""
    out, calls = lpick(tmp_path, [], dev={"sdb2": {"FSTYPE": fs}},
                       tail='if linux_safe_disk /dev/sdb; then echo "OK $WHOLE_NOFS"; else echo "WHY $MS_WHY"; fi\n')
    assert f"WHY holds {fs}; this tool formats only a stick formatted for Macs, or one with no file system" in out, out


@pytest.mark.parametrize("fs,nofs", [("hfsplus", "no"), ("apfs", "no"), (None, "yes")])
def test_on_linux_a_mac_stick_or_one_with_no_file_system_is_offered(tmp_path, fs, nofs):
    out, _ = lpick(tmp_path, [], dev={"sdb2": {"FSTYPE": fs}},
                   tail='if linux_safe_disk /dev/sdb; then echo "OK $WHOLE_NOFS"; else echo "WHY $MS_WHY"; fi\n')
    assert f"OK {nofs}" in out, out


def test_on_linux_a_stick_with_no_file_system_is_asked_about_encrypted_data(tmp_path):
    (tmp_path / "a").mkdir()
    out, calls = lpick(tmp_path / "a", ["", "0"], dev={"sdb2": {"FSTYPE": None, "LABEL": None}})
    assert "  /dev/sdb2   (no file system)   (no name)" in out and "If this stick holds encrypted data, answer n." in out, out
    assert out.index("If this stick holds encrypted data") < out.index("Erase the whole stick and format it") and calls == ""
    out, _ = lpick(tmp_path / "b", ["", "0"])  # the APFS stick: not said
    assert "If this stick holds encrypted data" not in out and "Erase the whole stick and format it" in out


def test_the_full_orcaslicer_is_left_out_where_it_does_not_fit(tmp_path):
    """Install test 2026-12-20: the installer checked no room for the full OrcaSlicer, about 5 GB in Docker. Where it
    does not fit on top of printfarm and slicing, it is left out, with the reason and how to add it later; the
    installation goes on."""
    # 3 GB free: printfarm (0.5 GB) and slicing (2.5 GB) fit, the full OrcaSlicer (5 GB) does not
    out = addons(tmp_path, ["2", "", "y", ""], stick=ALL, FREE_KB="3200000")
    assert "GOT yes no yes" in out, out
    assert "The full OrcaSlicer is left out: with it, printfarm needs about 7.6 GB free, and this machine has 3.1 GB." in out
    assert "sudo sh printfarm-install-linux.sh --add orca" in out
    # Room enough: added as chosen
    out = addons(tmp_path / "b", ["2", "", "y", ""], stick=ALL, FREE_KB="9000000")
    assert "GOT yes yes yes" in out and "is left out" not in out, out
    # --add orca afterwards: refused before anything is changed
    add = _function("add_orca")
    assert add.index('O_FREE=$(df -Pk /var/lib') < add.index('OTAR="$HERE/third-party/orcaslicer-$ARCH.tar"')
    assert '"$O_FREE" -lt "$ORCA_ROOM_KB"' in add and "Nothing on the machine has been changed." in add
