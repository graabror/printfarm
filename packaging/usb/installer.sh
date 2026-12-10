#!/bin/sh
# printfarm @VERSION@: install and update from a USB stick (packaging/usb, docs/operations/usb.md).
#
#   sudo sh /media/*/*/printfarm-installer.sh          install or update
#   sudo sh printfarm-installer.sh --check             check only, changes nothing
#   sudo sh printfarm-installer.sh --add slicing       add automatic slicing to printfarm in Docker (docs/operations/docker.md)
#   sh printfarm-installer.sh --help
#
# The file carries the .deb packages for amd64 (PC) and arm64 (Raspberry Pi 4 and 5) after the line __PAYLOAD_BELOW__.
# The simple way fetches nothing from the network. The Docker way fetches Docker itself when it is missing, and
# needs the folder printfarm-docker-<version> next to this file. Data in /var/lib/printfarm is never touched: the app takes its own copy before
# it updates the database (docs/operations/update.md). With that folder, a printfarm installed the simple way
# can also be moved to Docker, when that is asked for: the old installation is stopped, never removed.
set -u

VERSION="@VERSION@"
BUILT="@BUILT@"   # when this installer's commit was made (seconds since 1970), filled in by packaging/usb/build.py
DEB_amd64="@DEB_amd64@"
SHA_amd64="@SHA_amd64@"
DEB_arm64="@DEB_arm64@"
SHA_arm64="@SHA_arm64@"
LOG=/var/log/printfarm-install.log
SELF=$0
MODE=install
ADD=
NEXT=
for a in "$@"; do
  if [ "$NEXT" = add ]; then ADD=$a; NEXT=; continue; fi
  case "$a" in
    --check) MODE=check ;;
    --help|-h) MODE=help ;;
    --add) NEXT=add ;;
    --add=*) ADD=${a#--add=} ;;
  esac
done
# The slicer this installer belongs to: its image and pinned image IDs, and the locked OrcaSlicer AppImage
# (slicer.txt of the release's Docker folder, filled in by packaging/usb/build.py).
SLICER_TXT='@SLICER_TXT@'
case "$ADD" in
  ''|slicing) ;;
  *) echo "STOP: --add knows one add-on: slicing (got: $ADD)."; exit 1 ;;
esac

if [ "$MODE" = help ]; then
  cat <<EOF
printfarm $VERSION: install from a USB stick

  sudo sh /media/*/*/printfarm-installer.sh     install or update printfarm
  sudo sh printfarm-installer.sh --check        check the machine only, changes nothing
  sudo sh printfarm-installer.sh --add slicing  add automatic slicing to printfarm in Docker

Works on Raspberry Pi OS (64-bit), Ubuntu and Debian. The simple way fetches nothing from the network.
With the folder printfarm-docker-<version> next to this file, printfarm can be installed with Docker instead,
and a printfarm installed the simple way can be moved to Docker.
Data and settings are kept when updating. Log: $LOG
EOF
  exit 0
fi

# --- root, and log to file and screen --------------------------------------------------------------------
if [ "$(id -u)" != 0 ]; then
  ABS="$(cd "$(dirname "$SELF")" 2>/dev/null && pwd)/$(basename "$SELF")"
  # This user may not use sudo (Debian installed with a root password, for one): say what works instead, with
  # this file's real path, rather than stopping at sudo's own refusal (found on a real machine, 2026-12-09).
  no_rights() {
    echo
    echo "STOP: $1 Nothing on the machine has been changed."
    case "$ABS" in
      *[\'\"\$\\\`]*)
        # A path with a quote, $, backslash or backtick ("Bob's USB") cannot be pasted safely into su -c: the
        # lines then use the file name only (Kvalitet L1).
        case "$ABS" in
          /media/*|/mnt/*|/run/media/*)
            echo "    With the root password instead (Debian installed with a root password), copy the file to your"
            echo "    home folder and run it from there:"
            echo "      cp /media/*/*/printfarm-installer.sh ~ && su -c \"sh \$HOME/printfarm-installer.sh\"" ;;
          *)
            echo "    With the root password instead (Debian installed with a root password): copy the file to your"
            echo "    home folder by hand, as printfarm-installer.sh, and run:"
            echo "      su -c \"sh \$HOME/printfarm-installer.sh\"" ;;
        esac ;;
      *)
        echo "    With the root password instead (Debian installed with a root password):"
        echo "      su -c \"sh '$ABS'\""
        echo "    If that says Permission denied, copy the file to your home folder first:"
        echo "      cp '$ABS' ~ && su -c \"sh \$HOME/'$(basename "$SELF")'\"" ;;
    esac
    echo "    Or ask someone who may use sudo on this machine to run the installer."
    exit 1
  }
  if command -v sudo >/dev/null 2>&1; then
    echo "The installation needs administrator rights. Type your password if you are asked."
    echo "(Nothing is shown while you type the password. That is normal. Press Enter when you are done.)"
    sudo -v || no_rights "This user may not use sudo, so the installation cannot get administrator rights."
    # sudo may be allowed for other commands only (Kvalitet L2). With timestamp_timeout=0 sudo may ask once more.
    sudo -l sh "$SELF" >/dev/null 2>&1 || no_rights "This user may use sudo, but not to run the installer."
    exec sudo sh "$SELF" "$@"
  fi
  no_rights "The program sudo is not on this machine, so the installation cannot get administrator rights."
fi

if [ -z "${PRINTFARM_INSTALL_CHILD:-}" ]; then
  : > "$LOG" 2>/dev/null || LOG=/tmp/printfarm-install.log
  RC=$(mktemp)
  { PRINTFARM_INSTALL_CHILD=1 sh "$SELF" "$@"; echo $? > "$RC"; } 2>&1 | tee -a "$LOG"
  rc=$(cat "$RC" 2>/dev/null || echo 1)
  rm -f "$RC"
  # A copy of the log next to the installer (on the USB stick), so it can be sent to whoever is helping.
  cp "$LOG" "$(dirname "$SELF")/printfarm-install.txt" 2>/dev/null || true
  exit "$rc"
fi

# Where the copy of the log goes: next to the installer, which is the USB stick only when it runs from one.
case "$(cd "$(dirname "$SELF")" 2>/dev/null && pwd)" in
  /media/*|/mnt/*|/run/media/*) LOGCOPY="printfarm-install.txt on the USB stick" ;;
  *) LOGCOPY="printfarm-install.txt in $(cd "$(dirname "$SELF")" 2>/dev/null && pwd)" ;;
esac

CHANGED=no
step() { printf '\n==> %s\n' "$*"; }
note() { printf '    %s\n' "$*"; }
fail() {
  printf '\n*** STOP: %s\n' "$1"
  shift
  for line in "$@"; do printf '    %s\n' "$line"; done
  if [ "$CHANGED" = no ]; then
    printf '\n    Nothing on the machine has been changed.\n'
  fi
  printf '    The full log is in %s (and as %s).\n\n' "$LOG" "$LOGCOPY"
  exit 1
}

# Folders and files for the app's user in the container (uid 10001, which has no name on the host). Not with
# `install -o 10001`: Ubuntu 26.04's install (uutils) refuses a number it cannot find in /etc/passwd, while chown
# takes it (1.0.17, A1).
APP_UID=10001
app_dir() {  # app_dir <mode> <folder>...
  M=$1; shift
  for D in "$@"; do
    # Never through a symlink: a container that once ran could have put one there (Kvalitet, A1).
    [ ! -L "$D" ] || fail "$D is a link, not a folder. printfarm does not change what it points to." \
      "Remove the link, and run this line again."
    mkdir -p "$D" && chown "$APP_UID:$APP_UID" "$D" && chmod "$M" "$D" \
      || fail "Could not make the folder $D for printfarm." "Check that the disk is not full or read-only."
  done
}
app_file() {  # app_file <mode> <source> <destination>
  # rm first, as install did: cp would write through a symlink left at the destination, and chown follow it (F1).
  rm -f "$3" && cp "$2" "$3" && chown -h "$APP_UID:$APP_UID" "$3" && chmod "$1" "$3" \
    || fail "Could not copy $(basename "$2") to $(dirname "$3")." "Check that the disk is not full or read-only."
}

echo "printfarm $VERSION: install from a USB stick ($(date '+%Y-%m-%d %H:%M'))"
[ "$MODE" = check ] && echo "Check only (--check): nothing is changed."

# "sudo sh /media/*/*/printfarm-installer.sh" with two sticks (or two copies) runs the first match and passes the
# others as arguments. Say which one runs, and its version, so an older copy is not installed unnoticed (quality
# review of the install methods, L2).
for a in "$@"; do
  case "$a" in
    --check|--help|-h|--add|--add=*|slicing) ;;
    *)
      if [ -f "$a" ]; then
        OTHER=$(head -c 4096 "$a" 2>/dev/null | sed -n 's/^VERSION="\(.*\)"$/\1/p' | head -n 1)
        printf '\n    NOTE: More than one installer was found. Using %s (version %s).\n' "$SELF" "$VERSION"
        printf '    Not used: %s (version %s). Remove the other stick, or copy the one you want to your home folder\n' "$a" "${OTHER:-unknown}"
        printf '    and run it from there: cp <file> ~ && sudo sh ~/printfarm-installer.sh\n'
      else
        note "Ignored: $a (not an option of the installer)."
      fi ;;
  esac
done

# The release's SHA256SUMS and its signature (SHA256SUMS.sig), when both lie beside this file: the signature is
# checked with OpenSSL 3, and this file against the list. This catches a wrong or damaged download, or a list for
# another version. It cannot prove that the file is printfarm's: the key and the check are inside the file being
# checked. That proof is the manual check with the key from the repository (docs/operations/update.md, "Checking a
# download"). Without the two files, or without OpenSSL 3, it says so in one line and goes on.
RELEASE_KEY='@RELEASE_KEY@'  # filled in by packaging/usb/build.py from packaging/printfarm-release-key.pem
check_release_signature() {
  D=$(cd "$(dirname "$SELF")" && pwd)
  if [ ! -f "$D/SHA256SUMS" ] || [ ! -f "$D/SHA256SUMS.sig" ]; then
    note "No SHA256SUMS and SHA256SUMS.sig beside the installer: the download is not compared with the release's list."
    return 0
  fi
  MAJOR=$(openssl version 2>/dev/null | sed -n 's/^OpenSSL \([0-9][0-9]*\)\..*/\1/p')
  if [ -z "$MAJOR" ] || [ "$MAJOR" -lt 3 ]; then
    note "SHA256SUMS.sig is here, but this machine has no OpenSSL 3 to check it. Going on without that check."
    return 0
  fi
  KEYF=$(mktemp)
  printf '%s\n' "$RELEASE_KEY" > "$KEYF"
  if ! openssl pkeyutl -verify -pubin -inkey "$KEYF" -rawin -in "$D/SHA256SUMS" -sigfile "$D/SHA256SUMS.sig" >/dev/null 2>&1; then
    rm -f "$KEYF"
    fail "The signature on SHA256SUMS beside this file does not match printfarm's release key." \
      "Download printfarm-installer.sh, SHA256SUMS and SHA256SUMS.sig again from the release page."
  fi
  rm -f "$KEYF"
  WANT=$(awk '$2 == "printfarm-installer.sh" || $2 == "*printfarm-installer.sh" {print $1}' "$D/SHA256SUMS" | head -n 1)
  if [ -z "$WANT" ]; then
    note "SHA256SUMS is signed, but does not list printfarm-installer.sh. Going on without that check."
  elif [ "$(sha256sum "$SELF" | awk '{print $1}')" != "$WANT" ]; then
    fail "This file is not the printfarm-installer.sh that the signed SHA256SUMS beside it lists." \
      "Download it again from the release page, or remove SHA256SUMS and SHA256SUMS.sig if they belong to another version."
  else
    note "This file matches the signed SHA256SUMS beside it (a wrong or damaged download would not)."
    note "To check that it is the one printfarm released, see \"Checking a download\" in docs/operations/update.md."
  fi
}
check_release_signature

# A machine whose clock is before this installer was made has the wrong time: a Raspberry Pi has no clock of its
# own and, with no network, starts with the last saved time (or one from long ago). Nothing in printfarm stops
# working (update signatures and the printers' certificates do not use dates), but logs, jobs, plates and backups
# get the wrong time. Said plainly, with the fix; the installation goes on (docs/operations/deb.md, "The clock").
check_clock() {
  case "$BUILT" in ''|*[!0-9]*) return 0 ;; esac
  NOW=$(date +%s)
  [ "$NOW" -lt $((BUILT - 86400)) ] || return 0
  printf '\n    NOTE: The clock on this machine says %s, before this installer was made.\n' "$(date '+%Y-%m-%d %H:%M')"
  printf '    printfarm works, but its logs, jobs and backups will get the wrong time. Set the clock, for example:\n'
  printf "      sudo date -s 'YYYY-MM-DD HH:MM'   (the time now, on the 24-hour clock)\n"
  printf '    The page in the browser also says so when the clock is off, with the line to paste.\n'
}
check_clock

