#!/bin/sh
# printfarm @VERSION@ installer for Linux: printfarm in Docker (docs/operations/install-linux.md, docs/operations/usb.md).
#
#   sh printfarm-install-linux.sh                     asks: install on this machine, or make a USB stick
#   sudo sh printfarm-install-linux.sh --this-machine install or update printfarm on this machine
#   sh printfarm-install-linux.sh --stick [FOLDER]    make an installer USB stick for another machine
#   sudo sh printfarm-install-linux.sh --check        look at this machine and say what would be done; changes nothing
#   sudo sh printfarm-install-linux.sh --add slicer   add automatic slicing (or: orca, camera) to printfarm in Docker afterwards
#   sh printfarm-install-linux.sh --help
#
# printfarm runs in Docker (Docker Engine, installed when it is missing). The files come from the USB stick when the
# installer runs from one (the folder printfarm-docker-<version> beside it), and otherwise from printfarm's release
# of this installer's own version, only after a person has said yes on the screen that lists what is fetched, or
# with --yes. A run with no keyboard and no answers fetches nothing: it looks at the machine and stops.
# The add-ons come one at a time: automatic slicing, the full OrcaSlicer in the browser, and the camera (ffmpeg).
#
# printfarm without Docker (the .deb) is a separate way: printfarm-deb-installer.sh (docs/operations/deb.md).
# Data in an existing installation is never touched: the app takes its own copy before it updates the database
# (docs/operations/update.md). A printfarm installed from the .deb can be moved to Docker when that is asked for:
# the old installation is stopped, never removed.
set -u

VERSION="@VERSION@"
BUILT="@BUILT@"   # when this installer's commit was made (seconds since 1970), filled in by packaging/usb/build.py
# The release this installer belongs to (v<version>): the only place it fetches printfarm's own files from.
RELEASE_TAG="@RELEASE_TAG@"
# The slicer this installer belongs to: its image and pinned image IDs, and the locked OrcaSlicer AppImage
# (slicer.txt of the release's Docker folder, filled in by packaging/usb/build.py).
SLICER_TXT='@SLICER_TXT@'
# The camera add-on this installer belongs to: ffmpeg's build, its checksums and its source (ffmpeg.txt, likewise).
FFMPEG_TXT='@FFMPEG_TXT@'
LOG=/var/log/printfarm-install.log
SELF=$0
ARGS="$*"

# --- the options (the same names on Linux, Mac and Windows; docs/operations/usb.md, "Options") ----------------
# The environment variables of earlier versions (PRINTFARM_INSTALL_*) still work, so scripts keep working.
MODE=install TARGET= STICK_DEST= ADD= YES=${PRINTFARM_INSTALL_YES:-} OFFLINE=no FROM=
WITH= WITHOUT= ARG_LOGIN= ARG_ADMIN= ARG_PORT=
NEXT=
for a in "$@"; do
  if [ -n "$NEXT" ]; then
    case "$NEXT" in
      add) ADD=$a ;; with) WITH="$WITH,$a" ;; without) WITHOUT="$WITHOUT,$a" ;; login) ARG_LOGIN=$a ;;
      admin) ARG_ADMIN=$a ;; port) ARG_PORT=$a ;; from) FROM=$a ;;
      stick) case "$a" in -*) ;; *) STICK_DEST=$a; NEXT=; continue ;; esac ;;
    esac
    [ "$NEXT" = stick ] || { NEXT=; continue; }
    NEXT=
  fi
  case "$a" in
    --check) MODE=check ;;
    --help|-h) MODE=help ;;
    --this-machine) TARGET=machine ;;
    --stick) TARGET=stick; NEXT=stick ;;
    --stick=*) TARGET=stick; STICK_DEST=${a#--stick=} ;;
    --add) NEXT=add ;;
    --add=*) ADD=${a#--add=} ;;
    --with) NEXT=with ;;
    --with=*) WITH="$WITH,${a#--with=}" ;;
    --without) NEXT=without ;;
    --without=*) WITHOUT="$WITHOUT,${a#--without=}" ;;
    --login) NEXT=login ;;
    --login=*) ARG_LOGIN=${a#--login=} ;;
    --admin) NEXT=admin ;;
    --admin=*) ARG_ADMIN=${a#--admin=} ;;
    --port) NEXT=port ;;
    --port=*) ARG_PORT=${a#--port=} ;;
    --from) NEXT=from ;;
    --from=*) FROM=${a#--from=} ;;
    --offline) OFFLINE=yes ;;
    --yes|-y) YES=1 ;;
  esac
done
# "slicing" is the name --add had before 1.0.22.
case "$ADD" in
  ''|slicer|orca|camera) ;;
  slicing) ADD=slicer ;;
  *) echo "STOP: --add knows three add-ons: slicer, orca and camera (got: $ADD)."; exit 1 ;;
esac
# --with and --without: a comma-separated list of add-ons. They answer the add-on questions, also with no keyboard.
addon_choice() {  # addon_choice <name>: yes, no, or nothing when neither --with nor --without names it
  case ",$WITH," in *",$1,"*) echo yes; return ;; esac
  case ",$WITHOUT," in *",$1,"*) echo no; return ;; esac
}
for w in $(echo "$WITH,$WITHOUT" | tr ',' ' '); do
  case "$w" in slicer|orca|camera) ;;
    *) echo "STOP: --with and --without know the add-ons slicer, orca and camera (got: $w)."; exit 1 ;; esac
done
# The old variables answer the same questions.
[ -n "$(addon_choice slicer)" ] || case "${PRINTFARM_INSTALL_SLICER:-}" in yes) WITH="$WITH,slicer" ;; no) WITHOUT="$WITHOUT,slicer" ;; esac
[ -n "$(addon_choice orca)" ] || case "${PRINTFARM_INSTALL_ORCA:-}" in yes) WITH="$WITH,orca" ;; no) WITHOUT="$WITHOUT,orca" ;; esac
[ -n "$(addon_choice camera)" ] || case "${PRINTFARM_INSTALL_CAMERA:-}" in yes) WITH="$WITH,camera" ;; no) WITHOUT="$WITHOUT,camera" ;; esac
[ -n "$ARG_LOGIN" ] || ARG_LOGIN=${PRINTFARM_INSTALL_LOGIN:-}
[ -n "$ARG_ADMIN" ] || ARG_ADMIN=${PRINTFARM_INSTALL_ADMIN:-}
case "$ARG_LOGIN" in ''|off|remote|all) ;; *) echo "STOP: --login must be off, remote or all (got: $ARG_LOGIN)."; exit 1 ;; esac
case "$ARG_PORT" in ''|[1-9]|[1-9][0-9]|[1-9][0-9][0-9]|[1-9][0-9][0-9][0-9]|[1-9][0-9][0-9][0-9][0-9]) ;;
  *) echo "STOP: --port must be a port number (got: $ARG_PORT)."; exit 1 ;; esac
HOST_PORT=${ARG_PORT:-8000}

if [ "$MODE" = help ] && [ "$TARGET" = stick ]; then MODE=install; STICK_HELP=yes; fi
if [ "$MODE" = help ]; then
  cat <<EOF
printfarm $VERSION installer for Linux: printfarm in Docker

  sh printfarm-install-linux.sh                   asks what to do: install here, or make a USB stick
  sudo sh printfarm-install-linux.sh --this-machine
                                                  install or update printfarm on this machine
  sh printfarm-install-linux.sh --stick [FOLDER]  make an installer USB stick for another machine
  sudo sh printfarm-install-linux.sh --check      look at this machine, change nothing
  sudo sh printfarm-install-linux.sh --add slicer add automatic slicing afterwards (or: orca, camera)

Options, also for a run with no keyboard:
  --with slicer,orca,camera
                          add these add-ons (automatic slicing, the full OrcaSlicer in the browser, and ffmpeg for
                          the camera pictures from X1, H2 and P2S printers)
  --without slicer,orca,camera
                          leave them out
  --yes                   accepts the defaults and asks nothing; fetches what that needs
  --offline               never use the internet; stop instead
  --from FOLDER           take printfarm's files from this folder (default: the folder of this file)
  --port N                printfarm's port on this machine (default 8000)
  --login off|all         on the local network: No login (off, the default) or Login required (all); access
                          from outside starts Off and is turned on in the app (remote, from before, works as off)
  --admin NAME            make this administrator (password from PRINTFARM_ADMIN_PASSWORD, or asked)
  For --stick: PRINTFARM_STICK_SYSTEM and PRINTFARM_STICK_ARCH narrow the stick (see --stick --help).

Works on Ubuntu 24.04 and 26.04, Debian 12 and 13 and Raspberry Pi OS (64-bit), on a PC or a Raspberry Pi 4 or 5.
Without --yes or a person at the keyboard nothing is fetched from the internet.
Data and settings are kept when updating. Log: $LOG
printfarm without Docker: printfarm-deb-installer.sh (docs/operations/deb.md).
EOF
  exit 0
fi

HAVE_TTY=no
( : < /dev/tty ) 2>/dev/null && HAVE_TTY=yes

# --- the first choice: this machine, or a USB stick (operator 2026-12-11) --------------------------------------
# Asked before sudo: a stick is made as an ordinary user, and needs no rights on this machine.
if [ -z "$TARGET" ] && { [ "$MODE" = check ] || [ -n "$ADD" ] || [ -n "${PRINTFARM_INSTALL_CHILD:-}" ]; }; then
  TARGET=machine
fi
# A script from before 1.0.22 says what it wants with PRINTFARM_INSTALL_WAY (docker): that is this machine.
if [ -z "$TARGET" ] && [ "${PRINTFARM_INSTALL_WAY:-}" = docker ]; then TARGET=machine; fi
# --yes alone is an answer: install on this machine with the defaults (Kvalitet M1).
if [ -z "$TARGET" ] && [ -n "$YES" ]; then TARGET=machine; fi
if [ -z "$TARGET" ]; then
  if [ "$HAVE_TTY" = yes ]; then
    echo "printfarm installer $VERSION for Linux"
    echo
    echo "What do you want to do?"
    echo "  1) Install printfarm on this machine"
    echo "  2) Make an installer USB stick for another machine"
    while :; do
      printf 'Type a number and press Enter, or press Enter for 1: '
      read -r CHOICE < /dev/tty || CHOICE=
      case "$CHOICE" in ''|1) TARGET=machine ;; 2) TARGET=stick ;; *) echo "Type 1 or 2."; continue ;; esac
      break
    done
  else
    # No keyboard and no answer: nothing is fetched or changed; the machine is looked at only (--check).
    TARGET=machine
    MODE=check
    NOANSWER=yes
  fi
fi

if [ "$TARGET" = stick ]; then
  # The stick maker runs as the user who started it. It is printfarm-stick (packaging/usb/printfarm-stick.sh), put
  # inside this file by the build; a copy from the repository runs the one beside it.
  [ -z "$STICK_DEST" ] || export PRINTFARM_STICK_DEST="$STICK_DEST"
  [ -z "$YES" ] || export PRINTFARM_STICK_YES=1
  [ -z "$(addon_choice slicer)" ] || export PRINTFARM_STICK_SLICER="$(addon_choice slicer)"
  [ -z "$(addon_choice orca)" ] || export PRINTFARM_STICK_ORCA="$(addon_choice orca)"
  [ -z "$(addon_choice camera)" ] || export PRINTFARM_STICK_CAMERA="$(addon_choice camera)"
  export PRINTFARM_STICK_INSTALLER="$SELF"
  STICK_TOOL=$(mktemp "${TMPDIR:-/tmp}/printfarm-stick.XXXXXX") || { echo "STOP: could not make a temporary file."; exit 1; }
  if grep -q '^__STICK_TOOL_BELOW__$' "$SELF"; then
    sed '1,/^__STICK_TOOL_BELOW__$/d' "$SELF" > "$STICK_TOOL"
  else
    cp "$(dirname "$SELF")/printfarm-stick.sh" "$STICK_TOOL" 2>/dev/null \
      || { rm -f "$STICK_TOOL"; echo "STOP: printfarm-stick.sh is not beside this file."; exit 1; }
  fi
  if [ "${STICK_HELP:-}" = yes ]; then sh "$STICK_TOOL" --help; else sh "$STICK_TOOL"; fi
  rc=$?
  rm -f "$STICK_TOOL"
  exit $rc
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
            echo "      cp /media/*/*/printfarm-install-linux.sh ~ && su -c \"sh \$HOME/printfarm-install-linux.sh --this-machine\"" ;;
          *)
            echo "    With the root password instead (Debian installed with a root password): copy the file to your"
            echo "    home folder by hand, as printfarm-install-linux.sh, and run:"
            echo "      su -c \"sh \$HOME/printfarm-install-linux.sh --this-machine\"" ;;
        esac ;;
      *)
        echo "    With the root password instead (Debian installed with a root password):"
        echo "      su -c \"sh '$ABS' --this-machine\""
        echo "    If that says Permission denied, copy the file to your home folder first:"
        echo "      cp '$ABS' ~ && su -c \"sh \$HOME/'$(basename "$SELF")' --this-machine\""
        ;;
    esac
    echo "    Or ask someone who may use sudo on this machine to run the installer."
    exit 1
  }
  if command -v sudo >/dev/null 2>&1; then
    echo "Installing on this machine needs administrator rights. Type your password if you are asked."
    echo "Your password will not appear as you type. Press Enter when finished."
    sudo -v || no_rights "This user may not use sudo, so the installation cannot get administrator rights."
    # sudo may be allowed for other commands only (Kvalitet L2). With timestamp_timeout=0 sudo may ask once more.
    sudo -l sh "$SELF" >/dev/null 2>&1 || no_rights "This user may use sudo, but not to run the installer."
    # A run with no answer stays a look only after sudo too (Kvalitet L1): sudo does not pass NOANSWER on.
    exec sudo sh "$SELF" ${NOANSWER:+--check} --this-machine "$@"
  fi
  no_rights "The program sudo is not on this machine, so the installation cannot get administrator rights."
