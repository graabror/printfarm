#!/bin/sh
# printfarm @VERSION@ without Docker: install and update the .deb (packaging/usb, docs/operations/deb.md).
#
#   sudo sh /media/*/*/printfarm-deb-installer.sh      install or update
#   sudo sh printfarm-deb-installer.sh --check         check only, changes nothing
#   sh printfarm-deb-installer.sh --help
#
# The file carries the .deb packages for amd64 (PC) and arm64 (Raspberry Pi 4 and 5) after the line __PAYLOAD_BELOW__.
# It fetches nothing from the network. Data in /var/lib/printfarm is never touched: the app takes its own copy before
# it updates the database (docs/operations/update.md). printfarm in Docker has its own installer,
# printfarm-install-linux.sh, which also moves an installation made with this file to Docker when that is asked for.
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
for a in "$@"; do
  case "$a" in
    --check) MODE=check ;;
    --help|-h) MODE=help ;;
    --add|--add=*)
      echo "STOP: add-ons are for printfarm in Docker: sudo sh printfarm-install-linux.sh --add slicer"
      exit 1 ;;
  esac
done

if [ "$MODE" = help ]; then
  cat <<EOF
printfarm $VERSION without Docker: the .deb

  sudo sh /media/*/*/printfarm-deb-installer.sh  install or update printfarm
  sudo sh printfarm-deb-installer.sh --check     check the machine only, changes nothing

Works on Raspberry Pi OS (64-bit), Ubuntu and Debian. It fetches nothing from the network.
printfarm in Docker, with automatic slicing as an add-on: printfarm-install-linux.sh (docs/operations/install-linux.md).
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
            echo "      cp /media/*/*/printfarm-deb-installer.sh ~ && su -c \"sh \$HOME/printfarm-deb-installer.sh\"" ;;
          *)
            echo "    With the root password instead (Debian installed with a root password): copy the file to your"
            echo "    home folder by hand, as printfarm-deb-installer.sh, and run:"
            echo "      su -c \"sh \$HOME/printfarm-deb-installer.sh\"" ;;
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
    echo "Your password will not appear as you type. Press Enter when finished."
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
echo "printfarm $VERSION without Docker: install the .deb ($(date '+%Y-%m-%d %H:%M'))"
[ "$MODE" = check ] && echo "Check only (--check): nothing is changed."

# "sudo sh /media/*/*/printfarm-deb-installer.sh" with two sticks (or two copies) runs the first match and passes the
# others as arguments. Say which one runs, and its version, so an older copy is not installed unnoticed (quality
# review of the install methods, L2).
for a in "$@"; do
  case "$a" in
    --check|--help|-h) ;;
    *)
      if [ -f "$a" ]; then
        OTHER=$(head -c 4096 "$a" 2>/dev/null | sed -n 's/^VERSION="\(.*\)"$/\1/p' | head -n 1)
        printf '\n    NOTE: More than one installer was found. Using %s (version %s).\n' "$SELF" "$VERSION"
        printf '    Not used: %s (version %s). Remove the other stick, or copy the one you want to your home folder\n' "$a" "${OTHER:-unknown}"
        printf '    and run it from there: cp <file> ~ && sudo sh ~/printfarm-deb-installer.sh\n'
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
    note "Cannot check this download against the signed release list. It needs both SHA256SUMS and SHA256SUMS.sig beside the installer."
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
      "Download printfarm-deb-installer.sh, SHA256SUMS and SHA256SUMS.sig again from the release page."
  fi
  rm -f "$KEYF"
  WANT=$(awk '$2 == "printfarm-deb-installer.sh" || $2 == "*printfarm-deb-installer.sh" {print $1}' "$D/SHA256SUMS" | head -n 1)
  if [ -z "$WANT" ]; then
    note "SHA256SUMS is signed, but does not list printfarm-deb-installer.sh. Going on without that check."
  elif [ "$(sha256sum "$SELF" | awk '{print $1}')" != "$WANT" ]; then
    fail "This file is not the printfarm-deb-installer.sh that the signed SHA256SUMS beside it lists." \
      "Download it again from the release page, or remove SHA256SUMS and SHA256SUMS.sig if they belong to another version."
  else
    note "This installer matches its entry in the signed SHA256SUMS beside it."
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