# --- shared by the simple way and the Docker way ---------------------------------------------------------
# slicer_is_pinned <archive> <image ID>: whether the OCI archive holds exactly that image, by both of its lists.
# The JSON is read with sed, which expects the keys as build_slicer.py and printfarm-stick write them. Another
# key order, or other JSON, makes a field come out empty and the check fail: it fails closed, never open.
have_compose() { command -v docker >/dev/null 2>&1 && docker compose version >/dev/null 2>&1; }
slicer_is_pinned() {
  blob() { tar -xOf "$1" "blobs/sha256/${2#sha256:}" 2>/dev/null; }
  [ "sha256:$(blob "$1" "$2" | sha256sum | awk '{print $1}')" = "$2" ] || return 1
  MD=$(tar -xOf "$1" index.json 2>/dev/null | tr -d ' \n\r\t' | sed -n 's/.*"manifests":\[{[^}]*"digest":"\(sha256:[0-9a-f]*\)".*/\1/p')
  [ -n "$MD" ] && [ "sha256:$(blob "$1" "$MD" | sha256sum | awk '{print $1}')" = "$MD" ] || return 1
  M=$(blob "$1" "$MD" | tr -d ' \n\r\t')
  [ "$(echo "$M" | sed -n 's/.*"config":{[^}]*"digest":"\(sha256:[0-9a-f]*\)".*/\1/p')" = "$2" ] || return 1
  LAYERS=$(echo "$M" | sed 's/.*"layers":\[\([^]]*\)\].*/\1/' | grep -o 'sha256:[0-9a-f]*' | sed 's/^sha256:/blobs\/sha256\//' | tr '\n' ' ')
  C=$(tar -xOf "$1" manifest.json 2>/dev/null | tr -d ' \n\r\t')
  [ "$(echo "$C" | sed -n 's/.*"Config":"\([^"]*\)".*/\1/p')" = "blobs/sha256/${2#sha256:}" ] || return 1
  [ "$(echo "$C" | sed 's/.*"Layers":\[\([^]]*\)\].*/\1/' | tr -d '"' | tr ',' ' ')" = "${LAYERS% }" ] || return 1
}
LOGIN= ADMIN= ADMIN_OK=no RESTORED= HAVE_TTY=no
ENVFILE=/etc/printfarm/printfarm.env
ADMIN_CMD="sudo printfarm create-admin"
( : < /dev/tty ) 2>/dev/null && HAVE_TTY=yes

# Who must log in, new install only (operator 2026-12-06, docs/design/installer-docker.md). Asked before
# anything is changed. The administrator is made by "printfarm create-admin", which asks for the password
# itself, without echo. Without a keyboard: PRINTFARM_INSTALL_LOGIN (off, remote or all),
# PRINTFARM_INSTALL_ADMIN and PRINTFARM_ADMIN_PASSWORD.
ask_login() {
  step "Who must log in to printfarm?"
  LOGIN=${PRINTFARM_INSTALL_LOGIN:-}
  case "$LOGIN" in
    ''|off|remote|all) ;;
    *) fail "PRINTFARM_INSTALL_LOGIN must be off, remote or all (got: $LOGIN)." ;;
  esac
  if [ -z "$LOGIN" ] && [ "$HAVE_TTY" = yes ]; then
    note "1) Nobody. Every device on the network is an administrator. Only for a closed printer network."
    note "2) Only from outside. The local network needs no password, everything else must log in."
    note "3) Everyone must log in."
    while :; do
      printf '    Type the number and press Enter (Enter alone gives 2): '
      read -r CHOICE < /dev/tty || CHOICE=
      case "$CHOICE" in
        1) LOGIN=off ;;
        ''|2) LOGIN=remote ;;
        3) LOGIN=all ;;
        *) note "Type 1, 2 or 3."; continue ;;
      esac
      break
    done
  elif [ -z "$LOGIN" ]; then
    LOGIN=remote
    note "Cannot ask (no keyboard). Using: only from outside."
  fi
  if [ "$LOGIN" != off ]; then
    ADMIN=${PRINTFARM_INSTALL_ADMIN:-}
    while [ -z "$ADMIN" ] && [ "$HAVE_TTY" = yes ]; do
      printf '    User name for the first administrator (Enter alone gives admin): '
      read -r ADMIN < /dev/tty || ADMIN=
      ADMIN=${ADMIN:-admin}
      case "$ADMIN" in
        ?|*[!A-Za-z0-9._@-]*) note "Use 2 to 64 letters, digits, dot, dash, underscore or @, without spaces."; ADMIN= ;;
      esac
    done
  fi
  case "$LOGIN" in
    off) note "Chosen: nobody logs in. Every device on the network is an administrator and can change everything." ;;
    remote) note "Chosen: login only from outside the local network." ;;
    all) note "Chosen: everyone logs in." ;;
  esac
  if [ -n "$ADMIN" ] && [ -n "${PRINTFARM_ADMIN_PASSWORD:-}" ]; then
    note "The administrator \"$ADMIN\" is made at the end."
  elif [ -n "$ADMIN" ]; then
    note "The administrator \"$ADMIN\" is made at the end. You choose the password then."
  fi
}

set_name() {
  [ "$(hostname)" != printfarm ] || return 0
  step "Setting the machine name to printfarm (the address printfarm.local)"
  OLDNAME=$(hostname)
  CHANGED=yes
  if command -v hostnamectl >/dev/null 2>&1 && hostnamectl set-hostname printfarm 2>/dev/null; then
    :
  else
    { echo printfarm > /etc/hostname && hostname printfarm; } 2>/dev/null || note "Could not change the machine name. Use the IP address instead."
  fi
  if [ "$(hostname)" = printfarm ] && [ -w /etc/hosts ]; then
    if grep -q '^127\.0\.1\.1[[:space:]]' /etc/hosts; then
      sed -i 's/^127\.0\.1\.1[[:space:]].*/127.0.1.1\tprintfarm/' /etc/hosts
    else
      printf '127.0.1.1\tprintfarm\n' >> /etc/hosts
    fi
    note "The machine name was $OLDNAME, and is now printfarm."
  fi
  [ "$SYSTEMD" = yes ] && systemctl try-restart avahi-daemon >/dev/null 2>&1 || true
}

login_result() {
  case "$LOGIN" in
    off) echo "    Login: nobody logs in. Every device on the network can use printfarm." ;;
    remote) echo "    Login: only from outside the local network." ;;
    all) echo "    Login: everyone logs in." ;;
  esac
  if [ "$ADMIN_OK" = yes ]; then
    echo "    Administrator: $ADMIN (with the password you chose)."
  elif [ -n "$RESTORED" ] && [ "$LOGIN" != off ]; then
    echo "    The users come from the backup. To add an administrator: $ADMIN_CMD"
  elif [ "$LOGIN" = all ]; then
    echo "    NOTE: no administrator was made, so nobody can log in yet."
    echo "    Make one in Terminal: $ADMIN_CMD"
  elif [ "$LOGIN" = remote ]; then
    echo "    No administrator was made. To log in from outside, make one: $ADMIN_CMD"
  elif [ -z "$RESTORED" ]; then
    echo "    No administrator was made. Settings for the whole farm need one: $ADMIN_CMD"
  fi
  # Or in the browser, with the one-time setup code (app/setup_code.py): Log in, "Make the first administrator".
  [ "$ADMIN_OK" = yes ] || [ -n "$RESTORED" ] || \
    echo "    Or in a browser: Log in, then \"Make the first administrator\" with the code from: ${ADMIN_CMD%create-admin}setup-code"
  echo "    To change who must log in: PRINTFARM_REQUIRE_LOGIN in $ENVFILE"
  echo
}

# --- the addresses printfarm can be reached on (operator 2026-12-07) ----------------------------------------
# Every address of the machine is asked, from the machine itself, on every port printfarm should answer on.
# "Confirmed" is an address where printfarm answered just now. "Not confirmed" is one that should work but
# could not be tried from here: a name other devices look up themselves. Addresses of Docker's own networks
# are left out. $@ = the ports.
answers() {  # true when printfarm's health check answers at the address in $1
  case "$ASK_WITH" in
    py) "$ASK_PY" -I -c "
import sys, urllib.request, urllib.error
try:
    body = urllib.request.urlopen(sys.argv[1] + '/healthz', timeout=4).read().decode()
except urllib.error.HTTPError as e:
    body = e.read().decode()
except Exception:
    sys.exit(1)
sys.exit(0 if '\"status\"' in body else 1)" "$1" 2>/dev/null ;;
    curl) curl -sS -m 4 "$1/healthz" 2>/dev/null | grep -q '"status"' ;;
    wget) wget -q -T 4 -t 1 -O - "$1/healthz" 2>/dev/null | grep -q '"status"' ;;
    # The machine has no program to ask with: printfarm's own image asks, on the machine's network.
    docker) docker run --rm --network host --entrypoint /opt/printfarm/python/bin/python3 "printfarm:$TAG" -I -c "
import sys, urllib.request, urllib.error
try:
    body = urllib.request.urlopen(sys.argv[1] + '/healthz', timeout=4).read().decode()
except urllib.error.HTTPError as e:
    body = e.read().decode()
except Exception:
    sys.exit(1)
sys.exit(0 if '\"status\"' in body else 1)" "$1" >/dev/null 2>&1 ;;
    *) return 1 ;;
  esac
}
show_addresses() {
  ASK_WITH= ASK_PY=
  if [ -x /opt/printfarm/python/bin/python3 ]; then ASK_WITH=py ASK_PY=/opt/printfarm/python/bin/python3
  elif command -v python3 >/dev/null 2>&1; then ASK_WITH=py ASK_PY=python3
  elif command -v curl >/dev/null 2>&1; then ASK_WITH=curl
  elif command -v wget >/dev/null 2>&1; then ASK_WITH=wget
  elif [ -n "${TAG:-}" ] && command -v docker >/dev/null 2>&1; then ASK_WITH=docker
  fi
  IPS=$(ip -4 -o addr show scope global 2>/dev/null | awk '$2 !~ /^(docker|br-|veth|virbr|lxcbr|cni)/ {sub(/\/.*/, "", $4); print $4}')
  [ -n "$IPS" ] || IPS=$(hostname -I 2>/dev/null | tr ' ' '\n' | grep -v ':' || true)
  CONFIRMED= SILENT= UNTRIED= FIRST_OK= OKPORTS=
  for A in $IPS; do
    for P in "$@"; do
      if [ "$P" = 80 ]; then URL="http://$A"; else URL="http://$A:$P"; fi
      if [ -z "$ASK_WITH" ]; then UNTRIED="$UNTRIED $URL"
      elif answers "$URL"; then
        CONFIRMED="$CONFIRMED $URL"
        case " $OKPORTS " in *" $P "*) ;; *) OKPORTS="$OKPORTS $P" ;; esac
        # the address without a port number first: it is the one to write down
        if [ "$P" = 80 ] || [ -z "$FIRST_OK" ]; then FIRST_OK=$URL; fi
      else SILENT="$SILENT $URL"
      fi
    done
  done
  # The name: other devices find it with mDNS (avahi). It is confirmed when this machine can look it up and
  # gets one of its own addresses, on a port that answered. Otherwise it is a name that should work.
  NAME_URLS= NAME_STATE=
  if [ "$SYSTEMD" = yes ] && systemctl is-active --quiet avahi-daemon; then
    N="$(hostname).local"
    [ -n "$ASK_WITH" ] || OKPORTS="$*"
    for P in $OKPORTS; do
      if [ "$P" = 80 ]; then NAME_URLS="http://$N $NAME_URLS"; else NAME_URLS="$NAME_URLS http://$N:$P"; fi
    done
    GOT=$( { avahi-resolve -4 -n "$N" 2>/dev/null | awk '{print $2}'; getent ahostsv4 "$N" 2>/dev/null | awk '{print $1}'; } | head -n 1)
    NAME_STATE=assumed
    if [ -n "$GOT" ] && [ -n "$CONFIRMED" ] && printf '%s\n' $IPS | grep -q -x -F "$GOT"; then NAME_STATE=confirmed; fi
  fi
  echo "    Open the web browser on a PC or phone on the same network, and type:"
  echo
  if [ -n "$FIRST_OK" ]; then echo "        $FIRST_OK"; else echo "        http://<the-machine-IP-address>:$1"; fi
  echo
  if [ -n "$CONFIRMED" ] || [ "$NAME_STATE" = confirmed ]; then
    echo "    Confirmed: printfarm answered at these addresses when this machine asked just now."
    for U in $CONFIRMED; do echo "        $U"; done
    if [ "$NAME_STATE" = confirmed ]; then
      for U in $NAME_URLS; do echo "        $U   (the name points at this machine)"; done
    fi
    echo
  fi
  if [ "$NAME_STATE" = assumed ] || [ -n "$UNTRIED" ]; then
    echo "    Not confirmed: these should work, but could not be tried from here."
    for U in $UNTRIED; do echo "        $U"; done
    if [ "$NAME_STATE" = assumed ]; then
      for U in $NAME_URLS; do echo "        $U   (a .local name: not on Android, and not on every network)"; done
    fi
    echo
  fi
  if [ -n "$SILENT" ]; then
    echo "    No answer:$SILENT"
    echo "    Another program may be using that port, or printfarm is still starting."
    echo
  fi
  if [ -z "$IPS" ]; then
    echo "    The machine has no network address yet. Connect it to the network; the address is shown with: hostname -I"
    echo
  fi
  echo "    Confirmed means that printfarm answers on the machine. A firewall or a guest network between"
  echo "    the machine and your device can still stop it."
  if command -v ufw >/dev/null 2>&1 && ufw status 2>/dev/null | grep -q '^Status: active'; then
    echo "    A firewall (ufw) is on here. If other devices get no answer: sudo ufw allow $1/tcp"
  fi
  echo
}


# --- 1. the machine --------------------------------------------------------------------------------------
step "Checking the machine"
if ! command -v dpkg >/dev/null 2>&1 || ! command -v apt-get >/dev/null 2>&1; then
  fail "This machine does not run Ubuntu, Debian or Raspberry Pi OS." \
       "printfarm can only be installed on these. See the guide."
fi
ARCH=$(dpkg --print-architecture)
case "$ARCH" in
  amd64) DEB=$DEB_amd64; SHA=$SHA_amd64; KIND="PC (amd64)" ;;
  arm64) DEB=$DEB_arm64; SHA=$SHA_arm64; KIND="Raspberry Pi / ARM (arm64)" ;;
  armhf|armel)
    fail "The machine runs 32-bit Raspberry Pi OS. printfarm needs 64-bit." \
         "Install \"Raspberry Pi OS (64-bit)\" with Raspberry Pi Imager, and try again." \
         "Raspberry Pi 3 and older have too little memory and are not supported." ;;
  *) fail "The machine has an architecture that is not supported ($ARCH)." "printfarm is available for ordinary PCs (amd64) and Raspberry Pi 4 and 5 (arm64)." ;;
esac
OSNAME=$(. /etc/os-release 2>/dev/null && echo "${PRETTY_NAME:-}")
note "System: ${OSNAME:-unknown}, $KIND"
SYSTEMD=no
[ -d /run/systemd/system ] && SYSTEMD=yes
[ "$SYSTEMD" = no ] && note "Warning: systemd is not running. printfarm will be installed, but will not start by itself."