fi

if [ -z "${PRINTFARM_INSTALL_CHILD:-}" ]; then
  : > "$LOG" 2>/dev/null || LOG=/tmp/printfarm-install.log
  RC=$(mktemp)
  # Ctrl-C and a closed window reach every program here. These wait for the installer itself, which may have to
  # start the earlier printfarm again first, and tee keeps its messages.
  trap : HUP INT
  { trap : HUP INT; PRINTFARM_INSTALL_CHILD=1 NOANSWER=${NOANSWER:-} sh "$SELF" --this-machine "$@"; echo $? > "$RC"; } 2>&1 \
    | { trap '' HUP INT; tee -a "$LOG"; }
  rc=$(cat "$RC" 2>/dev/null || echo 1)
  rm -f "$RC"
  # A copy of the log next to the installer (on the USB stick), so it can be sent to whoever is helping.
  cp "$LOG" "$(dirname "$SELF")/printfarm-install.txt" 2>/dev/null || true
  exit "$rc"
fi
[ "${NOANSWER:-}" = yes ] && MODE=check

# Where the copy of the log goes: next to the installer, which is the USB stick only when it runs from one.
case "$(cd "$(dirname "$SELF")" 2>/dev/null && pwd)" in
  /media/*|/mnt/*|/run/media/*) ON_STICK=yes LOGCOPY="printfarm-install.txt on the USB stick" ;;
  *) ON_STICK=no LOGCOPY="printfarm-install.txt in $(cd "$(dirname "$SELF")" 2>/dev/null && pwd)" ;;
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

echo "printfarm $VERSION: install on this machine, in Docker ($(date '+%Y-%m-%d %H:%M'))"
if [ "${NOANSWER:-}" = yes ]; then
  echo "Nobody is at the keyboard and no answer was given (--this-machine, --stick or --yes), so this run only looks"
  echo "at the machine and says what would be done. Nothing is fetched or changed."
elif [ "$MODE" = check ]; then
  echo "Check only (--check): nothing is changed."
fi

# "sudo sh /media/*/*/printfarm-install-linux.sh" with two sticks (or two copies) runs the first match and passes
# the others as arguments. Say which one runs, and its version, so an older copy is not installed unnoticed (quality
# review of the install methods, L2).
SKIPNEXT=no
for a in "$@"; do
  if [ "$SKIPNEXT" = yes ]; then SKIPNEXT=no; continue; fi
  case "$a" in
    --add|--with|--without|--login|--admin|--port|--from) SKIPNEXT=yes ;;
    -*|slicer|slicing|orca|camera) ;;
    *)
      if [ -f "$a" ]; then
        OTHER=$(head -c 4096 "$a" 2>/dev/null | sed -n 's/^VERSION="\(.*\)"$/\1/p' | head -n 1)
        printf '\n    NOTE: More than one installer was found. Using %s (version %s).\n' "$SELF" "$VERSION"
        printf '    Not used: %s (version %s). Remove the other stick, or copy the one you want to your home folder\n' "$a" "${OTHER:-unknown}"
        printf '    and run it from there: cp <file> ~ && sudo sh ~/printfarm-install-linux.sh\n'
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
sig_ok() {  # sig_ok <list> <signature>: 0 matches, 1 does not, 2 cannot be checked here (no OpenSSL 3)
  MAJOR=$(openssl version 2>/dev/null | sed -n 's/^OpenSSL \([0-9][0-9]*\)\..*/\1/p')
  { [ -n "$MAJOR" ] && [ "$MAJOR" -ge 3 ]; } || return 2
  KEYF=$(mktemp)
  printf '%s\n' "$RELEASE_KEY" > "$KEYF"
  if openssl pkeyutl -verify -pubin -inkey "$KEYF" -rawin -in "$1" -sigfile "$2" >/dev/null 2>&1; then rm -f "$KEYF"; return 0; fi
  rm -f "$KEYF"
  return 1
}
check_release_signature() {
  D=$(cd "$(dirname "$SELF")" && pwd)
  if [ ! -f "$D/SHA256SUMS" ] || [ ! -f "$D/SHA256SUMS.sig" ]; then
    note "Cannot check this download against the signed release list. It needs both SHA256SUMS and SHA256SUMS.sig beside the installer."
    return 0
  fi
  sig_ok "$D/SHA256SUMS" "$D/SHA256SUMS.sig"
  case $? in
    2) note "SHA256SUMS.sig is here, but this machine has no OpenSSL 3 to check it. Going on without that check."
       return 0 ;;
    1) fail "The signature on SHA256SUMS beside this file does not match printfarm's release key." \
         "Download printfarm-install-linux.sh, SHA256SUMS and SHA256SUMS.sig again from the release page." ;;
  esac
  WANT=$(awk -v f="$(basename "$SELF")" '$2 == f || $2 == "*" f || $2 == "printfarm-install-linux.sh" || $2 == "*printfarm-install-linux.sh" {print $1}' "$D/SHA256SUMS" | head -n 1)
  if [ -z "$WANT" ]; then
    note "The signed SHA256SUMS omits printfarm-install-linux.sh. Continuing without verifying this installer."
  elif [ "$(sha256sum "$SELF" | awk '{print $1}')" != "$WANT" ]; then
    fail "This file is not the printfarm-install-linux.sh that the signed SHA256SUMS beside it lists." \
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

# Folders and files for the app's user in the container (uid 10001, which has no name on the host). Not with
# `install -o 10001`: Ubuntu 26.04's install (uutils) refuses a number it cannot find in /etc/passwd, while chown
# takes it (1.0.17, A1).
APP_UID=10001
APP_FAIL=fail  # give_up while the installed printfarm is stopped, so that it is started again
app_dir() {  # app_dir <mode> <folder>...
  M=$1; shift
  for D in "$@"; do
    # Never through a symlink: a container that once ran could have put one there (Kvalitet, A1).
    [ ! -L "$D" ] || "$APP_FAIL" "$D is a link, not a folder. printfarm does not change what it points to." \
      "Remove the link, and run this line again."
    mkdir -p "$D" && chown "$APP_UID:$APP_UID" "$D" && chmod "$M" "$D" \
      || "$APP_FAIL" "Could not make the folder $D for printfarm." "Check that the disk is not full or read-only."
  done
}
app_file() {  # app_file <mode> <source> <destination>
  # rm first, as install did: cp would write through a symlink left at the destination, and chown follow it (F1).
  rm -f "$3" && cp "$2" "$3" && chown -h "$APP_UID:$APP_UID" "$3" && chmod "$1" "$3" \
    || "$APP_FAIL" "Could not copy $(basename "$2") to $(dirname "$3")." "Check that the disk is not full or read-only."
}