# --- shared ---------------------------------------------------------------------------------------------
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
    note "Access from outside the local network starts Off: only devices on the local network can connect."
    note "To allow access from outside, open Settings › Remote access. Each remote user must log in."
    note "On the local network:"
    note "1) No login. Every device treated as local has full administrator access."
    note "2) Login required. Each user's role controls access."
    while :; do
      printf '    Type a number and press Enter, or press Enter for 1: '
      read -r CHOICE < /dev/tty || CHOICE=
      case "$CHOICE" in
        ''|1) LOGIN=off ;;
        2) LOGIN=all ;;
        *) note "Type 1 or 2."; continue ;;
      esac
      break
    done
  elif [ -z "$LOGIN" ]; then
    LOGIN=off
    note "Cannot ask (no keyboard). Using: No login on the local network."
  fi
  if [ "$LOGIN" != off ]; then
    ADMIN=${PRINTFARM_INSTALL_ADMIN:-}
    while [ -z "$ADMIN" ] && [ "$HAVE_TTY" = yes ]; do
      printf '    First administrator'\''s username (press Enter for admin): '
      read -r ADMIN < /dev/tty || ADMIN=
      ADMIN=${ADMIN:-admin}
      case "$ADMIN" in
        ?|*[!A-Za-z0-9._@-]*) note "Use 2 to 64 letters, digits, dot, dash, underscore or @, without spaces."; ADMIN= ;;
      esac
    done
  fi
  case "$LOGIN" in
    off|remote) note "Chosen: No login. Every device treated as local has full administrator access." ;;
    all) note "Chosen: Login required. Each user's role controls access." ;;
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
    off|remote) echo "    On the local network: No login, full access. Outside: Blocked." ;;
    all) echo "    On the local network: Login required. Outside: Blocked." ;;
  esac
  if [ "$ADMIN_OK" = yes ]; then
    echo "    Administrator: $ADMIN (with the password you chose)."
  elif [ -n "$RESTORED" ] && [ "$LOGIN" != off ]; then
    echo "    The users come from the backup. To add an administrator: $ADMIN_CMD"
  elif [ "$LOGIN" = all ]; then
    echo "    NOTE: no administrator was made, so nobody can log in yet."
    echo "    Make one in Terminal: $ADMIN_CMD"
  elif [ -z "$RESTORED" ]; then
    echo "    No administrator was made. Settings for the whole farm need one: $ADMIN_CMD"
  fi
  # Or in the browser, with the one-time setup code (app/setup_code.py): Log in, "Make the first administrator".
  [ "$ADMIN_OK" = yes ] || [ -n "$RESTORED" ] || \
    echo "    Or in a browser: Log in, then \"Make the first administrator\" with the code from: ${ADMIN_CMD%create-admin}setup-code"
  echo "    To turn on access from outside, or change this: Settings › Remote access in printfarm."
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
mdns_lookup() {  # the IPv4 address of a .local name, at most 3 s a try: avahi if it is there, otherwise the system's resolver
  if command -v timeout >/dev/null 2>&1; then MT="timeout 3"; else MT=; fi
  if command -v avahi-resolve >/dev/null 2>&1; then
    $MT avahi-resolve -4 -n "$1" 2>/dev/null | awk '{print $2}' | head -n 1
  else
    $MT getent ahostsv4 "$1" 2>/dev/null | awk '{print $1}' | head -n 1
  fi
}
mdns_name() {  # the .local name other devices find this machine by, in NAME; CLASH: the address that has the plain one
  # avahi gives the name a -2, -3 ... when another machine on the network already has it (operator 2026-12-18: a
  # second printfarm machine on the network was shown as printfarm.local, which led to the other one).
  NAME= CLASH= MDNS_OK=no
  MINE=$( { ip -4 -o addr show 2>/dev/null | awk '{sub(/\/.*/, "", $4); print $4}'; hostname -I 2>/dev/null | tr ' ' '\n'; } | grep -v -e '^$' -e ':' | sort -u)
  B=$(hostname)
  for I in "" -2 -3 -4 -5 -6 -7 -8 -9; do
    G=$(mdns_lookup "$B$I.local")
    [ -n "$G" ] || break  # avahi numbers the names in order: the first that nobody has ends the search
    if printf '%s\n' $MINE | grep -q -x -F "$G"; then NAME="$B$I.local" MDNS_OK=yes; return 0; fi
    [ -n "$I" ] || CLASH=$G
  done
  [ -n "$CLASH" ] || NAME="$B.local"  # nobody else has the name: it should work, though this machine could not look it up
}
show_addresses() {
  ASK_WITH= ASK_PY=
  if [ -x /opt/printfarm/python/bin/python3 ]; then ASK_WITH=py ASK_PY=/opt/printfarm/python/bin/python3
  elif command -v python3 >/dev/null 2>&1; then ASK_WITH=py ASK_PY=python3
  elif command -v curl >/dev/null 2>&1; then ASK_WITH=curl
  elif command -v wget >/dev/null 2>&1; then ASK_WITH=wget
  elif [ -n "${TAG:-}" ] && command -v docker >/dev/null 2>&1; then ASK_WITH=docker
  fi
  # hostname -I only where "ip" is missing: it also lists the addresses of Docker's own networks, which no other
  # device can reach. With no other address, the machine is not on a network.
  if IPS=$(ip -4 -o addr show scope global 2>/dev/null); then
    # Docker names its own networks br- and 12 hex digits. Another bridge (br-lan) can be the machine's real network.
    IPS=$(printf '%s\n' "$IPS" | awk '$2 ~ /^(docker|veth|virbr|lxcbr|lxdbr|incusbr|podman|cni)/ {next}
      $2 ~ /^br-[0-9a-f]+$/ && length($2) == 15 {next} {sub(/\/.*/, "", $4); print $4}')
  else IPS=$(hostname -I 2>/dev/null | tr ' ' '\n' | grep -v ':' || true); fi
  NO_NET=no
  if [ -z "$IPS" ]; then
    NO_NET=yes
    if [ "$1" = 80 ]; then P=; else P=":$1"; fi
    echo "    This machine is not connected to a network, so there is no address to open yet."
    echo
    echo "    1. Connect it to the network. It need not have internet. Nothing has to be installed again."
    echo "    2. Wait a minute, and type this on the machine to see its address: hostname -I"
    echo "       Choose the machine's local network address. Addresses starting with 172.17, 172.18 or 172.19 often belong to Docker."
    echo "    3. Open the web browser on a PC or phone on the same network, and type that address after http://"
    [ -z "$P" ] || echo "       with $P at the end. For example: http://192.168.1.50$P"
    if [ "$SYSTEMD" = yes ] && systemctl is-active --quiet avahi-daemon; then
      mdns_name
      [ -z "$NAME" ] || echo "       This may work too: http://$NAME$P   (not on Android, and not on every network)"
    fi
    echo
    return 0
  fi
  CONFIRMED= SILENT= UNTRIED= FIRST_OK= OKPORTS= NAME= CLASH= MDNS_OK=no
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
    mdns_name
    N=$NAME
    [ -n "$ASK_WITH" ] || OKPORTS="$*"
    if [ -n "$N" ]; then
      for P in $OKPORTS; do
        if [ "$P" = 80 ]; then NAME_URLS="http://$N $NAME_URLS"; else NAME_URLS="$NAME_URLS http://$N:$P"; fi
      done
      NAME_STATE=assumed
      if [ "$MDNS_OK" = yes ] && [ -n "$CONFIRMED" ]; then NAME_STATE=confirmed; fi
    fi
  fi
  echo "    Open the web browser on a PC or phone on the same network, and type:"
  echo
  if [ -n "$FIRST_OK" ]; then echo "        $FIRST_OK"; else echo "        http://<the-machine-IP-address>:$1"; fi
  echo
  if [ -n "$CONFIRMED" ] || [ "$NAME_STATE" = confirmed ]; then
    echo "    printfarm answered at these addresses when tested from this machine."
    for U in $CONFIRMED; do echo "        $U"; done
    if [ "$NAME_STATE" = confirmed ]; then
      for U in $NAME_URLS; do echo "        $U   (the name points at this machine)"; done
    fi
    echo
  fi
  if [ "$NAME_STATE" = assumed ] || [ -n "$UNTRIED" ]; then
    echo "    Addresses to try from your device (untested from this machine):"
    for U in $UNTRIED; do echo "        $U"; done
    if [ "$NAME_STATE" = assumed ]; then
      for U in $NAME_URLS; do echo "        $U   (a .local name: not on Android, and not on every network)"; done
    fi
    echo
  fi
  if [ -n "$CLASH" ]; then
    if [ -n "$N" ]; then echo "    Another machine on the network ($CLASH) is also called $(hostname), so this one is found as $N."
    else echo "    Another machine on the network ($CLASH) is also called $(hostname).local. Use the address above for this one."; fi
    echo
  fi
  if [ -n "$SILENT" ]; then
    echo "    No answer:$SILENT"
    echo "    Another program may be using that port, or printfarm is still starting."
    echo
  fi
  echo "    An answer here means that printfarm answers on the machine. A firewall or a guest network between"
  echo "    the machine and your device can still stop it."
  if command -v ufw >/dev/null 2>&1 && ufw status 2>/dev/null | grep -q '^Status: active'; then
    echo "    ufw is on. To allow incoming connections on this port, run: sudo ufw allow $1/tcp"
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

# --- 1b. never beside printfarm in Docker ---------------------------------------------------------------
# An installation in Docker is never changed by this file, and the .deb is not put beside it: one at
# /opt/printfarm-docker (finished, with a database, or begun), or one set up by hand in another folder.
DDIR=/opt/printfarm-docker
FOUND=
if [ -f "$DDIR/.installed" ] || [ -f "$DDIR/data/printfarm.sqlite3" ] || [ -f "$DDIR/compose.yaml" ]; then
  FOUND="the folder $DDIR"
elif command -v docker >/dev/null 2>&1; then
  if docker ps -a --filter label=com.docker.compose.project=printfarm --format '{{.ID}}' 2>/dev/null | grep -q .; then
    FOUND="printfarm's containers"
  elif docker ps -a --format '{{.Image}}' 2>/dev/null | grep -q '^printfarm:'; then
    FOUND="a printfarm container"
  fi
fi
if [ -n "$FOUND" ]; then
  step "printfarm is installed in Docker on this machine"
  note "Found $FOUND. This file installs printfarm without Docker, and does not change an installation in Docker."
  note "Update printfarm in the app: Settings › Update, or with printfarm-install-linux.sh."
  note "Nothing on the machine has been changed."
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
         "Put the file (adduser_<version>_all.deb) next to printfarm-deb-installer.sh on the USB stick, and run the line again."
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
      printf '    Install it? Type y and press Enter if the checksum is the right one, or press Enter for no: '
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
      note "Current prints will continue. Before continuing, make sure no job is starting or will start in the next few minutes."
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
echo "    $([ "$NO_NET" = yes ] || printf 'Write down the address. ')You can remove the USB stick now."
echo "  ================================================================"
echo
[ "$NAME_OK" = no ] && [ "$ACTION" = install ] && note "(printfarm.local does not work on this machine because avahi is missing. Use the IP address.)"
exit 0
__PAYLOAD_BELOW__