# --- 1a. --add slicing: automatic slicing for printfarm in Docker, afterwards (docs/operations/docker.md) -------
# It takes over the installation as it is: its data, printfarm.env and compose.yaml are kept; only the slicer's
# address and key, the slicer profile and the folder slicer-data are added. The slicer image is the one this
# installer pins by its ID: loaded from the USB stick (slicer/, made by printfarm-stick) with nothing fetched, or
# else pulled from ghcr.io, which the person asks for by running this line. OrcaSlicer comes from the stick
# (third-party/, checked against slicer.txt), or the slicer fetches it at its first start and checks it against
# the lock inside the pinned image. Checks come first; a stop says nothing was changed; a second run changes
# nothing.
add_slicing() {
  DDIR=/opt/printfarm-docker
  HERE=$(cd "$(dirname "$SELF")" && pwd)
  step "Adding automatic slicing"
  SIMG=$(printf '%s\n' "$SLICER_TXT" | sed -n 's/^SLICER_IMAGE=//p')
  SPIN=$(printf '%s\n' "$SLICER_TXT" | sed -n "s/^SLICER_IMAGE_ID_$ARCH=//p")
  set -- $(printf '%s\n' "$SLICER_TXT" | sed -n "s/^APPIMAGE_$ARCH=//p")
  APPNAME=${1:-} APPSUM=${3:-}
  case "$APPNAME" in */*|.*|*..*) fail "This installer names OrcaSlicer oddly ($APPNAME)." ;; esac
  if [ ! -f "$DDIR/compose.yaml" ]; then
    if dpkg-query -W -f '${Status}' printfarm 2>/dev/null | grep -q "install ok installed"; then
      fail "Automatic slicing needs printfarm in Docker, and printfarm here is installed the simple way, without Docker." \
        "printfarm can be moved to Docker, with its printers, jobs, files and users: make a USB stick with" \
        "printfarm-stick and choose \"With automatic slicing\", put it in this machine and run the installer from it" \
        "(sudo sh /media/*/*/printfarm-installer.sh). It asks whether to move printfarm to Docker; answer 2."
    fi
    OTHER=$(command -v docker >/dev/null 2>&1 && docker ps -a --filter label=com.docker.compose.project=printfarm \
              --format '{{.Label "com.docker.compose.project.working_dir"}}' 2>/dev/null | head -n 1)
    [ -z "$OTHER" ] || fail "printfarm runs in Docker from $OTHER, installed with the Docker line from ghcr.io." \
      "Add automatic slicing with that line instead, in that folder's user account:" \
      "curl -fsSL https://raw.githubusercontent.com/graabror/printfarm/main/packaging/docker/install-docker.sh | sh -s -- --add slicing"
    fail "printfarm is not installed on this machine. Install it first, and choose \"With Docker\"."
  fi
  # The slicer that belongs to this installation, kept beside its compose.yaml (since 1.0.13), wins over the one
  # this installer was built with: then the installer of any later release can add it.
  if [ -f "$DDIR/slicer.txt" ]; then
    SLICER_TXT=$(cat "$DDIR/slicer.txt")
    SIMG=$(printf '%s\n' "$SLICER_TXT" | sed -n 's/^SLICER_IMAGE=//p')
    SPIN=$(printf '%s\n' "$SLICER_TXT" | sed -n "s/^SLICER_IMAGE_ID_$ARCH=//p")
    set -- $(printf '%s\n' "$SLICER_TXT" | sed -n "s/^APPIMAGE_$ARCH=//p")
    APPNAME=${1:-} APPSUM=${3:-}
    case "$APPNAME" in */*|.*|*..*) fail "$DDIR/slicer.txt names OrcaSlicer oddly ($APPNAME)." ;; esac
    [ -n "$SIMG" ] && [ -n "$SPIN" ] || fail "$DDIR/slicer.txt pins no slicer image for $ARCH."
  fi
  have_compose || fail "Docker with Docker Compose is not available, so the slicer cannot be added." \
    "printfarm in $DDIR needs it to run: check with: sudo docker compose version"
  [ -n "$SIMG" ] && [ -n "$SPIN" ] || fail "This installer does not know which slicer image belongs to it (a development build)." \
    "Use the printfarm-installer.sh of a release."
  WANT=$(sed -n 's|^ *image: *ghcr\.io/graabror/printfarm-slicer:\([^ #]*\).*|\1|p' "$DDIR/compose.yaml" | head -n 1)
  [ -n "$WANT" ] || fail "$DDIR/compose.yaml has no slicer from ghcr.io: it was set up before 1.0.12." \
    "Adding slicing with this line needs printfarm set up with 1.0.13 or later. To add it by hand: docs/operations/docker.md, \"Enable by hand\"."
  if [ "$WANT" != "${SIMG##*:}" ]; then
    # Never advice to run an older installer with --add: one from before 1.0.13 does not know it and would install
    # or update instead (Kvalitet M1). Slicers are pinned since 1.0.13, and slicer <v> comes with release v<v>.
    if [ "$(printf '%s\n%s\n' "$WANT" 1.0.13 | sort -V | head -n 1)" != 1.0.13 ]; then
      fail "printfarm in $DDIR names slicer $WANT, from before 1.0.13, which has no pinned image." \
        "Adding slicing with this line needs printfarm set up with 1.0.13 or later. To add it by hand:" \
        "docs/operations/docker.md, \"Enable by hand\"."
    fi
    fail "printfarm in $DDIR names slicer $WANT; this installer belongs to slicer ${SIMG##*:}." \
      "Use the installer that belongs to slicer $WANT:" \
      "wget -O printfarm-installer.sh https://github.com/graabror/printfarm/releases/download/v$WANT/printfarm-installer.sh && sudo sh printfarm-installer.sh --add slicing"
  fi
  ENVFILE=$DDIR/printfarm.env
  PROFILES=$(sed -n 's/^COMPOSE_PROFILES=//p' "$DDIR/.env" 2>/dev/null | tail -n 1)
  HAVE=$(docker image inspect --format '{{.Id}}' "$SIMG" 2>/dev/null || true)
  note "Adding the slicer restarts printfarm for about a minute. Prints in progress carry on at the printers."
  ONPROFILE=no
  case ",$PROFILES," in *,slicer,*) ONPROFILE=yes ;; esac
  if [ "$HAVE" = "$SPIN" ] && [ "$ONPROFILE" = yes ] && grep -q '^PRINTFARM_SLICER_URL=' "$ENVFILE" 2>/dev/null; then
    note "Automatic slicing is added already (slicer ${SIMG##*:}). Nothing on the machine has been changed."
    exit 0
  fi
  STAR="$HERE/slicer/printfarm-slicer-${SIMG##*:}-$ARCH.tar"
  APPFILE=
  [ -n "$APPNAME" ] && [ -f "$HERE/third-party/$APPNAME" ] && APPFILE="$HERE/third-party/$APPNAME"
  if [ "$HAVE" = "$SPIN" ]; then
    FROM=here
    note "The slicer image is on the machine already."
  elif [ -f "$STAR" ]; then
    FROM=stick
    note "Checking slicer/$(basename "$STAR") on the USB stick (a minute)"
    slicer_is_pinned "$STAR" "$SPIN" || fail "slicer/$(basename "$STAR") is not the slicer image this installer names ($SPIN)." \
      "Make the USB stick again with printfarm-stick of this version."
  else
    FROM=net
    note "The slicer image is not on a USB stick here, so it is fetched from ghcr.io (about 230 MB)."
  fi
  if [ -n "$APPFILE" ]; then
    [ "$(sha256sum "$APPFILE" | awk '{print $1}')" = "$APPSUM" ] || fail "third-party/$APPNAME does not match the checksum this installer names." \
      "Make the USB stick again with printfarm-stick of this version."
    note "OrcaSlicer is on the USB stick: nothing is fetched for it."
  else
    note "OrcaSlicer is fetched by the slicer at its first start, from GitHub (about 200 MB), and checked against its lock."
  fi
  if [ "$MODE" = check ]; then
    step "The check is done"
    note "Would add automatic slicing to printfarm in $DDIR: the slicer image (from: $FROM), the folder slicer-data,"
    note "the slicer's address and key in printfarm.env and the slicer profile, then restart printfarm."
    exit 0
  fi

  if [ "$FROM" = stick ]; then
    note "Loading the slicer image (a minute)"
    ALOG=$(mktemp) || fail "Could not make a temporary file."
    docker load -i "$STAR" > "$ALOG" 2>&1 || { tail -n 5 "$ALOG"; rm -f "$ALOG"; fail "Could not load the slicer image into Docker."; }
    rm -f "$ALOG"
  elif [ "$FROM" = net ]; then
    note "Fetching $SIMG"
    docker pull "$SIMG" || fail "Could not fetch the slicer image from ghcr.io. Is this machine online?" \
      "Without internet: make a USB stick with printfarm-stick, with automatic slicing, and run this line from it."
  fi
  if [ "$(docker image inspect --format '{{.Id}}' "$SIMG" 2>/dev/null)" != "$SPIN" ]; then
    [ "$FROM" = here ] || docker image rm "$SIMG" >/dev/null 2>&1 || true
    fail "The slicer image is not the one this installer names ($SPIN), so it was removed again."
  fi
  CHANGED=yes
  app_dir 0750 "$DDIR/slicer-data"
  [ -z "$APPFILE" ] || app_file 0640 "$APPFILE" "$DDIR/slicer-data/$APPNAME"
  # The address and the key each on their own: a key set by hand is kept, an address commented out is added (L2).
  # The files are written whole, so a last line without a line break is never glued to a new one (L3).
  ENVNEW=$(mktemp) || fail "Could not make a temporary file."
  { grep -v '^PRINTFARM_SLICER_URL=' "$ENVFILE" || true; } > "$ENVNEW"
  [ -z "$(tail -c 1 "$ENVNEW")" ] || echo >> "$ENVNEW"
  echo "PRINTFARM_SLICER_URL=http://slicer:8091" >> "$ENVNEW"
  if ! grep -q '^PRINTFARM_SLICER_KEY=..' "$ENVFILE"; then
    # The shared key between the app and the slicer is made here and never shown.
    grep -v '^PRINTFARM_SLICER_KEY=' "$ENVNEW" > "$ENVNEW.k" || true
    printf 'PRINTFARM_SLICER_KEY=%s\n' "$(head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n')" >> "$ENVNEW.k"
    mv "$ENVNEW.k" "$ENVNEW"
  fi
  cat "$ENVNEW" > "$ENVFILE" && rm -f "$ENVNEW"
  if [ "$ONPROFILE" = no ]; then
    NEW=${PROFILES:+$PROFILES,}slicer
    { grep -v '^COMPOSE_PROFILES=' "$DDIR/.env" 2>/dev/null || true; } > "$DDIR/.env.part"
    [ -z "$(tail -c 1 "$DDIR/.env.part")" ] || echo >> "$DDIR/.env.part"
    echo "COMPOSE_PROFILES=$NEW" >> "$DDIR/.env.part"
    mv "$DDIR/.env.part" "$DDIR/.env"
  fi
  note "Starting the slicer, and restarting printfarm so that it uses it"
  ( cd "$DDIR" && docker compose up -d ) || fail "Docker Compose could not start the slicer. See: cd $DDIR && sudo docker compose logs slicer"
  step "Automatic slicing is added"
  note "Slicer ${SIMG##*:} (image ${SPIN#sha256:}) in $DDIR, with its data in $DDIR/slicer-data."
  note "Added: the slicer's address and key in $ENVFILE, and the slicer profile in $DDIR/.env."
  note "Nothing else was changed: your printers, jobs, files, users and settings are as they were."
  [ -n "$APPFILE" ] && note "OrcaSlicer was copied from the USB stick." || note "The first start of the slicer fetches OrcaSlicer, which takes a few minutes."
  note "Settings › Slicing shows when it is ready."
  exit 0
}
[ -z "$ADD" ] || add_slicing

# --- 1b. simple or with Docker (operator 2026-12-06, docs/design/installer-docker.md, I2) ----------------
# The Docker way needs the folder printfarm-docker-<version> next to this file (docs/operations/docker.md):
# the images, compose.yaml, printfarm.env, the update helper and SHA256SUMS. Docker itself is used as it is
# when it is on the machine. Otherwise it is installed from the folder docker/ next to this file, if the build
# tool (printfarm-stick) put Docker's packages for this system there (I3b), and else fetched from
# download.docker.com, for which the machine must be online.
HERE=$(cd "$(dirname "$SELF")" && pwd)
DDIR=/opt/printfarm-docker
DEB_HERE=no
dpkg-query -W -f '${Status}' printfarm 2>/dev/null | grep -q "install ok installed" && DEB_HERE=yes

# An installation in Docker is never changed by this file: one this file finished (.installed), one that has a
# database, or one set up by hand in another folder. An attempt that stopped before printfarm answered has
# none of these, and is set up again.
UNFINISHED=no
# A machine that was moved to Docker keeps the old package, stopped and turned off. It is a Docker installation
# now, and the old package is never updated or started by this file.
if [ "$DEB_HERE" = yes ] && [ -f "$DDIR/.installed" ] && [ "$SYSTEMD" = yes ] \
   && ! systemctl is-enabled --quiet printfarm 2>/dev/null && ! systemctl is-active --quiet printfarm; then
  step "printfarm already runs in Docker on this machine"
  note "It was moved to Docker, in $DDIR. The earlier installation is stopped and is left as it is."
  note "Update printfarm in the app: Settings › Update. Nothing on the machine has been changed."
  exit 0
fi
if [ "$DEB_HERE" = no ]; then
  FOUND=
  if [ -f "$DDIR/.installed" ] || [ -f "$DDIR/data/printfarm.sqlite3" ]; then
    FOUND="the folder $DDIR"
  elif command -v docker >/dev/null 2>&1; then
    OTHER_DIR=$(docker ps -a --filter label=com.docker.compose.project=printfarm \
                  --format '{{.Label "com.docker.compose.project.working_dir"}}' 2>/dev/null | grep -v "^$DDIR\$" | head -n 1)
    if [ -n "$OTHER_DIR" ]; then
      FOUND="printfarm in the folder $OTHER_DIR"
    elif docker ps -a --filter label=com.docker.compose.project=printfarm --format '{{.ID}}' 2>/dev/null | grep -q .; then
      UNFINISHED=yes
    elif docker ps -a --format '{{.Image}}' 2>/dev/null | grep -q '^printfarm:'; then
      FOUND="a printfarm container"
    fi
  fi
  [ -z "$FOUND" ] && [ -f "$DDIR/compose.yaml" ] && UNFINISHED=yes
  if [ -n "$FOUND" ]; then
    step "printfarm already runs in Docker on this machine"
    note "Found $FOUND. This file does not change an installation in Docker."
    note "Update it in the app: Settings › Update. Nothing on the machine has been changed."
    exit 0
  fi
fi

BUNDLE= TAG= OTHERS=
# A reused stick may hold the Docker folders of several versions: the newest is used, by version and not by the
# order of the names ("1.0.9" sorts after "1.0.13"), and the others are named (round 4, L5).
# The list goes through mktemp, never a name another user could guess (Kvalitet, full pass L1).
BUNDLES=$(mktemp) || fail "Could not make a temporary file (is /tmp full or read-only?)." "Nothing was changed. Free some space and run the line again."
for d in "$HERE"/printfarm-docker-*/; do
  [ -f "${d}compose.yaml" ] || continue
  T=$(sed -n 's/^ *image: printfarm:\(.*\)$/\1/p' "${d}compose.yaml" | head -n 1)
  if [ -n "$T" ] && [ -f "${d}printfarm-$T-$ARCH.tar" ] && [ -f "${d}SHA256SUMS" ]; then
    printf '%s %s\n' "$T" "${d%/}"
  fi
done | sort -V -k1,1 > "$BUNDLES" 2>/dev/null
if [ -s "$BUNDLES" ]; then
  TAG=$(tail -n 1 "$BUNDLES" | cut -d' ' -f1)
  BUNDLE=$(tail -n 1 "$BUNDLES" | cut -d' ' -f2-)
  OTHERS=$(sed '$d' "$BUNDLES" | cut -d' ' -f2- | sed 's|.*/||' | tr '\n' ' ')
fi
rm -f "$BUNDLES"
[ -z "$OTHERS" ] || note "Also on the USB stick, not used (older): $OTHERS"

# Whether this stick carries automatic slicing for this machine's processor (printfarm-stick puts it there).
# The checksums are checked later, before anything is loaded.
STICK_SLICING=no
if [ -n "$BUNDLE" ] && [ -f "$BUNDLE/slicer.txt" ]; then
  SL_IMG=$(sed -n 's/^SLICER_IMAGE=//p' "$BUNDLE/slicer.txt")
  SL_APP=$(sed -n "s/^APPIMAGE_$ARCH=//p" "$BUNDLE/slicer.txt" | cut -d' ' -f1)
  if [ -n "$SL_IMG" ] && [ -f "$HERE/slicer/printfarm-slicer-${SL_IMG##*:}-$ARCH.tar" ] \
     && [ -n "$SL_APP" ] && [ -f "$HERE/third-party/$SL_APP" ]; then
    STICK_SLICING=yes
  fi
fi
# Slicing is the default only where it can be had without the internet and fits the machine (Kvalitet M1, L1):
# Docker is here, or its packages for this system are on the stick; and the space and memory A2 asks for.
# Otherwise the default is without it, and the reason is told.
SL_WHY=
# Told only where the default is decided by it: the question, or no answer (Kvalitet, nit on E2).
sl_why_note() {
  [ -n "$SL_WHY" ] || return 0
  note "The USB stick carries automatic slicing, but the default here is without it: $SL_WHY"
  note "printfarm works without it: slice in OrcaSlicer, Bambu Studio or PrusaSlicer and send the files."
}
if [ "$STICK_SLICING" = yes ] && ! have_compose; then
  SL_REPO= SL_CODE=
  case "$(. /etc/os-release 2>/dev/null && echo "${ID:-}")" in
    ubuntu) SL_REPO=ubuntu; SL_CODE=$(. /etc/os-release && echo "${UBUNTU_CODENAME:-${VERSION_CODENAME:-}}") ;;
    debian|raspbian) SL_REPO=debian; SL_CODE=$(. /etc/os-release && echo "${VERSION_CODENAME:-}") ;;
  esac
  if [ -z "$SL_REPO" ] || [ ! -f "$HERE/docker/$SL_REPO-$SL_CODE/$ARCH/InRelease" ]; then
    STICK_SLICING=no
    SL_WHY="Docker is not on the USB stick for this system (${OSNAME:-unknown}, $ARCH)."
  fi