# --- shared helpers ------------------------------------------------------------------------------------------
# slicer_is_pinned <archive> <image ID>: whether the OCI archive holds exactly that image, by both of its lists.
# The JSON is read with sed, which expects the keys as build_slicer.py and printfarm-stick write them. Another
# key order, or other JSON, makes a field come out empty and the check fail: it fails closed, never open.
have_compose() { command -v docker >/dev/null 2>&1 && docker compose version >/dev/null 2>&1; }
from_where() {  # from_where <stick, net or here>: the same in words a person reads
  case "$1" in stick) echo "from the USB stick" ;; net) echo "from the internet" ;; *) echo "on the machine already" ;; esac
}
gb() { awk -v k="$1" 'BEGIN {printf "%.1f GB", k / 1048576}'; }  # gb <KB>: "7.6 GB"
fetch_url() {  # fetch_url <url> <file>
  if command -v curl >/dev/null 2>&1; then curl -fsSL --retry 2 -o "$2" "$1"
  elif command -v wget >/dev/null 2>&1; then wget -q -O "$2" "$1"
  else return 9; fi
}
# --- the camera add-on: ffmpeg (docs/features/camera-addon.md) ------------------------------------------------------
# One file, addons/ffmpeg beside compose.yaml, which the container sees read-only as /opt/addons/ffmpeg. It is taken out
# of the build's own archive, from the USB stick or from its release page. A problem with it never stops an
# installation: each helper returns 1 and says why in CAM_WHY.
cam_lock() {  # what ffmpeg.txt names for this processor: FFNAME, FFSIZE, FFSUM (the archive) and FFBIN (the program)
  FFVER=$(printf '%s\n' "$FFMPEG_TXT" | sed -n 's/^FFMPEG_VERSION=//p')
  FFURL=$(printf '%s\n' "$FFMPEG_TXT" | sed -n 's/^FFMPEG_RELEASE=//p')
  FFNAME= FFSIZE= FFSUM= FFBIN=
  # shellcheck disable=SC2046
  set -- $(printf '%s\n' "$FFMPEG_TXT" | sed -n "s/^FFMPEG_$ARCH=//p")
  [ $# -eq 4 ] || return 1
  case "$1" in */*|.*|*..*) return 1 ;; *.tar.xz) ;; *) return 1 ;; esac
  case "$2" in ''|*[!0-9]*) return 1 ;; esac
  case "$3$4" in *[!0-9a-f]*) return 1 ;; esac
  [ ${#3} -eq 64 ] && [ ${#4} -eq 64 ] || return 1
  FFNAME=$1 FFSIZE=$2 FFSUM=$3 FFBIN=$4
}
cam_mount() {  # cam_mount <compose.yaml>: the folder addons in the container; a file from before 1.0.21 lacks the line
  grep -q '^ *- \./addons:/opt/addons:ro' "$1" && return 0
  # A new file with the same owner and mode, moved into place, so that compose.yaml is never half written.
  cp -p "$1" "$1.part" && awk '{print} !done && /^ *- \.\/data:\/data( |$)/ {match($0, /^ */); printf "%s- ./addons:/opt/addons:ro   # the camera add-on (ffmpeg)\n", substr($0, 1, RLENGTH); done = 1}' \
    "$1" > "$1.part" || { rm -f "$1.part"; CAM_WHY="$1 could not be written (is the disk full?)"; return 1; }
  if ! grep -q '^ *- \./addons:/opt/addons:ro' "$1.part"; then
    rm -f "$1.part"
    CAM_WHY="$1 has no line for printfarm's data folder, so the folder addons could not be added to it"
    return 1
  fi
  mv -f "$1.part" "$1" || { rm -f "$1.part"; CAM_WHY="$1 could not be written"; return 1; }
}
cam_add() {  # cam_add <archive, or "" to fetch it> <printfarm image> <folder of compose.yaml>
  CAM_WHY=
  CAMTMP=$(mktemp -d /var/tmp/printfarm-camera.XXXXXX 2>/dev/null || mktemp -d /tmp/printfarm-camera.XXXXXX) || { CAM_WHY="no temporary folder could be made"; return 1; }
  cam_put "$@"
  CAMRC=$?
  rm -f "$CAMTMP"/*
  rmdir "$CAMTMP" 2>/dev/null
  return "$CAMRC"
}
cam_put() {
  CAMFILE=$1
  if [ -z "$CAMFILE" ]; then
    CAMFILE=$CAMTMP/$FFNAME
    fetch_url "$FFURL$FFNAME" "$CAMFILE" || { CAM_WHY="ffmpeg could not be fetched from GitHub (is this machine online?)"; return 1; }
  fi
  [ "$(sha256sum "$CAMFILE" | awk '{print $1}')" = "$FFSUM" ] \
    || { CAM_WHY="$FFNAME does not match its checksum, so it is not used"; return 1; }
  # Unpacked with the Python inside printfarm's own image, with no network: a small Linux may lack the program xz.
  for F in bin/ffmpeg LICENSE.txt; do
    docker run --rm -i --network none --read-only --cap-drop ALL --entrypoint /opt/printfarm/python/bin/python3 "$2" -I -c '
import shutil, sys, tarfile
with tarfile.open(fileobj=sys.stdin.buffer, mode="r|xz") as t:
    for m in t:
        if m.isfile() and m.name.split("/", 1)[-1] == sys.argv[1]:
            shutil.copyfileobj(t.extractfile(m), sys.stdout.buffer)
            sys.exit(0)
sys.exit(1)' "$F" < "$CAMFILE" > "$CAMTMP/$(basename "$F")" 2>/dev/null || { CAM_WHY="$FFNAME could not be unpacked"; return 1; }
  done
  [ "$(sha256sum "$CAMTMP/ffmpeg" | awk '{print $1}')" = "$FFBIN" ] || { CAM_WHY="the program in $FFNAME does not match its checksum"; return 1; }
  # Owned by root: the container only reads it. Never through a link.
  [ ! -L "$3/addons" ] || { CAM_WHY="$3/addons is a link, not a folder"; return 1; }
  mkdir -p "$3/addons" && chmod 0755 "$3/addons" && rm -f "$3/addons/ffmpeg.part" \
    && cp "$CAMTMP/ffmpeg" "$3/addons/ffmpeg.part" && chmod 0755 "$3/addons/ffmpeg.part" \
    || { CAM_WHY="ffmpeg could not be copied to $3/addons (is the disk full?)"; rm -f "$3/addons/ffmpeg.part"; return 1; }
  # A file the container cannot run is not put in use.
  docker run --rm --network none --read-only --cap-drop ALL -v "$3/addons:/opt/addons:ro" --entrypoint /opt/addons/ffmpeg.part "$2" \
    -hide_banner -version >/dev/null 2>&1 || { CAM_WHY="ffmpeg does not run on this machine"; rm -f "$3/addons/ffmpeg.part"; return 1; }
  mv -f "$3/addons/ffmpeg.part" "$3/addons/ffmpeg" || { CAM_WHY="ffmpeg could not be put in $3/addons"; return 1; }
  rm -f "$3/addons/ffmpeg-LICENSE.txt" "$3/addons/ffmpeg-SOURCE-CODE.txt"
  cp "$CAMTMP/LICENSE.txt" "$3/addons/ffmpeg-LICENSE.txt"
  {
    echo "ffmpeg $FFVER ($FFNAME), not part of printfarm"
    echo "Licence: $(printf '%s\n' "$FFMPEG_TXT" | sed -n 's/^FFMPEG_LICENCE=//p'), in ffmpeg-LICENSE.txt"
    echo "Source code: $(printf '%s\n' "$FFMPEG_TXT" | sed -n 's/^FFMPEG_SOURCE=//p')"
    echo "How it was built: $(printf '%s\n' "$FFMPEG_TXT" | sed -n 's/^FFMPEG_BUILD_SOURCE=//p')"
  } > "$3/addons/ffmpeg-SOURCE-CODE.txt"
  chmod 0644 "$3/addons/ffmpeg-LICENSE.txt" "$3/addons/ffmpeg-SOURCE-CODE.txt" 2>/dev/null
  return 0
}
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

# Who must log in, new install only. The installer asks nothing about it (operator 2026-12-11): the default is only
# the local network, straight in (operator 2026-12-18), and the first account is made in the browser, in the setup
# wizard. A professional sets both here: --login (off or all; remote from before is read as off), and --admin with PRINTFARM_ADMIN_PASSWORD or the password
# asked at the end. The administrator is then made by "printfarm create-admin", which asks for the password itself,
# without echo.
ask_login() {
  LOGIN=${ARG_LOGIN:-off}
  ADMIN=$ARG_ADMIN
  case "$ADMIN" in
    ''|??*) case "$ADMIN" in *[!A-Za-z0-9._@-]*) fail "--admin: use 2 to 64 letters, digits, dot, dash, underscore or @ (got: $ADMIN)." ;; esac ;;
    *) fail "--admin: use 2 to 64 letters, digits, dot, dash, underscore or @ (got: $ADMIN)." ;;
  esac
  [ "$LOGIN" != off ] || ADMIN=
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

login_result() {  # what to do first, then who must log in
  if [ "$ADMIN_OK" = yes ]; then
    echo "    Administrator: $ADMIN (with the password you chose)."
  elif [ -n "$RESTORED" ] && [ "$LOGIN" != off ]; then
    echo "    The users come from the backup. To add an administrator: $ADMIN_CMD"
  else
    # The first account is made in the browser (operator 2026-12-11). Whoever opens printfarm first makes it.
    if [ "$NO_NET" = yes ]; then echo "    Create the first administrator as soon as the address opens in a browser."
    else echo "    Open the address above in a browser and create the first administrator now."; fi
    echo "    Anyone who can open the address can do this until an account exists."
    echo "    If printfarm asks for a setup code, it is shown by: ${ADMIN_CMD%create-admin}setup-code"
    echo "    In Terminal instead: $ADMIN_CMD"
  fi
  echo
  case "$LOGIN" in
    off|remote) echo "    On the local network: No login, full access. Outside: Blocked." ;;
    all) echo "    On the local network: Login required. Outside: Blocked." ;;
  esac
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
camera_result() {  # the camera add-on's line in the summary
  case "$CAMERA" in
    yes) echo "    Camera add-on: installed (ffmpeg $FFVER)." ;;
    failed) echo "    Camera add-on: not added, $CAM_WHY."
            echo "    Add it later: sudo sh printfarm-install-linux.sh --add camera" ;;
    *) echo "    Camera add-on: not chosen. Add it later: sudo sh printfarm-install-linux.sh --add camera" ;;
  esac
  echo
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
# The address of the full OrcaSlicer, for the certificate warning: the browser warns for exactly this address
orca_url() {
  OU=$(printf '%s\n' "${IPS:-}" | sed '/^$/d' | head -n 1)
  [ -n "$OU" ] || OU=$(hostname -I 2>/dev/null | awk '{print $1}')
  [ -n "$OU" ] || OU="<this machine's address>"
  echo "https://$OU:8443"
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
# Is the local image the pinned slicer? The pin is the image's config ID. Docker's classic image store gives that as
# the image's ID; the containerd image store (Docker Desktop, and new installs of Docker Engine 29) gives the ID of the
# index or manifest instead, so there the config is read from what "docker save" writes (manifest.json), for this
# processor. Nothing is written to disk. Only one config, the pinned one, passes.
is_pinned() {  # is_pinned <image> <config ID>
  [ -n "$2" ] || return 1
  [ "$(docker image inspect --format '{{.Id}}' "$1" 2>/dev/null || true)" = "$2" ] && return 0
  docker image inspect "$1" >/dev/null 2>&1 || return 1
  PINNED_CFG=$({ docker save --platform "linux/$ARCH" "$1" 2>/dev/null || docker save "$1" 2>/dev/null; } | tar xOf - manifest.json 2>/dev/null \
    | grep -o '"Config": *"[^"]*"' | sed 's/.*\([0-9a-f]\{64\}\)[^"]*"$/sha256:\1/' | sort -u)
  [ "$PINNED_CFG" = "$2" ]
}
case "$ARCH" in
  amd64) KIND="PC (amd64)" ;;
  arm64) KIND="Raspberry Pi / ARM (arm64)" ;;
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
[ "$SYSTEMD" = yes ] || fail "printfarm in Docker needs systemd, and it is not running on this machine." \
  "Without systemd, printfarm can be installed from the .deb instead: printfarm-deb-installer.sh (docs/operations/deb.md)."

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
      fail "Automatic slicing needs printfarm in Docker, and printfarm here is installed from the .deb, without Docker." \
        "printfarm can be moved to Docker, with its printers, jobs, files and users: run this installer without --add" \
        "(sudo sh printfarm-install-linux.sh --this-machine). It asks whether to move printfarm to Docker; answer 2."
    fi
    OTHER=$(command -v docker >/dev/null 2>&1 && docker ps -a --filter label=com.docker.compose.project=printfarm \
              --format '{{.Label "com.docker.compose.project.working_dir"}}' 2>/dev/null | head -n 1)
    [ -z "$OTHER" ] || fail "printfarm runs in Docker from $OTHER, installed with the Docker line from ghcr.io." \
      "Add automatic slicing with that line instead, in that folder's user account:" \
      "curl -fsSL https://raw.githubusercontent.com/graabror/printfarm/main/packaging/docker/install-docker.sh | sh -s -- --add slicing"
    fail "printfarm is not installed on this machine. Install it first: sudo sh printfarm-install-linux.sh --this-machine"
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
    "Use the printfarm-install-linux.sh of a release."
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
      "Use the installer that belongs to slicer $WANT (every release has it under this name):" \
      "wget -O printfarm-installer.sh https://github.com/graabror/printfarm/releases/download/v$WANT/printfarm-installer.sh && sudo sh printfarm-installer.sh --add slicing"
  fi
  ENVFILE=$DDIR/printfarm.env
  PROFILES=$(sed -n 's/^COMPOSE_PROFILES=//p' "$DDIR/.env" 2>/dev/null | tail -n 1)
  HAVE=no
  is_pinned "$SIMG" "$SPIN" && HAVE=yes
  note "Adding the slicer restarts printfarm for about a minute. Prints in progress carry on at the printers."
  ONPROFILE=no
  case ",$PROFILES," in *,slicer,*) ONPROFILE=yes ;; esac
  if [ "$HAVE" = yes ] && [ "$ONPROFILE" = yes ] && grep -q '^PRINTFARM_SLICER_URL=' "$ENVFILE" 2>/dev/null; then
    note "Automatic slicing is added already (slicer ${SIMG##*:}). Nothing on the machine has been changed."
    exit 0
  fi
  STAR="$HERE/slicer/printfarm-slicer-${SIMG##*:}-$ARCH.tar"
  APPFILE=
  [ -n "$APPNAME" ] && [ -f "$HERE/third-party/$APPNAME" ] && APPFILE="$HERE/third-party/$APPNAME"
  if [ "$HAVE" = yes ]; then
    FROM=here
    note "The slicer image is on the machine already."
  elif [ -f "$STAR" ]; then
    FROM=stick
    note "Checking slicer/$(basename "$STAR") on the USB stick (a minute)"
    slicer_is_pinned "$STAR" "$SPIN" || fail "slicer/$(basename "$STAR") is not the slicer image this installer names ($SPIN)." \
      "Make the USB stick again with this version's installer (option 2, Make an installer USB stick)."
  else
    FROM=net
    note "The slicer image is not on a USB stick here, so it is fetched from ghcr.io (about 230 MB)."
  fi
  if [ -n "$APPFILE" ]; then
    [ "$(sha256sum "$APPFILE" | awk '{print $1}')" = "$APPSUM" ] || fail "third-party/$APPNAME does not match the checksum this installer names." \
      "Make the USB stick again with this version's installer (option 2, Make an installer USB stick)."
    note "OrcaSlicer is on the USB stick: nothing is fetched for it."
  else
    note "OrcaSlicer is fetched by the slicer at its first start, from GitHub (about 200 MB), and checked against its lock."
  fi
  if [ "$MODE" = check ]; then
    step "The check is done"
    note "Would add automatic slicing to printfarm in $DDIR: the slicer image ($(from_where "$FROM")), the folder slicer-data,"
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
      "Without internet: make a USB stick with this installer (option 2) on a computer that is online, and run this line from it."
  fi
  if ! is_pinned "$SIMG" "$SPIN"; then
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
  note "Starting the slicer, and restarting printfarm to use it"
  ( cd "$DDIR" && docker compose up -d ) || fail "Docker Compose could not start the slicer. See: cd $DDIR && sudo docker compose logs slicer"
  step "Automatic slicing is added"
  note "Slicer ${SIMG##*:} (image ${SPIN#sha256:}) in $DDIR, with its data in $DDIR/slicer-data."
  note "Added: the slicer's address and key in $ENVFILE, and the slicer profile in $DDIR/.env."
  note "Nothing else was changed: your printers, jobs, files, users and settings are as they were."
  [ -n "$APPFILE" ] && note "OrcaSlicer was copied from the USB stick." || note "The first start of the slicer fetches OrcaSlicer, which takes a few minutes."
  note "Settings › Slicing shows when the slicer is ready."
  exit 0
}
# --add orca: the full OrcaSlicer in the browser, afterwards (docs/operations/docker.md, "The full OrcaSlicer in the
# browser"). Like --add slicer: the installation is kept as it is, and only the gate's key, the folders and the
# orca-gui profile are added. The image is loaded from the USB stick (third-party/orcaslicer-<arch>.tar, checked against
# the checksum written beside it), or else fetched from its own source, which the person asks for by running this line.
# The room the full OrcaSlicer takes in Docker: LinuxServer.io's image, about 1.3 GB packed, is about 5 GB on the
# disk once loaded (said to the user since the add-on came, docs/design/orca-gui.md). It is loaded from the stick or
# fetched straight into Docker, so it needs that room once.
ORCA_ROOM_KB=5000000
add_orca() {
  DDIR=/opt/printfarm-docker
  HERE=$(cd "$(dirname "$SELF")" && pwd)
  step "Adding the full OrcaSlicer in the browser"
  [ -f "$DDIR/compose.yaml" ] || fail "printfarm is not installed in Docker on this machine ($DDIR)." \
    "Install it first: sudo sh printfarm-install-linux.sh --this-machine"
  have_compose || fail "Docker with Docker Compose is not available, so OrcaSlicer cannot be added."
  grep -q '^  orca-gui:' "$DDIR/compose.yaml" || fail "$DDIR/compose.yaml has no orca-gui service: it is from an older version." \
    "Update printfarm first (Settings › Update), then run this line again."
  ENVFILE=$DDIR/printfarm.env
  PROFILES=$(sed -n 's/^COMPOSE_PROFILES=//p' "$DDIR/.env" 2>/dev/null | tail -n 1)
  case ",$PROFILES," in
    *,orca-gui,*) note "The full OrcaSlicer is added already. Nothing on the machine has been changed."; exit 0 ;;
  esac
  O_FREE=$(df -Pk /var/lib 2>/dev/null | awk 'NR == 2 {print $4}')
  if [ -n "$O_FREE" ] && [ "$O_FREE" -lt "$ORCA_ROOM_KB" ]; then
    fail "There is too little free space for the full OrcaSlicer ($(gb "$O_FREE") free, needs about $(gb "$ORCA_ROOM_KB"))." \
      "Delete something you do not need, or use a larger disk. Nothing on the machine has been changed."
  fi
  OTAR="$HERE/third-party/orcaslicer-$ARCH.tar"
  if [ -f "$OTAR" ]; then
    WANT=$(sed -n 's/^SHA256: \([0-9a-f]\{64\}\) .*/\1/p' "$HERE/third-party/orcaslicer-$ARCH.txt" 2>/dev/null | head -n 1)
    [ -n "$WANT" ] || fail "third-party/orcaslicer-$ARCH.txt is missing or has no checksum." \
      "Make the USB stick again with this version's installer (option 2)."
    note "Checking third-party/orcaslicer-$ARCH.tar on the USB stick (a minute)"
    [ "$(sha256sum "$OTAR" | awk '{print $1}')" = "$WANT" ] || fail "third-party/orcaslicer-$ARCH.tar does not match its checksum." \
      "Make the USB stick again with this version's installer (option 2)."
    ORCA_FROM=stick
  else
    [ "$OFFLINE" = no ] || fail "The full OrcaSlicer is not on a USB stick here, and --offline was given."
    ORCA_FROM=net
    note "It is not on a USB stick here, so it is fetched from its own source, lscr.io (about 1.3 GB)."
  fi
  note "OrcaSlicer itself, in the web browser, behind printfarm's login, on port 8443. It is not part of printfarm:"
  note "the image is LinuxServer.io's (about 5 GB on the disk). Whoever gets in can do anything inside its container."
  if [ "$MODE" = check ]; then
    step "The check is done"
    note "Would add the full OrcaSlicer ($(from_where "$ORCA_FROM")), the gate's key in printfarm.env and the orca-gui profile."
    exit 0
  fi
  DTMP=$(mktemp -d /tmp/printfarm-install.XXXXXX)
  trap 'rm -rf "$DTMP"' EXIT
  if [ "$ORCA_FROM" = stick ]; then
    note "Loading the full OrcaSlicer (several minutes)"
    docker load -i "$OTAR" > "$DTMP/load.log" 2>&1 || { tail -n 5 "$DTMP/load.log"; fail "Could not load the image into Docker."; }
  else
    ( cd "$DDIR" && docker compose --profile orca-gui pull orca-gui ) > "$DTMP/load.log" 2>&1 \
      || { tail -n 5 "$DTMP/load.log"; fail "Could not fetch the full OrcaSlicer. Is this machine online?"; }
  fi
  CHANGED=yes
  app_dir 0750 "$DDIR/orca-gui-data" "$DDIR/orca-gate-data"
  app_dir 0770 "$DDIR/orca-exchange"
  ENVNEW=$(mktemp) || fail "Could not make a temporary file."
  { grep -v -e '^PRINTFARM_ORCA_GATE_PORT=' -e '^PRINTFARM_ORCA_EXCHANGE=' "$ENVFILE" || true; } > "$ENVNEW"
  [ -z "$(tail -c 1 "$ENVNEW")" ] || echo >> "$ENVNEW"
  if ! grep -q '^PRINTFARM_ORCA_GATE_KEY=..' "$ENVNEW"; then
    # The key between the app and the gate is made here and never shown.
    grep -v '^PRINTFARM_ORCA_GATE_KEY=' "$ENVNEW" > "$ENVNEW.k" || true
    printf 'PRINTFARM_ORCA_GATE_KEY=%s\n' "$(head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n')" >> "$ENVNEW.k"
    mv "$ENVNEW.k" "$ENVNEW"
  fi
  printf 'PRINTFARM_ORCA_GATE_PORT=8443\nPRINTFARM_ORCA_EXCHANGE=/exchange\n' >> "$ENVNEW"
  cat "$ENVNEW" > "$ENVFILE" && rm -f "$ENVNEW"
  NEW=${PROFILES:+$PROFILES,}orca-gui
  { grep -v '^COMPOSE_PROFILES=' "$DDIR/.env" 2>/dev/null || true; } > "$DDIR/.env.part"
  [ -z "$(tail -c 1 "$DDIR/.env.part")" ] || echo >> "$DDIR/.env.part"
  echo "COMPOSE_PROFILES=$NEW" >> "$DDIR/.env.part"
  mv "$DDIR/.env.part" "$DDIR/.env"
  note "Starting OrcaSlicer and its gate, and restarting printfarm so that it shows the button"
  ( cd "$DDIR" && docker compose up -d ) || fail "Docker Compose could not start OrcaSlicer. See: cd $DDIR && sudo docker compose logs orca-gui"
  step "The full OrcaSlicer is added"
  note "Open it with \"Open OrcaSlicer\" on the Files page. It answers at $(orca_url) with its own certificate."
  note "The browser warns about that certificate the first time: expected for this address and port 8443."
  note "Nothing else was changed."
  exit 0
}
# --add camera: ffmpeg for the camera pictures from X1, H2 and P2S printers, afterwards. The installation is kept as it
# is: the file goes in addons/, compose.yaml gets its line when it is from before 1.0.21, and printfarm restarts.
add_camera() {
  DDIR=/opt/printfarm-docker
  HERE=$(cd "${FROM:-$(dirname "$SELF")}" && pwd)
  step "Adding the camera add-on"
  if [ ! -f "$DDIR/compose.yaml" ]; then
    if dpkg-query -W -f '${Status}' printfarm 2>/dev/null | grep -q "install ok installed"; then
      fail "printfarm here is installed from the .deb, without Docker. Add ffmpeg with Linux's own package instead:" "sudo apt install ffmpeg"
    fi
    fail "printfarm is not installed in Docker by this installer on this machine ($DDIR)." \
      "Install it first: sudo sh printfarm-install-linux.sh --this-machine" \
      "With the Docker line from ghcr.io, add it with that line and --add camera: docs/operations/docker.md, \"The camera add-on\"."
  fi
  have_compose || fail "Docker with Docker Compose is not available, so the camera add-on cannot be added."
  cam_lock || fail "This installer names no ffmpeg for this processor ($ARCH)."
  IMG=$(sed -n 's/^ *image: *\(printfarm:[^ #]*\).*/\1/p' "$DDIR/compose.yaml" | head -n 1)
  docker run --rm --network none --entrypoint /opt/printfarm/python/bin/python3 "${IMG:-printfarm}" -I -c "import app.ffmpeg" >/dev/null 2>&1 \
    || fail "The printfarm installed here is from before 1.0.21, which does not know the camera add-on." \
            "Update printfarm first (Settings › Update), then run this line again."
  if [ -f "$DDIR/addons/ffmpeg" ] && [ "$(sha256sum "$DDIR/addons/ffmpeg" | awk '{print $1}')" = "$FFBIN" ] \
     && grep -q '^ *- \./addons:/opt/addons:ro' "$DDIR/compose.yaml"; then
    note "The camera add-on is added already (ffmpeg $FFVER). Nothing on the machine has been changed."
    exit 0
  fi
  CAMTAR="$HERE/third-party/ffmpeg/$ARCH/$FFNAME"
  if [ -f "$CAMTAR" ]; then
    CAM_FROM=stick
    note "ffmpeg is on the USB stick: nothing is fetched."
  else
    [ "$OFFLINE" = no ] || fail "The camera add-on is not on a USB stick here, and --offline was given."
    CAM_FROM=net CAMTAR=
    note "ffmpeg is not on a USB stick here, so it is fetched from its release page on GitHub ($((FFSIZE / 1048576)) MB)."
  fi
  note "Adding it restarts printfarm for about a minute. Prints in progress carry on at the printers."
  if [ "$MODE" = check ]; then
    step "The check is done"
    note "Would add ffmpeg $FFVER ($(from_where "$CAM_FROM")) to $DDIR/addons, and restart printfarm."
    exit 0
  fi
  cam_add "$CAMTAR" "$IMG" "$DDIR" || fail "The camera add-on was not added: $CAM_WHY." \
    "printfarm runs as before. Without internet: make a USB stick with this installer (option 2) on a computer that is online."
  CHANGED=yes
  cam_mount "$DDIR/compose.yaml" || fail "The camera add-on was not added: $CAM_WHY."
  ( cd "$DDIR" && docker compose up -d --force-recreate --no-deps printfarm ) || fail "Docker Compose could not restart printfarm. See: cd $DDIR && sudo docker compose logs printfarm"
  step "The camera add-on is added"
  note "ffmpeg $FFVER in $DDIR/addons. Nothing else was changed."
  note "Pictures from X1, H2 and P2S also need \"LAN-only liveview\" switched on at the printer."
  exit 0
}
case "$ADD" in
  slicer) add_slicing ;;
  orca) add_orca ;;
  camera) add_camera ;;