fi
if [ "$STICK_SLICING" = yes ]; then
  SL_FREE=$(df -Pk /var/lib 2>/dev/null | awk 'NR == 2 {print $4}')
  SL_MEM=$(awk '/^MemTotal:/ {print $2}' /proc/meminfo 2>/dev/null)
  SL_IMG_KB=$(du -k "$BUNDLE/printfarm-$TAG-$ARCH.tar" 2>/dev/null | awk '{print $1}')
  # printfarm's own need, as the Docker way counts it below, and the 2.5 GB of A2 on top
  SL_NEED=$(( ${SL_IMG_KB:-0} * 3 + 500000 + 2500000 ))
  have_compose || SL_NEED=$(( SL_NEED + 1500000 ))
  if [ -n "$SL_FREE" ] && [ "$SL_FREE" -lt "$SL_NEED" ]; then
    STICK_SLICING=no
    SL_WHY="With automatic slicing, printfarm needs about $((SL_NEED / 1024)) MB free, and this machine has $((SL_FREE / 1024)) MB."
  elif [ -n "$SL_MEM" ] && [ "$SL_MEM" -lt 1800000 ]; then
    STICK_SLICING=no
    SL_WHY="Automatic slicing needs at least 2 GB of memory, and this machine has $((SL_MEM / 1024)) MB."
  fi
fi

WAY=simple
if [ "$DEB_HERE" = no ]; then
  step "How to install"
  WAY=${PRINTFARM_INSTALL_WAY:-}
  case "$WAY" in
    ''|simple|docker) ;;
    *) fail "PRINTFARM_INSTALL_WAY must be simple or docker (got: $WAY)." ;;
  esac
  if [ -z "$BUNDLE" ]; then
    [ "$WAY" = docker ] && fail "The Docker way was asked for, but the printfarm images are not next to this file." \
      "Copy the folder printfarm-docker-<version> to the USB stick, next to this file, and try again."
    WAY=simple
    note "Simple: printfarm is installed directly on the machine, without Docker."
    note "(With Docker is not available: the folder printfarm-docker-<version> with the image for"
    note " this machine, $ARCH, is not next to this file.)"
  elif [ -z "$WAY" ] && [ "$UNFINISHED" = yes ]; then
    WAY=docker
    note "With Docker, as in the earlier attempt on this machine."
  elif [ -z "$WAY" ] && [ "$STICK_SLICING" = yes ]; then
    # E2 (operator 2026-12-10): the stick was made with automatic slicing, so the question is about that, and
    # it is the default, with no keyboard too. PRINTFARM_INSTALL_WAY=simple still installs the simple way.
    WAY=docker
    if [ "$HAVE_TTY" = yes ]; then
      note "Automatic slicing?"
      note "1) With automatic slicing (recommended). printfarm runs in Docker, with the slicer from this USB stick."
      if have_compose; then
        note "   Docker is already on this machine and is used as it is."
      else
        note "   Docker is taken from the USB stick if it has the packages for this system. Otherwise it is"
        note "   fetched from download.docker.com, and the machine must then be online now."
      fi
      note "2) Without. printfarm is installed directly on the machine; you send files you sliced yourself."
      while :; do
        printf '    Type the number and press Enter (Enter alone gives 1): '
        read -r CHOICE < /dev/tty || CHOICE=
        case "$CHOICE" in
          ''|1) WAY=docker ;;
          2) WAY=simple ;;
          *) note "Type 1 or 2."; continue ;;
        esac
        break
      done
    else
      note "With automatic slicing, as this USB stick was made."
    fi
  elif [ -z "$WAY" ] && [ "$HAVE_TTY" = yes ]; then
    sl_why_note
    note "1) Simple. printfarm is installed directly on the machine. Nothing is fetched from the network."
    note "2) With Docker. printfarm runs in a container. Needed for automatic slicing."
    if have_compose; then
      note "   Docker is already on this machine and is used as it is."
    elif [ -d "$HERE/docker" ]; then
      note "   Docker is taken from the USB stick if it has the packages for this system. Otherwise it is"
      note "   fetched from download.docker.com, and the machine must then be online now."
    else
      note "   Docker is fetched from download.docker.com, so the machine must be online now."
    fi
    while :; do
      printf '    Type the number and press Enter (Enter alone gives 1): '
      read -r CHOICE < /dev/tty || CHOICE=
      case "$CHOICE" in
        ''|1) WAY=simple ;;
        2) WAY=docker ;;
        *) note "Type 1 or 2."; continue ;;
      esac
      break
    done
  elif [ -z "$WAY" ]; then
    sl_why_note
    WAY=simple
    note "Simple: printfarm is installed directly on the machine, without Docker."
  fi
fi

# --- 1c. move an installation from the simple way to Docker (docs/design/installer-docker.md, I5) ---------
# Asked for, never assumed: Enter alone, no keyboard and no folder next to this file all mean an ordinary update.
MOVE=no
if [ "$DEB_HERE" = yes ]; then
  MOVE=${PRINTFARM_INSTALL_MOVE:-}
  case "$MOVE" in
    ''|no|yes) ;;
    *) fail "PRINTFARM_INSTALL_MOVE must be no or yes (got: $MOVE)." ;;
  esac
  if [ -z "$BUNDLE" ]; then
    [ "$MOVE" = yes ] && fail "Moving to Docker was asked for, but the printfarm images are not next to this file." \
      "Copy the folder printfarm-docker-<version> to the USB stick, next to this file, and try again."
    MOVE=no
  elif [ -z "$MOVE" ] && [ "$HAVE_TTY" = yes ]; then
    step "printfarm is installed directly on this machine"
    note "1) Update it."
    note "2) Move it to Docker. printfarm then runs in a container, with the same printers, jobs, files,"
    note "   users and settings. Needed for automatic slicing. printfarm is away for a few minutes."
    note "   The installation that is here now is stopped and kept, so you can go back."
    while :; do
      printf '    Type the number and press Enter (Enter alone gives 1): '
      read -r CHOICE < /dev/tty || CHOICE=
      case "$CHOICE" in
        ''|1) MOVE=no ;;
        2) MOVE=yes ;;
        *) note "Type 1 or 2."; continue ;;
      esac
      break
    done
  fi
  MOVE=${MOVE:-no}
  [ "$MOVE" = yes ] && WAY=docker
fi

if [ "$WAY" = docker ]; then
  ACTION=install
  NEW=$TAG
  ENVFILE=$DDIR/printfarm.env
  ADMIN_CMD="cd $DDIR && sudo docker compose exec printfarm printfarm create-admin"
  DTMP=$(mktemp -d /tmp/printfarm-install.XXXXXX)
  trap 'rm -rf "$DTMP"' EXIT

  step "Checking the machine for Docker"
  [ "$UNFINISHED" = yes ] && note "An earlier attempt in $DDIR did not finish. It is set up again."
  [ "$SYSTEMD" = yes ] || fail "The Docker way needs systemd, and it is not running on this machine."
  NEED_DOCKER=no DREPO= CODE= DOCKER_FROM= DSET=
  if have_compose; then
    note "Docker is installed ($(docker --version 2>/dev/null)). It is used as it is."
  else
    NEED_DOCKER=yes
    OTHER=$(dpkg --get-selections docker.io docker-compose docker-compose-v2 docker-doc docker-buildx podman-docker containerd runc 2>/dev/null \
            | awk '$2 == "install" {printf "%s ", $1}')
    if [ -n "$OTHER" ] || command -v docker >/dev/null 2>&1; then
      fail "Another Docker is on this machine, without Compose v2: ${OTHER:-docker}" \
           "This file never removes programs. Remove these, or install Docker's own packages" \
           "(docs.docker.com/engine/install), and run this file again."
    fi
    OSID=$(. /etc/os-release 2>/dev/null && echo "${ID:-}")
    case "$OSID" in
      ubuntu) DREPO=ubuntu; CODE=$(. /etc/os-release && echo "${UBUNTU_CODENAME:-${VERSION_CODENAME:-}}") ;;
      debian|raspbian) DREPO=debian; CODE=$(. /etc/os-release && echo "${VERSION_CODENAME:-}") ;;
    esac
    case "$DREPO/$CODE" in
      ubuntu/noble|ubuntu/resolute|debian/bookworm|debian/trixie) ;;
      *) fail "Docker cannot be installed by this file on this system (${OSNAME:-unknown})." \
              "It can on Ubuntu 24.04 and 26.04, Debian 12 and 13, and Raspberry Pi OS 64-bit (bookworm or newer)." \
              "Install Docker yourself and run this file again: it then uses the Docker that is there." \
              "Or install printfarm without Docker: run this file again and choose Without (or Simple), or set PRINTFARM_INSTALL_WAY=simple." ;;
    esac
    DSET="$HERE/docker/$DREPO-$CODE/$ARCH"
    if [ -f "$DSET/InRelease" ]; then
      DOCKER_FROM=stick
      note "Docker is not installed. Its packages are on the USB stick ($DREPO $CODE, $ARCH). Nothing is fetched."
    else
      DOCKER_FROM=net
      [ -d "$HERE/docker" ] && note "The USB stick has Docker's packages, but not for this system ($DREPO $CODE, $ARCH)."
      note "Docker is not installed. It will be fetched from download.docker.com ($DREPO $CODE)."
    fi
  fi
  if [ "$MOVE" = no ] && command -v ss >/dev/null 2>&1 && ss -Hltn "sport = :8000" 2>/dev/null | grep -q .; then
    fail "Port 8000 is already used by another program on this machine." \
         "Stop that program, or ask whoever is helping you."
  fi
  IMG_KB=$(du -k "$BUNDLE/printfarm-$TAG-$ARCH.tar" | awk '{print $1}')
  NEED_KB=$(( IMG_KB * 3 + 500000 ))
  [ "$NEED_DOCKER" = yes ] && NEED_KB=$(( NEED_KB + 1500000 ))

  # The installation that is moved: where it is, and what it answers on. Nothing is changed here.
  if [ "$MOVE" = yes ]; then
    OLDENV=/etc/printfarm/printfarm.env
    OLDPY=/opt/printfarm/python/bin/python3
    OLDVER=$(dpkg-query -W -f '${Version}' printfarm)
    old_setting() { sed -n "s/^$1=//p" "$OLDENV" 2>/dev/null | tail -n 1; }
    ODATA=$(old_setting PRINTFARM_DATA_DIR); ODATA=${ODATA:-/var/lib/printfarm}
    OKEY=$(old_setting PRINTFARM_SECRET_KEY_FILE); OKEY=${OKEY:-$ODATA/secret.key}
    ODB=$ODATA/printfarm.sqlite3
    OPORTS=$(old_setting PRINTFARM_PORT | tr ',' ' '); OPORTS=${OPORTS:-8000}
    OPORT=${OPORTS%% *}
    [ -f "$ODB" ] && [ -x "$OLDPY" ] || fail "Cannot find the data of the printfarm that is installed ($ODB)." \
      "Update it instead: run this file again and choose 1."
    old_health() {  # the JSON from /healthz of the installed printfarm on the port in $1, or nothing
      "$OLDPY" -I -c "
import sys, urllib.request, urllib.error
try:
    print(urllib.request.urlopen('http://127.0.0.1:' + sys.argv[1] + '/healthz', timeout=4).read().decode())
except urllib.error.HTTPError as e:
    print(e.read().decode())
except Exception:
    pass" "$1" 2>/dev/null
    }
    counts() {  # "<printers> <jobs> <database version>" from the database file in $1, read only
      "$OLDPY" -I -c "
import sqlite3, sys
c = sqlite3.connect('file:' + sys.argv[1] + '?mode=ro', uri=True)
n = lambda t: c.execute('SELECT COUNT(*) FROM ' + t).fetchone()[0]
print(n('printers'), n('jobs'), c.execute('PRAGMA user_version').fetchone()[0])" "$1" 2>/dev/null
    }
    BEFORE=$(counts "$ODB")
    [ -n "$BEFORE" ] || fail "Cannot read the database of the printfarm that is installed ($ODB)."
    note "Moving printfarm $OLDVER from $ODATA: $(echo "$BEFORE" | awk '{print $1 " printers, " $2 " jobs"}')."
    # Every port printfarm answers on now is kept. The others in PRINTFARM_PORT were taken by another program.
    EXTRA_PORTS=
    for P in $OPORTS; do
      case "$P" in ''|*[!0-9]*|8000) continue ;; esac
      printf '%s' "$(old_health "$P")" | grep -q '"status"' && EXTRA_PORTS="$EXTRA_PORTS $P"
    done
    # The data is there three more times for a while: the backup, its copy in the new folder, and restored.
    DATA_KB=$(du -sk "$ODATA" 2>/dev/null | awk '{print $1}')
    NEED_KB=$(( NEED_KB + ${DATA_KB:-0} * 4 ))
    for D in "$ODATA" /opt; do
      F=$(df -Pk "$D" 2>/dev/null | awk 'NR == 2 {print $4}')
      if [ -n "$F" ] && [ "$F" -lt $(( ${DATA_KB:-0} * 3 + 200000 )) ]; then
        fail "There is too little free space on the machine to move the data ($((F / 1024)) MB free at $D, needs $(( (${DATA_KB:-0} * 3 + 200000) / 1024 )) MB)." \
             "Delete old backups under Settings › Backup, or use a larger disk."
      fi
    done
  fi
  FREE_KB=$(df -Pk /var/lib 2>/dev/null | awk 'NR == 2 {print $4}')
  if [ -n "$FREE_KB" ] && [ "$FREE_KB" -lt "$NEED_KB" ]; then
    fail "There is too little free space on the machine ($((FREE_KB / 1024)) MB, needs $((NEED_KB / 1024)) MB)." \
         "Delete something you do not need, or use a larger disk."
  fi

  step "Checking the files in $(basename "$BUNDLE")"
  check_sum() {
    WANT=$(awk -v f="$1" '$2 == f || $2 == "*" f {print $1}' "$BUNDLE/SHA256SUMS" | head -n 1)
    [ -n "$WANT" ] && [ -f "$BUNDLE/$1" ] || fail "The file $1 is missing in the folder on the USB stick." \
      "Copy the whole folder printfarm-docker-<version> to the USB stick again."
    GOT=$(sha256sum "$BUNDLE/$1" | awk '{print $1}')
    [ "$GOT" = "$WANT" ] || fail "The file $1 is damaged (the checksum does not match)." \
      "Copy the folder to the USB stick again. Eject the USB stick properly before you remove it."
  }
  for f in "printfarm-$TAG-$ARCH.tar" compose.yaml printfarm.env printfarm-update printfarm-update.path printfarm-update.service; do
    check_sum "$f"
  done
  note "Checksums OK. Version $TAG."

  # Docker's packages from the stick (I3b). The build tool has no way to check Docker's signature on Windows
  # or macOS, so it is checked here, against the key Docker documents (docs.docker.com/engine/install): the
  # signed list (InRelease) names the checksum of the package list, which names the checksum of each package.
  # Then apt is asked, without changing anything, whether the machine has everything the packages need.
  DOCKER_KEY=9DC858229FC7DD38854AE2D88D81803C0EBFCD88
  DOCKER_PKGS="containerd.io docker-ce docker-ce-cli docker-buildx-plugin docker-compose-plugin"
  if [ "$DOCKER_FROM" = stick ]; then
    step "Checking Docker's packages on the USB stick"
    AGAIN="Run the build tool (printfarm-stick) again on a machine that is online, and copy the folder docker to the USB stick."
    # Fingerprints of the keys in <keyring> that have a valid signature on <file>. Debian 12, Ubuntu and
    # Raspberry Pi OS have gpgv. Debian 13 has sqv instead.
    signers() {
      if command -v gpgv >/dev/null 2>&1; then
        gpgv --status-fd 1 --keyring "$1" "$2" 2>/dev/null | awk '$2 == "VALIDSIG" {print $NF}'
      else
        # sqv will not write over a file that exists, /dev/null included.
        rm -f "$DTMP/sqv.out"
        sqv --keyring "$1" --cleartext "$2" --output "$DTMP/sqv.out" 2>/dev/null
        rm -f "$DTMP/sqv.out"
      fi
    }
    { command -v gpgv >/dev/null 2>&1 || command -v sqv >/dev/null 2>&1; } && command -v base64 >/dev/null 2>&1 || fail \
      "The machine lacks gpgv (or sqv) or base64, which are needed to check Docker's packages." \
      "Connect the machine to the internet and run this file again without the folder docker on the USB stick."
    [ -f "$HERE/docker/docker.asc" ] && [ -f "$DSET/Packages" ] || fail "Docker's packages on the USB stick are not complete." "$AGAIN"
    grep -v -e '^-----' -e ':' -e '^=' -e '^$' "$HERE/docker/docker.asc" | base64 -d > "$DTMP/docker.gpg" 2>/dev/null || true
    head -n 1 "$DSET/InRelease" | grep -q '^-----BEGIN PGP SIGNED MESSAGE-----' \
      && signers "$DTMP/docker.gpg" "$DSET/InRelease" | grep -q -x "$DOCKER_KEY" \
      || fail "Docker's package list on the USB stick is not signed by Docker." "$AGAIN"
    WANT=$(awk -v f="stable/binary-$ARCH/Packages" '
      /^-----BEGIN PGP SIGNATURE-----/ {exit}
      /^SHA256:/ {s = 1; next}
      /^[^ ]/ {s = 0}
      s && $3 == f {print $1; exit}' "$DSET/InRelease")
    [ -n "$WANT" ] && [ "$(sha256sum "$DSET/Packages" | awk '{print $1}')" = "$WANT" ] \
      || fail "Docker's package list on the USB stick does not match its signed checksum." "$AGAIN"
    mkdir "$DTMP/debs"
    for P in $DOCKER_PKGS; do
      N=0
      for F in "$DSET/${P}"_*_"$ARCH".deb; do [ -f "$F" ] && N=$((N + 1)) && DEBF=$F; done
      [ "$N" = 1 ] || fail "Docker's package $P is missing on the USB stick, or is there more than once." "$AGAIN"
      SUM=$(sha256sum "$DEBF" | awk '{print $1}')
      awk -v b="$(basename "$DEBF")" -v s="$SUM" -v p="$P" '
        /^Package:/ {pk = $2}
        /^Filename:/ {n = split($2, a, "/"); f = a[n]}
        /^SHA256:/ {if (pk == p && f == b && $2 == s) ok = 1}
        /^$/ {pk = ""; f = ""}
        END {exit ok ? 0 : 1}' "$DSET/Packages" \
        || fail "Docker's package $(basename "$DEBF") is damaged, or is not the one in Docker's list." "$AGAIN"
      cp "$DEBF" "$DTMP/debs/"
    done
    note "Signed by Docker, and the checksums match: $(basename "$DSET/docker-ce_"*.deb | sed 's/^docker-ce_//; s/_.*//')."

    # The system's own packages that Docker needs (iptables, nftables and what they depend on), which the
    # build tool brings for Debian and Raspberry Pi OS. They are checked the same way, against the keys the
    # machine already trusts for its own packages, and only those that are not installed are taken.
    ADDED=
    if [ -f "$DSET/system/InRelease" ]; then
      SYSKEYS=
      for K in /usr/share/keyrings/debian-archive-keyring.gpg /usr/share/keyrings/debian-archive-keyring.pgp; do
        [ -f "$K" ] && SYSKEYS=$K && break
      done
      [ -n "$SYSKEYS" ] && head -n 1 "$DSET/system/InRelease" | grep -q '^-----BEGIN PGP SIGNED MESSAGE-----' \
        && [ -n "$(signers "$SYSKEYS" "$DSET/system/InRelease")" ] \
        || fail "The system packages on the USB stick are not signed by Debian's keys on this machine." "$AGAIN"
      WANT=$(awk -v f="main/binary-$ARCH/Packages.gz" '
        /^-----BEGIN PGP SIGNATURE-----/ {exit}
        /^SHA256:/ {s = 1; next}
        /^[^ ]/ {s = 0}
        s && $3 == f {print $1; exit}' "$DSET/system/InRelease")
      [ -n "$WANT" ] && [ -f "$DSET/system/Packages.gz" ] && [ "$(sha256sum "$DSET/system/Packages.gz" | awk '{print $1}')" = "$WANT" ] \
        || fail "The system package list on the USB stick does not match its signed checksum." "$AGAIN"
      gzip -dc "$DSET/system/Packages.gz" > "$DTMP/sys.Packages"
      for F in "$DSET"/system/*.deb; do
        [ -f "$F" ] || continue
        P=$(dpkg-deb -f "$F" Package 2>/dev/null)
        SUM=$(sha256sum "$F" | awk '{print $1}')
        awk -v b="$(basename "$F")" -v s="$SUM" -v p="$P" '
          /^Package:/ {pk = $2}
          /^Filename:/ {n = split($2, a, "/"); f = a[n]}
          /^SHA256:/ {if (pk == p && f == b && $2 == s) ok = 1}
          /^$/ {pk = ""; f = ""}
          END {exit ok ? 0 : 1}' "$DTMP/sys.Packages" \
          || fail "The system package $(basename "$F") is damaged, or is not the one in Debian's list." "$AGAIN"
        dpkg-query -W -f '${Status}' "$P" 2>/dev/null | grep -q "install ok installed" && continue
        cp "$F" "$DTMP/debs/"
        ADDED="$ADDED $P"
      done
      rm -f "$DTMP/sys.Packages"
      if [ -n "$ADDED" ]; then
        note "Signed by Debian. From the USB stick the machine also gets:$ADDED."
      else
        note "The machine already has the system packages that are on the USB stick."
      fi
    fi
    SIM=0
    apt-get -s --no-download --no-install-recommends install "$DTMP"/debs/*.deb > "$DTMP/sim.log" 2>&1 || SIM=1
    # What apt would add from the system's own packages, or names as not installable when it knows no source.
    MISSING=$({ awk '$1 == "Inst" {print $2}' "$DTMP/sim.log"
                sed -n 's/.*Depends: \([^ ]*\).* but it is not \(installable\|going to be installed\).*/\1/p' "$DTMP/sim.log"
              } | grep -v -x -F "$(echo "$DOCKER_PKGS$ADDED" | tr ' ' '\n')" | sort -u | tr '\n' ' ' | sed 's/ $//' || true)
    if [ -n "$MISSING" ]; then
      fail "Docker needs programs that are not on this machine: $MISSING" \
           "They are not on the USB stick. Connect the machine to the internet once and type:" \
           "    sudo apt-get install $MISSING" \
           "Then run this file again."
    fi
    if [ "$SIM" = 1 ]; then
      tail -n 15 "$DTMP/sim.log"
      fail "Docker's packages cannot be installed on this machine as it is. See the messages above."
    fi
    note "The machine has everything Docker's packages need."
  fi

  if [ "$MODE" = check ]; then
    step "The check is done"
    [ "$DOCKER_FROM" = net ] && note "Would fetch and install Docker from download.docker.com."
    [ "$DOCKER_FROM" = stick ] && note "Would install Docker from the USB stick."
    if [ "$MOVE" = yes ]; then
      note "Would set up printfarm $TAG with Docker in $DDIR, stop the printfarm that is installed now"
      note "(it is kept), take a full backup of it and restore that into the new one."
      note "Would add automatic slicing if it is on the USB stick, and ask about the full OrcaSlicer if it is there."
      exit 0
    fi
    note "Would install printfarm $TAG with Docker in $DDIR, and set the machine name to printfarm."
    note "Would ask who must log in (default: only from outside), add automatic slicing if it is on the"
    note "USB stick, and ask about the full OrcaSlicer in the browser if it is there."
    exit 0
  fi

  [ "$MOVE" = yes ] || ask_login

  # Automatic slicing, with no internet: printfarm's slicer image for this processor (slicer/) and the
  # OrcaSlicer AppImage it uses (third-party/), both put on the stick by printfarm-stick and named in slicer.txt
  # in the Docker folder (operator 2026-12-09; docs/operations/usb.md).
  step "Automatic slicing"
  SLICER=${PRINTFARM_INSTALL_SLICER:-}
  case "$SLICER" in
    ''|no|yes) ;;
    *) fail "PRINTFARM_INSTALL_SLICER must be no or yes (got: $SLICER)." ;;
  esac
  SIMAGE= STAR= APPNAME= APPSUM=
  if [ -f "$BUNDLE/slicer.txt" ]; then
    check_sum slicer.txt
    SIMAGE=$(sed -n 's/^SLICER_IMAGE=//p' "$BUNDLE/slicer.txt")
    STAR="$HERE/slicer/printfarm-slicer-${SIMAGE##*:}-$ARCH.tar"
    set -- $(sed -n "s/^APPIMAGE_$ARCH=//p" "$BUNDLE/slicer.txt")
    APPNAME=${1:-} APPSUM=${3:-}
    case "$APPNAME" in */*|.*|*..*) fail "slicer.txt names OrcaSlicer oddly ($APPNAME)." ;; esac
    SPIN=$(sed -n "s/^SLICER_IMAGE_ID_$ARCH=//p" "$BUNDLE/slicer.txt")
  fi
  if [ -z "$SIMAGE" ] || [ ! -f "$STAR" ] || [ -z "$APPNAME" ] || [ ! -f "$HERE/third-party/$APPNAME" ]; then
    [ "$SLICER" = yes ] && fail "Automatic slicing was asked for, but it is not on the USB stick." \
      "printfarm-stick puts it there (the folders slicer and third-party)."
    SLICER=no
    note "Not on the USB stick. printfarm-stick puts it there (the folders slicer and third-party),"
    note "or it can be added later (docs/operations/docker.md)."
  elif [ -z "$SLICER" ]; then
    # The stick was made with automatic slicing, so that was the choice: no question here (operator 2026-12-10,
    # A2). PRINTFARM_INSTALL_SLICER=no still leaves it out. A machine too small for it gets printfarm without it.
    SL_FREE=$(df -Pk /var/lib 2>/dev/null | awk 'NR == 2 {print $4}')
    SL_MEM=$(awk '/^MemTotal:/ {print $2}' /proc/meminfo 2>/dev/null)
    # Nothing is loaded yet, so printfarm's own need (NEED_KB, checked above) comes on top (Kvalitet, A2).
    SL_NEED=$(( 2500000 + ${NEED_KB:-0} ))
    if [ -n "$SL_FREE" ] && [ "$SL_FREE" -lt "$SL_NEED" ]; then
      SLICER=no
      note "On the USB stick, but left out: with it, printfarm needs about $((SL_NEED / 1024)) MB free, and this machine has $((SL_FREE / 1024)) MB."
      note "printfarm works without it. To add it later, free some space and run: sudo sh /media/*/*/printfarm-installer.sh --add slicing"
    elif [ -n "$SL_MEM" ] && [ "$SL_MEM" -lt 1800000 ]; then
      SLICER=no
      note "On the USB stick, but left out: slicing needs at least 2 GB of memory, and this machine has $((SL_MEM / 1024)) MB."
      note "printfarm works without it: slice in OrcaSlicer, Bambu Studio or PrusaSlicer and send the files. With more"
      note "memory later, add it with: sudo sh /media/*/*/printfarm-installer.sh --add slicing"
    else
      SLICER=yes
      note "On the USB stick: installing it (about 1.3 GB on the disk)."
      note "It can be switched off later under Settings › Features."
    fi
  fi
  if [ "$SLICER" = yes ]; then
    # printfarm-stick wrote the image's checksum next to it, and slicer.txt in the Docker folder (itself in that
    # folder's SHA256SUMS) gives OrcaSlicer's. A file that has changed since is not used.
    note "Checking the files (a minute)"
    WANT=$(sed -n 's/^SHA256: \([0-9a-f]\{64\}\) .*/\1/p' "${STAR%.tar}.txt" 2>/dev/null | head -n 1)
    [ -n "$WANT" ] && [ "$(sha256sum "$STAR" | awk '{print $1}')" = "$WANT" ] \
      || fail "slicer/$(basename "$STAR") does not match its checksum: the copy is damaged or changed." \
              "Run printfarm-stick again and copy the folder slicer to the USB stick."
    # The image must be the one this version names by its ID (slicer.txt is in the folder's SHA256SUMS), not only
    # match the text file the stick tool wrote beside it: the config blob must hash to the ID, and both the OCI index's
    # manifest and the classic manifest.json (which Docker's classic store loads from) must name that config and the
    # same layers. Docker then checks every layer against the config's diff IDs (Kvalitet L4 and round 3, L1).
    if [ -n "$SPIN" ]; then
      slicer_is_pinned "$STAR" "$SPIN" \
        || fail "slicer/$(basename "$STAR") is not the slicer image this printfarm names ($SPIN)." \
                "Run printfarm-stick again with the Docker folder of this version, and copy the folder slicer to the USB stick."
    else
      note "slicer.txt locks no image (a development build): the image is checked against the stick's own note only."
    fi
    [ "$(sha256sum "$HERE/third-party/$APPNAME" | awk '{print $1}')" = "$APPSUM" ] \
      || fail "third-party/$APPNAME does not match the checksum in slicer.txt: the copy is damaged or changed." \
              "Run printfarm-stick again and copy the folder third-party to the USB stick."
    note "Chosen: automatic slicing is added, from the USB stick. Nothing is fetched."
  else
    note "Chosen: no automatic slicing. It can be added later (docs/operations/docker.md)."
  fi

  # The full OrcaSlicer in the browser (docs/design/orca-gui.md, B4). It runs behind a gate that follows
  # printfarm's login, never on its own. The image is not ours: it comes from the USB stick, where the build
  # tool put it from its source, or Docker fetches it from that source now.
  step "The full OrcaSlicer in the browser"
  OTAR="$HERE/third-party/orcaslicer-$ARCH.tar"
  ORCA=${PRINTFARM_INSTALL_ORCA:-}
  case "$ORCA" in
    ''|no|yes) ;;
    *) fail "PRINTFARM_INSTALL_ORCA must be no or yes (got: $ORCA)." ;;
  esac
  ORCA_FROM=net
  if [ -f "$OTAR" ]; then
    ORCA_FROM=stick
    note "It is on the USB stick (third-party/orcaslicer-$ARCH.tar). Nothing is fetched."
  fi
  # E2 (operator 2026-12-10): asked only when the stick carries it. Without it on the stick it is an expert's
  # choice: PRINTFARM_INSTALL_ORCA=yes fetches it now, or it is added later (docs/operations/docker.md).
  if [ -z "$ORCA" ] && [ "$HAVE_TTY" = yes ] && [ "$ORCA_FROM" = stick ]; then
    note "OrcaSlicer itself, in the web browser, to fix a model when automatic slicing fails."
    note "It is opened from printfarm and follows printfarm's login. Whoever gets in can do anything"
    note "inside OrcaSlicer's own container, which sees only a folder it shares with printfarm."
    note "It is not part of printfarm: the image is LinuxServer.io's (about 5 GB on the disk)."
    case "$KIND" in *Raspberry*) note "On a Raspberry Pi it can be slow." ;; esac
    note "1) No."
    note "2) Yes."
    while :; do
      printf '    Type the number and press Enter (Enter alone gives 1): '
      read -r CHOICE < /dev/tty || CHOICE=
      case "$CHOICE" in
        ''|1) ORCA=no ;;
        2) ORCA=yes ;;
        *) note "Type 1 or 2."; continue ;;
      esac
      break
    done
  else
    ORCA=${ORCA:-no}
  fi
  if [ "$ORCA" = yes ] && [ "$ORCA_FROM" = stick ]; then
    # The build tool wrote the checksum next to the file. A file that has changed since is not loaded.
    WANT=$(sed -n 's/^SHA256: \([0-9a-f]\{64\}\) .*/\1/p' "$HERE/third-party/orcaslicer-$ARCH.txt" 2>/dev/null | head -n 1)
    [ -n "$WANT" ] || fail "third-party/orcaslicer-$ARCH.txt is missing or has no checksum." \
                           "Run the build tool (printfarm-stick) again and copy the folder third-party to the USB stick."
    note "Checking the file (a minute)"
    GOT=$(sha256sum "$OTAR" | awk '{print $1}')
    [ "$GOT" = "$WANT" ] || fail "third-party/orcaslicer-$ARCH.tar does not match its checksum: the copy is damaged or changed." \
                                 "Run the build tool (printfarm-stick) again and copy the folder third-party to the USB stick."
  fi
  if [ "$ORCA" = yes ]; then
    note "Chosen: the full OrcaSlicer is added, on port 8443."
  else
    note "Chosen: no OrcaSlicer in the browser. It can be added later (docs/operations/docker.md)."
  fi

  if [ "$DOCKER_FROM" = stick ]; then
    step "Installing Docker from the USB stick"
    CHANGED=yes
    export DEBIAN_FRONTEND=noninteractive
    # Not --no-download: apt then fails on local files ("Pathname to install is not absolute"). The check
    # above has shown that nothing has to be fetched.
    if ! apt-get -o DPkg::Lock::Timeout=300 -y --no-install-recommends install "$DTMP"/debs/*.deb > "$DTMP/apt.log" 2>&1; then
      tail -n 25 "$DTMP/apt.log"
      fail "Installing Docker failed. See the messages above."
    fi
  elif [ "$NEED_DOCKER" = yes ]; then
    step "Installing Docker from download.docker.com (a few minutes)"
    CHANGED=yes
    APT="apt-get -o DPkg::Lock::Timeout=300 -y"
    export DEBIAN_FRONTEND=noninteractive
    if ! { $APT update && $APT install ca-certificates curl; } > "$DTMP/apt.log" 2>&1; then
      tail -n 15 "$DTMP/apt.log"
      fail "Could not fetch packages for the machine. Is it connected to the internet?" \
           "The Docker way needs the internet this once. The simple way needs none."
    fi
    install -m 0755 -d /etc/apt/keyrings
    if ! curl -fsSL "https://download.docker.com/linux/$DREPO/gpg" -o /etc/apt/keyrings/docker.asc; then
      fail "Could not reach download.docker.com. Is the machine connected to the internet?"
    fi
    chmod a+r /etc/apt/keyrings/docker.asc
    if [ ! -f /etc/apt/sources.list.d/docker.sources ] && [ ! -f /etc/apt/sources.list.d/docker.list ]; then
      cat > /etc/apt/sources.list.d/docker.sources <<EOF
Types: deb
URIs: https://download.docker.com/linux/$DREPO
Suites: $CODE
Components: stable
Architectures: $ARCH
Signed-By: /etc/apt/keyrings/docker.asc
EOF
    fi
    if ! { $APT update && $APT install docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin; } > "$DTMP/apt.log" 2>&1; then
      tail -n 25 "$DTMP/apt.log"
      fail "Installing Docker failed. See the messages above."
    fi
  fi
  if [ "$NEED_DOCKER" = yes ]; then
    systemctl is-active --quiet docker || systemctl start docker
    i=0
    while [ $i -lt 30 ] && ! docker info >/dev/null 2>&1; do sleep 2; i=$((i + 1)); done
    have_compose && docker info >/dev/null 2>&1 || fail "Docker was installed, but does not answer." "Restart the machine and run this file again."
    note "Installed: $(docker --version)."
    [ "$DOCKER_FROM" = stick ] && note "Docker came from the USB stick, so the system does not update it. A newer stick does."
  fi

  step "Setting up printfarm $TAG in $DDIR"
  CHANGED=yes
  install -d -m 0755 "$DDIR" /media
  for f in compose.yaml printfarm-update printfarm-update.path printfarm-update.service; do
    cp "$BUNDLE/$f" "$DDIR/$f"
  done
  chmod 0755 "$DDIR/printfarm-update"
  # Which slicer belongs to this compose.yaml, pinned by its ID: --add slicing reads it, with any later installer.
  # The update helper never changes the slicer line in compose.yaml, so this stays true after updates.
  [ ! -f "$BUNDLE/slicer.txt" ] || cp "$BUNDLE/slicer.txt" "$DDIR/slicer.txt"
  if [ "$MOVE" = yes ]; then
    # The choices of the installation that is moved: who must log in, the networks and the proxy, and a slicer
    # service elsewhere. Where the data is and which ports are used is decided by compose.yaml in Docker.
    CARRY="PRINTFARM_REQUIRE_LOGIN PRINTFARM_LOCAL_NETS PRINTFARM_REMOTE_NETS PRINTFARM_COOKIE_SECURE PRINTFARM_TRUST_FORWARDED PRINTFARM_TRUSTED_PROXIES PRINTFARM_ALLOWED_HOSTS PRINTFARM_SLICER_URL PRINTFARM_SLICER_KEY"
    ( umask 077
      awk -F= -v carry=" $CARRY " '
        NR == FNR { if ($0 ~ /^[A-Z_][A-Z0-9_]*=/ && index(carry, " " $1 " ")) { if (!($1 in keep)) order[++n] = $1; keep[$1] = $0 }; next }
        $0 ~ /^[A-Z_][A-Z0-9_]*=/ && ($1 in keep) { next }
        { print }
        END { if (n) { print ""; print "# From the installation that was moved to Docker"; for (i = 1; i <= n; i++) print keep[order[i]] } }
      ' "$OLDENV" "$BUNDLE/printfarm.env" > "$ENVFILE" )
    # A slicer service on the machine itself is not reachable from the container under that address.
    if grep -q '^PRINTFARM_SLICER_URL=.*\(127\.0\.0\.1\|localhost\)' "$ENVFILE"; then
      sed -i '/^PRINTFARM_SLICER_\(URL\|KEY\)=/d' "$ENVFILE"
      note "The slicer service on this machine (PRINTFARM_SLICER_URL) is not carried over: set it again in $ENVFILE."
    fi
    LEFT=$(sed -n 's/^\([A-Z_][A-Z0-9_]*\)=.*/\1/p' "$OLDENV" | grep -v -x -F "$(echo "$CARRY PRINTFARM_DATA_DIR PRINTFARM_HOST PRINTFARM_PORT" | tr ' ' '\n')" | sort -u | tr '\n' ' ' | sed 's/ $//' || true)
    [ -n "$LEFT" ] && note "Not carried over from $OLDENV: $LEFT. See docs/operations/configuration.md."
    note "Kept from the installation that is moved: who must log in, and the network settings."
  else
    cp "$BUNDLE/printfarm.env" "$ENVFILE"
  fi
  chmod 0600 "$ENVFILE"
  if [ "$MOVE" = yes ]; then
    :
  elif grep -q '^PRINTFARM_REQUIRE_LOGIN=' "$ENVFILE"; then
    sed -i "s/^PRINTFARM_REQUIRE_LOGIN=.*/PRINTFARM_REQUIRE_LOGIN=$LOGIN/" "$ENVFILE"
  else
    printf '\nPRINTFARM_REQUIRE_LOGIN=%s\n' "$LOGIN" >> "$ENVFILE"
  fi
  ZONE=$(timedatectl show -p Timezone --value 2>/dev/null || cat /etc/timezone 2>/dev/null || true)
  case "$ZONE" in
    */*) sed -i "s|^TZ=.*|TZ=$ZONE|" "$ENVFILE" ;;
  esac
  app_dir 0750 "$DDIR/data"
  : > "$DDIR/.env"
  PROFILES=
  if [ "$SLICER" = yes ]; then
    app_dir 0750 "$DDIR/slicer-data"
    # The slicer unpacks OrcaSlicer from this file at its first start, after it has checked it (slicer/install.py).
    app_file 0640 "$HERE/third-party/$APPNAME" "$DDIR/slicer-data/$APPNAME"
    # The shared key between the app and the slicer is made here and never shown.
    KEY=$(head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n')
    sed -i '/^PRINTFARM_SLICER_\(URL\|KEY\)=/d' "$ENVFILE"
    printf '\nPRINTFARM_SLICER_URL=http://slicer:8091\nPRINTFARM_SLICER_KEY=%s\n' "$KEY" >> "$ENVFILE"
    KEY=
    PROFILES=slicer
  fi
  if [ "$ORCA" = yes ]; then
    app_dir 0750 "$DDIR/orca-gui-data" "$DDIR/orca-gate-data"
    app_dir 0770 "$DDIR/orca-exchange"
    # The key between the app and the gate is made here and never shown.
    KEY=$(head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n')
    printf '\nPRINTFARM_ORCA_GATE_KEY=%s\nPRINTFARM_ORCA_GATE_PORT=8443\nPRINTFARM_ORCA_EXCHANGE=/exchange\n' "$KEY" >> "$ENVFILE"
    KEY=
    PROFILES=${PROFILES:+$PROFILES,}orca-gui
  else
    app_dir 0770 "$DDIR/orca-exchange"  # so that Docker does not make it as root
  fi
  [ -n "${PROFILES:-}" ] && printf 'COMPOSE_PROFILES=%s\n' "$PROFILES" > "$DDIR/.env"
  # The other ports the moved installation answered on (port 80 gives the address without a port number).
  if [ "$MOVE" = yes ] && [ -n "$EXTRA_PORTS" ]; then
    if [ -f "$DDIR/compose.override.yaml" ] && ! grep -q '^# Made by printfarm-installer' "$DDIR/compose.override.yaml"; then
      note "$DDIR/compose.override.yaml is there already and is left as it is. Add these ports yourself:$EXTRA_PORTS."
    else
      { echo "# Made by printfarm-installer when this installation was moved to Docker: the other ports"
        echo "# printfarm answered on before. Docker Compose reads this file together with compose.yaml."
        echo "services:"
        echo "  printfarm:"
        echo "    ports:"
        for P in $EXTRA_PORTS; do echo "      - \"0.0.0.0:$P:8000\""; done  # IPv4 only, as compose.yaml
      } > "$DDIR/compose.override.yaml"
      note "printfarm keeps answering on port 8000 and on:$EXTRA_PORTS."
    fi
  fi

  step "Loading the printfarm image (a minute or two)"
  if ! docker load -i "$BUNDLE/printfarm-$TAG-$ARCH.tar" > "$DTMP/load.log" 2>&1; then
    tail -n 10 "$DTMP/load.log"
    fail "Could not load the printfarm image into Docker."
  fi
  if [ "$SLICER" = yes ]; then
    note "Loading the slicer image (several minutes)"
    if ! docker load -i "$STAR" > "$DTMP/load.log" 2>&1; then
      tail -n 10 "$DTMP/load.log"
      fail "Could not load the slicer image into Docker."
    fi
  fi

  if [ "$ORCA" = yes ]; then
    # A problem here never stops the installation: printfarm starts without it, and the guide says how to add it.
    if [ "$ORCA_FROM" = stick ]; then
      note "Loading the full OrcaSlicer from the USB stick (several minutes)"
      docker load -i "$OTAR" > "$DTMP/load.log" 2>&1 || ORCA=failed
    else
      note "Fetching the full OrcaSlicer from lscr.io (about 1.3 GB)"
      ( cd "$DDIR" && docker compose pull orca-gui ) > "$DTMP/load.log" 2>&1 || ORCA=failed
    fi
    if [ "$ORCA" = failed ]; then
      tail -n 5 "$DTMP/load.log" | sed 's/^/    /'
      note "The full OrcaSlicer could not be added. printfarm is installed without it."
      note "Add it later: \"The full OrcaSlicer in the browser\" in docs/operations/docker.md."
      # Without the gate the key must be off too, or the app would show a button that leads nowhere.
      sed -i 's/^PRINTFARM_ORCA_GATE_KEY=/#PRINTFARM_ORCA_GATE_KEY=/' "$ENVFILE"
      PROFILES=$(printf '%s' "$PROFILES" | sed 's/,*orca-gui//')
      if [ -n "$PROFILES" ]; then printf 'COMPOSE_PROFILES=%s\n' "$PROFILES" > "$DDIR/.env"; else : > "$DDIR/.env"; fi
    fi
  fi

  # --- the move: everything in Docker is in place, and the installed printfarm has not been touched yet ---
  give_up() { fail "$@"; }
  if [ "$MOVE" = yes ]; then
    step "Checking that the new printfarm can read the data"
    IMG_DB=$(docker run --rm --network none --entrypoint /opt/printfarm/python/bin/python3 "printfarm:$TAG" \
               -I -c "from app.db import SCHEMA; print(len(SCHEMA))" 2>/dev/null | tr -d '\r')
    OLD_DB=$(echo "$BEFORE" | awk '{print $3}')
    case "$IMG_DB" in
      ''|*[!0-9]*) fail "The printfarm image does not answer." "The installed printfarm has not been touched." ;;
    esac
    [ "$OLD_DB" -le "$IMG_DB" ] || fail "The printfarm on the USB stick ($TAG) is older than the one installed ($OLDVER)." \
      "Its data cannot be read by an older version. Use a newer printfarm-docker folder." \
      "The installed printfarm has not been touched."
    note "OK."

    if systemctl is-active --quiet printfarm; then
      step "Waiting until no printer is starting a job"
      waited=0
      while :; do
        N=$(printf '%s' "$(old_health "$OPORT")" | sed -n 's/.*"starting": *\([0-9][0-9]*\).*/\1/p')
        if [ -z "$N" ]; then
          note "Cannot see whether a printer is starting a job (version $OLDVER does not report it)."
          note "Prints in progress continue on the printers. Make sure no job is started in the next few minutes."
          [ "$HAVE_TTY" = yes ] || fail "Needs confirmation, but cannot read from the keyboard." "Run the line in a Terminal window."
          printf '    Press Enter to continue, or Ctrl-C to cancel: '
          read -r _ < /dev/tty || true
          break
        fi
        [ "$N" = 0 ] && { note "No start in progress. Prints in progress continue on the printers."; break; }
        [ "$waited" -ge 300 ] && fail "A printer has been starting a job for more than 5 minutes." \
          "Look in printfarm to see what is happening, and try again when the start is done." \
          "The installed printfarm has not been touched."
        note "$N printer(s) starting a job. Waiting ..."
        sleep 10
        waited=$((waited + 10))
      done
    fi

    # From here the installed printfarm is stopped. Whatever goes wrong, it is started again as it was.
    WAS_ENABLED=no UPD_ENABLED=no
    systemctl is-enabled --quiet printfarm 2>/dev/null && WAS_ENABLED=yes
    systemctl is-enabled --quiet printfarm-updater.path 2>/dev/null && UPD_ENABLED=yes
    give_up() {
      step "Going back to printfarm as it was"
      ( cd "$DDIR" && docker compose down ) > /dev/null 2>&1 || true
      [ "$WAS_ENABLED" = yes ] && systemctl enable printfarm > /dev/null 2>&1
      [ "$UPD_ENABLED" = yes ] && systemctl enable --now printfarm-updater.path > /dev/null 2>&1
      systemctl start printfarm > /dev/null 2>&1
      i=0 BACK=no
      while [ $i -lt 60 ]; do
        printf '%s' "$(old_health "$OPORT")" | grep -q '"status"' && { BACK=yes; break; }
        sleep 2
        i=$((i + 1))
      done
      if [ "$BACK" = yes ]; then
        note "printfarm $OLDVER is running again, with its data as it was. Nothing was moved."
      else
        note "printfarm $OLDVER was started again, but does not answer yet. Its data is as it was."
        note "Look at it with: sudo systemctl status printfarm"
      fi
      fail "$@"
    }

    step "Stopping printfarm $OLDVER (it is kept, not removed)"
    CHANGED=yes
    systemctl stop printfarm-updater.path > /dev/null 2>&1 || true
    systemctl stop printfarm || give_up "Could not stop printfarm."
    systemctl disable printfarm > /dev/null 2>&1 || true
    systemctl disable printfarm-updater.path > /dev/null 2>&1 || true
    BEFORE=$(counts "$ODB")
    [ -n "$BEFORE" ] || give_up "Cannot read the database after printfarm was stopped ($ODB)."

    step "Taking a full backup"
    OUT=$(printfarm backup 2>&1) || { printf '%s\n' "$OUT" | sed 's/^/    /'; give_up "The backup failed. See the message above."; }
    # "Backup: <file>" in English, and another word in front in versions before 1.0.
    BFILE=$(printf '%s\n' "$OUT" | sed -n 's|^[^/]*: \(/.*\.zip\)$|\1|p' | tail -n 1)
    [ -n "$BFILE" ] && [ -f "$BFILE" ] || give_up "The backup was not written."
    BNAME=$(basename "$BFILE")
    printfarm backup-scan "$(dirname "$BFILE")" 2>/dev/null | cut -f1 | grep -q -x -F "$BFILE" \
      || give_up "The backup cannot be read back ($BFILE)."
    note "Backup: $BFILE ($(( $(du -k "$BFILE" | awk '{print $1}') / 1024 + 1 )) MB), checked."
    if cp "$BFILE" "$HERE/$BNAME.part" 2>/dev/null && mv "$HERE/$BNAME.part" "$HERE/$BNAME"; then
      note "A copy is on the USB stick: $BNAME"
    else
      rm -f "${HERE:?}/${BNAME:?}.part"
      note "Could not put a copy on the USB stick (too little space, or it cannot be written to)."
      note "The backup is on the machine, and the data of the earlier installation stays where it is."
    fi

    step "Restoring the backup into the new printfarm"
    app_dir 0750 "$DDIR/data/backups"
    cp "$BFILE" "$DDIR/data/backups/$BNAME" && chown 10001:10001 "$DDIR/data/backups/$BNAME" && chmod 0640 "$DDIR/data/backups/$BNAME" \
      || give_up "Could not copy the backup to $DDIR/data/backups."
    # The same key, so that the printers' access codes can be read. It is copied as a file and never shown.
    if [ -f "$OKEY" ]; then
      cp "$OKEY" "$DDIR/data/secret.key" && chown 10001:10001 "$DDIR/data/secret.key" && chmod 0600 "$DDIR/data/secret.key" \
        || give_up "Could not copy the key to $DDIR/data."
    fi
    RC=$(mktemp)
    { ( cd "$DDIR" && docker compose run --rm --no-deps -T --entrypoint printfarm printfarm restore --yes "/data/backups/$BNAME" ) 2>&1
      echo $? > "$RC"; } | grep -v -e '^ *Network ' -e '^ *Container ' | tee "$DTMP/restore.log" | sed 's/^/    /'
    rc=$(cat "$RC"); rm -f "${RC:?}"
    [ "$rc" = 0 ] || give_up "The backup could not be restored into the new printfarm. See the message above."
    grep -q "must be entered again" "$DTMP/restore.log" && NOKEY=yes
    AFTER=$( ( cd "$DDIR" && docker compose run --rm --no-deps -T --entrypoint /opt/printfarm/python/bin/python3 printfarm -I -c "
import sqlite3
c = sqlite3.connect('file:/data/printfarm.sqlite3?mode=ro', uri=True)
n = lambda t: c.execute('SELECT COUNT(*) FROM ' + t).fetchone()[0]
print(n('printers'), n('jobs'))" ) 2>/dev/null | tr -d '\r' | tail -n 1)
    WANT=$(echo "$BEFORE" | awk '{print $1 " " $2}')
    [ "$AFTER" = "$WANT" ] || give_up "The new printfarm does not have the same data (printers and jobs: $WANT before, ${AFTER:-nothing} after)."
    note "The same number of printers and jobs as before: $(echo "$WANT" | awk '{print $1 " printers, " $2 " jobs"}')."
  fi

  step "Starting printfarm"
  if ! ( cd "$DDIR" && docker compose up -d ) > "$DTMP/up.log" 2>&1; then
    tail -n 15 "$DTMP/up.log"
    give_up "Docker could not start printfarm. See the messages above."
  fi
  i=0 OK=no
  while [ $i -lt 90 ]; do
    CID=$(cd "$DDIR" && docker compose ps -q printfarm 2>/dev/null)
    [ -n "$CID" ] && [ "$(docker inspect -f '{{.State.Health.Status}}' "$CID" 2>/dev/null)" = healthy ] && { OK=yes; break; }
    sleep 2
    i=$((i + 1))
  done
  if [ "$OK" = no ]; then
    ( cd "$DDIR" && docker compose logs --tail 20 printfarm ) 2>/dev/null | sed 's/^/    /'
    [ "$MOVE" = yes ] && give_up "The new printfarm in Docker does not answer. See the messages above."
    fail "printfarm is installed, but does not answer." "Restart the machine and try the address again." \
         "If it still does not work: send the file $LOGCOPY to whoever is helping you."
  fi
  note "printfarm answers."
  date '+%Y-%m-%d %H:%M' > "$DDIR/.installed"
  if ( cd "$DDIR" && ./printfarm-update install ) >/dev/null 2>&1; then
    note "Updates from Settings › Update are set up."
  else
    note "Could not set up the update helper. Do it later: sudo $DDIR/printfarm-update install"
  fi

  if [ -n "$ADMIN" ]; then
    if [ -n "${PRINTFARM_ADMIN_PASSWORD:-}" ]; then
      step "Making the administrator \"$ADMIN\""
      ( cd "$DDIR" && docker compose exec -T -e PRINTFARM_ADMIN_PASSWORD printfarm printfarm create-admin --username "$ADMIN" ) && ADMIN_OK=yes
    elif [ "$HAVE_TTY" = yes ]; then
      step "Making the administrator \"$ADMIN\""
      note "Choose a password of at least 10 characters. Nothing is shown while you type."
      tries=0
      while [ "$tries" -lt 3 ]; do
        if ( cd "$DDIR" && docker compose exec printfarm printfarm create-admin --username "$ADMIN" < /dev/tty ); then ADMIN_OK=yes; break; fi
        tries=$((tries + 1))
        [ "$tries" -lt 3 ] && note "Try again."
      done
    fi
  fi

  [ "$MOVE" = yes ] || set_name

  if [ "$MOVE" = yes ]; then
    echo
    echo "  ================================================================"
    echo "    Done! printfarm $TAG is running in Docker, with the data from"
    echo "    printfarm $OLDVER: $(echo "$WANT" | awk '{print $1 " printers and " $2 " jobs"}')."
    echo
    echo "    The address is the same as before, and so are the users."
    echo
    # shellcheck disable=SC2086
    show_addresses 8000 $EXTRA_PORTS
    [ "${NOKEY:-no}" = yes ] && { echo "    The printers' access codes must be entered again under Settings › Printers."; echo; }
    [ "$SLICER" = yes ] && { echo "    Automatic slicing is on. The first start of the slicer takes a few minutes."; echo; }
    if [ "$ORCA" = yes ]; then
      echo "    The full OrcaSlicer is on. Open it with \"Open OrcaSlicer\" on the Files page."
      echo
    fi
    echo "    printfarm is now in $DDIR. Keep that folder: it holds the data."
    echo "    Settings: $ENVFILE. Updates: Settings › Update, as before."
    echo
    echo "    The earlier installation is stopped and kept, with its data in $ODATA."
    echo "    To go back to it:"
    echo "        cd $DDIR && sudo docker compose down"
    echo "        sudo systemctl enable --now printfarm"
    echo "    When you are sure you do not need it:"
    echo "        sudo apt-get remove printfarm"
    echo "    Its data stays in $ODATA until you delete that folder yourself."
    echo
    echo "    You can remove the USB stick now."
    echo "  ================================================================"
    echo
    exit 0
  fi
  echo
  echo "  ================================================================"
  echo "    Done! printfarm $TAG is running in Docker."
  echo
  show_addresses 8000
  login_result
  [ "$SLICER" = yes ] && { echo "    Automatic slicing is on. The first start of the slicer takes a few minutes."; echo; }
  if [ "$ORCA" = yes ]; then
    echo "    The full OrcaSlicer is on. Open it with \"Open OrcaSlicer\" on the Files page."
    echo "    It answers on port 8443 with its own certificate: the browser warns the first time."
    echo
  fi
  echo "    printfarm is in $DDIR. Keep that folder: it holds the data."
  echo "    To move an existing printfarm here: restore its backup under Settings › Backup."
  echo
  echo "    Write down the address. You can remove the USB stick now."
  echo "  ================================================================"
  echo
  exit 0
fi

# --- 2. the package from the file ------------------------------------------------------------------------
step "Unpacking printfarm $VERSION"
SKIP=$(awk '/^__PAYLOAD_BELOW__$/ { print NR + 1; exit }' "$SELF")
[ -n "$SKIP" ] || fail "The installer is incomplete." "Download it again and copy it to the USB stick again."
TMP=$(mktemp -d /tmp/printfarm-install.XXXXXX)
trap 'rm -rf "$TMP"' EXIT
chmod 0755 "$TMP"
if ! tail -n +"$SKIP" "$SELF" | tar -xf - -C "$TMP" "$DEB" 2>/dev/null || [ ! -f "$TMP/$DEB" ]; then
  fail "Could not unpack the installer." "The file may be damaged. Download it again and copy it to the USB stick again."
fi
chmod 0644 "$TMP/$DEB"
GOT=$(sha256sum "$TMP/$DEB" | awk '{print $1}')
[ "$GOT" = "$SHA" ] || fail "The installer is damaged (the checksum does not match)." \
  "Download it again and copy it to the USB stick again. Eject the USB stick properly before you remove it."
NEW=$(dpkg-deb -f "$TMP/$DEB" Version)
note "Checksum OK."

# glibc and space
NEED_LIBC=$(dpkg-deb -f "$TMP/$DEB" Depends | sed -n 's/.*libc6 (>= \([^)]*\)).*/\1/p')
HAVE_LIBC=$(dpkg-query -W -f '${Version}' libc6 2>/dev/null || echo 0)
if [ -n "$NEED_LIBC" ] && ! dpkg --compare-versions "$HAVE_LIBC" ge "$NEED_LIBC"; then
  fail "The operating system is too old (libc6 $HAVE_LIBC, needs $NEED_LIBC)." \
       "Use Ubuntu 24.04 or 26.04, Debian 12 or 13, or Raspberry Pi OS (64-bit) bookworm or newer."
fi
# adduser is on every system the installer supports, but a trimmed one may lack it, and a machine that is never
# online cannot fetch it. Its package (one small file for every processor) can lie beside the installer on the
# stick; it is installed from there with dpkg, which fetches nothing.
if ! command -v adduser >/dev/null 2>&1; then
  ADDUSER_DEB=
  for f in "$(dirname "$SELF")"/adduser_*_all.deb; do
    [ -f "$f" ] || continue
    # Only adduser's own package for every processor, named as Debian names it (Kvalitet L7).
    [ "$(dpkg-deb -f "$f" Package 2>/dev/null)" = adduser ] && [ "$(dpkg-deb -f "$f" Architecture 2>/dev/null)" = all ] \
      && [ "$(basename "$f")" = "adduser_$(dpkg-deb -f "$f" Version 2>/dev/null | sed 's/^[0-9]*://')_all.deb" ] && ADDUSER_DEB=$f
  done
  if [ -z "$ADDUSER_DEB" ]; then
    fail "The program adduser is missing on the machine. printfarm needs it to make its own user." \
         "On a machine with internet: sudo apt install adduser" \
         "Without internet: on any machine with internet, download adduser for this system (Debian or Ubuntu," \
         "the same version) from packages.debian.org or packages.ubuntu.com, or with: apt download adduser" \
         "Put the file (adduser_<version>_all.deb) next to printfarm-installer.sh on the USB stick, and run the line again."
  fi
  # It is installed as root, so it must be the package the system's own package lists name. apt checked those lists'
  # signatures against the system's key when it fetched them (Kvalitet L7).
  ASUM=$(sha256sum "$ADDUSER_DEB" | awk '{print $1}')
  AVER=$(dpkg-deb -f "$ADDUSER_DEB" Version)
  LISTED=no
  APT_LISTS=/var/lib/apt/lists
  if ls "$APT_LISTS"/*_Packages >/dev/null 2>&1; then
    if awk -v v="$AVER" -v h="$ASUM" '/^Package:/ {p = $2} /^Version:/ {ver = $2} /^SHA256:/ {if (p == "adduser" && ver == v && $2 == h) f = 1}
                                     END {exit f ? 0 : 1}' "$APT_LISTS"/*_Packages; then
      LISTED=yes
      note "$(basename "$ADDUSER_DEB") matches this system's package list."
    else
      # Which version fits, so the right one can be fetched (Kvalitet round 3, L2)
      FITS=$(awk '/^Package:/ {p = $2} /^Version:/ {if (p == "adduser") print $2}' "$APT_LISTS"/*_Packages | sort -u | tr '\n' ' ')
      fail "$(basename "$ADDUSER_DEB") is not the adduser this system's package lists name (version $AVER, checksum $ASUM)." \
           "This system's lists name adduser ${FITS:-in no version}. Download that version: packages.debian.org or" \
           "snapshot.debian.org (Debian, Raspberry Pi OS), launchpad.net/ubuntu/+source/adduser (Ubuntu)," \
           "put it next to the installer, and run the line again."
    fi
  fi
  if [ "$LISTED" = no ]; then
    note "This system has no package lists to check $(basename "$ADDUSER_DEB") against."
    note "Its SHA256 is: $ASUM"
    note "Compare it with the one on packages.debian.org or packages.ubuntu.com for that version."
    if [ -n "${PRINTFARM_INSTALL_ADDUSER_SHA256:-}" ]; then
      [ "$PRINTFARM_INSTALL_ADDUSER_SHA256" = "$ASUM" ] || fail "PRINTFARM_INSTALL_ADDUSER_SHA256 does not match $(basename "$ADDUSER_DEB")."
    elif [ "$MODE" = check ]; then
      note "Would ask whether to install it, showing this checksum."
    elif [ "$HAVE_TTY" = yes ]; then
      printf '    Install it? Type y and press Enter if the checksum is the right one (Enter alone gives no): '
      read -r ANSWER < /dev/tty || ANSWER=
      case "$ANSWER" in y|Y|yes) ;; *) fail "adduser was not installed, so printfarm was not either." ;; esac
    else
      fail "Cannot ask (no keyboard), and $(basename "$ADDUSER_DEB") cannot be checked here." \
           "Give its SHA256 in PRINTFARM_INSTALL_ADDUSER_SHA256 to install it without a keyboard."
    fi
  fi
  if [ "$MODE" = check ]; then
    note "Would install adduser from $(basename "$ADDUSER_DEB") next to the installer."
  else
    note "adduser is missing: installing it from $(basename "$ADDUSER_DEB") next to the installer."
    CHANGED=yes
    if ! dpkg -i "$ADDUSER_DEB" > "$TMP/adduser.log" 2>&1 || ! command -v adduser >/dev/null 2>&1; then
      tail -n 15 "$TMP/adduser.log" | sed 's/^/    /'
      fail "Could not install $(basename "$ADDUSER_DEB"). The lines above say why." \
           "It may be for another system version: download the one for this system and run the line again."
    fi
  fi
fi
NEED_KB=$(( $(dpkg-deb -f "$TMP/$DEB" Installed-Size) + 300000 ))
FREE_KB=$(df -Pk /opt 2>/dev/null | awk 'NR == 2 {print $4}')
if [ -n "$FREE_KB" ] && [ "$FREE_KB" -lt "$NEED_KB" ]; then
  fail "There is too little free space on the machine ($((FREE_KB / 1024)) MB, needs $((NEED_KB / 1024)) MB)." \
       "Delete something you do not need, or use a larger memory card or disk."
fi

# --- 3. new install or update ----------------------------------------------------------------------------
step "Looking for an existing printfarm"
OLD=
if dpkg-query -W -f '${Status}' printfarm 2>/dev/null | grep -q "install ok installed"; then
  OLD=$(dpkg-query -W -f '${Version}' printfarm)
fi
PORT=8000
if [ -f /etc/printfarm/printfarm.env ]; then
  P=$(sed -n 's/^PRINTFARM_PORT=//p' /etc/printfarm/printfarm.env | tail -n 1)
  P=${P%%,*}
  [ -n "$P" ] && PORT=$P
fi

health() {  # prints the JSON from /healthz on the port in $1 (default: the first port), or nothing
  /opt/printfarm/python/bin/python3 -I -c "
import json, sys, urllib.request, urllib.error
try:
    r = urllib.request.urlopen('http://127.0.0.1:${1:-$PORT}/healthz', timeout=4); print(r.read().decode())
except urllib.error.HTTPError as e:
    print(e.read().decode())
except Exception:
    pass" 2>/dev/null
}

if [ -z "$OLD" ]; then
  ACTION=install
  note "Not installed. Installing printfarm $NEW."
  if command -v ss >/dev/null 2>&1 && ss -Hltn "sport = :8000" 2>/dev/null | grep -q .; then
    fail "Port 8000 is already used by another program on this machine." \
         "Is printfarm already running in Docker here? Then update it with Docker, not with this file." \
         "See docs/operations/docker.md, or ask whoever is helping you."
  fi
elif dpkg --compare-versions "$OLD" lt "$NEW"; then
  ACTION=upgrade
  note "Installed: $OLD. Updating to $NEW. Data and settings are kept."
elif dpkg --compare-versions "$OLD" eq "$NEW"; then
  ACTION=same
  note "printfarm $NEW is already installed."
else
  fail "A newer printfarm is installed ($OLD). This file has $NEW." \
       "Use a newer installer. Going back to an older version is done by hand (docs/operations/deb.md)."
fi

# Update: never in the middle of a transfer or the start of a job (docs/requirements.md, app/web/app.py healthz).
if [ "$ACTION" = upgrade ] && [ "$SYSTEMD" = yes ] && systemctl is-active --quiet printfarm; then
  step "Waiting until no printer is starting a job"
  waited=0
  while :; do
    H=$(health)
    N=$(printf '%s' "$H" | sed -n 's/.*"starting": *\([0-9][0-9]*\).*/\1/p')
    if [ -z "$N" ]; then
      note "Cannot see whether a printer is starting a job (version $OLD does not report it)."
      note "Prints in progress continue on the printers. Make sure no job is started in the next few minutes."
      if [ "$MODE" = install ]; then
        if ! ( : < /dev/tty ) 2>/dev/null; then
          fail "Needs confirmation, but cannot read from the keyboard." "Run the line in a Terminal window."
        fi
        printf '    Press Enter to continue, or Ctrl-C to cancel: '
        read -r _ < /dev/tty || true
      fi
      break
    fi
    [ "$N" = 0 ] && { note "No start in progress. Prints in progress continue on the printers."; break; }
    [ "$waited" -ge 300 ] && fail "A printer has been starting a job for more than 5 minutes." \
      "Look in printfarm to see what is happening, and try again when the start is done."
    note "$N printer(s) starting a job. Waiting ..."
    sleep 10
    waited=$((waited + 10))
  done
fi

if [ "$MODE" = check ]; then
  step "The check is done"
  case "$ACTION" in
    install) note "Would install printfarm $NEW and set the machine name to printfarm."
             note "Would ask who must log in (default: only from outside) and make the first administrator." ;;
    upgrade) note "Would update from $OLD to $NEW." ;;
    same) note "Would restart printfarm and show the address." ;;
  esac
  exit 0