esac

# --- 1b. what is here already (docs/design/installer-docker.md) ------------------------------------------------
# printfarm's files: the folder printfarm-docker-<version> beside this file (docs/operations/docker.md), with the
# images, compose.yaml, printfarm.env, the update helper and SHA256SUMS. Docker itself is used as it is when it is
# on the machine. Otherwise it is installed from the folder docker/ beside this file, if the stick has Docker's
# packages for this system (I3b), and else fetched from download.docker.com, for which the machine must be online.
if [ -n "$FROM" ]; then
  [ -d "$FROM" ] || fail "--from: $FROM is not a folder."
  HERE=$(cd "$FROM" && pwd)
else
  HERE=$(cd "$(dirname "$SELF")" && pwd)
fi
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

# Where printfarm's files come from (operator 2026-12-11): the folder printfarm-docker-<version> beside this file,
# which a USB stick made by this installer carries, or else printfarm's release of this installer's own version,
# fetched only after the person has said yes on the screen that lists what is fetched (or with --yes).
BUNDLE_FROM=stick
if [ -z "$BUNDLE" ]; then
  BUNDLE_FROM=net
  case "$RELEASE_TAG" in
    ''|*@*) fail "printfarm's files (the folder printfarm-docker-<version>) are not beside this file, and this copy of" \
              "the installer is not from a release, so it does not know where to fetch them." \
              "Put the folder beside it (packaging/docker/build.py makes it), or use the installer from a release." ;;
  esac
  [ "$OFFLINE" = no ] || fail "printfarm's files (the folder printfarm-docker-<version>) are not beside this file, and --offline was given." \
    "Make a USB stick with this installer on a computer that is online (option 2), and run the installer from it."
  TAG=${RELEASE_TAG#v}
fi
RELEASE=${PRINTFARM_INSTALL_RELEASE:-https://github.com/graabror/printfarm/releases/download/$RELEASE_TAG}
# slicer.txt of the Docker folder, or the copy built into this installer when the folder is fetched later: the same
# file, from the same build.
sltxt() {
  if [ -n "$BUNDLE" ] && [ -f "$BUNDLE/slicer.txt" ]; then sed -n "s/^$1=//p" "$BUNDLE/slicer.txt"
  else printf '%s\n' "$SLICER_TXT" | sed -n "s/^$1=//p"; fi
}

# --- 1c. the scan: what this machine has (operator 2026-12-11) ---------------------------------------------------
MEM_KB=$(awk '/^MemTotal:/ {print $2}' /proc/meminfo 2>/dev/null)
FREE_KB=$(df -Pk /var/lib 2>/dev/null | awk 'NR == 2 {print $4}')
if have_compose; then DOCKER_SEEN="$(docker --version 2>/dev/null | sed 's/,.*//'), with Compose $(docker compose version --short 2>/dev/null)"
elif command -v docker >/dev/null 2>&1; then DOCKER_SEEN="installed, without Docker Compose v2"
else DOCKER_SEEN="not installed: Docker Engine will be installed"; fi
port_used() { command -v ss >/dev/null 2>&1 && ss -Hltn "sport = :$1" 2>/dev/null | grep -q .; }
attempt_port() {  # attempt_port <port>: an unfinished attempt's own container has it, and is set up again
  [ "$UNFINISHED" = yes ] && docker ps --filter label=com.docker.compose.project=printfarm --filter "publish=$1" \
    --format '{{.ID}}' 2>/dev/null | grep -q .
}
deb_port() {  # deb_port <port>: the printfarm installed from the .deb has it
  [ "$DEB_HERE" = yes ] || return 1
  DEB_PID=$(systemctl show -p MainPID --value printfarm 2>/dev/null)
  [ "${DEB_PID:-0}" != 0 ] && ss -Hltnp "sport = :$1" 2>/dev/null | grep -q "pid=$DEB_PID,"
}
free_port() {  # free_port <port>: the first free one of the 20 after it. 8443 is the full OrcaSlicer's.
  P=$1
  while [ "$P" -lt $(($1 + 20)) ] && [ "$P" -lt 65535 ]; do
    P=$((P + 1))
    [ "$P" != 8443 ] || continue
    if ! port_used "$P" || attempt_port "$P"; then echo "$P"; return; fi
  done
}
PORT_SEEN=free PORT_BUSY=no
if port_used "$HOST_PORT"; then
  if attempt_port "$HOST_PORT"; then PORT_SEEN="in use by the earlier attempt, which is set up again"
  elif deb_port "$HOST_PORT"; then PORT_SEEN="in use by the printfarm that is installed now"
  else PORT_SEEN="in use by another program" PORT_BUSY=yes; fi
fi
if [ "$DEB_HERE" = yes ]; then PF_SEEN="installed from the .deb ($(dpkg-query -W -f '${Version}' printfarm 2>/dev/null))"
elif [ "$UNFINISHED" = yes ]; then PF_SEEN="an earlier attempt in $DDIR did not finish; it is set up again"
else PF_SEEN="not installed"; fi
step "This machine"
note "System:      ${OSNAME:-unknown}"
note "Processor:   $KIND"
[ -z "$MEM_KB" ] || note "Memory:      $(gb "$MEM_KB")"
[ -z "$FREE_KB" ] || note "Free disk:   $(gb "$FREE_KB")"
note "Docker:      $DOCKER_SEEN"
note "printfarm:   $PF_SEEN"
note "Port $HOST_PORT:   $PORT_SEEN"
if [ "$BUNDLE_FROM" = stick ]; then note "Files:       printfarm $TAG, from $(basename "$BUNDLE") beside this file"
else note "Files:       printfarm $TAG, from printfarm's release page (only after you say yes below)"; fi

# Whether the stick carries automatic slicing for this machine's processor (the installer's option 2 puts it there).
# The checksums are checked later, before anything is loaded.
STICK_SLICING=no
SL_IMG=$(sltxt SLICER_IMAGE)
SL_APP=$(sltxt "APPIMAGE_$ARCH" | cut -d' ' -f1)
if [ -n "$SL_IMG" ] && [ -f "$HERE/slicer/printfarm-slicer-${SL_IMG##*:}-$ARCH.tar" ] \
   && [ -n "$SL_APP" ] && [ -f "$HERE/third-party/$SL_APP" ]; then
  STICK_SLICING=yes
fi

WAY=docker
# --- 1d. move an installation from the .deb to Docker (docs/design/installer-docker.md, I5; operator 2026-12-11) ---
# Offered, never assumed: Enter alone and no keyboard leave the .deb installation as it is.
MOVE=no
if [ "$DEB_HERE" = yes ]; then
  MOVE=$(echo "${PRINTFARM_INSTALL_MOVE:-}" | tr -d ' ')
  case "$MOVE" in
    ''|no|yes) ;;
    *) fail "PRINTFARM_INSTALL_MOVE must be no or yes (got: $MOVE)." ;;
  esac
  if [ -z "$MOVE" ] && [ "$HAVE_TTY" = yes ] && [ "$MODE" != check ]; then
    step "printfarm is installed from the .deb on this machine"
    note "1) Leave it as it is. Update it with printfarm-deb-installer.sh, or under Settings › Update."
    note "2) Move it to Docker. printfarm then runs in a container, with the same printers, jobs, files,"
    note "   users and settings. Automatic slicing needs Docker. printfarm will be unavailable for a few minutes."
    note "   The installation that is here now is stopped and kept, so you can go back."
    while :; do
      printf '    Type a number and press Enter, or press Enter for 1: '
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
  if [ "$MOVE" = no ] && [ "$MODE" = check ]; then
    step "The check is done"
    note "printfarm is installed from the .deb here, and stays as it is unless you choose to move it to Docker."
    note "To check the move: sudo PRINTFARM_INSTALL_MOVE=yes sh $(basename "$SELF") --check"
    note "Nothing has been changed, and nothing was fetched."
    exit 0
  fi
  if [ "$MOVE" = no ]; then
    step "printfarm stays as it is"
    note "printfarm is installed from the .deb here, and is left as it is. To update it: printfarm-deb-installer.sh"
    note "of the same version, or Settings › Update. Nothing on the machine has been changed."
    exit 0
  fi