fi

# --- 3b. who must log in, new install only (operator 2026-12-06, docs/design/installer-docker.md) ----------
# Asked before anything is changed. The answer is written to printfarm.env after the package is in place, and
# the administrator is made with "printfarm create-admin", which asks for the password itself, without echo.
# Without a keyboard: PRINTFARM_INSTALL_LOGIN (off, remote or all), PRINTFARM_INSTALL_ADMIN and
# PRINTFARM_ADMIN_PASSWORD. An update asks nothing and keeps what is there.
if [ "$ACTION" = install ]; then
  ask_login
fi

# --- 4. machine name (new install only) ------------------------------------------------------------------
if [ "$ACTION" = install ]; then
  set_name
fi

# --- 5. install ------------------------------------------------------------------------------------------
if [ "$ACTION" = same ]; then
  step "Restarting printfarm"
  [ "$SYSTEMD" = yes ] && systemctl restart printfarm
else
  step "Installing printfarm $NEW (1 to 3 minutes)"
  CHANGED=yes
  # dpkg -i: never fetches anything from the network. force-confold: your settings in /etc/printfarm are kept.
  # If automatic updates hold the lock, we wait up to 5 minutes.
  waited=0
  while :; do
    if DEBIAN_FRONTEND=noninteractive dpkg -i --force-confold "$TMP/$DEB" > "$TMP/apt.log" 2>&1; then break; fi
    if grep -qi "lock" "$TMP/apt.log" && [ "$waited" -lt 300 ]; then
      [ "$waited" = 0 ] && note "The machine is installing other updates. Waiting ..."
      sleep 10
      waited=$((waited + 10))
      continue
    fi
    tail -n 25 "$TMP/apt.log"
    grep -qi "lock" "$TMP/apt.log" && fail "The machine is installing other updates." "Wait 10 minutes and try again."
    fail "Installing the package failed. See the messages above."
  done
  note "Installed."