fi

if [ "$WAY" = docker ]; then
  ACTION=install
  NEW=$TAG
  ENVFILE=$DDIR/printfarm.env
  ADMIN_CMD="cd $DDIR && sudo docker compose exec printfarm printfarm create-admin"
  # /var/tmp, not /tmp: printfarm's files fetched from the release (about 150 MB) may not fit in a /tmp in memory.
  DTMP=$(mktemp -d /var/tmp/printfarm-install.XXXXXX 2>/dev/null || mktemp -d /tmp/printfarm-install.XXXXXX)
  trap 'rm -rf "$DTMP"' EXIT

  # One way to ask (operator 2026-12-16): y or n for a yes or no, and numbers only to choose between things.
  yesno() {  # yesno <y or n, what Enter alone gives>: ANSWER=yes or no, from the keyboard
    while :; do
      printf '    Type y or n and press Enter, or press Enter for %s: ' "$1"
      read -r CHOICE < /dev/tty || CHOICE=
      case "${CHOICE:-$1}" in [yY]|[yY][eE][sS]) ANSWER=yes ;; [nN]|[nN][oO]) ANSWER=no ;; *) note "Type y or n."; continue ;; esac
      break
    done
  }
  ASKING=no
  [ "$HAVE_TTY" = yes ] && [ "$MODE" != check ] && [ -z "$YES" ] && ASKING=yes

  step "Checking the machine for Docker"
  [ "$UNFINISHED" = yes ] && note "An earlier attempt in $DDIR did not finish. It is set up again."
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
              "Or install printfarm without Docker: printfarm-deb-installer.sh (docs/operations/deb.md)." ;;
    esac
    DSET="$HERE/docker/$DREPO-$CODE/$ARCH"
    if [ -f "$DSET/InRelease" ]; then
      DOCKER_FROM=stick
      note "Docker is not installed. Its packages are on the USB stick ($DREPO $CODE, $ARCH). Nothing is fetched."
    else
      DOCKER_FROM=net
      [ "$OFFLINE" = no ] || fail "Docker is not installed, its packages for this system ($DREPO $CODE, $ARCH) are not beside this file," \
        "and --offline was given. Make a USB stick for this system with this installer (option 2)."
      [ -d "$HERE/docker" ] && note "The USB stick has Docker's packages, but not for this system ($DREPO $CODE, $ARCH)."
      note "Docker is not installed. It will be fetched from download.docker.com ($DREPO $CODE)."
    fi
  fi
  # The port: a person is offered the next free one. With nobody to ask it stops: an address is not changed unseen.
  if [ "$MOVE" = no ] && [ "$PORT_BUSY" = yes ]; then
    FREEP=$(free_port "$HOST_PORT")
    if [ "$ASKING" = yes ] && [ -n "$FREEP" ]; then
      step "Port $HOST_PORT is in use"
      note "Another program on this machine uses port $HOST_PORT. printfarm can use port $FREEP instead: its address then"
      note "ends with :$FREEP. Use port $FREEP?"
      yesno y
      if [ "$ANSWER" = yes ]; then HOST_PORT=$FREEP PORT_BUSY=no; fi
    fi
    [ "$PORT_BUSY" = no ] || fail "Port $HOST_PORT is already used by another program on this machine." \
      "Stop that program, or choose another port, for example: sudo sh printfarm-install-linux.sh --port ${FREEP:-8080}"
  fi
  # printfarm's image is about 60 MB packed; fetched from the release it is counted as 200 MB, with the archive.
  if [ "$BUNDLE_FROM" = stick ]; then IMG_KB=$(du -k "$BUNDLE/printfarm-$TAG-$ARCH.tar" | awk '{print $1}'); else IMG_KB=200000; fi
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
      "Update it instead with printfarm-deb-installer.sh."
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
        fail "There is too little free space on the machine to move the data ($(gb "$F") free at $D, needs $(gb $(( ${DATA_KB:-0} * 3 + 200000 ))))." \
             "Delete old backups under Settings › Backup, or use a larger disk."
      fi
    done
  fi
  FREE_KB=$(df -Pk /var/lib 2>/dev/null | awk 'NR == 2 {print $4}')
  if [ -n "$FREE_KB" ] && [ "$FREE_KB" -lt "$NEED_KB" ]; then
    fail "There is too little free space on the machine ($(gb "$FREE_KB"), needs $(gb "$NEED_KB"))." \
         "Delete something you do not need, or use a larger disk."
  fi

  check_bundle() {
    step "Checking the files in $(basename "$BUNDLE")"
    for f in "printfarm-$TAG-$ARCH.tar" compose.yaml printfarm.env printfarm-update printfarm-update.path printfarm-update.service; do
      check_sum "$f"
    done
    # slicer.txt says which slicer belongs to this version: it must be the one the folder's SHA256SUMS lists.
    [ ! -f "$BUNDLE/slicer.txt" ] || check_sum slicer.txt
    # ffmpeg.txt names the camera add-on and its checksums.
    [ ! -f "$BUNDLE/ffmpeg.txt" ] || check_sum ffmpeg.txt
    note "Checksums OK. Version $TAG."
  }
  check_sum() {
    WANT=$(awk -v f="$1" '$2 == f || $2 == "*" f {print $1}' "$BUNDLE/SHA256SUMS" | head -n 1)
    [ -n "$WANT" ] && [ -f "$BUNDLE/$1" ] || fail "The file $1 is missing in the folder $(basename "$BUNDLE")." \
      "Copy the whole folder printfarm-docker-<version> to the USB stick again."
    GOT=$(sha256sum "$BUNDLE/$1" | awk '{print $1}')
    [ "$GOT" = "$WANT" ] || fail "The file $1 is damaged (the checksum does not match)." \
      "Copy the folder to the USB stick again. Eject the USB stick properly before you remove it."
  }
  [ "$BUNDLE_FROM" = net ] || check_bundle

  # Docker's packages from the stick (I3b). The build tool has no way to check Docker's signature on Windows
  # or macOS, so it is checked here, against the key Docker documents (docs.docker.com/engine/install): the
  # signed list (InRelease) names the checksum of the package list, which names the checksum of each package.
  # Then apt is asked, without changing anything, whether the machine has everything the packages need.
  DOCKER_KEY=9DC858229FC7DD38854AE2D88D81803C0EBFCD88
  DOCKER_PKGS="containerd.io docker-ce docker-ce-cli docker-buildx-plugin docker-compose-plugin"
  # apt for the stick's packages sees only those packages and what the machine has installed. The machine's own
  # sources are never read: a machine installed from a DVD has a "deb cdrom:" line, and apt then sat waiting for the
  # disc without a word (Debian 13, 2026-12-18); a mirror without network would wait too. Its sources list is left as
  # it is. No apt step waits for ever: stdin is closed, so apt cannot ask, and each step has a time limit.
  APT_STICK="apt-get -o Dir::Etc::SourceList=/dev/null -o Dir::Etc::SourceParts=$DTMP/apt-parts"
  APT_STICK="$APT_STICK -o Dir::State::lists=$DTMP/apt-lists -o Dir::Cache::pkgcache= -o Dir::Cache::srcpkgcache="
  if command -v timeout >/dev/null 2>&1; then APT_LIMIT="timeout"; else APT_LIMIT=; fi
  # apt_within <seconds> <log> <apt-get arguments...>: 0 when apt succeeded, 124 (or 137) when it ran out of time.
  apt_within() {
    AW_S=$1 AW_LOG=$2
    shift 2
    if [ -n "$APT_LIMIT" ]; then $APT_LIMIT -k 10 "$AW_S" "$@" < /dev/null > "$AW_LOG" 2>&1; else "$@" < /dev/null > "$AW_LOG" 2>&1; fi
  }
  CD='^[[:space:]]*deb\(-src\)\{0,1\}[[:space:]].*cdrom:'  # a cdrom: line in a .list file, deb or deb-src
  has_cdrom() {  # the machine's package sources name a DVD or CD
    grep -q -s "$CD" /etc/apt/sources.list /etc/apt/sources.list.d/*.list \
      || grep -q -s '^[[:space:]]*URIs:.*cdrom:' /etc/apt/sources.list.d/*.sources
  }
  # For apt online: the machine's sources without its cdrom: ones, as copies in $DTMP, in APT_NET. With a cdrom: line
  # beside a mirror, "apt-get update" stops at once ("Please use apt-cdrom to make this CD-ROM recognized"). The
  # machine's files are not changed, and List-Cleanup=0 keeps the disc's package lists. Without a cdrom: source,
  # APT_NET is empty and apt reads the machine's sources as they are.
  net_sources() {
    APT_NET=
    has_cdrom || return 0
    NS=$(mktemp -d "$DTMP/apt-net.XXXXXX")  # a new folder each time, so nothing is removed
    mkdir "$NS/parts"
    grep -v -s "$CD" /etc/apt/sources.list > "$NS/sources.list" || true
    for F in /etc/apt/sources.list.d/*.list; do
      [ -f "$F" ] && { grep -v "$CD" "$F" > "$NS/parts/$(basename "$F")" || true; }
    done
    for F in /etc/apt/sources.list.d/*.sources; do
      [ -f "$F" ] && awk 'BEGIN {RS = ""; ORS = "\n\n"}
        {n = split($0, l, "\n"); c = 0; for (i = 1; i <= n; i++) if (l[i] ~ /^[ \t]*URIs:.*cdrom:/) c = 1; if (!c) print}' \
        "$F" > "$NS/parts/$(basename "$F")"
    done
    APT_NET="-o Dir::Etc::SourceList=$NS/sources.list -o Dir::Etc::SourceParts=$NS/parts -o APT::Get::List-Cleanup=0"
    note "The machine's DVD or CD (cdrom:) package source is left out here; everything comes from the internet."
  }
  mirror_line() {  # the line for the system's own mirror, for a machine whose only source is its DVD
    case $DREPO-$ARCH in
      ubuntu-amd64|ubuntu-i386) echo "deb http://archive.ubuntu.com/ubuntu $CODE main" ;;
      ubuntu-*) echo "deb http://ports.ubuntu.com/ubuntu-ports $CODE main" ;;
      *) echo "deb http://deb.debian.org/debian $CODE main" ;;
    esac
  }
  apt_slow() {  # the message when apt ran out of time (the limit of the last apt_within)
    tail -n 15 "$1"
    if has_cdrom; then
      fail "apt did not finish within $((AW_S / 60)) minutes. This machine's package sources name a DVD or CD (a line with cdrom:)," \
           "and apt may be waiting for that disc. Put the disc in, or put # in front of the cdrom line in" \
           "/etc/apt/sources.list, and run this file again."
    fi
    fail "apt did not finish within $((AW_S / 60)) minutes. See the messages above." \
         "Is another installation or update running (apt, unattended-upgrades)? Wait for it, and run this file again."
  }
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
    # A simulation never fetches anything. Not --no-download: it forbids fetching a package that the machine's
    # package lists also offer, so with lists present (the stick's own system packages, or a missing dependency)
    # apt stopped with "Unable to fetch some archives" on every apt version, and the offline installation with it.
    mkdir -p "$DTMP/apt-parts" "$DTMP/apt-lists/partial"
    apt_within 300 "$DTMP/sim.log" $APT_STICK -s --no-install-recommends install "$DTMP"/debs/*.deb || SIM=$?
    case $SIM in 124|137) apt_slow "$DTMP/sim.log" ;; esac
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
    if [ "$SIM" != 0 ]; then
      tail -n 15 "$DTMP/sim.log"
      fail "Docker's packages cannot be installed on this machine as it is. See the messages above."
    fi
    note "The machine has everything Docker's packages need."
  fi

  [ "$MOVE" = yes ] || ask_login

  # --- the add-ons (operator 2026-12-11 and 2026-12-16) ------------------------------------------------------------
  # First what this machine can have and from where, then one question: the recommended choices, or one at a time.
  # Nothing is fetched here: the person sees the whole list, with what comes from the internet, and says yes on the
  # screen below. With no keyboard, --with and --without answer; without them, an add-on on the stick is added (it was
  # chosen when the stick was made) and nothing is fetched for one. The full OrcaSlicer is never added unasked.
  NETFETCH=   # what is fetched from the internet, one line per thing, for the screen before anything is changed
  netfetch() { NETFETCH="$NETFETCH$1
"; }
  [ "$BUNDLE_FROM" = net ] && netfetch "printfarm $TAG (about 150 MB), from printfarm's release page on GitHub"
  [ "$DOCKER_FROM" = net ] && netfetch "Docker Engine (about 100 MB), from download.docker.com"

  # Automatic slicing: printfarm's slicer image for this processor and the OrcaSlicer AppImage it uses, both named in
  # slicer.txt (operator 2026-12-09; docs/operations/usb.md).
  SIMAGE=$(sltxt SLICER_IMAGE)
  SPIN=$(sltxt "SLICER_IMAGE_ID_$ARCH")
  set -- $(sltxt "APPIMAGE_$ARCH")
  APPNAME=${1:-} APPSUM=${3:-}
  case "$APPNAME" in */*|.*|*..*) fail "slicer.txt names OrcaSlicer oddly ($APPNAME)." ;; esac
  STAR="$HERE/slicer/printfarm-slicer-${SIMAGE##*:}-$ARCH.tar"
  SLICER=$(addon_choice slicer)
  SL_FROM=
  if [ "$STICK_SLICING" = yes ]; then SL_FROM=stick
  elif [ -n "$SIMAGE" ] && [ -n "$SPIN" ] && [ "$OFFLINE" = no ]; then SL_FROM=net
  fi
  # It is the default only where it fits the machine (Kvalitet M1, L1, A2): 2.5 GB free on top of printfarm's own
  # need, and 2 GB of memory. The 2.5 GB: the slicer image takes about 1.9 GB in Docker once loaded (measured with
  # slicer 1.0.13 under Docker's containerd store: 469 MB packed, 1.91 GB on the disk), OrcaSlicer's AppImage about
  # 190 MB, and slicing itself needs room for a model and its print file. Otherwise the default is without it, and the reason is told.
  SL_WHY=
  SL_NEED=$(( 2500000 + ${NEED_KB:-0} ))
  if [ -n "$FREE_KB" ] && [ "$FREE_KB" -lt "$SL_NEED" ]; then
    SL_WHY="with it, printfarm needs about $(gb "$SL_NEED") free, and this machine has $(gb "$FREE_KB")."
  elif [ -n "$MEM_KB" ] && [ "$MEM_KB" -lt 1800000 ]; then
    SL_WHY="it needs at least 2 GB of memory, and this machine has $(gb "$MEM_KB")."
  fi
  SL_DEF=yes
  [ -n "$SL_FROM" ] && [ -z "$SL_WHY" ] || SL_DEF=no

  # The full OrcaSlicer in the browser (docs/design/orca-gui.md, B4). It runs behind a gate that follows printfarm's
  # login, never on its own. The image is not ours: it comes from the USB stick, where the stick maker put it from its
  # source, or Docker fetches it from that source.
  OTAR="$HERE/third-party/orcaslicer-$ARCH.tar"
  ORCA=$(addon_choice orca)
  ORCA_FROM=
  if [ -f "$OTAR" ]; then ORCA_FROM=stick
  elif [ "$OFFLINE" = no ]; then ORCA_FROM=net
  fi

  # The camera (docs/features/camera-addon.md): ffmpeg, from the USB stick or its release page. The installer cannot
  # know which printers the farm will have, so the default is yes when a person answers. Nothing here stops the
  # installation.
  [ -z "$BUNDLE" ] || [ ! -f "$BUNDLE/ffmpeg.txt" ] || FFMPEG_TXT=$(cat "$BUNDLE/ffmpeg.txt")
  CAMERA=$(addon_choice camera)
  CAM_FROM= CAMTAR= CAM_WHY=
  if cam_lock; then
    if [ -f "$HERE/third-party/ffmpeg/$ARCH/$FFNAME" ]; then CAM_FROM=stick CAMTAR="$HERE/third-party/ffmpeg/$ARCH/$FFNAME"
    elif [ "$OFFLINE" = no ]; then CAM_FROM=net; fi
  fi

  # One question for all three, when none of them is answered by --with or --without.
  QUICK=no
  if [ "$ASKING" = yes ] && [ -z "$SLICER$ORCA$CAMERA" ]; then
    step "Add-ons"
    note "printfarm works without add-ons, and each can be added later. Recommended for this machine:"
    note "  Automatic slicing: $SL_DEF. printfarm makes the print file itself from a 3D model."
    if [ -z "$SL_FROM" ]; then note "    (It is not on the USB stick.)"
    elif [ -n "$SL_WHY" ]; then note "    Why not: $SL_WHY"; fi
    note "  The full OrcaSlicer in the browser: no. For those who want to fix a model by hand."
    [ "$ORCA_FROM" != stick ] || note "    (It is on the USB stick. To add it, choose 2.)"
    if [ -n "$CAM_FROM" ]; then note "  The camera: yes. Pictures from X1, H2 and P2S printers (P1 and A1 do not need it)."
    else note "  The camera: no. Pictures from X1, H2 and P2S printers. (It is not on the USB stick.)"; fi
    note "1) Use the recommended choices"
    note "2) Let me choose"
    while :; do
      printf '    Type a number and press Enter, or press Enter for 1: '
      read -r CHOICE < /dev/tty || CHOICE=
      case "$CHOICE" in ''|1) QUICK=yes ;; 2) ;; *) note "Type 1 or 2."; continue ;; esac
      break
    done
    if [ "$QUICK" = yes ]; then
      SLICER=$SL_DEF ORCA=no
      if [ -n "$CAM_FROM" ]; then CAMERA=yes; else CAMERA=no; fi
    fi
  fi

  if [ "$QUICK" = no ]; then
    step "Add-on 1 of 3: automatic slicing"
    note "printfarm makes the print file itself from a 3D model (STL, or 3MF without print settings)."
    if [ -z "$SL_FROM" ]; then
      [ "$SLICER" = yes ] && fail "Automatic slicing was asked for, but it is not on the USB stick and cannot be fetched here." \
        "Without --offline, a release's installer fetches it; or make a USB stick with it (option 2)."
      SLICER=no
      note "It is not on the USB stick, so it is left out."
    else
      if [ "$SL_FROM" = stick ]; then note "It is on the USB stick: nothing is fetched. About 1.3 GB on the disk."
      else note "It is fetched from the internet: about 430 MB."; fi
      [ -z "$SL_WHY" ] || note "The default here is no: $SL_WHY"
      if [ -z "$SLICER" ] && [ "$ASKING" = yes ]; then
        note "Add automatic slicing?$([ "$SL_DEF" = no ] || printf ' (Recommended: yes)')"
        if [ "$SL_DEF" = yes ]; then yesno y; else yesno n; fi
        SLICER=$ANSWER
      elif [ -z "$SLICER" ] && [ "$SL_FROM" = stick ] && [ "$SL_DEF" = yes ]; then
        SLICER=yes
        note "No keyboard: added, as the USB stick was made with it."
      elif [ -z "$SLICER" ] && [ -n "$YES" ] && [ "$SL_DEF" = yes ]; then
        SLICER=yes
        note "--yes: added, as the default is yes."
      elif [ -z "$SLICER" ]; then
        SLICER=no
        [ "$MODE" = check ] || note "No answer given: not added (--with slicer adds it)."
      fi
    fi

    step "Add-on 2 of 3: the full OrcaSlicer in the browser"
    note "OrcaSlicer itself, in the web browser, to fix a model when automatic slicing fails. It is opened from"
    note "printfarm and follows printfarm's login. Whoever gets in can do anything inside OrcaSlicer's own container,"
    note "which sees only a folder it shares with printfarm. It is not part of printfarm. About 5 GB on the disk."
    case "$KIND" in *Raspberry*) note "On a Raspberry Pi it can be slow." ;; esac
    if [ "$ORCA_FROM" = stick ]; then note "It is on the USB stick: nothing is fetched."
    elif [ "$ORCA_FROM" = net ]; then note "It is fetched from the internet: about 1.3 GB."
    fi
    if [ -z "$ORCA_FROM" ]; then
      [ "$ORCA" = yes ] && fail "The full OrcaSlicer was asked for, but it is not on the USB stick, and --offline was given."
      ORCA=no
      note "It is not on the USB stick, so it is left out."
    elif [ -z "$ORCA" ] && [ "$ASKING" = yes ]; then
      note "Add the full OrcaSlicer?"
      yesno n
      ORCA=$ANSWER
    else
      ORCA=${ORCA:-no}
    fi

    step "Add-on 3 of 3: the camera"
    note "Needed for the camera pictures from X1, H2 and P2S printers, not for P1 and A1. About 150 MB on the disk."
    note "It is a program that is not part of printfarm."
    if [ -z "$CAM_FROM" ]; then
      note "It is not on the USB stick, so it is left out."
      [ "$CAMERA" != yes ] || CAM_WHY="it is not on this USB stick"
      if [ "$CAMERA" = yes ]; then CAMERA=failed; else CAMERA=no; fi
    else
      if [ "$CAM_FROM" = stick ]; then note "It is on the USB stick: nothing is fetched."
      else note "It is fetched from the internet: about $((FFSIZE / 1048576)) MB."; fi
      if [ -z "$CAMERA" ] && [ "$ASKING" = yes ]; then
        note "Install the camera add-on? (Recommended: yes)"
        yesno y
        CAMERA=$ANSWER
      elif [ -z "$CAMERA" ] && [ "$CAM_FROM" = stick ]; then
        CAMERA=yes
        note "No keyboard: added, as the USB stick was made with it."
      elif [ -z "$CAMERA" ] && [ -n "$YES" ]; then
        CAMERA=yes
        note "--yes: added, as the default is yes."
      elif [ -z "$CAMERA" ]; then
        CAMERA=no
        [ "$MODE" = check ] || note "No answer given: not added (--with camera adds it)."
      fi
    fi
  fi

  # The full OrcaSlicer only where it fits, on top of printfarm and slicing: otherwise left out, and said, with how to
  # add it later. The installation goes on without it.
  if [ "$ORCA" = yes ] && [ -n "$FREE_KB" ]; then
    O_NEED=$(( ${NEED_KB:-0} + ORCA_ROOM_KB ))
    [ "$SLICER" != yes ] || O_NEED=$(( O_NEED + 2500000 ))
    if [ "$FREE_KB" -lt "$O_NEED" ]; then
      note "The full OrcaSlicer is left out: with it, printfarm needs about $(gb "$O_NEED") free, and this machine has $(gb "$FREE_KB")."
      note "With more room, add it later: sudo sh printfarm-install-linux.sh --add orca"
      ORCA=no
    fi
  fi

  # The files on the stick are checked when every question is answered, so that nobody waits between two questions.
  if { [ "$SLICER" = yes ] && [ "$SL_FROM" = stick ]; } || { [ "$ORCA" = yes ] && [ "$ORCA_FROM" = stick ]; }; then
    step "Checking the add-ons on the USB stick (a minute or two)"
  fi
  if [ "$SLICER" = yes ] && [ "$SL_FROM" = stick ]; then
    # The stick maker wrote the image's checksum next to it, and slicer.txt in the Docker folder (itself in
    # that folder's SHA256SUMS) gives OrcaSlicer's. A file that has changed since is not used.
    WANT=$(sed -n 's/^SHA256: \([0-9a-f]\{64\}\) .*/\1/p' "${STAR%.tar}.txt" 2>/dev/null | head -n 1)
    [ -n "$WANT" ] && [ "$(sha256sum "$STAR" | awk '{print $1}')" = "$WANT" ] \
      || fail "slicer/$(basename "$STAR") does not match its checksum: the copy is damaged or changed." \
              "Make the USB stick again with this version's installer (option 2)."
    # The image must be the one this version names by its ID (slicer.txt is in the folder's SHA256SUMS), not only
    # match the text file written beside it: the config blob must hash to the ID, and both the OCI index's manifest
    # and the classic manifest.json (which Docker's classic store loads from) must name that config and the same
    # layers. Docker then checks every layer against the config's diff IDs (Kvalitet L4 and round 3, L1).
    if [ -n "$SPIN" ]; then
      slicer_is_pinned "$STAR" "$SPIN" \
        || fail "slicer/$(basename "$STAR") is not the slicer image this printfarm names ($SPIN)." \
                "Make the USB stick again with this version's installer (option 2)."
    else
      note "For this development build, slicer.txt gives no expected image. The only check uses the stick's own record."
    fi
    [ "$(sha256sum "$HERE/third-party/$APPNAME" | awk '{print $1}')" = "$APPSUM" ] \
      || fail "third-party/$APPNAME does not match the checksum in slicer.txt: the copy is damaged or changed." \
              "Make the USB stick again with this version's installer (option 2)."
    note "Automatic slicing: OK."
  fi
  if [ "$ORCA" = yes ] && [ "$ORCA_FROM" = stick ]; then
    # The checksum was written next to the file when the stick was made. A file that has changed since is not loaded.
    WANT=$(sed -n 's/^SHA256: \([0-9a-f]\{64\}\) .*/\1/p' "$HERE/third-party/orcaslicer-$ARCH.txt" 2>/dev/null | head -n 1)
    [ -n "$WANT" ] || fail "third-party/orcaslicer-$ARCH.txt is missing or has no checksum." \
                           "Make the USB stick again with this version's installer (option 2)."
    GOT=$(sha256sum "$OTAR" | awk '{print $1}')
    [ "$GOT" = "$WANT" ] || fail "third-party/orcaslicer-$ARCH.tar does not match its checksum: the copy is damaged or changed." \
                                 "Make the USB stick again with this version's installer (option 2)."
    note "The full OrcaSlicer: OK."
  fi
  if [ "$SLICER" = yes ] && [ "$SL_FROM" = net ]; then
    netfetch "Automatic slicing (about 230 MB), from ghcr.io; OrcaSlicer (about 200 MB) from GitHub at the slicer's first start"
  fi
  [ "$ORCA" = yes ] && [ "$ORCA_FROM" = net ] && netfetch "The full OrcaSlicer (about 1.3 GB), from lscr.io (LinuxServer.io)"
  [ "$CAMERA" = yes ] && [ "$CAM_FROM" = net ] && netfetch "The camera add-on, ffmpeg ($((FFSIZE / 1048576)) MB), from its release page on GitHub"

  # --- what will be done, before anything is changed (operator 2026-12-11) -----------------------------------------
  step "Ready to install"
  if [ "$MOVE" = yes ]; then
    note "Install printfarm $TAG in Docker in $DDIR. The installer will stop, keep and back up the current installation,"
    note "then restore the backup into the new installation."
  else
    note "printfarm $TAG in Docker, in $DDIR, on port $HOST_PORT."
  fi
  case "$DOCKER_FROM" in
    stick|net) note "Docker, which printfarm runs in, $(from_where "$DOCKER_FROM")." ;;
    *) note "Docker: the one on this machine, as it is." ;;
  esac
  if [ "$SLICER" = yes ] || [ "$ORCA" = yes ] || [ "$CAMERA" = yes ]; then
    note "Add-ons:"
    [ "$SLICER" = yes ] && note "  - automatic slicing, $(from_where "$SL_FROM")"
    [ "$ORCA" = yes ] && note "  - the full OrcaSlicer (LinuxServer.io's image), $(from_where "$ORCA_FROM")"
    [ "$CAMERA" = yes ] && note "  - the camera (the program ffmpeg), $(from_where "$CAM_FROM")"
  else
    note "Add-ons: none."
  fi
  LEFT_OUT= LATER=
  [ "$SLICER" = yes ] || LEFT_OUT=", automatic slicing" LATER=", slicer"
  [ "$ORCA" = yes ] || LEFT_OUT="$LEFT_OUT, the full OrcaSlicer" LATER="$LATER, orca"
  [ "$CAMERA" = yes ] || LEFT_OUT="$LEFT_OUT, the camera" LATER="$LATER, camera"
  if [ -n "$LEFT_OUT" ]; then
    LATER=${LATER#, }
    case "$LATER" in *,*) LATER="${LATER%%,*} (or: ${LATER#*, })" ;; esac
    note "Not added now: ${LEFT_OUT#, }. Add later with: sudo sh printfarm-install-linux.sh --add $LATER"
  fi
  if [ -n "$NETFETCH" ]; then
    note "From the internet:"
    printf '%s' "$NETFETCH" | while IFS= read -r L; do note "  - $L"; done
    note "Every file is checked against its checksum, and printfarm's against the release's signed list."
  else
    note "Nothing is fetched from the internet."
  fi
  if [ "$MODE" = check ]; then
    step "The check is done"
    note "Nothing has been changed, and nothing was fetched."
    if [ "${NOANSWER:-}" = yes ]; then
      note "To install: sudo sh $(basename "$SELF") --this-machine (with a person at the keyboard), or, to accept the defaults and be asked nothing: sudo sh $(basename "$SELF") --this-machine --yes"
    fi
    exit 0
  fi
  note "Nothing has been changed yet."
  if [ "$HAVE_TTY" = yes ] && [ -z "$YES" ]; then
    while :; do
      printf '    Press Enter to install, or type n and press Enter to stop: '
      read -r CHOICE < /dev/tty || CHOICE=
      case "$CHOICE" in ''|[yY]|[yY][eE][sS]) break ;; [nN]|[nN][oO]) fail "Stopped, as you chose." ;; *) note "Press Enter, or type n." ;; esac
    done
  elif [ -n "$NETFETCH" ] && [ -z "$YES" ]; then
    fail "Nobody is at the keyboard, and this needs files from the internet." \
      "Nothing is fetched without an answer: run it again with --yes, or from a USB stick that has the files."
  fi

  # --- printfarm's own files from its release (only after the yes above) ------------------------------------------
  if [ "$BUNDLE_FROM" = net ]; then
    step "Fetching printfarm $TAG from its release page"
    command -v curl >/dev/null 2>&1 || command -v wget >/dev/null 2>&1 \
      || fail "This needs the program curl or wget to fetch printfarm, and neither is on the machine." "Install one: sudo apt install curl"
    mkdir "$DTMP/release"
    fetch_url "$RELEASE/SHA256SUMS" "$DTMP/release/SHA256SUMS" \
      || fail "Could not fetch SHA256SUMS from $RELEASE." "Is the machine online? Without internet: make a USB stick (option 2) on a computer that is."
    # The installer fetches only its own release, which is always signed: a missing signature stops it (Kvalitet L2).
    { fetch_url "$RELEASE/SHA256SUMS.sig" "$DTMP/release/SHA256SUMS.sig" && [ -s "$DTMP/release/SHA256SUMS.sig" ]; } \
      || fail "Could not fetch SHA256SUMS.sig from $RELEASE: the release's list cannot be checked, so nothing is installed." \
              "Is the machine online? Run the installer again, or make a USB stick (option 2) on a computer that is."
    sig_ok "$DTMP/release/SHA256SUMS" "$DTMP/release/SHA256SUMS.sig"
    case $? in
      0) note "SHA256SUMS: the release key's signature matches." ;;
      1) fail "The signature on the release's SHA256SUMS does not match printfarm's release key. Nothing was installed." ;;
      *) note "This machine has no OpenSSL 3, so the signature on SHA256SUMS is not checked here. Every file is still"
         note "checked against SHA256SUMS, fetched from GitHub over HTTPS." ;;
    esac
    TGZ=$(awk '$2 ~ /^\*?printfarm-docker-[A-Za-z0-9.+_-]*\.tar\.gz$/ {sub(/^\*/, "", $2); print $2; exit}' "$DTMP/release/SHA256SUMS")
    [ -n "$TGZ" ] || fail "The release's SHA256SUMS lists no printfarm-docker-<version>.tar.gz."
    note "fetching $TGZ"
    fetch_url "$RELEASE/$TGZ" "$DTMP/release/$TGZ" || fail "Could not fetch $TGZ from $RELEASE." "Is the machine online?"
    WANT=$(awk -v f="$TGZ" '$2 == f || $2 == "*" f {print $1; exit}' "$DTMP/release/SHA256SUMS")
    [ "$(sha256sum "$DTMP/release/$TGZ" | awk '{print $1}')" = "$WANT" ] \
      || fail "$TGZ does not match the release's SHA256SUMS. Run the installer again."
    tar -xzf "$DTMP/release/$TGZ" -C "$DTMP/release" || fail "Could not unpack $TGZ."
    rm -f "$DTMP/release/$TGZ"
    BUNDLE=$DTMP/release/${TGZ%.tar.gz}
    T=$(sed -n 's/^ *image: printfarm:\(.*\)$/\1/p' "$BUNDLE/compose.yaml" 2>/dev/null | head -n 1)
    [ -n "$T" ] && [ -f "$BUNDLE/printfarm-$T-$ARCH.tar" ] || fail "$TGZ has no printfarm image for this processor ($ARCH)."
    TAG=$T NEW=$T
    check_bundle
  fi

  if [ "$DOCKER_FROM" = stick ]; then
    step "Installing Docker from the USB stick"
    CHANGED=yes
    export DEBIAN_FRONTEND=noninteractive
    note "This takes a few minutes. apt waits up to 5 minutes if another installation is running."
    # Not --no-download: apt then fails on local files ("Pathname to install is not absolute"). The check
    # above has shown that nothing has to be fetched, and apt knows no source to fetch from.
    R=0
    apt_within 1800 "$DTMP/apt.log" $APT_STICK -o DPkg::Lock::Timeout=300 -y --no-install-recommends install "$DTMP"/debs/*.deb || R=$?
    case $R in 124|137) apt_slow "$DTMP/apt.log" ;; esac
    if [ "$R" != 0 ]; then
      tail -n 25 "$DTMP/apt.log"
      fail "Installing Docker failed. See the messages above."
    fi
  elif [ "$NEED_DOCKER" = yes ]; then
    step "Installing Docker from download.docker.com (a few minutes)"
    CHANGED=yes
    net_sources
    APT="apt-get -o DPkg::Lock::Timeout=300 -y $APT_NET"
    export DEBIAN_FRONTEND=noninteractive
    # The machine's own sources are needed here; apt still never waits for ever (see apt_within above).
    R=0
    apt_within 900 "$DTMP/apt.log" $APT update || R=$?
    [ "$R" = 0 ] && { apt_within 900 "$DTMP/apt.log" $APT install ca-certificates curl || R=$?; }
    case $R in 124|137) apt_slow "$DTMP/apt.log" ;; esac
    if [ "$R" != 0 ]; then
      tail -n 15 "$DTMP/apt.log"
      [ -n "$APT_NET" ] && ! grep -q -s -e '^[[:space:]]*deb[[:space:]]' -e '^[[:space:]]*URIs:' "$NS/sources.list" "$NS"/parts/* \
        && fail "This machine's only package source is its DVD or CD (cdrom:), so apt has nowhere to fetch from." \
                "Add a line like this to /etc/apt/sources.list and run this file again:" \
                "    $(mirror_line)" \
                "Or install from a USB stick made with option 2, which needs no internet."
      fail "Could not fetch packages for the machine. Is it connected to the internet?" \
           "Docker needs the internet this once, or a USB stick made with option 2. printfarm-deb-installer.sh needs none."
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
    net_sources >/dev/null  # again, now with Docker's source
    APT="apt-get -o DPkg::Lock::Timeout=300 -y $APT_NET"
    R=0
    apt_within 900 "$DTMP/apt.log" $APT update || R=$?
    [ "$R" = 0 ] && { apt_within 1800 "$DTMP/apt.log" $APT install docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin || R=$?; }
    case $R in 124|137) apt_slow "$DTMP/apt.log" ;; esac
    if [ "$R" != 0 ]; then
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

  # Automatic slicing from ghcr.io: the image this version names by its ID, or none. An add-on never stops the
  # installation: printfarm is installed without it, and the end says how to add it.
  if [ "$SLICER" = yes ] && [ "$SL_FROM" = net ]; then
    step "Fetching the slicer from ghcr.io (about 230 MB)"
    if docker pull "$SIMAGE" > "$DTMP/pull.log" 2>&1 && is_pinned "$SIMAGE" "$SPIN"; then
      note "The slicer image is the one this version names ($SPIN)."
    else
      tail -n 5 "$DTMP/pull.log" | sed 's/^/    /'
      docker image inspect "$SIMAGE" >/dev/null 2>&1 && ! is_pinned "$SIMAGE" "$SPIN" \
        && docker image rm "$SIMAGE" >/dev/null 2>&1
      SLICER=failed
      note "Automatic slicing could not be fetched, or was not the image this version names. printfarm is installed without it."
      note "Add it later: sudo sh printfarm-install-linux.sh --add slicer"
    fi
  fi

  step "Setting up printfarm $TAG in $DDIR"
  CHANGED=yes
  install -d -m 0755 "$DDIR" /media
  for f in compose.yaml printfarm-update printfarm-update.path printfarm-update.service; do
    cp "$BUNDLE/$f" "$DDIR/$f"
  done
  chmod 0755 "$DDIR/printfarm-update"
  # Another port on this machine (--port): only the host side of the line changes; inside, printfarm keeps 8000.
  if [ "$HOST_PORT" != 8000 ] && [ "$MOVE" = no ]; then
    sed -i "s|\"0\.0\.0\.0:8000:8000\"|\"0.0.0.0:$HOST_PORT:8000\"|" "$DDIR/compose.yaml"
    grep -q "\"0.0.0.0:$HOST_PORT:8000\"" "$DDIR/compose.yaml" || fail "Could not set port $HOST_PORT in $DDIR/compose.yaml."
  fi
  # Which slicer belongs to this compose.yaml, pinned by its ID: --add slicing reads it, with any later installer.
  # The update helper never changes the slicer line in compose.yaml, so this stays true after updates.
  [ ! -f "$BUNDLE/slicer.txt" ] || cp "$BUNDLE/slicer.txt" "$DDIR/slicer.txt"
  if [ "$MOVE" = yes ]; then
    # The choices of the installation that is moved: who must log in, the networks and the proxy, and a slicer
    # service elsewhere. Where the data is and which ports are used is decided by compose.yaml in Docker.
    CARRY="PRINTFARM_REQUIRE_LOGIN PRINTFARM_LOCAL_NETS PRINTFARM_COOKIE_SECURE PRINTFARM_TRUST_FORWARDED PRINTFARM_TRUSTED_PROXIES PRINTFARM_ALLOWED_HOSTS PRINTFARM_SLICER_URL PRINTFARM_SLICER_KEY"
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
      note "The move does not copy the slicer service address. Set PRINTFARM_SLICER_URL again in $ENVFILE."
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
    # Without it on the stick, the slicer fetches it at its first start and checks it against its lock.
    [ "$SL_FROM" != stick ] || app_file 0640 "$HERE/third-party/$APPNAME" "$DDIR/slicer-data/$APPNAME"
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

  # The folder is always there, empty or not, so that Docker does not make it itself.
  [ -L "$DDIR/addons" ] || install -d -m 0755 "$DDIR/addons"

  step "Loading the printfarm image (a minute or two)"
  if ! docker load -i "$BUNDLE/printfarm-$TAG-$ARCH.tar" > "$DTMP/load.log" 2>&1; then
    tail -n 10 "$DTMP/load.log"
    fail "Could not load the printfarm image into Docker."
  fi
  if [ "$SLICER" = yes ] && [ "$SL_FROM" = stick ]; then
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

  if [ "$CAMERA" = yes ]; then
    if [ "$CAM_FROM" = stick ]; then note "Adding ffmpeg for the camera from the USB stick"; else note "Fetching ffmpeg for the camera ($((FFSIZE / 1048576)) MB)"; fi
    if cam_add "$CAMTAR" "printfarm:$TAG" "$DDIR" && cam_mount "$DDIR/compose.yaml"; then
      note "The camera add-on is in $DDIR/addons (ffmpeg $FFVER)."
    else
      CAMERA=failed
      note "The camera add-on could not be added: $CAM_WHY. printfarm is installed without it."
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
          note "Current prints will continue. Before continuing, make sure no job is starting or will start in the next few minutes."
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
    # A run that was cut off (the power, kill -9) has turned them off already: what that run found is what counts.
    if [ -f "$DDIR/.moving" ]; then
      grep -q '^printfarm=yes$' "$DDIR/.moving" && WAS_ENABLED=yes
      grep -q '^updater=yes$' "$DDIR/.moving" && UPD_ENABLED=yes
    fi
    printf 'printfarm=%s\nupdater=%s\n' "$WAS_ENABLED" "$UPD_ENABLED" > "$DDIR/.moving" \
      || fail "Could not write in $DDIR." "Check that the disk is not full or read-only." "The installed printfarm has not been touched."
    give_up() {
      trap '' HUP INT TERM PIPE  # nothing stops the way back, not even that nobody reads the messages any more
      step "Going back to printfarm as it was"
      [ "$WAS_ENABLED" = yes ] && systemctl enable printfarm > /dev/null 2>&1
      ( cd "$DDIR" && docker compose down ) > /dev/null 2>&1 || true
      [ "$UPD_ENABLED" = yes ] && systemctl enable --now printfarm-updater.path > /dev/null 2>&1
      systemctl start printfarm > /dev/null 2>&1
      rm -f "$DDIR/.moving"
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

    APP_FAIL=give_up
    # Ctrl-C, a lost SSH session or a stop from outside, until the new printfarm answers.
    trap 'give_up "The installer was stopped before it was finished."' HUP INT TERM PIPE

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
    BKB=$(du -k "$BFILE" | awk '{print $1}')  # nothing from du would end the script in the sum below
    note "Backup: $BFILE ($(( ${BKB:-0} / 1024 + 1 )) MB), checked."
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
    RC=$(mktemp) || give_up "Could not make a temporary file." "Check that the disk is not full or read-only."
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
  # Without .installed, the next run would offer the move again: no signal may come in between.
  trap '' HUP INT TERM PIPE
  date '+%Y-%m-%d %H:%M' > "$DDIR/.installed"
  rm -f "$DDIR/.moving"
  trap - HUP INT TERM PIPE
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
    echo "    printfarm $TAG is running in Docker, with the data from"
    echo "    printfarm $OLDVER: $(echo "$WANT" | awk '{print $1 " printers and " $2 " jobs"}')."
    echo
    echo "    The address is the same as before, and so are the users."
    echo
    # shellcheck disable=SC2086
    show_addresses 8000 $EXTRA_PORTS
    [ "${NOKEY:-no}" = yes ] && { echo "    The printers' access codes must be entered again under Settings › Printers."; echo; }
    [ "$SLICER" = yes ] && { echo "    Automatic slicing is on. The first start of the slicer takes a few minutes."; echo; }
    [ "$SLICER" = failed ] && { echo "    Automatic slicing could not be added. Add it later: sudo sh printfarm-install-linux.sh --add slicer"; echo; }
    camera_result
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
    echo "    To remove the old installation once you no longer need it:"
    echo "        sudo apt-get remove printfarm"
    echo "    Its data stays in $ODATA until you delete that folder yourself."
    echo
    [ "$ON_STICK" = no ] || echo "    You can remove the USB stick now."
    echo "  ================================================================"
    echo
    exit 0
  fi
  echo
  echo "  ================================================================"
  echo "    printfarm $TAG is running in Docker."
  echo
  show_addresses "$HOST_PORT"
  login_result
  [ "$SLICER" = yes ] && { echo "    Automatic slicing is on. The first start of the slicer takes a few minutes."; echo; }
  [ "$SLICER" = failed ] && { echo "    Automatic slicing could not be added. Add it later: sudo sh printfarm-install-linux.sh --add slicer"; echo; }
  camera_result
  if [ "$ORCA" = yes ]; then
    echo "    The full OrcaSlicer is on. Open it with \"Open OrcaSlicer\" on the Files page."
    echo "    It answers at $(orca_url) with its own certificate. The browser warns about that certificate"
    echo "    the first time: expected for this address and port 8443."
    echo
  fi
  echo "    printfarm is in $DDIR. Keep that folder: it holds the data."
  echo "    To move an existing printfarm here: restore its backup under Settings › Backup."
  echo
  if [ "$NO_NET" = no ]; then echo "    Write down the address.$([ "$ON_STICK" = no ] || printf ' You can remove the USB stick now.')"
  elif [ "$ON_STICK" = yes ]; then echo "    You can remove the USB stick now."; fi
  echo "  ================================================================"
  echo
  exit 0
fi
exit 0
# The stick maker (packaging/usb/printfarm-stick.sh) follows, put here by packaging/usb/build.py for option 2.
__STICK_TOOL_BELOW__