fi

# The login choice goes into printfarm.env before the app is used (new install only).
if [ "$ACTION" = install ] && [ -n "$LOGIN" ] && [ -f "$ENVFILE" ]; then
  if grep -q '^PRINTFARM_REQUIRE_LOGIN=' "$ENVFILE"; then
    sed -i "s/^PRINTFARM_REQUIRE_LOGIN=.*/PRINTFARM_REQUIRE_LOGIN=$LOGIN/" "$ENVFILE"
  else
    printf '\nPRINTFARM_REQUIRE_LOGIN=%s\n' "$LOGIN" >> "$ENVFILE"
  fi
  [ "$SYSTEMD" = yes ] && systemctl restart printfarm
fi

# --- 6. is it running? -----------------------------------------------------------------------------------
wait_up() {
  [ "$SYSTEMD" = yes ] || return 0
  step "Waiting for printfarm to answer"
  i=0 OK=no
  while [ $i -lt 60 ]; do
    if printf '%s' "$(health)" | grep -q '"status": *"ok"'; then OK=yes; break; fi
    sleep 2
    i=$((i + 1))
  done
  if [ "$OK" = no ]; then
    journalctl -u printfarm -n 20 --no-pager 2>/dev/null | sed 's/^/    /'
    fail "printfarm is installed, but does not answer." "Restart the machine and try the address again." \
         "If it still does not work: send the file $LOGCOPY to whoever is helping you."
  fi
}
wait_up

# --- 6b. backup from the USB stick, new install only (operator 2026-12-06) -------------------------------
# Backups (.zip from Settings › Backup or "sudo printfarm backup") right next to this file are shown in a
# numbered list. The chosen one is checked and restored with "printfarm restore". On an update they are not
# touched, so an old backup never replaces a farm in operation.
NOKEY=no
if [ "$ACTION" = install ]; then
  USBDIR=$(cd "$(dirname "$SELF")" && pwd)
  LIST=$(cd /opt/printfarm && /opt/printfarm/python/bin/python3 -I -m app.cli backup-scan "$USBDIR" 2>/dev/null)
  if [ -n "$LIST" ]; then
    step "Found a printfarm backup on the USB stick"
    if ! ( : < /dev/tty ) 2>/dev/null; then
      note "Cannot ask which backup to restore (no keyboard). Starting with an empty printfarm."
      note "Restore the backup later: sudo printfarm restore <file>"
      LIST=
    fi
  fi
  DATA=$(sed -n 's/^PRINTFARM_DATA_DIR=//p' /etc/printfarm/printfarm.env 2>/dev/null | tail -n 1)
  DATA=${DATA:-/var/lib/printfarm}
  TAB=$(printf '\t')
  while [ -n "$LIST" ]; do
    note "Do you want to move an existing printfarm here? Choose the backup to restore:"
    # backup-scan (from the version just installed) answers yes/no for "has the key" and "has the file archive".
    printf '%s\n' "$LIST" | awk -F "$TAB" '{
      n = split($1, part, "/")
      extra = ($5 == "no") ? ", without key" : ""; files = ($6 == "no") ? ", without file archive" : ""
      printf "      %d) %s   %s printers, %s jobs%s%s   (%s)\n", NR, $2, $3, $4, files, extra, part[n] }'
    note "  0) Do not restore anything. Start with an empty printfarm."
    printf '    Type the number and press Enter: '
    read -r CHOICE < /dev/tty || CHOICE=0
    case "$CHOICE" in
      0) note "Starting with an empty printfarm."; break ;;
      ''|*[!0-9]*) note "Type a number only."; continue ;;
    esac
    LINE=$(printf '%s\n' "$LIST" | sed -n "${CHOICE}p")
    [ -n "$LINE" ] || { note "There is no number $CHOICE."; continue; }
    SRC=$(printf '%s' "$LINE" | cut -f1)
    WHEN=$(printf '%s' "$LINE" | cut -f2)
    # The service user cannot read the USB stick, so the backup is put in the data folder first (and stays there).
    DEST="$DATA/backups/from-usb-$(basename "$SRC")"
    install -d -o printfarm -g printfarm -m 0750 "$DATA/backups"
    if ! cp "$SRC" "$DEST.part" 2>/dev/null; then
      rm -f "$DEST.part"
      note "Could not copy the file from the USB stick (too little space, or the stick was removed). Choose again, or 0."
      continue
    fi
    mv "$DEST.part" "$DEST"
    chown printfarm:printfarm "$DEST"
    chmod 0640 "$DEST"
    step "Restoring the backup from $WHEN"
    [ "$SYSTEMD" = yes ] && systemctl stop printfarm
    # The passphrase (if the backup has the key) is asked for directly in Terminal, without echo.
    RC=$(mktemp)
    { printfarm restore --yes "$DEST" 2>&1; echo $? > "$RC"; } | tee "$TMP/restore.log" | sed 's/^/    /'
    rc=$(cat "$RC"); rm -f "$RC"
    [ "$SYSTEMD" = yes ] && systemctl start printfarm
    if [ "$rc" = 0 ]; then
      RESTORED=$WHEN
      # The restore warning when the access codes cannot be read (app/cli.py backup_cli).
      grep -q "must be entered again" "$TMP/restore.log" && NOKEY=yes
      wait_up
      break
    fi
    wait_up
    note "The backup was not restored (see the message above). printfarm is still empty."
    note "Choose again (for example if the passphrase was wrong), or 0."
  done
fi

# --- 6c. the first administrator, new install only -------------------------------------------------------
# After a restore the users come from the backup, so none is made here.
if [ "$ACTION" = install ] && [ -n "$ADMIN" ] && [ -z "$RESTORED" ]; then
  if [ "$HAVE_TTY" = yes ] || [ -n "${PRINTFARM_ADMIN_PASSWORD:-}" ]; then
    step "Making the administrator \"$ADMIN\""
    [ -z "${PRINTFARM_ADMIN_PASSWORD:-}" ] && note "Choose a password of at least 10 characters. Nothing is shown while you type."
    tries=0
    while [ "$tries" -lt 3 ]; do
      if printfarm create-admin --username "$ADMIN"; then ADMIN_OK=yes; break; fi
      tries=$((tries + 1))
      [ "$tries" -lt 3 ] && note "Try again."
    done
  fi
fi

# --- 7. the address --------------------------------------------------------------------------------------
# Port 80 gives the address without a port number, but only if printfarm is the one answering there (app/serve.py).
NAME_OK=no
if [ "$(hostname)" = printfarm ] && [ "$SYSTEMD" = yes ] && systemctl is-active --quiet avahi-daemon; then NAME_OK=yes; fi

echo
echo "  ================================================================"
if [ "$SYSTEMD" = yes ]; then echo "    Done! printfarm $NEW is running."; else echo "    Done! printfarm $NEW is installed (start it by hand: systemd is missing)."; fi
echo
# shellcheck disable=SC2046
show_addresses $(sed -n 's/^PRINTFARM_PORT=//p' "$ENVFILE" 2>/dev/null | tail -n 1 | tr ',' ' ' | grep . || echo 8000)
if [ -n "$RESTORED" ]; then
  echo "    The backup from $RESTORED has been restored."
  [ "$NOKEY" = yes ] && echo "    The printers' access codes must be entered again under Settings › Printers."
  echo
fi
if [ "$ACTION" = install ] && [ -n "$LOGIN" ]; then
  login_result
fi
echo "    Write down the address. You can remove the USB stick now."
echo "  ================================================================"
echo
[ "$NAME_OK" = no ] && [ "$ACTION" = install ] && note "(printfarm.local does not work on this machine because avahi is missing. Use the IP address.)"
exit 0
__PAYLOAD_BELOW__
