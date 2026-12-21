#!/bin/sh
# printfarm-stick: makes an installer USB stick for a Linux printfarm machine with no internet (scenario B in
# docs/design/installer-docker.md, step I3b; operator 2026-12-11). It is option 2 of the installer, "Make an
# installer USB stick": the build puts this file inside printfarm-install-linux.sh, which runs it as the user who
# started it. Run on its own (a copy from the repository) it works the same:
#
#   sh printfarm-stick.sh
#
# The screen (operator 2026-12-18, docs/operations/install-usb.md): two questions with a default (which computer:
# Linux, or a Mac or a Windows PC with Docker Desktop; the add-ons as a yes/no list), the choice of stick, "Ready to make the stick", one progress line with
# the total and the time left, and what to do next. Everything technical (file names, systems, processors,
# checksums, registries) goes to printfarm-stick.txt on the stick, not to the screen. At the keyboard it waits
# instead of stopping when it can: for a stick to be put in, for a stick formatted for Macs only (which it offers to
# format as exFAT, default no), and for the internet to come back.
#
# It fetches printfarm's files from the release of its own version (SHA256SUMS signed with the release key, checked
# with OpenSSL 3 or, on macOS and Windows, with ssh-keygen and SHA256SUMS.sshsig), Docker's own packages from
# download.docker.com (each checked against the checksum in Docker's package list; the installer checks Docker's
# signature on the list before it installs anything), and with automatic slicing printfarm's slicer image from
# ghcr.io into slicer/ and the OrcaSlicer AppImage it uses, locked in slicer.txt, into third-party/. The full
# OrcaSlicer for the browser (lscr.io/linuxserver/orcaslicer) goes into third-party/ too when it is chosen, and
# ffmpeg, locked in ffmpeg.txt, into third-party/ffmpeg/<processor>/ with its licence and where its source code is.
#
# Needs only what macOS and Linux come with: sh, curl, awk, sed, sort, tar, gzip and sha256sum or shasum.
# For a Mac or a Windows PC (PRINTFARM_STICK_SYSTEM=desktop): no Docker packages, the same add-ons; the installers of the one-line way
# (install-docker.sh and .ps1, in the Docker folder) and the files to double-click, printfarm-install-mac.command and
# printfarm-install-windows.cmd, at the top of the stick; and Docker Desktop's installer when asked
# (PRINTFARM_STICK_DOCKER_DESKTOP: no, mac-arm64, mac-amd64 or windows; default no).
# Settings: PRINTFARM_STICK_SYSTEM (ubuntu, debian, ubuntu-24.04, ubuntu-26.04, debian-12, debian-13, pios, all or
# desktop, default all), PRINTFARM_STICK_ARCH (amd64, arm64 or both, default both), PRINTFARM_STICK_SLICER (yes or no, default
# yes), PRINTFARM_STICK_ORCA (no or yes, default no), PRINTFARM_STICK_CAMERA (yes or no, default yes),
# PRINTFARM_STICK_DEST, PRINTFARM_STICK_SUBDIR and PRINTFARM_STICK_YES=1. "--stick --help" says what it does.
# Keep it in step with printfarm-stick.ps1.
set -eu

# PRINTFARM_STICK_SOURCE is for the tests, which read from a folder instead.
SOURCE=${PRINTFARM_STICK_SOURCE:-https://download.docker.com/linux}
PKGS="containerd.io docker-ce docker-ce-cli docker-buildx-plugin docker-compose-plugin"
# Docker needs iptables and nftables from the system. Ubuntu has both. Debian and Raspberry Pi OS may lack
# them (Raspberry Pi OS lacks iptables), so for those the tool also brings the two and what they depend on,
# from Debian's own package source. The installer installs only the ones the machine does not have.
SYSSOURCE=${PRINTFARM_STICK_SYSTEM_SOURCE:-https://deb.debian.org/debian}
SYSROOTS="iptables nftables"
# The full OrcaSlicer in the browser: LinuxServer.io's image, fetched from its registry by the person who
# runs this. It is never part of printfarm's own packages (docs/design/licence-slicing.md).
# PRINTFARM_STICK_REGISTRY is for the tests, which read from a folder instead.
ORCA_IMAGE=lscr.io/linuxserver/orcaslicer:latest
ORCA_REPO=linuxserver/orcaslicer
ORCA_TAG=latest
REGISTRY=${PRINTFARM_STICK_REGISTRY:-https://lscr.io}
GUIDE=https://github.com/graabror/printfarm/blob/main/docs/operations/install-usb.md

case "${1:-}" in
  --help|-h)
    cat <<'HELP'
Make an installer USB stick: printfarm in Docker, for a computer with no internet.

  sh printfarm-install-linux.sh --stick [FOLDER]

Run it on a Mac or a Linux PC that is online. It asks which computer will run printfarm (press Enter for any: Linux,
a Mac or a Windows PC), and the add-ons as a list (press Enter for automatic slicing and the camera add-on, not OrcaSlicer in
the browser), then fetches what they need, checked against their checksums:
  printfarm-install-linux.sh, printfarm-docker-<version>/   printfarm, from its release page
  docker/        Docker's own packages (and iptables and nftables for Debian)
  slicer/        printfarm's slicer for automatic slicing, from ghcr.io
  third-party/   the OrcaSlicer it uses, from GitHub, the full OrcaSlicer for the browser when chosen, and
                 ffmpeg for the cameras of X1, H2 and P2S printers
For any Linux computer, with automatic slicing and the camera, that is about 1.9 GB. Making the stick is the only
step that uses the internet. It lists the USB sticks it finds; without one it waits for one, or writes to the folder
of the installer. What it did, file by file, is in printfarm-stick.txt on the stick.

For a Mac or a Windows PC (choice 3, or PRINTFARM_STICK_SYSTEM=desktop): printfarm runs in Docker Desktop there,
which must be installed first. The stick gets printfarm and the add-ons, as for Linux, and printfarm-install-mac.command
and printfarm-install-windows.cmd to double-click. It asks which one (PRINTFARM_STICK_DESKTOP: mac-arm64, mac-amd64,
windows, or any for all of them), and fetches the add-ons for that computer's processor only. Docker Desktop's
installer only when asked (PRINTFARM_STICK_DOCKER_DESKTOP: yes for that computer, or mac-arm64, mac-amd64 or windows).

A smaller stick for one kind of computer (about 750 MB): choose "Choose one Linux system to save space", or say which:
  PRINTFARM_STICK_SYSTEM=ubuntu PRINTFARM_STICK_ARCH=amd64 sh printfarm-install-linux.sh --stick
PRINTFARM_STICK_SYSTEM: ubuntu, debian, ubuntu-24.04, ubuntu-26.04, debian-12, debian-13, pios, all or desktop
(default all).
PRINTFARM_STICK_ARCH: amd64 (an ordinary PC), arm64 (a Raspberry Pi) or both (default both).
Other files on the same stick: printfarm may go into a folder of its own on the stick. The steps it writes then
name that folder; it finds the folder by itself when it writes to the stick. For a folder made on this computer and
copied onto a stick later, say where it will be: PRINTFARM_STICK_SUBDIR=printfarm (or Course/printfarm; / for the
top). Without it, the steps work wherever on the stick the files are copied.
The add-ons without questions: --with slicer,orca,camera and --without slicer,orca,camera (or
PRINTFARM_STICK_SLICER, PRINTFARM_STICK_ORCA and PRINTFARM_STICK_CAMERA, yes or no). Without a keyboard: also --yes
(PRINTFARM_STICK_YES=1); then it never waits, and never formats a stick.
HELP
    exit 0 ;;
esac

# The folder of the installer this runs in (PRINTFARM_STICK_INSTALLER), or of this file when it runs on its own.
TOOLDIR=$(cd "$(dirname "${PRINTFARM_STICK_INSTALLER:-$0}")" && pwd)
INSTALLER=printfarm-install-linux.sh
# The release this copy belongs to, and its key, filled in by packaging/usb/build.py. The tool fetches that
# release's files, never "latest", so the stick holds the version the tool came with.
RELEASE_TAG="@RELEASE_TAG@"
RELEASE_KEY='@RELEASE_KEY@'
# The same key as an OpenSSH public key, for ssh-keygen -Y verify where there is no OpenSSL 3 (macOS).
RELEASE_SSH_KEY='@RELEASE_SSH_KEY@'
# PRINTFARM_STICK_RELEASE, PRINTFARM_STICK_VOLUMES, PRINTFARM_STICK_SLICER_REGISTRY, PRINTFARM_STICK_ORCA_RELEASE
# and PRINTFARM_STICK_FFMPEG_RELEASE
# are for the tests, which read from folders instead.
RELEASE=${PRINTFARM_STICK_RELEASE:-https://github.com/graabror/printfarm/releases/download/$RELEASE_TAG}
SREGISTRY=${PRINTFARM_STICK_SLICER_REGISTRY:-https://ghcr.io}
T_START=$(date +%s)

# --- the screen and the log ------------------------------------------------------------------------------------
# say: what a person reads. step and note: the details, for printfarm-stick.txt only. The log starts in a temporary
# folder and moves to the stick (or the folder written to) as soon as that is known.
WORK0=$(mktemp -d "${TMPDIR:-/tmp}/printfarm-stick0.XXXXXX")
WORK=
trap 'rm -rf "$WORK0" ${WORK:+"$WORK"}' EXIT
LOG=$WORK0/printfarm-stick.txt
LOGHOME=
log() { printf '%s  %s\n' "$(date '+%H:%M:%S')" "$*" >> "$LOG"; }
step() { log "== $*"; }
note() { log "   $*"; }
say() { printf '%s\n' "$*"; log "[screen] $*"; }
log_home() {  # log_home <folder>: the log goes on there, as printfarm-stick.txt
  if cp "$LOG" "$1/printfarm-stick.txt" 2>/dev/null; then LOG=$1/printfarm-stick.txt; LOGHOME=$1; fi
}
fail() {  # fail <what stopped, in words a person reads> [<what to do>...]: the details are in the log
  log "STOP: $*"
  progress_end
  printf '\nStopped: %s\n' "$1" >&2
  shift
  for l in "$@"; do printf '%s\n' "$l" >&2; done
  if [ -z "$LOGHOME" ] && [ -w "$TOOLDIR" ]; then log_home "$TOOLDIR"; fi
  [ -z "$LOGHOME" ] || printf 'Details: %s\n' "$LOG" >&2
  exit 1
}
log "printfarm-stick ${RELEASE_TAG}, started $(date '+%Y-%m-%d %H:%M %Z'), on $(uname -s) $(uname -r)"

# --- the progress line -----------------------------------------------------------------------------------------
# One line with the share done, the amount, and the time left once there is a speed to go by, and under it what
# is being fetched now. At the keyboard it is redrawn in place, at most once a second; in a log, a line every 10 %.
SHOW=no
if [ -t 1 ]; then SHOW=yes; fi
P_TOTAL=0 P_DONE=0 P_T0=0 P_LABEL= P_DRAWN=no P_STEP=-1 P_LAST=0 P_BASE=0
progress_start() { P_TOTAL=$1 P_DONE=0 P_T0=$(date +%s) P_LABEL=$2 P_STEP=-1 P_LAST=0 P_BASE=0; }
progress_end() { if [ "$P_DRAWN" = yes ]; then printf '\n'; P_DRAWN=no; fi; }
progress() {  # progress <bytes done> [force]
  PR_NOW=$(date +%s)
  if [ "$SHOW" = yes ]; then
    [ "$PR_NOW" != "$P_LAST" ] || [ "${2:-}" = force ] || return 0
    P_LAST=$PR_NOW
    # The time left goes by the speed since P_T0, from P_BASE bytes: both start again when a download does
    PR_LINES=$(awk -v d="$1" -v t="$P_TOTAL" -v e="$((PR_NOW - P_T0))" -v w="$P_LABEL" -v b="$P_BASE" 'BEGIN {
      G = 1073741824; M = 1048576
      if (t > 0) { p = int(d * 100 / t); if (p > 100) p = 100 } else p = -1
      if (t >= G) a = sprintf("%.1f of %.1f GB", d / G, t / G); else if (t > 0) a = sprintf("%d of %d MB", d / M, t / M); else a = sprintf("%d MB", d / M)
      left = ""
      if (e >= 10 && d > b && t > d) { s = (t - d) * e / (d - b); left = (s < 60) ? "less than a minute left" : sprintf("about %d min left", int((s + 59) / 60)) }
      bar = ""
      if (p >= 0) { for (i = 0; i < 20; i++) bar = bar ((i < int(p / 5)) ? "\342\226\210" : "\342\226\221"); printf "  %s  %3d %%   %s   %s\n", bar, p, a, left }
      else printf "  %s\n", a
      printf "  Now: %s", w
    }')
    if [ "$P_DRAWN" = yes ]; then printf '\r\033[1A\033[K%s' "$(printf '%s' "$PR_LINES" | head -n 1)"; printf '\n\033[K%s' "$(printf '%s' "$PR_LINES" | tail -n 1)"
    else printf '%s' "$PR_LINES"; P_DRAWN=yes; fi
  else
    [ "$P_TOTAL" -gt 0 ] || return 0
    PR_STEP=$(awk -v d="$1" -v t="$P_TOTAL" 'BEGIN { s = int(d * 10 / t); if (s > 10) s = 10; print s }')
    [ "$PR_STEP" -gt "$P_STEP" ] || return 0
    P_STEP=$PR_STEP
    awk -v d="$1" -v t="$P_TOTAL" -v w="$P_LABEL" -v s="$PR_STEP" 'BEGIN { G = 1073741824; M = 1048576
      a = (t >= G) ? sprintf("%.1f of %.1f GB", d / G, t / G) : sprintf("%d of %d MB", d / M, t / M)
      printf "  %d %%  %s  (now: %s)\n", s * 10, a, w }'
  fi
}
gb() { awk -v b="$1" 'BEGIN { if (b >= 1073741824) printf "%.1f GB", b / 1073741824; else printf "%d MB", b / 1048576 + 1 }'; }

size() { wc -c < "$1" | tr -d ' '; }
fsize() { if [ -f "$1" ]; then wc -c < "$1" | tr -d ' '; else echo 0; fi; }
if command -v sha256sum >/dev/null 2>&1; then sha() { sha256sum "$1" | cut -d' ' -f1; }
else sha() { shasum -a 256 "$1" | cut -d' ' -f1; }; fi
command -v curl >/dev/null 2>&1 || fail "This needs the program curl, and it is not on this computer."
TTY=no
if [ -t 0 ]; then TTY=yes; fi
# The keyboard as fd 3, so that a question asked inside a loop that reads a file still reads the keyboard.
exec 3<&0
# Three tries of our own, not curl's --retry: the curl in macOS 27 then answers 0 for a download that failed
# (seen 2026-12-16 with curl 8.14.1), and the failure would be told as a wrong checksum.
tries() { "$@" || { sleep 1; "$@"; } || { sleep 1; "$@"; }; }
# dl <url> <file> [<expected bytes>] [<curl options>]: a big file at the keyboard is fetched in the background, so
# that the progress line moves while it comes. A download that stalls (no connection in 30 s, or under 1 KB/s for
# 60 s) fails, so that it reaches the wait-and-retry of get (Kvalitet 2026-12-18).
STALL="--connect-timeout 30 --speed-limit 1024 --speed-time 60"
dl() {
  DL_U=$1 DL_F=$2 DL_Z=${3:-0}
  shift 2
  if [ $# -gt 0 ]; then shift; fi
  # shellcheck disable=SC2086
  if [ "$SHOW" = no ] || [ "$DL_Z" -lt 2097152 ]; then curl -fsSL ${STALL:-} "$@" -o "$DL_F" "$DL_U" 2>> "$LOG"; return; fi
  # shellcheck disable=SC2086
  curl -fsSL ${STALL:-} "$@" -o "$DL_F" "$DL_U" 2>> "$LOG" &
  DL_P=$!
  while kill -0 "$DL_P" 2>/dev/null; do
    progress $((P_DONE + $(fsize "$DL_F")))
    sleep 0.3
  done
  wait "$DL_P"
}
site() {  # who did not answer, in words
  case "$1" in
    *download.docker.com*) echo "Docker's website" ;;
    *deb.debian.org*) echo "Debian's website" ;;
    *ghcr.io*|*github.com*|*githubusercontent.com*) echo "GitHub" ;;
    *lscr.io*) echo "LinuxServer.io's website" ;;
    *) echo "the website" ;;
  esac
}
# again <file> <size>: a download broke off and is tried again. Said on the screen for a big file, always in the
# log; the time left then goes by the new speed only (install test 2026-12-20: "0 %, about 137581 min left").
again() {  # again <file> <size> <resume|over>: what the next try does
  AG_GOT=$(fsize "$1")
  log "the download of $(basename "$1") stopped at $AG_GOT bytes; trying again ($3)"
  if [ "$2" -ge 2097152 ] && [ "$AG_GOT" -gt 0 ]; then
    progress_end
    # "from where it stopped" only when the next try does so (Kvalitet N2)
    if [ "$3" = resume ]; then say "The download broke off at $(gb "$AG_GOT") of $(gb "$2"). Trying again, from where it stopped."
    else say "The download broke off at $(gb "$AG_GOT") of $(gb "$2"). Trying again."; fi
  fi
  P_T0=$(date +%s) P_BASE=$P_DONE
  [ "$3" != resume ] || P_BASE=$((P_DONE + AG_GOT))
}
# get <url> <file> [<size>] [<curl options>]: three tries, the second from where the first stopped (curl -C -; the
# checksum after says whether the whole file is right); then, at the keyboard, Enter tries again. GET_RESUME=no: never
# from where it stopped, for a file with no checksum at a moving address, where a resume could join two versions
# (Docker Desktop's installer, Kvalitet N1).
GET_RESUME=yes
get() {
  GT_U=$1 GT_F=$2 GT_Z=${3:-0}
  shift 2
  if [ $# -gt 0 ]; then shift; fi
  while :; do
    dl "$GT_U" "$GT_F" "$GT_Z" "$@" && return 0
    if [ -s "$GT_F" ] && [ "$GET_RESUME" = yes ]; then
      again "$GT_F" "$GT_Z" resume; sleep 1
      dl "$GT_U" "$GT_F" "$GT_Z" "$@" -C - && return 0
    else
      again "$GT_F" "$GT_Z" over; sleep 1
      rm -f "$GT_F"
      dl "$GT_U" "$GT_F" "$GT_Z" "$@" && return 0
    fi
    again "$GT_F" "$GT_Z" over; sleep 1
    rm -f "$GT_F"
    dl "$GT_U" "$GT_F" "$GT_Z" "$@" && return 0
    log "could not fetch $GT_U"
    [ "$TTY" = yes ] || return 1
    progress_end
    say ""
    say "The download stopped: this computer lost the internet, or $(site "$GT_U") did not answer."
    say "Files already fetched are kept. Check the connection, and press Enter to go on."
    say "Or close this window, and run it again later."
    printf '> '
    read -r _ <&3 || return 1
  done
}
fail_net() {  # fail_net <url>
  fail "the download stopped: this computer lost the internet, or $(site "$1") did not answer." \
    "Files already fetched are kept. Run this again when the computer is online."
}
# getsum <url> <file> <sha256> [<size>] [<curl options>]: fetch to <file>.part, check it, and keep it. Answers 1 when
# the download stopped, 2 when the file came damaged (at the keyboard, Enter fetches it again).
getsum() {
  GS_U=$1 GS_F=$2 GS_S=$3
  shift 3
  while :; do
    get "$GS_U" "$GS_F.part" "$@" || return 1
    if [ "$(sha "$GS_F.part")" = "$GS_S" ]; then mv "$GS_F.part" "$GS_F"; return 0; fi
    rm -f "$GS_F.part"
    log "$(basename "$GS_F") does not match its checksum (from $GS_U)"
    [ "$TTY" = yes ] || return 2
    progress_end
    say ""
    say "A downloaded file failed its check and was discarded."
    say "Press Enter to download it again."
    printf '> '
    read -r _ <&3 || return 2
  done
}
fetch() { get "$1" "$2"; }
# A size and a checksum read from slicer.txt are used in $(( )) and compared: digits only, and 64 hex characters,
# checked before any use (bash, which is sh on macOS, evaluates a[$(...)] inside $(( ))).
pinned() {  # pinned <size> <sha256>
  case "$1" in ''|*[!0-9]*) return 1 ;; esac
  case "$2" in *[!0-9a-f]*) return 1 ;; esac
  [ ${#2} -eq 64 ]
}

ask() {  # ask <highest number> <default, or "" for none> [<lowest number, 1 unless given>] [<what Enter alone does>]
  while :; do
    if [ -n "${4:-}" ]; then printf 'Type a number and press Enter. %s\n> ' "$4"
    elif [ -n "$2" ]; then printf 'Type a number and press Enter, or press Enter for %s.\n> ' "$2"
    else printf 'Type a number and press Enter.\n> '; fi
    read -r ANSWER <&3 || ANSWER=
    log "[answer] $ANSWER"
    [ -n "$ANSWER" ] || ANSWER=$2
    case "$ANSWER" in ''|*[!0-9]*) ;; *) [ "$ANSWER" -ge "${3:-1}" ] && [ "$ANSWER" -le "$1" ] && return 0 ;; esac
    echo "Type a number from the list."
  done
}
yesno() {  # yesno <y or n, what Enter alone gives> <question>: ANSWER=yes or no
  while :; do
    if [ "$1" = y ]; then printf '%s Type y or n and press Enter, or press Enter for yes.\n> ' "$2"
    else printf '%s Type y or n and press Enter, or press Enter for no.\n> ' "$2"; fi
    read -r ANSWER <&3 || ANSWER=
    log "[answer] $ANSWER"
    case "${ANSWER:-$1}" in [yY]|[yY][eE][sS]) ANSWER=yes; return 0 ;; [nN]|[nN][oO]) ANSWER=no; return 0 ;; esac
    echo "Type y or n."
  done
}
free_mb() { df -Pk "$1" | awk 'NR == 2 {printf "%d", $4 / 1024}'; }

VERSION_TEXT=${RELEASE_TAG#v}
case "$RELEASE_TAG" in ''|*@*) VERSION_TEXT="(a copy that is not from a release)" ;; esac
say ""
say "printfarm $VERSION_TEXT · Make an installer USB stick"
say ""
say "Make a USB stick to install printfarm on a machine without internet access."
say "Only this computer uses the internet, and only now."

# --- which computer, and the add-ons (operator 2026-12-18) -------------------------------------------------------
# Any Linux computer by default ("Alt som standard, kan snevres"); "one kind" has four plain choices, each with both
# versions of its system. The answers go into the same settings a run with no keyboard gives (PRINTFARM_STICK_SYSTEM,
# _ARCH, _SLICER, _ORCA, _CAMERA).
if [ "$TTY" = yes ] && [ -z "${PRINTFARM_STICK_SYSTEM:-}" ] && [ -z "${PRINTFARM_STICK_ARCH:-}" ]; then
  while :; do
    say ""
    say "Which computer will run printfarm?"
    say "The computer that gets the stick, not this one."
    say ""
    say "  1) Any computer: Linux, a Mac or a Windows PC (recommended)"
    say "     You need not know which. The stick brings Docker for Linux; a Mac or a Windows PC needs Docker Desktop."
    say "  2) Choose one Linux system to save space"
    say "  3) A Mac or a Windows PC with Docker Desktop"
    say "     Docker Desktop must be installed there first."
    ask 3 1
    if [ "$ANSWER" = 3 ]; then
      # Which one: the add-ons are then fetched for its processor only (about 450 MB less), and the end names its
      # installer (operator 2026-12-20)
      say ""
      say "Which one?"
      say "  1) A Mac with an Apple chip (M1 or newer)"
      say "  2) A Mac with an Intel processor"
      say "  3) A Windows PC"
      say "  4) Not sure, or more than one: the stick then works on all of them (about 450 MB more)"
      ask 4 0 0 "Press Enter to go back."
      case "$ANSWER" in
        1) PRINTFARM_STICK_DESKTOP=mac-arm64 ;; 2) PRINTFARM_STICK_DESKTOP=mac-amd64 ;;
        3) PRINTFARM_STICK_DESKTOP=windows ;; 4) PRINTFARM_STICK_DESKTOP=any ;; *) continue ;;
      esac
      PRINTFARM_STICK_SYSTEM=desktop
      break
    fi
    [ "$ANSWER" = 2 ] || break
    say ""
    say "Which kind?"
    say "  1) A PC with Ubuntu"
    say "  2) A PC with Debian"
    say "  3) A Raspberry Pi 4 or 5 with Raspberry Pi OS"
    say "  4) A Raspberry Pi 4 or 5 with Ubuntu or Debian"
    ask 4 0 0 "Press Enter to go back."
    case "$ANSWER" in
      1) PRINTFARM_STICK_SYSTEM=ubuntu PRINTFARM_STICK_ARCH=amd64; break ;;
      2) PRINTFARM_STICK_SYSTEM=debian PRINTFARM_STICK_ARCH=amd64; break ;;
      3) PRINTFARM_STICK_SYSTEM=pios; break ;;
      4) PRINTFARM_STICK_SYSTEM=all PRINTFARM_STICK_ARCH=arm64; break ;;
    esac
  done
fi
# The add-ons as a list of what will happen; 1 takes it as it is (operator 2026-12-18).
if [ "$TTY" = yes ] && [ -z "${PRINTFARM_STICK_SLICER:-}${PRINTFARM_STICK_ORCA:-}${PRINTFARM_STICK_CAMERA:-}" ]; then
  say ""
  say "Add-ons. The stick will bring:"
  say ""
  say "  yes  Automatic slicing           printfarm makes the print file from a 3D model"
  say "  yes  Camera add-on               for X1, H2 and P2S printers"
  say "  no   OrcaSlicer in the browser   to fix a model by hand (+1.3 GB)"
  say ""
  say "Each can be added later, from a new stick or over the internet."
  say "  1) Yes, as listed (recommended)"
  say "  2) Change the list"
  ask 2 1
  if [ "$ANSWER" = 1 ]; then PRINTFARM_STICK_SLICER=yes PRINTFARM_STICK_ORCA=no PRINTFARM_STICK_CAMERA=yes; fi
fi
if [ "$TTY" = yes ] && [ -z "${PRINTFARM_STICK_SLICER:-}" ]; then
  say ""
  say "Automatic slicing: printfarm makes the print file itself from a 3D model (STL, or 3MF without print settings)."
  say "About 400 MB for each kind of processor."
  yesno y "Include automatic slicing on the stick?"
  PRINTFARM_STICK_SLICER=$ANSWER
fi
if [ "$TTY" = yes ] && [ -z "${PRINTFARM_STICK_CAMERA:-}" ]; then
  say ""
  say "Camera add-on: needed for the cameras of X1, H2 and P2S printers, not for P1 and A1. It is a program that"
  say "is not part of printfarm (ffmpeg). About 60 MB for each kind of processor."
  yesno y "Include the camera add-on?"
  PRINTFARM_STICK_CAMERA=$ANSWER
fi
if [ "$TTY" = yes ] && [ -z "${PRINTFARM_STICK_ORCA:-}" ]; then
  say ""
  say "OrcaSlicer in the browser: OrcaSlicer itself, behind printfarm's login, to fix a model by hand. It is not part"
  say "of printfarm. About 1.3 GB for each kind of processor."
  [ "${PRINTFARM_STICK_SYSTEM:-}" != desktop ] || say "On a Mac or a Windows PC it needs about 4 GB of memory for Docker Desktop."
  yesno n "Include OrcaSlicer in the browser on the stick?"
  PRINTFARM_STICK_ORCA=$ANSWER
fi

# A Mac or a Windows PC (operator 2026-12-18): printfarm in Docker Desktop, with the same add-ons and defaults as Linux. Then
# Docker Desktop's own installer, asked after the add-ons.
if [ "${PRINTFARM_STICK_SYSTEM:-}" = desktop ]; then
  # Docker Desktop's own installer on the stick, for a computer without internet: default no (operator 2026-12-18)
  if [ "$TTY" = yes ] && [ -z "${PRINTFARM_STICK_DOCKER_DESKTOP:-}" ]; then
    say ""
    say "Docker Desktop must be installed on that computer before printfarm. Its installer can go on the stick too"
    say "(about 600 MB), for a computer that has no internet."
    say "Docker Desktop is Docker's, not printfarm's. Docker's own terms say who may use it for free and who needs a"
    say "paid subscription: https://www.docker.com/legal/docker-subscription-service-agreement/"
    yesno n "Put the Docker Desktop installer on the stick?"
    PRINTFARM_STICK_DOCKER_DESKTOP=no
    case "$ANSWER ${PRINTFARM_STICK_DESKTOP:-any}" in
      "yes any") ;;
      yes*) PRINTFARM_STICK_DOCKER_DESKTOP=$PRINTFARM_STICK_DESKTOP; ANSWER=chosen ;;
    esac
    if [ "$ANSWER" = yes ]; then
      say ""
      say "Which computer will run Docker Desktop?"
      say "  1) A Mac with an Apple chip (M1 or newer)"
      say "  2) A Mac with an Intel processor"
      say "  3) A Windows PC"
      ask 3 0 0 "Press Enter to skip the Docker Desktop installer."
      case "$ANSWER" in 1) PRINTFARM_STICK_DOCKER_DESKTOP=mac-arm64 ;; 2) PRINTFARM_STICK_DOCKER_DESKTOP=mac-amd64 ;;
        3) PRINTFARM_STICK_DOCKER_DESKTOP=windows ;; esac
    fi
  fi
fi

# --- where to write: a USB stick, or a folder (never a disk that is not removable) ------------------------------
# One mounted folder per line: a removable or external disk's volume, found by the system's own tools. The system's
# own volume, and /boot, are never listed (round 4, L2).
removable() {
  if [ -n "${PRINTFARM_STICK_VOLUMES+x}" ]; then printf '%s\n' "$PRINTFARM_STICK_VOLUMES" | sed '/^$/d'; return; fi
  case "$(uname -s)" in
    Darwin)
      for v in "${VOLROOT:-/Volumes}"/*; do
        [ -d "$v" ] && [ "$(cd "$v" 2>/dev/null && pwd -P)" != / ] || continue
        INFO=$(diskutil info "$v" 2>/dev/null) || continue
        echo "$INFO" | grep -Eq 'Removable Media: +(Removable|Yes)|Device Location: +External|Protocol: +USB' || continue
        echo "$INFO" | grep -Eq 'Internal: +Yes' && ! echo "$INFO" | grep -Eq 'Removable Media: +(Removable|Yes)' && continue
        echo "$v"
      done ;;
    Linux)
      # A partition, or a whole disk formatted without a partition table (round 4, N5)
      lsblk -rpno RM,TYPE,MOUNTPOINT 2>/dev/null | awk '$1 == 1 && ($2 == "part" || $2 == "disk") && $3 != "" {print $3}' |
        while read -r M; do
          M=$(unx "$M")
          case "$M" in /|/boot|/boot/*) continue ;; esac
          echo "$M"
        done ;;
  esac
}
# lsblk -r writes a space as \x20 (and other unsafe bytes as \xHH). printf '%b' does not decode \x in dash, the sh of
# Debian and Ubuntu, so awk does it: the same on every sh (a stick named "MY STICK" was read-only on Linux before).
# LC_ALL=C: gawk in a UTF-8 locale would write %c of 195 as two bytes. A control character (\x00-\x1f, \x7f) is
# left escaped, so one value is always one line.
unx() {
  printf '%s\n' "$1" | LC_ALL=C awk '{
    out = ""; s = $0
    while ((i = index(s, "\\x")) > 0) {
      h = tolower(substr(s, i + 2, 2))
      if (h !~ /^[0-9a-f][0-9a-f]$/) { out = out substr(s, 1, i + 1); s = substr(s, i + 2); continue }
      n = (index("0123456789abcdef", substr(h, 1, 1)) - 1) * 16 + index("0123456789abcdef", substr(h, 2, 1)) - 1
      out = out substr(s, 1, i - 1) (n < 32 || n == 127 ? substr(s, i, 4) : sprintf("%c", n))
      s = substr(s, i + 4)
    }
    print out s
  }'
}
gb_of() { df -Pk "$1" 2>/dev/null | awk -v c="$2" 'NR == 2 {printf "%d", $c / 1048576 + 0.5}'; }
vol_line() {  # what a person sees for a volume: its name, its size and the free space
  printf '%s   %s GB, %s GB free' "$(basename "$1")" "$(gb_of "$1" 2)" "$(gb_of "$1" 4)"
}
# The volume that holds a folder, when it is one under /Volumes on a Mac (a folder on a stick too).
mac_volume() { df -P "$1" 2>/dev/null | sed -n '2s/^.*%[[:space:]]*//p'; }
mac_fs() { diskutil info "$1" 2>/dev/null | sed -n 's/^ *File System Personality: *//p' | head -n 1; }
# The whole disk behind a volume or a device (an APFS volume: the disk of its physical store).
mac_whole_of() {
  MW_I=$(diskutil info "$1" 2>/dev/null) || return 1
  MW_S=$(printf '%s\n' "$MW_I" | sed -n 's/^ *APFS Physical Store: *//p' | head -n 1)
  if [ -n "$MW_S" ]; then MW_I=$(diskutil info "$MW_S" 2>/dev/null) || return 1; fi
  printf '%s\n' "$MW_I" | sed -n 's/^ *Part of Whole: *//p' | head -n 1
}
# mac_disk_volumes <whole disk>: WHOLE_VOLS, one line per volume a person keeps files on, "<id> <name>": the disk's
# partitions from diskutil list, and for a partition that is an APFS container's store ("APFS Container: diskM" in
# its info) the volumes diskutil list diskM gives, since diskutil list of the physical disk does not show them
# (Kvalitet 2026-12-18). Left out: a partition with no file system (the store itself), EFI, and the system's own APFS
# volumes. MV_TM=yes when one of them is a Time Machine disk.
mac_disk_volumes() {
  MV_TM=no WHOLE_VOLS=
  MV_IDS=$(diskutil list "$1" 2>/dev/null | awk '{print $NF}' | grep -E "^$1s[0-9]+\$" || true)
  for MV_P in $MV_IDS; do
    MV_C=$(diskutil info "$MV_P" 2>/dev/null | sed -n 's/^ *APFS Container: *\(disk[0-9]*\).*/\1/p' | head -n 1)
    [ -n "$MV_C" ] && [ "$MV_C" != "$1" ] || continue
    MV_IDS="$MV_IDS
$(diskutil list "$MV_C" 2>/dev/null | awk '{print $NF}' | grep -E "^${MV_C}s[0-9]+\$" || true)"
  done
  for MV_ID in $(printf '%s\n' "$MV_IDS" | sed '/^$/d' | sort -u); do
    MV_I=$(diskutil info "$MV_ID" 2>/dev/null) || continue
    MV_FS=$(printf '%s\n' "$MV_I" | sed -n 's/^ *File System Personality: *//p' | head -n 1)
    MV_N=$(printf '%s\n' "$MV_I" | sed -n 's/^ *Volume Name: *//p' | head -n 1)
    MV_M=$(printf '%s\n' "$MV_I" | sed -n 's/^ *Mount Point: *//p' | head -n 1)
    [ -n "$MV_FS" ] || continue
    printf '%s\n' "$MV_I" | grep -Eq 'Partition Type: +EFI' && continue
    case "$MV_N" in EFI|Preboot|Recovery|VM|Update|xART|Hardware|iSCPreboot) continue ;; esac
    # Time Machine: its role, its folders, or tmutil naming it as a backup disk
    if printf '%s\n' "$MV_I" | grep -Eiq 'Role.*Backup|Time Machine' \
      || { [ -n "$MV_M" ] && { [ -e "$MV_M/Backups.backupdb" ] || [ -e "$MV_M/.timemachine" ] \
        || { command -v tmutil >/dev/null 2>&1 && tmutil destinationinfo 2>/dev/null | grep -Fqx "Mount Point   : $MV_M"; }; }; }; then
      MV_TM=yes
    fi
    WHOLE_VOLS="$WHOLE_VOLS$MV_ID ${MV_N:-$MV_ID}
"
  done
}
# mac_safe_disk <volume>: WHOLE, WHOLE_SIZE, WHOLE_NAME, WHOLE_VOLS and VOL_UUID for formatting, only when the whole
# disk is a USB stick: removable, or on USB and at most 256 GB (a USB SSD or a backup disk is larger), not internal,
# not the disk the Mac runs from, with one volume only, and not a Time Machine disk (Kvalitet 2026-12-18). Anything
# else answers 1, with why in MS_WHY, and nothing is offered.
mac_safe_disk() {
  WHOLE= WHOLE_SIZE= WHOLE_NAME= WHOLE_VOLS= VOL_UUID= MS_WHY="not a USB disk apart from the Mac's own"
  MS_W=$(mac_whole_of "$1") || return 1
  case "$MS_W" in disk[0-9]|disk[0-9][0-9]) ;; *) return 1 ;; esac
  MS_I=$(diskutil info "$MS_W" 2>/dev/null) || return 1
  if printf '%s\n' "$MS_I" | grep -Eq 'Internal: +Yes'; then return 1; fi
  MS_ROOT=$(mac_whole_of /) || return 1
  [ -n "$MS_ROOT" ] && [ "$MS_W" != "$MS_ROOT" ] || return 1
  MS_B=$(printf '%s\n' "$MS_I" | sed -n 's/^ *Disk Size:.*(\([0-9]*\) Bytes).*/\1/p' | head -n 1)
  if ! printf '%s\n' "$MS_I" | grep -Eq 'Removable Media: +(Removable|Yes)'; then
    printf '%s\n' "$MS_I" | grep -Eq 'Protocol: +USB' || return 1
    [ -n "$MS_B" ] && awk -v b="$MS_B" 'BEGIN {exit !(b <= 256000000000)}' \
      || { MS_WHY="a USB disk larger than 256 GB, or of unknown size: not a stick"; return 1; }
  fi
  mac_disk_volumes "$MS_W"
  [ "$MV_TM" = no ] || { MS_WHY="a Time Machine disk"; return 1; }
  [ -n "$WHOLE_VOLS" ] || { MS_WHY="no volume found on the disk"; return 1; }
  [ "$(printf '%s\n' "$WHOLE_VOLS" | sed '/^$/d' | wc -l | tr -d ' ')" = 1 ] \
    || { MS_WHY="the disk holds more than one volume: $(printf '%s\n' "$WHOLE_VOLS" | sed '/^$/d' | cut -d' ' -f2- | tr '\n' ',' | sed 's/,$//; s/,/, /g')"; return 1; }
  WHOLE=$MS_W
  WHOLE_SIZE=$(printf '%s\n' "$MS_I" | sed -n 's/^ *Disk Size: *\([0-9.]* [KMGT]B\).*/\1/p' | head -n 1)
  WHOLE_NAME=$(printf '%s\n' "$MS_I" | sed -n 's/^ *Device \/ Media Name: *//p' | head -n 1)
  VOL_UUID=$(diskutil info "$1" 2>/dev/null | sed -n 's/^ *Volume UUID: *//p' | head -n 1)
}

# --- formatting on Linux (operator 2026-12-18): the same rules as on a Mac ---------------------------------------
# Offered only at the keyboard, default no, for a stick this tool finds that the Linux computer cannot read: a
# removable disk, or a USB disk of at most 256 GB; never a disk that holds / or /boot or is otherwise in use by this
# computer, never one with more than one volume holding data. Everything on it is named in the question.
LINUX_MAX=256000000000
# The whole disk (/dev/sdX) behind a partition, or behind the folder a volume is mounted on.
linux_disk_of() {
  LD_S=$1
  case "$LD_S" in /dev/*) ;; *) LD_S=$(findmnt -nro SOURCE --target "$1" 2>/dev/null | head -n 1) ;; esac
  case "$LD_S" in /dev/*) ;; *) return 1 ;; esac
  if [ "$(lsblk -dnro TYPE "$LD_S" 2>/dev/null)" = disk ]; then echo "$LD_S"; return 0; fi
  LD_P=$(lsblk -dnro PKNAME "$LD_S" 2>/dev/null)
  [ -n "$LD_P" ] || return 1
  echo "/dev/${LD_P##*/}"
}
lsb() { unx "$(lsblk -dnro "$1" "$2" 2>/dev/null)" | sed 's/[[:space:]]*$//'; }  # lsb <column> <device>
# linux_safe_disk <disk>: answers 0, with WHOLE_NOFS (yes: nothing on it has a file system Linux knows), WHOLE, WHOLE_SIZE, WHOLE_NAME, WHOLE_VOLS (one line per partition, "<device>
# <file system> <name>", with tabs between), WHOLE_MOUNTS and DISK_ID (serial or WWN, size and partitions), when the disk may be offered
# for formatting. Else 1, with MS_WHY. The EFI partition a Mac puts on a stick holds no data of its own.
linux_safe_disk() {
  WHOLE= WHOLE_SIZE= WHOLE_NAME= WHOLE_VOLS= WHOLE_MOUNTS= DISK_ID= MS_WHY=
  [ "$(lsb TYPE "$1")" = disk ] || { MS_WHY="not a whole disk"; return 1; }
  LS_RM=$(lsb RM "$1") LS_B=$(lsblk -dnrbo SIZE "$1" 2>/dev/null | tr -d ' ')
  case "$LS_B" in ''|*[!0-9]*) LS_B=0 ;; esac
  if [ "$LS_RM" != 1 ]; then
    [ "$(lsb TRAN "$1")" = usb ] || { MS_WHY="neither a removable disk nor a USB disk"; return 1; }
    [ "$LS_B" -gt 0 ] && [ "$LS_B" -le "$LINUX_MAX" ] || { MS_WHY="a USB disk larger than 256 GB, or of unknown size"; return 1; }
  fi
  LS_DATA=0 LS_FSS= LS_BAD= WHOLE_NOFS=no
  for LS_D in $(lsblk -rnpo NAME "$1" 2>/dev/null); do
    LS_T=$(lsb TYPE "$LS_D")
    [ "$LS_D" = "$1" ] || [ "$LS_T" = part ] || { MS_WHY="it holds a volume of the kind $LS_T (encrypted, LVM or RAID)"; return 1; }
    LS_M=$(lsb MOUNTPOINT "$LS_D")
    case "$LS_M" in
      '') ;;
      /media/*|/run/media/*|/mnt/*) WHOLE_MOUNTS="$WHOLE_MOUNTS $LS_D" ;;
      *) MS_WHY="$LS_D is in use by this computer (at $LS_M)"; return 1 ;;
    esac
    LS_FS=$(lsb FSTYPE "$LS_D")
    [ "$LS_D" != "$1" ] || [ -n "$LS_FS" ] || continue  # the disk itself, unless it is formatted without partitions
    LS_L=$(lsb LABEL "$LS_D")
    WHOLE_VOLS="$WHOLE_VOLS${WHOLE_VOLS:+
}$LS_D	${LS_FS:-(no file system)}	${LS_L:-(no name)}"
    [ -n "$LS_FS" ] || { WHOLE_NOFS=yes; continue; }
    case "$(lsb PARTTYPE "$LS_D")" in c12a7328-f81f-11d2-ba4b-00a0c93ec93b|0xef) [ "$LS_FS" != vfat ] || continue ;; esac
    LS_DATA=$((LS_DATA + 1)) LS_FSS="$LS_FSS $LS_FS"
    # An allow-list (Kvalitet 2026-12-18): only a file system for Macs. Anything else, an encrypted container, LVM,
    # RAID, swap or a file system Linux reads, may hold data this tool cannot see, and is never offered.
    case "$LS_FS" in apfs|hfsplus|hfs) ;; *) LS_BAD=${LS_BAD:-$LS_FS} ;; esac
  done
  [ "$LS_DATA" -le 1 ] || { MS_WHY="the disk holds more than one volume: $(echo $LS_FSS | sed 's/ /, /g')"; return 1; }
  [ -z "$LS_BAD" ] || { MS_WHY="holds $LS_BAD; this tool formats only a stick formatted for Macs, or one with no file system"; return 1; }
  [ "$LS_DATA" = 0 ] || WHOLE_NOFS=no
  LS_ID=$(udevadm info --query=property --name="$1" 2>/dev/null | sed -n 's/^ID_SERIAL=//p; s/^ID_WWN=//p' | tr '\n' ' ')
  [ -n "${LS_ID% }" ] || { MS_WHY="the disk has no serial number or WWN to know it again by"; return 1; }
  WHOLE=$1
  WHOLE_SIZE=$(awk -v b="$LS_B" 'BEGIN { printf "%.1f GB", b / 1000000000 }')
  WHOLE_NAME=$(lsb MODEL "$1")
  DISK_ID="$LS_ID$LS_B $WHOLE_VOLS"
}
# The disks this tool could format, one per line: the sticks it does not list because Linux cannot use them as they are.
linux_unusable() {
  for LU in $(lsblk -dnrpo NAME 2>/dev/null); do
    linux_safe_disk "$LU" && echo "$LU" || note "not offered to format $LU: $MS_WHY"
  done
}
linux_tool() { PATH="$PATH:/usr/sbin:/sbin" command -v "$1" 2>/dev/null; }
# linux_offer <disk>: at the keyboard, ask (default no) and format it. 0: formatted (and mounted, when the computer
# can); 1: not formatted; 3: the disk changed while the question waited.
linux_offer() {
  say "To use this stick, it must be formatted as exFAT. That deletes everything on it."
  if ! linux_safe_disk "$1"; then log "not offered to format $1: $MS_WHY"; return 1; fi
  LO_MK=$(linux_tool mkfs.exfat || true) LO_SF=$(linux_tool sfdisk || true)
  if [ -z "$LO_MK" ]; then
    say "This computer cannot make exFAT: the program mkfs.exfat is missing. It comes with the package exfatprogs"
    say "(sudo apt install exfatprogs). Nothing was fetched or changed."
    return 1
  fi
  if [ -z "$LO_SF" ] || ! command -v sudo > /dev/null 2>&1; then
    say "This computer cannot format it here: sfdisk or sudo is missing. Nothing was changed."
    return 1
  fi
  LO_W=$WHOLE LO_ID=$DISK_ID
  say ""
  say "Formatting erases everything on this USB stick: $WHOLE (${WHOLE_NAME:-no name}, $WHOLE_SIZE). Contents:"
  if [ -n "$WHOLE_VOLS" ]; then
    printf '%s\n' "$WHOLE_VOLS" | while IFS='	' read -r LO_D LO_F LO_N; do say "  $LO_D   $LO_F   $LO_N"; done
  else
    say "  no partitions"
  fi
  [ "$WHOLE_NOFS" = no ] || say "If this stick holds encrypted data, answer n."
  yesno n "Erase the whole stick and format it as exFAT named PRINTFARM?"
  [ "$ANSWER" = yes ] || return 1
  if ! linux_safe_disk "$LO_W" || [ "$DISK_ID" != "$LO_ID" ]; then
    log "changed while asked: $LO_W ($LO_ID) is now ${WHOLE:-refused: $MS_WHY} ($DISK_ID)"
    say "The selected stick changed. Nothing was formatted. Check which stick is connected."
    return 3
  fi
  case "$WHOLE" in *[0-9]) LO_P=${WHOLE}p1 ;; *) LO_P=${WHOLE}1 ;; esac
  say "Formatting $WHOLE … sudo may ask for your password."
  log "format $WHOLE ($WHOLE_NAME, $WHOLE_SIZE, $DISK_ID): unmount$WHOLE_MOUNTS, one MBR partition, mkfs.exfat $LO_P"
  # shellcheck disable=SC2016,SC2086
  if ! sudo sh -c 'set -e; d=$1 p=$2 mk=$3 sf=$4; shift 4
      for m in "$@"; do umount "$m"; done
      printf "label: dos\ntype=7\n" | "$sf" --wipe always --wipe-partitions always -q "$d"
      udevadm settle 2> /dev/null || true
      i=0; while [ ! -b "$p" ] && [ $i -lt 10 ]; do sleep 1; i=$((i + 1)); done
      "$mk" -n PRINTFARM "$p"' printfarm-format "$WHOLE" "$LO_P" "$LO_MK" "$LO_SF" $WHOLE_MOUNTS >> "$LOG" 2>&1; then
    say "It could not be formatted here."
    return 1
  fi
  say "Done: the stick is now called PRINTFARM."
  # Mounted for this user as the desktop does it; without udisks, taking the stick out and in again does it
  if ! udisksctl mount --no-user-interaction -b "$LO_P" >> "$LOG" 2>&1; then
    say "Take the stick out and put it in again, so that this computer opens it."
  fi
  return 0
}

linux_by_hand() {
  say ""
  say "Formatting erases the whole stick. In Disks, check the stick's name and size, then choose Format Disk."
  say "Add one exFAT partition."
  say ""
}
pick_stick() {  # sets DEST: a stick the Linux computer can read, or this tool's folder
  PICK=
  while :; do
    VOLS="$WORK0/vols"
    removable > "$VOLS.all" || true
    : > "$VOLS"
    while read -r V; do
      if [ -w "$V" ]; then echo "$V" >> "$VOLS"
      else say "$(basename "$V") is read-only and cannot be used."; note "read-only: $V"; fi  # round 4, N4
    done < "$VOLS.all"
    N=$(wc -l < "$VOLS" | tr -d ' ')
    if [ "$N" = 0 ]; then
      if [ "$TTY" = no ]; then
        DEST=$TOOLDIR
        say "No USB stick found. Saving files to $DEST to copy to a stick later."
        return 0
      fi
      # On Linux a stick the computer cannot use as it is (formatted for Macs only, or with no file system) is not
      # mounted, so it is not in the list: offered for formatting when it is the only one (operator 2026-12-18).
      if [ "$(uname -s)" = Linux ]; then
        LU=$(linux_unusable || true)
        if [ -n "$LU" ] && [ "$(printf '%s\n' "$LU" | wc -l | tr -d ' ')" = 1 ]; then
          say ""
          say "The Linux printfarm machine cannot read this stick in its current format: $LU."
          LO_RC=0; linux_offer "$LU" || LO_RC=$?
          case "$LO_RC" in 0) PICK=PRINTFARM; sleep 2; continue ;; 3) continue ;; esac
          linux_by_hand
          say "Then press Enter here to look again."
          say "Or type 0 to put the files in a folder on this computer instead."
          printf '> '
          read -r ANSWER <&3 || ANSWER=0
          if [ "$ANSWER" = 0 ]; then DEST=$TOOLDIR; return 0; fi
          continue
        fi
      fi
      say ""
      say "No USB stick found."
      say ""
      say "Put a USB stick in now (at least 4 GB), and press Enter."
      say "Or type 0 to put the files in a folder on this computer, and copy them to a stick later."
      printf '> '
      read -r ANSWER <&3 || ANSWER=0
      if [ "$ANSWER" = 0 ]; then DEST=$TOOLDIR; return 0; fi
      say "Looking again …"
      sleep 2
      continue
    fi
    DEST=
    if [ -n "$PICK" ]; then DEST=$(grep -x ".*/$PICK" "$VOLS" | head -n 1 || true); fi
    if [ -n "$DEST" ]; then
      say "Using $(basename "$DEST")."
    elif [ "$TTY" = yes ]; then
      say ""
      say "Which USB stick?"
      I=0
      while read -r V; do I=$((I + 1)); say "  $I) $(vol_line "$V")"; note "$I) $V"; done < "$VOLS"
      say "  0) None: put the files in a folder on this computer, and copy them later"
      say ""
      say "Choosing a stick here does not format it."
      if [ "$N" = 1 ]; then ask 1 1 0; else ask "$N" "" 0; fi  # no default when there is more than one
      if [ "$ANSWER" = 0 ]; then DEST=$TOOLDIR; return 0; fi
      DEST=$(sed -n "${ANSWER}p" "$VOLS")
    elif [ "$N" = 1 ]; then
      DEST=$(cat "$VOLS")
    else
      fail "more than one USB stick is in, and nobody is at the keyboard." "Set PRINTFARM_STICK_DEST to the one to use."
    fi
    stick_readable "$DEST" && return 0
    PICK=
    # The stick cannot be read by the Linux computer: at the keyboard, format it (asked, default no) or wait.
    say ""
    say "The Linux computer cannot read $(basename "$MACVOL"): it is formatted for Macs only."
    if [ "$(uname -s)" = Linux ]; then
      LO_RC=0; linux_offer "$(linux_disk_of "$MACVOL" || echo none)" || LO_RC=$?
      case "$LO_RC" in 0) PICK=PRINTFARM; sleep 2; continue ;; 3) continue ;; esac
      linux_by_hand
    else
      say "To use this stick, it must be formatted as exFAT. That deletes everything on it."
      if mac_safe_disk "$MACVOL"; then
        say ""
        say "Formatting erases all data on $WHOLE (${WHOLE_NAME:-name unknown}, ${WHOLE_SIZE:-size unknown}), including $(printf '%s\n' "$WHOLE_VOLS" | cut -d' ' -f2- | head -n 1)."
        yesno n "Erase the whole stick containing $(basename "$MACVOL") (${WHOLE_SIZE:-size unknown}) and format it as exFAT named PRINTFARM?"
        # Looked at again right before: the same disk, and the same volume on it (Kvalitet 2026-12-18)
        if [ "$ANSWER" = yes ]; then
          MS_WAS=$WHOLE MS_UUID=$VOL_UUID
          if ! mac_safe_disk "$MACVOL" || [ "$WHOLE" != "$MS_WAS" ] || [ "$VOL_UUID" != "$MS_UUID" ]; then
            log "not formatted: $MACVOL changed after the question (was $MS_WAS $MS_UUID, now ${WHOLE:-none} ${VOL_UUID:-none})"
            say "The selected stick changed. Nothing was formatted. Check which stick is connected."
            continue
          fi
        fi
        if [ "$ANSWER" = yes ]; then
          say "Formatting $(basename "$MACVOL") …"
          log "diskutil eraseDisk ExFAT PRINTFARM MBR $WHOLE ($MACVOL, $WHOLE_SIZE)"
          if diskutil eraseDisk ExFAT PRINTFARM MBR "$WHOLE" >> "$LOG" 2>&1; then
            say "Done: the stick is now called PRINTFARM."
            PICK=PRINTFARM
            sleep 2
            continue
          fi
          say "It could not be formatted here."
        fi
      else
        log "not offered to format $MACVOL: $MS_WHY"
      fi
      say ""
      say "Manual formatting erases the whole stick."
      say "  1. Open Disk Utility: press Cmd and Space, type Disk Utility, press Enter."
      say "  2. Check that $(basename "$MACVOL") is your stick. Select it on the left and click Erase."
      say "  3. Choose the format ExFAT, and press Erase."
      say ""
    fi
    say "Then press Enter here to look again."
    say "Or type 0 to put the files in a folder on this computer instead."
    printf '> '
    read -r ANSWER <&3 || ANSWER=0
    if [ "$ANSWER" = 0 ]; then DEST=$TOOLDIR; return 0; fi
  done
}
# The stick's file system (1.0.14): a Mac writes happily to a volume formatted for Macs only, which a Linux printfarm
# machine cannot read. The volume holding the destination is checked (a folder on a stick too), only one under
# /Volumes. Without a keyboard it stops; at the keyboard pick_stick offers to format it (operator 2026-12-18).
stick_readable() {  # stick_readable <folder>: 1, with MACVOL, when it is on a Mac volume formatted for Macs only
  MACVOL=
  if [ "$(uname -s)" = Linux ]; then
    SR_V=$(findmnt -nro TARGET --target "$1" 2>/dev/null | head -n 1)
    SR_FS=$(lsb FSTYPE "$(findmnt -nro SOURCE --target "$1" 2>/dev/null | head -n 1)")
    note "file system of ${SR_V:-$1}: ${SR_FS:-unknown}"
    case "$SR_FS" in
      apfs|hfsplus|hfs)
        MACVOL=$SR_V
        [ "$TTY" = yes ] || fail "$(basename "$SR_V") is formatted for Macs only ($SR_FS), and the Linux computer cannot read it." \
          "Format it as exFAT with the program Disks (this deletes everything on it). Without a keyboard this tool never" \
          "formats a stick. Then run it again."
        return 1 ;;
    esac
    return 0
  fi
  [ "$(uname -s)" = Darwin ] || return 0
  SR_V=$(mac_volume "$1")
  case "$SR_V" in "${VOLROOT:-/Volumes}"/*) ;; *) return 0 ;; esac
  SR_FS=$(mac_fs "$SR_V")
  note "file system of $SR_V: $SR_FS"
  case "$SR_FS" in
    *APFS*|*HFS*)
      MACVOL=$SR_V
      [ "$TTY" = yes ] || fail "$(basename "$SR_V") is formatted for Macs only ($SR_FS), and the Linux computer cannot read it." \
        "To use this stick: open Disk Utility, choose the stick in the list, press Erase, and choose the format ExFAT." \
        "Erasing deletes everything on the stick. Without a keyboard this tool never formats a stick. Then run it again."
      return 1 ;;
  esac
  return 0
}

DEST=${PRINTFARM_STICK_DEST:-}
if [ -z "$DEST" ]; then pick_stick
elif [ -d "$DEST" ] && ! stick_readable "$DEST"; then
  fail "$(basename "$MACVOL") is formatted for Macs only, and the Linux computer cannot read it." \
    "Format it as ExFAT in Disk Utility (this deletes everything on it), or run this without PRINTFARM_STICK_DEST."
fi
[ -d "$DEST" ] && [ -w "$DEST" ] || fail "cannot write to $DEST."
HERE=$(cd "$DEST" && pwd)
log_home "$HERE"
# A folder on this computer, or a stick: this tool's own folder, and any folder on no removable volume, are said to be
# a folder, so the end does not tell anyone to eject a stick that is not there (install test 2026-12-20)
INFOLDER=yes
if [ "$HERE" != "$TOOLDIR" ]; then
  HERE_P=$(cd "$HERE" && pwd -P)
  while read -r V; do
    [ -n "$V" ] && V_P=$(cd "$V" 2>/dev/null && pwd -P) || continue
    case "$HERE_P/" in "${V_P%/}"/*) INFOLDER=no ;; esac
  done <<EOF
$(removable)
EOF
fi
# Where the folder is on the stick (operator 2026-12-20: printfarm in a subfolder of a course folder on a stick with
# other documents). STICK_SUB is its path from the top of the stick ('' at the top), SUB_KNOWN=no when it cannot be
# told: a folder on this computer, to be copied onto a stick later. PRINTFARM_STICK_SUBDIR says it outright.
# V_ROOT: the stick itself, for its name.
SUB_KNOWN=no STICK_SUB= V_ROOT=$HERE
HERE_P=$(cd "$HERE" && pwd -P)
while read -r V; do
  [ -n "$V" ] && V_P=$(cd "$V" 2>/dev/null && pwd -P) || continue
  [ "$V_P" != / ] || continue
  case "$HERE_P/" in "${V_P%/}"/*) SUB_KNOWN=yes V_ROOT=$V STICK_SUB=${HERE_P#"${V_P%/}"} STICK_SUB=${STICK_SUB#/} ;; esac
done <<EOF
$(removable)
EOF
if [ -n "${PRINTFARM_STICK_SUBDIR+x}" ]; then
  SUB_KNOWN=yes
  STICK_SUB=$(printf '%s' "$PRINTFARM_STICK_SUBDIR" | tr '\\' / | sed 's|^[A-Za-z]:||; s|//*|/|g; s|^/||; s|/$||; s|^\./||; s|^\.$||')
fi
[ -z "$STICK_SUB" ] || note "The folder on the stick: $STICK_SUB"
OUT=$HERE/docker
TP=$HERE/third-party
SL=$HERE/slicer
note "Writing installer files to $HERE ($(free_mb "$HERE") MB free)."
say ""
say "Fetching printfarm, then looking up what else to download …"

# printfarm in Docker is the only way on the stick (operator 2026-12-11); the .deb has its own installer.

# --- printfarm's own files, from the release of this tool's version --------------------------------------------
RELEASED=yes
case "$RELEASE_TAG" in ''|*@*) RELEASED=no ;; esac  # a development build, or a copy from the repository
listed() { awk -v f="$1" '$2 == f || $2 == "*" f {print $1; exit}' "$HERE/SHA256SUMS"; }
release_file() {  # release_file <name> [<size>]: fetch it unless it is here and matches SHA256SUMS
  # A name from SHA256SUMS is only ever a plain file name here (round 4, L4).
  case "$1" in ''|*/*|*\\*|.*|*..*) fail "the release's SHA256SUMS names a file oddly: $1" ;; esac
  WANT=$(listed "$1")
  [ -n "$WANT" ] || fail "the release's SHA256SUMS does not list $1."
  if [ -f "$HERE/$1" ] && [ "$(sha "$HERE/$1")" = "$WANT" ]; then note "already here and checked: $1"; return 0; fi
  note "fetching $1"
  getsum "$RELEASE/$1" "$HERE/$1" "$WANT" "${2:-0}" || case $? in
    2) fail "a downloaded file failed its check: $1 does not match the release's SHA256SUMS." "Run this again." ;;
    *) fail_net "$RELEASE/$1" ;;
  esac
}
# check_signature <list> <.sig> <.sshsig>: the release key's signature over the list. OpenSSL 3 where the computer
# has it (Linux), else ssh-keygen -Y verify (macOS, and Windows in the .ps1). Only a signature that does not match is
# said on the screen; a computer that can check neither says so in the log, and the installer checks it again.
check_signature() {
  MAJOR=$(openssl version 2>/dev/null | sed -n 's/^OpenSSL \([0-9][0-9]*\)\..*/\1/p')
  if [ -s "$2" ] && [ -n "$MAJOR" ] && [ "$MAJOR" -ge 3 ]; then
    printf '%s\n' "$RELEASE_KEY" > "$WORK0/key.pem"
    if openssl pkeyutl -verify -pubin -inkey "$WORK0/key.pem" -rawin -in "$1" -sigfile "$2" >/dev/null 2>&1; then
      note "SHA256SUMS: the release key's signature matches (OpenSSL)."; return 0
    fi
    return 1
  fi
  if [ -s "$3" ] && command -v ssh-keygen >/dev/null 2>&1 && [ -n "$RELEASE_SSH_KEY" ]; then
    case "$RELEASE_SSH_KEY" in *@*) ;; *)
      printf 'printfarm %s\n' "$RELEASE_SSH_KEY" > "$WORK0/allowed_signers"
      CS_OUT=$(ssh-keygen -Y verify -f "$WORK0/allowed_signers" -I printfarm -n printfarm-release -s "$3" < "$1" 2>&1) && CS_RC=0 || CS_RC=$?
      note "ssh-keygen: $(printf '%s' "$CS_OUT" | tr '\n' ' ')"
      if [ "$CS_RC" = 0 ] && printf '%s' "$CS_OUT" | grep -q '^Good'; then
        note "SHA256SUMS: the release key's signature matches (ssh-keygen)."; return 0
      fi
      # An ssh-keygen too old for -Y cannot check it; a signature it read and refused does not match.
      if printf '%s' "$CS_OUT" | grep -Eqi 'verification failed|could not verify|incorrect signature|not in allowed'; then return 1; fi ;;
    esac
  fi
  if [ ! -s "$2" ] && [ ! -s "$3" ]; then
    note "The release has no SHA256SUMS.sig. File checks use SHA256SUMS without verifying who signed it."
  else
    note "This computer cannot verify the SHA256SUMS signature. It needs OpenSSL 3 or a compatible ssh-keygen."
    note "This computer checks each file against SHA256SUMS from GitHub over HTTPS."
    note "The installer checks the signature on the printfarm machine."
  fi
  return 0
}
optional() {  # optional <name>: a signature file of the release into $WORK0; a 404 (an older release) leaves it empty
  # A release without a signature answers 404; any other failure is said as such, not as "no signature" (N1).
  while :; do
    OPCODE=$(curl -sSL -o "$WORK0/$1" -w '%{http_code}' "$RELEASE/$1" 2>/dev/null) && OPRC=0 || OPRC=$?
    case "$RELEASE" in file://*) if [ "$OPRC" = 0 ]; then OPCODE=200; else OPCODE=404; fi ;; esac  # a folder (the tests)
    case "$OPCODE" in
      200) return 0 ;;
      404) : > "$WORK0/$1"; return 0 ;;
    esac
    log "could not fetch $1 from $RELEASE (${OPCODE:-no answer})"
    [ "$TTY" = yes ] || fail_net "$RELEASE"
    say ""
    say "The download stopped: this computer lost the internet, or GitHub did not answer."
    say "Check your internet connection and press Enter to retry, or close this window and run the stick maker later."
    printf '> '
    read -r _ <&3 || fail_net "$RELEASE"
  done
}
remote_size() {  # the size a server gives for a file, or 0
  curl -sSIL "$1" 2>/dev/null | tr -d '\r' | awk 'tolower($1) == "content-length:" {n = $2} END {print n + 0}'
}
if [ "$RELEASED" = yes ]; then
  step "Fetching printfarm $RELEASE_TAG from its release page"
  get "$RELEASE/SHA256SUMS" "$WORK0/SHA256SUMS" || fail_net "$RELEASE/SHA256SUMS"
  optional SHA256SUMS.sig
  optional SHA256SUMS.sshsig
  check_signature "$WORK0/SHA256SUMS" "$WORK0/SHA256SUMS.sig" "$WORK0/SHA256SUMS.sshsig" \
    || fail "these files are not printfarm's own." \
      "The download does not match printfarm's signature. No printfarm files were put on the stick." \
      "Download the stick maker again from https://github.com/graabror/printfarm/releases, and run that one." \
      "If this happens again, tell us."
  cp "$WORK0/SHA256SUMS" "$HERE/SHA256SUMS"
  # A signature from an earlier release must not stay beside the new list: the installer would stop on it (L6).
  for S in SHA256SUMS.sig SHA256SUMS.sshsig; do
    if [ -s "$WORK0/$S" ]; then cp "$WORK0/$S" "$HERE/$S"
    elif [ -f "$HERE/$S" ]; then
      rm -f "$HERE/$S"
      note "Removed $S from an earlier release: it does not belong to the new SHA256SUMS."
    fi
  done
  # The installer this runs in is the release's own when its checksum is listed: it is copied, not fetched again.
  if [ -n "${PRINTFARM_STICK_INSTALLER:-}" ] && [ -f "$PRINTFARM_STICK_INSTALLER" ] && [ -n "$(listed "$INSTALLER")" ] \
    && [ "$(sha "$PRINTFARM_STICK_INSTALLER")" = "$(listed "$INSTALLER")" ] \
    && [ "$(cd "$(dirname "$PRINTFARM_STICK_INSTALLER")" && pwd -P)/$(basename "$PRINTFARM_STICK_INSTALLER")" != "$(cd "$HERE" && pwd -P)/$INSTALLER" ]; then
    cp "$PRINTFARM_STICK_INSTALLER" "$HERE/$INSTALLER.part" && mv "$HERE/$INSTALLER.part" "$HERE/$INSTALLER" \
      || fail "could not write $INSTALLER to $HERE."
    note "copied this installer: $INSTALLER"
  else
    release_file "$INSTALLER"
  fi
  TGZ=$(awk '$2 ~ /^\*?printfarm-docker-[A-Za-z0-9.+_-]*\.tar\.gz$/ {sub(/^\*/, "", $2); print $2; exit}' "$HERE/SHA256SUMS")
  [ -n "$TGZ" ] || fail "the release's SHA256SUMS lists no printfarm-docker-<version>.tar.gz."
  THIS=$HERE/${TGZ%.tar.gz}
  # Unpacked and complete already (checked against the folder's own SHA256SUMS): the archive is not needed.
  if [ -d "$THIS" ] && (cd "$THIS" && while read -r SUM F; do F=${F#\*}; [ -f "$F" ] && [ "$(sha "$F")" = "$SUM" ] || exit 1; done < SHA256SUMS) 2>/dev/null; then
    note "already here and checked: ${TGZ%.tar.gz}"
  else
    TGZ_SIZE=0
    case "$RELEASE" in file://*) ;; *) TGZ_SIZE=$(remote_size "$RELEASE/$TGZ") ;; esac
    progress_start "$TGZ_SIZE" "printfarm"
    release_file "$TGZ" "$TGZ_SIZE"
    progress_end
    TGZ_GOT=$(fsize "$HERE/$TGZ")
    note "unpacking $TGZ"
    tar -xzf "$HERE/$TGZ" -C "$HERE" || fail "could not unpack $TGZ." "The stick may be full or damaged. Try another USB stick."
  fi
  # The archive is not used on the machine: it goes once the folder is unpacked (round 4, N2).
  rm -f "$HERE/$TGZ"
  THIS_BUNDLE=$THIS
else
  note "This copy of printfarm-stick is not from a release, so it fetches no printfarm files: it uses the ones here."
  if [ ! -f "$HERE/$INSTALLER" ] && [ -n "${PRINTFARM_STICK_INSTALLER:-}" ] && [ -f "$PRINTFARM_STICK_INSTALLER" ]; then
    cp "$PRINTFARM_STICK_INSTALLER" "$HERE/$INSTALLER" || fail "could not write $INSTALLER to $HERE."
  fi
  [ -f "$HERE/$INSTALLER" ] || fail "$INSTALLER is not in $HERE." \
    "Use the installer from a release, or put the file there yourself, and run it again."
fi

[ -f "$HERE/$INSTALLER" ] || fail "$INSTALLER is not in $HERE."
BUNDLE=${THIS_BUNDLE:-}
# A copy from the repository: the newest folder by version; a reused stick's older ones are named (round 4, L5)
if [ -z "$BUNDLE" ]; then
  BUNDLE=$(for d in "$HERE"/printfarm-docker-*/; do [ -f "${d}SHA256SUMS" ] && echo "${d%/}"; done | sort -V | tail -n 1)
fi
# Folders of other versions go to old/ (never deleted), so that nothing picks them by mistake (round 4, L5)
for d in "$HERE"/printfarm-docker-*/; do
  [ -d "$d" ] && [ "${d%/}" != "$BUNDLE" ] || continue
  mkdir -p "$HERE/old"
  if mv "${d%/}" "$HERE/old/" 2>/dev/null; then note "Moved a Docker folder from another version to old/: $(basename "$d")"
  else note "Also on the USB stick, not used by this version: $(basename "$d")"; fi
done
[ -n "$BUNDLE" ] || fail "the folder printfarm-docker-<version> is not in $HERE." \
  "Use printfarm-stick from a release, which fetches it, or unpack printfarm-docker-<version>.tar.gz there."
note "Found $INSTALLER and $(basename "$BUNDLE")."

# --- what the printfarm machine is ------------------------------------------------------------------------
# E2 (operator 2026-12-10): any Linux computer unless narrowed; few know their system or processor.
SYSTEM=${PRINTFARM_STICK_SYSTEM:-all}
# Raspberry Pi OS uses Docker's packages for Debian, and can be built on Debian 12 or 13.
case "$SYSTEM" in
  ubuntu) SETS="ubuntu-noble ubuntu-resolute" ;;
  debian) SETS="debian-bookworm debian-trixie" ;;
  ubuntu-24.04) SETS="ubuntu-noble" ;;
  ubuntu-26.04) SETS="ubuntu-resolute" ;;
  debian-12) SETS="debian-bookworm" ;;
  debian-13) SETS="debian-trixie" ;;
  pios) SETS="debian-bookworm debian-trixie" ;;
  all) SETS="ubuntu-noble ubuntu-resolute debian-bookworm debian-trixie" ;;
  desktop) SETS="" ;;  # Docker Desktop is there already: no Docker packages
  *) fail "PRINTFARM_STICK_SYSTEM must be ubuntu, debian, ubuntu-24.04, ubuntu-26.04, debian-12, debian-13, pios, all or desktop (got: $SYSTEM)." ;;
esac

# A Mac or a Windows PC: which one (PRINTFARM_STICK_DESKTOP), or the one Docker Desktop's installer is for, gives
# the processor. "any" keeps both.
DESKTOP=
if [ "$SYSTEM" = desktop ]; then
  DESKTOP=${PRINTFARM_STICK_DESKTOP:-}
  case "${PRINTFARM_STICK_DOCKER_DESKTOP:-no}" in yes) DESKTOP=${DESKTOP:-any} ;;
    no) ;; *) DESKTOP=${DESKTOP:-$PRINTFARM_STICK_DOCKER_DESKTOP} ;; esac
  DESKTOP=${DESKTOP:-any}
  case "$DESKTOP" in
    mac-arm64) DESK_ARCH=arm64 ;; mac-amd64|windows) DESK_ARCH=amd64 ;; any) DESK_ARCH=both ;;
    *) fail "PRINTFARM_STICK_DESKTOP must be mac-arm64, mac-amd64, windows or any (got: $DESKTOP)." ;;
  esac
  [ -n "${PRINTFARM_STICK_ARCH:-}" ] || PRINTFARM_STICK_ARCH=$DESK_ARCH
fi
[ "$SYSTEM" = desktop ] || [ -z "${PRINTFARM_STICK_DESKTOP:-}" ] \
  || fail "PRINTFARM_STICK_DESKTOP is for a stick for a Mac or a Windows PC (PRINTFARM_STICK_SYSTEM=desktop)."
ARCHS=${PRINTFARM_STICK_ARCH:-both}
[ "$SYSTEM" = pios ] && ARCHS=arm64
case "$ARCHS" in
  amd64|arm64) ;;
  both) ARCHS="amd64 arm64" ;;
  *) fail "PRINTFARM_STICK_ARCH must be amd64, arm64 or both (got: $ARCHS)." ;;
esac
# What the person chose, in their words, for "Ready to make the stick"
case "$SYSTEM $ARCHS" in
  "all amd64 arm64") FOR_TEXT="Linux: Ubuntu, Debian and Raspberry Pi OS" ;;
  "ubuntu amd64") FOR_TEXT="a PC with Ubuntu" ;;
  "debian amd64") FOR_TEXT="a PC with Debian" ;;
  "pios arm64") FOR_TEXT="a Raspberry Pi with Raspberry Pi OS" ;;
  "all arm64") FOR_TEXT="a Raspberry Pi with Ubuntu or Debian" ;;
  "desktop "*) case "$DESKTOP" in
      mac-arm64) FOR_TEXT="a Mac with an Apple chip, with Docker Desktop" ;;
      mac-amd64) FOR_TEXT="a Mac with an Intel processor, with Docker Desktop" ;;
      windows) FOR_TEXT="a Windows PC with Docker Desktop" ;;
      *) FOR_TEXT="a Mac or a Windows PC with Docker Desktop" ;;
    esac ;;
  *) FOR_TEXT="Linux: $SYSTEM, $(echo "$ARCHS" | sed 's/amd64/PC/; s/arm64/ARM/; s/ / and /')" ;;
esac
note "For: $SYSTEM${SETS:+ ($SETS)}${DESKTOP:+ ($DESKTOP)}, $ARCHS"
for A in $ARCHS; do
  ls "$BUNDLE"/printfarm-*-"$A".tar >/dev/null 2>&1 || {
    note "Note: $(basename "$BUNDLE") has no printfarm image for $A."
    case "$A" in amd64) KIND_TEXT="a PC" ;; *) KIND_TEXT="a Raspberry Pi or another ARM computer" ;; esac
    say "This stick cannot install printfarm on $KIND_TEXT. Choose a supported printfarm machine."
  }
done

# The full OrcaSlicer for the browser is an expert's choice (E2): only with PRINTFARM_STICK_ORCA=yes.
ORCA=${PRINTFARM_STICK_ORCA:-}
[ -n "$ORCA" ] || ORCA=no
case "$ORCA" in no|yes) ;; *) fail "PRINTFARM_STICK_ORCA must be no or yes (got: $ORCA)." ;; esac

# Automatic slicing: printfarm's slicer and the OrcaSlicer it runs, so that the installer can add it with no
# internet on the printfarm machine (operator 2026-12-09).
SLICER=${PRINTFARM_STICK_SLICER:-}
if [ -f "$BUNDLE/slicer.txt" ]; then
  # slicer.txt says which slicer to fetch: it must be the one the folder's SHA256SUMS lists (Kvalitet round 3).
  WANT=$(awk '$2 == "slicer.txt" || $2 == "*slicer.txt" {print $1; exit}' "$BUNDLE/SHA256SUMS")
  [ -z "$WANT" ] || [ "$(sha "$BUNDLE/slicer.txt")" = "$WANT" ] \
    || fail "slicer.txt in $(basename "$BUNDLE") does not match the folder's SHA256SUMS." "Run this again; if it happens again, use another USB stick."
  SLICER_IMAGE=$(sed -n 's/^SLICER_IMAGE=//p' "$BUNDLE/slicer.txt")
  SLICER_VERSION=${SLICER_IMAGE##*:}
  ORCA_VERSION=$(sed -n 's/^ORCA_VERSION=//p' "$BUNDLE/slicer.txt")
  ORCA_RELEASE=${PRINTFARM_STICK_ORCA_RELEASE:-$(sed -n 's/^ORCA_RELEASE=//p' "$BUNDLE/slicer.txt")}
else
  # A Docker folder from before 1.0.13 does not say which slicer belongs to it.
  [ "$SLICER" = yes ] && fail "$(basename "$BUNDLE") has no slicer.txt, so automatic slicing cannot be brought." \
    "Download the Docker folder of 1.0.13 or newer."
  SLICER=no
fi
[ -n "$SLICER" ] || SLICER=yes
case "$SLICER" in no|yes) ;; *) fail "PRINTFARM_STICK_SLICER must be no or yes (got: $SLICER)." ;; esac

# The camera add-on: ffmpeg's own archive for each processor, locked in ffmpeg.txt in the Docker folder.
CAMERA=${PRINTFARM_STICK_CAMERA:-}
case "$CAMERA" in ''|no|yes) ;; *) fail "PRINTFARM_STICK_CAMERA must be no or yes (got: $CAMERA)." ;; esac
if [ -f "$BUNDLE/ffmpeg.txt" ]; then
  WANT=$(awk '$2 == "ffmpeg.txt" || $2 == "*ffmpeg.txt" {print $1; exit}' "$BUNDLE/SHA256SUMS")
  [ -z "$WANT" ] || [ "$(sha "$BUNDLE/ffmpeg.txt")" = "$WANT" ] \
    || fail "ffmpeg.txt in $(basename "$BUNDLE") does not match the folder's SHA256SUMS." "Run this again; if it happens again, use another USB stick."
  CAMERA=${CAMERA:-yes}
  fftxt() { sed -n "s/^FFMPEG_$1=//p" "$BUNDLE/ffmpeg.txt"; }
  FF_VERSION=$(fftxt VERSION)
  FF_RELEASE=${PRINTFARM_STICK_FFMPEG_RELEASE:-$(fftxt RELEASE)}
else
  [ "$CAMERA" = yes ] && fail "$(basename "$BUNDLE") has no ffmpeg.txt, so the camera add-on cannot be brought." \
    "Download the Docker folder of 1.0.21 or newer."
  CAMERA=no
fi

# --- a Mac or a Windows PC: the installers of the one-line way, and Docker Desktop's installer if asked -----------
if [ "$SYSTEM" = desktop ]; then
  for F in install-docker.sh install-docker.ps1 printfarm-install-mac.command printfarm-install-windows.cmd; do
    [ -f "$BUNDLE/$F" ] || fail "these printfarm files cannot install on a Mac or a Windows PC from a stick: they are from before 1.0.22." \
      "Use the stick maker of 1.0.22 or newer."
  done
fi
# Any computer (operator 2026-12-20): the stick for all of Linux, with both processors, is also a stick for a Mac or a
# Windows PC. They use the same printfarm folder, slicer/ and third-party/; Docker Desktop's installers leave docker/
# alone. It only needs the files to double-click at the top.
UNIVERSAL=no
if [ "$SYSTEM $ARCHS" = "all amd64 arm64" ]; then
  UNIVERSAL=yes
  for F in install-docker.sh install-docker.ps1 printfarm-install-mac.command printfarm-install-windows.cmd; do
    [ -f "$BUNDLE/$F" ] || UNIVERSAL=no
  done
  if [ "$UNIVERSAL" = yes ]; then FOR_TEXT="any computer: Linux (Ubuntu, Debian, Raspberry Pi OS), a Mac or a Windows PC"
  else FOR_TEXT="Linux: Ubuntu, Debian and Raspberry Pi OS"; note "$(basename "$BUNDLE") has no installers for a Mac or a Windows PC: a stick for Linux only."; fi
fi
DD=${PRINTFARM_STICK_DOCKER_DESKTOP:-no}
if [ "$DD" = yes ]; then
  [ "$DESKTOP" != any ] || fail "PRINTFARM_STICK_DOCKER_DESKTOP=yes needs PRINTFARM_STICK_DESKTOP: mac-arm64, mac-amd64 or windows."
  DD=$DESKTOP
fi
DD_URL= DD_NAME= DD_KB=0 DD_TODO=no DD_SIZE=0
case "$DD" in
  no) ;;
  mac-arm64) DD_URL=https://desktop.docker.com/mac/main/arm64/Docker.dmg DD_NAME=Docker.dmg DD_FOR="a Mac with an Apple chip" ;;
  mac-amd64) DD_URL=https://desktop.docker.com/mac/main/amd64/Docker.dmg DD_NAME=Docker.dmg DD_FOR="a Mac with an Intel processor" ;;
  windows) DD_URL="https://desktop.docker.com/win/main/amd64/Docker%20Desktop%20Installer.exe"
           DD_NAME="Docker Desktop Installer.exe" DD_FOR="a Windows PC" ;;
  *) fail "PRINTFARM_STICK_DOCKER_DESKTOP must be no, mac-arm64, mac-amd64 or windows (got: $DD)." ;;
esac
[ "$DD" = no ] || [ "$SYSTEM" = desktop ] \
  || fail "PRINTFARM_STICK_DOCKER_DESKTOP is for a stick for a Mac or a Windows PC (PRINTFARM_STICK_SYSTEM=desktop)."
DD_FILE=$TP/docker-desktop/$DD_NAME
if [ -n "$DD_URL" ]; then
  DD_URL=${PRINTFARM_STICK_DD_URL:-$DD_URL}  # for the tests
  DD_SIZE=$(remote_size "$DD_URL")
  case "$DD_SIZE" in ''|*[!0-9]*) DD_SIZE=0 ;; esac
  if [ -f "$DD_FILE" ] && [ "$DD_SIZE" -gt 0 ] && [ "$(fsize "$DD_FILE")" = "$DD_SIZE" ]; then
    note "Docker Desktop's installer for $DD_FOR: already here"
  else
    DD_TODO=yes
    DD_KB=614400  # about 600 MB when the server does not say
    [ "$DD_SIZE" = 0 ] || DD_KB=$(( (DD_SIZE + 1023) / 1024 ))
    note "Docker Desktop's installer for $DD_FOR: $((DD_KB / 1024)) MB, from $DD_URL"
  fi
fi

# --- Docker's package lists, and what to fetch ------------------------------------------------------------
WORK=$(mktemp -d "${TMPDIR:-/tmp}/printfarm-stick.XXXXXX")

step "Reading Docker's package lists from download.docker.com"
: > "$WORK/plan"   # one line per file: <set> <arch> <size> <sha256> <path in the source> <docker|system>
for S in $SETS; do
  DIST=${S%%-*}; CODE=${S#*-}
  fetch "$SOURCE/$DIST/dists/$CODE/InRelease" "$WORK/$S.InRelease" || fail_net "$SOURCE"
  for A in $ARCHS; do
    fetch "$SOURCE/$DIST/dists/$CODE/stable/binary-$A/Packages" "$WORK/$S.$A.Packages" \
      || { log "Could not fetch Docker's package list for $DIST $CODE ($A)."; fail_net "$SOURCE"; }
    WANT=$(awk -v f="stable/binary-$A/Packages" '
      /^-----BEGIN PGP SIGNATURE-----/ {exit}
      /^SHA256:/ {s = 1; next}
      /^[^ ]/ {s = 0}
      s && $3 == f {print $1; exit}' "$WORK/$S.InRelease")
    [ -n "$WANT" ] && [ "$(sha "$WORK/$S.$A.Packages")" = "$WANT" ] \
      || fail "Docker's package list for $DIST $CODE ($A) does not match its checksum." "Run this again."
    for P in $PKGS; do
      # The newest version of the package: one line per version, sorted as versions.
      LINE=$(awk -v p="$P" '
        /^Package:/ {pk = $2}
        /^Version:/ {v = $2}
        /^Filename:/ {f = $2}
        /^Size:/ {z = $2}
        /^SHA256:/ {h = $2}
        /^$/ {if (pk == p) print v, z, h, f; pk = ""}
        END {if (pk == p) print v, z, h, f}' "$WORK/$S.$A.Packages" | sort -V | tail -n 1)
      [ -n "$LINE" ] || fail "Docker's list for $DIST $CODE ($A) has no package $P."
      set -- $LINE
      echo "$S $A $2 $3 $4 docker" >> "$WORK/plan"
      [ "$P" = docker-ce ] && note "$DIST $CODE, $A: Docker ${1#*:}"
    done
  done
done

# The system's own packages that Docker needs, for Debian and Raspberry Pi OS: the roots and everything
# they depend on (the first alternative of each), stopping at what every installation has (libc6, and
# packages that are Essential or of priority required).
for S in $SETS; do
  DIST=${S%%-*}; CODE=${S#*-}
  [ "$DIST" = debian ] || continue
  [ -f "$WORK/sys.$CODE.InRelease" ] || fetch "$SYSSOURCE/dists/$CODE/InRelease" "$WORK/sys.$CODE.InRelease" \
    || fail_net "$SYSSOURCE"
  for A in $ARCHS; do
    fetch "$SYSSOURCE/dists/$CODE/main/binary-$A/Packages.gz" "$WORK/sys.$S.$A.Packages.gz" \
      || { log "Could not fetch Debian's package list for $CODE ($A)."; fail_net "$SYSSOURCE"; }
    WANT=$(awk -v f="main/binary-$A/Packages.gz" '
      /^-----BEGIN PGP SIGNATURE-----/ {exit}
      /^SHA256:/ {s = 1; next}
      /^[^ ]/ {s = 0}
      s && $3 == f {print $1; exit}' "$WORK/sys.$CODE.InRelease")
    [ -n "$WANT" ] && [ "$(sha "$WORK/sys.$S.$A.Packages.gz")" = "$WANT" ] \
      || fail "Debian's package list for $CODE ($A) does not match its checksum." "Run this again."
    gzip -dc "$WORK/sys.$S.$A.Packages.gz" | awk -v roots="$SYSROOTS" -v s="$S" -v a="$A" '
      /^Package:/ {pk = $2}
      /^Priority:/ {pri[pk] = $2}
      /^Essential:/ {ess[pk] = $2}
      /^(Pre-)?Depends:/ {d = $0; sub(/^[^:]*: /, "", d); dep[pk] = dep[pk] ", " d}
      /^Filename:/ {fn[pk] = $2}
      /^Size:/ {sz[pk] = $2}
      /^SHA256:/ {sum[pk] = $2}
      END {
        n = split(roots, q, " ")
        for (i = 1; i <= n; i++) want[q[i]] = 1
        for (i = 1; i <= n; i++) {
          p = q[i]
          if (!(p in fn)) continue
          m = split(dep[p], parts, ",")
          for (j = 1; j <= m; j++) {
            x = parts[j]; sub(/\|.*/, "", x); sub(/\(.*/, "", x); sub(/:.*/, "", x); gsub(/ /, "", x)
            if (x == "" || x == "libc6" || (x in want) || !(x in fn)) continue
            if (ess[x] == "yes" || pri[x] == "required") continue
            want[x] = 1; q[++n] = x
          }
        }
        for (i = 1; i <= n; i++) if (q[i] in fn) print s, a, sz[q[i]], sum[q[i]], fn[q[i]], "system"
      }' > "$WORK/sysplan"
    for R in $SYSROOTS; do
      grep -q "/${R}_[^/]*\.deb system\$" "$WORK/sysplan" || fail "Debian's list for $CODE ($A) has no package $R."
    done
    cat "$WORK/sysplan" >> "$WORK/plan"
    note "debian $CODE, $A: iptables, nftables and what they need ($(wc -l < "$WORK/sysplan" | tr -d ' ') small packages)"
  done
done

# The full OrcaSlicer: read from the registry what the image for each processor is made of (I3a). JSON is
# read without a JSON tool: all whitespace out, "\/" to "/", and the nested "platform" and "annotations"
# objects turned into (...) so that every object we care about ends at its own "}".
flat() { tr -d ' \n\r\t' < "$1" | sed 's#\\/#/#g; s/"platform":{\([^}]*\)}/"platform":(\1)/g; s/"annotations":{\([^}]*\)}/"annotations":(\1)/g'; }
field() { sed -n "s/.*\"$1\":\"\\([^\"]*\\)\".*/\\1/p" | head -n 1; }
ACCEPT='Accept: application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json, application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json'
AUTH=
# shellcheck disable=SC2086
rget() { if [ -n "$AUTH" ]; then tries curl -fsSL ${STALL:-} -H "$AUTH" "$@" 2>> "$LOG"; else tries curl -fsSL ${STALL:-} "$@" 2>> "$LOG"; fi; }

# img_plan <key> <registry> <repo> <tag> <image name> <file base>: read from the registry what the image for each
# processor is made of, without Docker (I3a). Writes $WORK/<key>.todo (the processors still to fetch) and
# $WORK/<key>.kb. An image already fetched, with the same manifest, is kept: <file base>-<arch>.tar and .txt.
img_plan() {
  K=$1; RBASE=$2/v2/$3; T=$4; NAME=$5; BASE=$6
  AUTH=
  # The registry says where to ask for a token in the WWW-Authenticate header of a 401. No account is needed.
  : > "$WORK/h"
  curl -sS -o /dev/null -D "$WORK/h" -H "$ACCEPT" "$RBASE/manifests/$T" 2>/dev/null || fail_net "$2"
  if grep -qi '^HTTP/[0-9.]* 401' "$WORK/h"; then
    CH=$(grep -i '^www-authenticate:' "$WORK/h" | tr -d '\r')
    REALM=$(echo "$CH" | sed -n 's/.*realm="\([^"]*\)".*/\1/p')
    SERVICE=$(echo "$CH" | sed -n 's/.*service="\([^"]*\)".*/\1/p')
    [ -n "$REALM" ] || fail "the registry asked for a login this tool does not know."
    curl -fsS -o "$WORK/token" "$REALM?service=$SERVICE&scope=repository:$3:pull" 2>/dev/null || fail_net "$REALM"
    TOKEN=$(tr -d ' \n\r\t' < "$WORK/token" | field token)
    [ -n "$TOKEN" ] || fail "the answer from $REALM had no token."
    AUTH="Authorization: Bearer $TOKEN"
  fi
  printf '%s\n%s\n' "$RBASE" "$AUTH" > "$WORK/$K.reg"
  rget -H "$ACCEPT" -o "$WORK/$K.top" "$RBASE/manifests/$T" || fail_net "$2"
  KB_ALL=0; TODO=
  for A in $ARCHS; do
    MDIGEST=$(flat "$WORK/$K.top" | tr '}' '\n' | grep '"os":"linux"' | grep "\"architecture\":\"$A\"" | head -n 1 | field digest)
    [ -n "$MDIGEST" ] || fail "$NAME has no image for $A."
    rget -H "$ACCEPT" -o "$WORK/$K.$A.manifest" "$RBASE/manifests/$MDIGEST" || fail_net "$2"
    [ "sha256:$(sha "$WORK/$K.$A.manifest")" = "$MDIGEST" ] || fail "the description of the image for $A does not match its checksum." "Run this again."
    echo "$MDIGEST" > "$WORK/$K.$A.digest"
    # One line per part: <digest> <size>. The config first, then the layers in order.
    {
      flat "$WORK/$K.$A.manifest" | sed -n 's/.*"config":{\([^}]*\)}.*/\1/p'
      echo   # sed on macOS ends its output without a line break when its input has none
      flat "$WORK/$K.$A.manifest" | sed 's/.*"layers":\[\([^]]*\)\].*/\1/' | tr '}' '\n'
    } | while read -r PART; do
      D=$(echo "$PART" | sed -n 's/.*"digest":"\(sha256:[0-9a-f]*\)".*/\1/p')
      Z=$(echo "$PART" | sed -n 's/.*"size":\([0-9]*\).*/\1/p')
      [ -n "$D" ] && echo "$D ${Z:-0}"
    done > "$WORK/$K.$A.blobs"
    [ "$(wc -l < "$WORK/$K.$A.blobs" | tr -d ' ')" -ge 2 ] || fail "could not read the parts of the image for $A."
    KB=$(awk '{s += $2} END {printf "%d", s / 1024}' "$WORK/$K.$A.blobs")
    if [ -f "$BASE-$A.tar" ] && grep -q "^Manifest: $MDIGEST\$" "$BASE-$A.txt" 2>/dev/null; then
      note "$A: already here, and still the newest ($((KB / 1024)) MB)"
    else
      note "$A: $(($(wc -l < "$WORK/$K.$A.blobs") - 1)) layers, $((KB / 1024)) MB"
      KB_ALL=$((KB_ALL + KB))
      TODO="$TODO $A"
    fi
  done
  echo "$TODO" > "$WORK/$K.todo"
  echo "$KB_ALL" > "$WORK/$K.kb"
}

ORCA_KB=0
ORCA_TODO=
if [ "$ORCA" = yes ]; then
  step "Reading what the full OrcaSlicer is made of, from ${REGISTRY#https://}"
  img_plan orca "$REGISTRY" "$ORCA_REPO" "$ORCA_TAG" "$ORCA_IMAGE" "$TP/orcaslicer"
  ORCA_TODO=$(cat "$WORK/orca.todo"); ORCA_KB=$(cat "$WORK/orca.kb")
fi

# Automatic slicing without internet (L3 and L6 of the install review): printfarm's slicer image for the farm's
# processor, from ghcr.io, and the OrcaSlicer AppImage it uses, locked in slicer.txt in the Docker folder.
SLICER_KB=0
SLICER_TODO=
APP_TODO=
if [ "$SLICER" = yes ]; then
  step "Reading what the slicer is made of, from ${SREGISTRY#https://}"
  SREF=${SLICER_IMAGE#ghcr.io/}
  img_plan slicer "$SREGISTRY" "${SREF%:*}" "${SREF##*:}" "$SLICER_IMAGE" "$SL/printfarm-slicer-$SLICER_VERSION"
  SLICER_TODO=$(cat "$WORK/slicer.todo"); SLICER_KB=$(cat "$WORK/slicer.kb"); SL_IMG_KB=$SLICER_KB
  for A in $ARCHS; do
    # Only the image this version of printfarm names by its ID (slicer.txt, in the folder's SHA256SUMS): a tag on
    # ghcr.io that now points elsewhere is refused before anything big is fetched.
    PIN=$(sed -n "s/^SLICER_IMAGE_ID_$A=//p" "$BUNDLE/slicer.txt")
    GOT=$(head -n 1 "$WORK/slicer.$A.blobs" | cut -d' ' -f1)
    if [ -n "$PIN" ]; then
      [ "$GOT" = "$PIN" ] || fail "the slicer on GitHub is not the one this printfarm names, so it was not fetched." \
        "Expected the image $PIN, found $GOT. Run this again later, or without automatic slicing."
    else
      note "slicer.txt locks no image for $A (a development build): the image is taken as ghcr.io gives it."
    fi
    set -- $(sed -n "s/^APPIMAGE_$A=//p" "$BUNDLE/slicer.txt")
    [ $# -eq 3 ] || fail "slicer.txt in $(basename "$BUNDLE") has no OrcaSlicer for $A."
    pinned "$2" "$3" || fail "slicer.txt names OrcaSlicer for $A oddly (size or checksum)."
    case "$1" in */*|.*|*..*) fail "slicer.txt names OrcaSlicer for $A oddly ($1)." ;; esac
    if [ -f "$TP/$1" ] && [ "$(size "$TP/$1")" = "$2" ] && [ "$(sha "$TP/$1")" = "$3" ]; then
      note "OrcaSlicer $ORCA_VERSION for $A: already here"
    else
      note "OrcaSlicer $ORCA_VERSION for $A: $(($2 / 1048576)) MB"
      APP_TODO="$APP_TODO $A"
      SLICER_KB=$((SLICER_KB + $2 / 1024))
    fi
  done
fi

# The camera add-on
CAM_KB=0
CAM_TODO=
if [ "$CAMERA" = yes ]; then
  step "The camera add-on: ffmpeg $FF_VERSION"
  for A in $ARCHS; do
    # shellcheck disable=SC2046
    set -- $(fftxt "$A")
    [ $# -eq 4 ] || fail "ffmpeg.txt in $(basename "$BUNDLE") has no ffmpeg for $A."
    pinned "$2" "$3" || fail "ffmpeg.txt names ffmpeg for $A oddly (size or checksum)."
    case "$1" in */*|.*|*..*) fail "ffmpeg.txt names ffmpeg for $A oddly ($1)." ;; esac
    if [ -f "$TP/ffmpeg/$A/$1" ] && [ "$(sha "$TP/ffmpeg/$A/$1")" = "$3" ]; then
      note "ffmpeg for $A: already here"
    else
      note "ffmpeg for $A: $(($2 / 1048576)) MB"
      CAM_TODO="$CAM_TODO $A"
      CAM_KB=$((CAM_KB + $2 / 1024))
    fi
  done
fi

PLAN_BYTES=$(awk '{s += $3} END {printf "%d", s}' "$WORK/plan")
TOTAL_KB=$((PLAN_BYTES / 1024))
TOTAL_BYTES=$((PLAN_BYTES + (ORCA_KB + SLICER_KB + CAM_KB + DD_KB) * 1024))
FREE_KB=$(df -Pk "$HERE" | awk 'NR == 2 {print $4}')
COUNT=$(wc -l < "$WORK/plan" | tr -d ' ')
step "What will be fetched"
[ "$COUNT" = 0 ] || note "$COUNT files, $((TOTAL_KB / 1024)) MB in all, to the folder docker in $HERE."
[ -z "$ORCA_TODO" ] || note "The full OrcaSlicer, $((ORCA_KB / 1024)) MB, to the folder third-party. It needs twice that while it is put together."
[ "$SLICER_KB" = 0 ] || note "Automatic slicing, $((SLICER_KB / 1024)) MB, to the folders slicer and third-party."
[ "$CAM_KB" = 0 ] || note "The camera add-on, $((CAM_KB / 1024)) MB, to the folder third-party."
note "Free space there: $((FREE_KB / 1024)) MB."
# Twice the images while they are put together on the stick; the AppImages and the rest once
NEED_KB=$((TOTAL_KB + ORCA_KB * 2 + SLICER_KB + ${SL_IMG_KB:-0} + CAM_KB + DD_KB + 10240))
if [ "$INFOLDER" = yes ]; then WHERE_TEXT="this computer"; else WHERE_TEXT=$(basename "$V_ROOT"); fi
[ "$FREE_KB" -gt "$NEED_KB" ] || fail "there is too little room on $WHERE_TEXT: it needs about $(gb $((NEED_KB * 1024))), and has $(gb $((FREE_KB * 1024))) free." \
  "Use a larger USB stick, fewer add-ons, or \"Choose one Linux system to save space\" (about 750 MB)."
ADDONS_TEXT=
[ "$SLICER" = no ] || ADDONS_TEXT="automatic slicing"
[ "$CAMERA" = no ] || ADDONS_TEXT="${ADDONS_TEXT:+$ADDONS_TEXT, }camera add-on"
[ "$ORCA" = no ] || ADDONS_TEXT="${ADDONS_TEXT:+$ADDONS_TEXT, }OrcaSlicer in the browser"
say ""
say "Ready to make the stick"
say "  For:        $FOR_TEXT"
say "  Add-ons:    ${ADDONS_TEXT:-none}"
[ "$DD" = no ] || say "  Also:       Docker Desktop's installer, for $DD_FOR"
if [ "$INFOLDER" = yes ]; then say "  Folder:     $HERE"
else
  say "  USB stick:  $(basename "$V_ROOT"), $(gb_of "$HERE" 4) GB free"
  [ -z "$STICK_SUB" ] || say "  Folder:     $STICK_SUB, on the stick"
fi
if [ "${TGZ_GOT:-0}" -gt 0 ]; then say "  Download:   about $(gb "$TOTAL_BYTES") more (printfarm itself, $(gb "$TGZ_GOT"), is fetched)"
else say "  Download:   about $(gb "$TOTAL_BYTES")"; fi
if [ -z "${PRINTFARM_STICK_YES:-}" ]; then
  [ "$TTY" = yes ] || fail "nobody is at the keyboard, and PRINTFARM_STICK_YES is not set."
  say ""
  printf 'Press Enter to start, or close this window to stop.\n> '
  read -r ANSWER <&3 || true
fi
say ""
say "Making the stick. Leave it plugged in until the files have been checked."

# --- fetch and check ---------------------------------------------------------------------------------------
if [ -n "$SETS" ]; then progress_start "$TOTAL_BYTES" "Docker"; else progress_start "$TOTAL_BYTES" "printfarm"; fi
if [ -n "$SETS" ]; then
step "Fetching Docker's packages"
mkdir -p "$OUT"
# Docker's key is the same file for Ubuntu and Debian. It is taken from the first system chosen.
FIRST=${SETS%% *}
fetch "$SOURCE/${FIRST%%-*}/gpg" "$OUT/docker.asc" || fail_net "$SOURCE"
I=0
while read -r S A SIZE SUM PATHNAME KIND; do
  # The size and checksum come from a package list (checked against InRelease, whose signature is checked only by
  # the installer): plain digits and 64 hex characters before any use in $(( )).
  pinned "$SIZE" "$SUM" || fail "a package list names a size or checksum oddly ($(basename "$PATHNAME"))." "Run this again."
  I=$((I + 1))
  DIR=$OUT/$S/$A
  FROM=$SOURCE/${S%%-*}
  if [ "$KIND" = system ]; then DIR=$DIR/system; FROM=$SYSSOURCE; fi
  FILE=$DIR/$(basename "$PATHNAME")
  mkdir -p "$DIR"
  if [ -f "$FILE" ] && [ "$(sha "$FILE")" = "$SUM" ]; then
    note "$I/$COUNT  already here: $(basename "$FILE")"
  else
    note "$I/$COUNT  $(basename "$FILE") ($SIZE bytes)"
    getsum "$FROM/$PATHNAME" "$FILE" "$SUM" "$SIZE" || case $? in
      2) fail "a downloaded file failed its check: $(basename "$FILE") does not match its checksum." "Run this again." ;;
      *) fail_net "$FROM" ;;
    esac
  fi
  P_DONE=$((P_DONE + SIZE))
  progress "$P_DONE"
done < "$WORK/plan"

# The lists the installer checks the packages against, and older versions of the packages out of the way.
for S in $SETS; do
  for A in $ARCHS; do
    DIR=$OUT/$S/$A
    cp "$WORK/$S.InRelease" "$DIR/InRelease"
    cp "$WORK/$S.$A.Packages" "$DIR/Packages"
    if [ -f "$WORK/sys.$S.$A.Packages.gz" ]; then
      cp "$WORK/sys.${S#*-}.InRelease" "$DIR/system/InRelease"
      cp "$WORK/sys.$S.$A.Packages.gz" "$DIR/system/Packages.gz"
    fi
    for F in "$DIR"/*.deb "$DIR"/system/*.deb; do
      [ -f "$F" ] || continue
      K=docker; case "$F" in */system/*) K=system ;; esac
      awk -v s="$S" -v a="$A" -v k="$K" -v b="$(basename "$F")" '$1 == s && $2 == a && $6 == k {n = split($5, p, "/"); if (p[n] == b) ok = 1} END {exit ok ? 0 : 1}' "$WORK/plan" \
        || { note "Removing an older package: $(basename "$F")"; rm -f "$F"; }
    done
  done
done
{
  echo "Docker's packages, fetched by printfarm-stick from $SOURCE"
  echo "The packages in the folders named system are Debian's own, fetched from $SYSSOURCE"
  echo "Fetched: $(date -u '+%Y-%m-%d %H:%M') UTC"
  echo "They are Docker's and Debian's own files, under their own licences. printfarm does not distribute them."
  echo
  awk '{n = split($5, p, "/"); print $1 "/" $2 "/" ($6 == "system" ? "system/" : "") p[n] "  sha256:" $4}' "$WORK/plan"
} > "$OUT/SOURCE.txt"
fi

# --- the images ----------------------------------------------------------------------------------------------
# Every part is checked against its digest and kept between runs, so a run that is cut off goes on where
# it stopped. The file is an OCI image layout with a manifest.json beside it, as plain ustar: that is what
# `docker load` takes both with and without the containerd image store (I3a).
# img_fetch <key> <arch> <image name> <tag> <file base>: fetch the parts img_plan read, check each against its
# digest, and put them together as <file base>-<arch>.tar.
img_fetch() {
  K=$1; A=$2; NAME=$3; T=$4; BASE=$5
  RBASE=$(sed -n 1p "$WORK/$K.reg"); AUTH=$(sed -n 2p "$WORK/$K.reg")
  PARTS=$BASE-$A.parts
  mkdir -p "$PARTS/blobs/sha256"
  MDIGEST=$(cat "$WORK/$K.$A.digest")
  N=$(($(wc -l < "$WORK/$K.$A.blobs") - 1))
  I=0
  while read -r D Z; do
    F=$PARTS/blobs/sha256/${D#sha256:}
    case "$Z" in ''|*[!0-9]*) Z=0 ;; esac
    if [ -f "$F" ] && [ "sha256:$(sha "$F")" = "$D" ]; then
      note "$I/$N  already here"
    else
      note "$I/$N  $((Z / 1048576)) MB"
      if [ -n "$AUTH" ]; then set -- -H "$AUTH"; else set --; fi
      getsum "$RBASE/blobs/$D" "$F" "${D#sha256:}" "$Z" "$@" || case $? in
        2) fail "a downloaded file failed its check: a part of $NAME does not match its checksum." "Run this again." ;;
        *) fail_net "$RBASE" ;;
      esac
    fi
    P_DONE=$((P_DONE + Z))
    progress "$P_DONE"
    I=$((I + 1))
  done < "$WORK/$K.$A.blobs"
  CONFIG=$(head -n 1 "$WORK/$K.$A.blobs" | cut -d' ' -f1)
  grep -q "\"architecture\": *\"$A\"" "$PARTS/blobs/sha256/${CONFIG#sha256:}" || fail "the image is not built for $A."
  cp "$WORK/$K.$A.manifest" "$PARTS/blobs/sha256/${MDIGEST#sha256:}"
  MTYPE=$(flat "$WORK/$K.$A.manifest" | sed 's/"config":.*//; s/"layers":.*//' | field mediaType)
  [ -n "$MTYPE" ] || MTYPE=application/vnd.oci.image.manifest.v1+json
  printf '{"imageLayoutVersion":"1.0.0"}' > "$PARTS/oci-layout"
  printf '{"schemaVersion":2,"mediaType":"application/vnd.oci.image.index.v1+json","manifests":[{"mediaType":"%s","digest":"%s","size":%s,"annotations":{"io.containerd.image.name":"%s","org.opencontainers.image.ref.name":"%s"},"platform":{"architecture":"%s","os":"linux"}}]}' \
    "$MTYPE" "$MDIGEST" "$(size "$WORK/$K.$A.manifest")" "$NAME" "$T" "$A" > "$PARTS/index.json"
  LIST=$(tail -n +2 "$WORK/$K.$A.blobs" | while read -r D Z; do printf '"blobs/sha256/%s",' "${D#sha256:}"; done)
  printf '[{"Config":"blobs/sha256/%s","RepoTags":["%s"],"Layers":[%s]}]' "${CONFIG#sha256:}" "$NAME" "${LIST%,}" > "$PARTS/manifest.json"
  note "Putting the file together"
  # Plain ustar: tar on macOS otherwise adds attributes that Docker refuses.
  COPYFILE_DISABLE=1 tar --format=ustar -cf "$BASE-$A.tar.part" -C "$PARTS" oci-layout index.json blobs manifest.json \
    || fail "could not write the file for $NAME." "The stick may be full or damaged. Try another USB stick."
  mv "$BASE-$A.tar.part" "$BASE-$A.tar"
  rm -rf "${PARTS:?}"
}

P_LABEL="OrcaSlicer in the browser"
for A in $ORCA_TODO; do
  step "Fetching the full OrcaSlicer for $A"
  mkdir -p "$TP"
  img_fetch orca "$A" "$ORCA_IMAGE" "$ORCA_TAG" "$TP/orcaslicer"
  {
    echo "The full OrcaSlicer for the browser, fetched by printfarm-stick"
    echo "Image: $ORCA_IMAGE"
    echo "Manifest: $(cat "$WORK/orca.$A.digest")"
    echo "Processor: $A"
    echo "Fetched: $(date -u '+%Y-%m-%d %H:%M') UTC, from ${REGISTRY#https://}"
    echo "SHA256: $(sha "$TP/orcaslicer-$A.tar")  orcaslicer-$A.tar"
    echo "Load it with: docker load -i orcaslicer-$A.tar"
    echo
    echo "The image is LinuxServer.io's (its packaging is GPL-3.0) with OrcaSlicer (AGPL-3.0) inside."
    echo "It is their file, fetched by you from its source. printfarm does not distribute it."
  } > "$TP/orcaslicer-$A.txt"
  note "Done: third-party/orcaslicer-$A.tar ($(($(size "$TP/orcaslicer-$A.tar") / 1048576)) MB)"
done

# --- automatic slicing ----------------------------------------------------------------------------------------
P_LABEL="automatic slicing"
for A in $SLICER_TODO; do
  step "Fetching printfarm's slicer for $A"
  mkdir -p "$SL"
  img_fetch slicer "$A" "$SLICER_IMAGE" "${SLICER_IMAGE##*:}" "$SL/printfarm-slicer-$SLICER_VERSION"
  {
    echo "printfarm's slicer for automatic slicing, fetched by printfarm-stick"
    echo "Image: $SLICER_IMAGE"
    echo "Manifest: $(cat "$WORK/slicer.$A.digest")"
    echo "Processor: $A"
    echo "Fetched: $(date -u '+%Y-%m-%d %H:%M') UTC, from ${SREGISTRY#https://}"
    echo "SHA256: $(sha "$SL/printfarm-slicer-$SLICER_VERSION-$A.tar")  printfarm-slicer-$SLICER_VERSION-$A.tar"
    echo "The installer loads it when automatic slicing is chosen: docker load -i printfarm-slicer-$SLICER_VERSION-$A.tar"
  } > "$SL/printfarm-slicer-$SLICER_VERSION-$A.txt"
  note "Done: slicer/printfarm-slicer-$SLICER_VERSION-$A.tar ($(($(size "$SL/printfarm-slicer-$SLICER_VERSION-$A.tar") / 1048576)) MB)"
done
for A in $APP_TODO; do
  set -- $(sed -n "s/^APPIMAGE_$A=//p" "$BUNDLE/slicer.txt")
  case "$1" in */*|.*|*..*) fail "slicer.txt names OrcaSlicer for $A oddly ($1)." ;; esac
  step "Fetching OrcaSlicer $ORCA_VERSION for $A ($(($2 / 1048576)) MB)"
  mkdir -p "$TP"
  getsum "$ORCA_RELEASE$1" "$TP/$1" "$3" "$2" || case $? in
    2) fail "a downloaded file failed its check: $1 does not match the checksum in slicer.txt." "Run this again." ;;
    *) fail_net "$ORCA_RELEASE" ;;
  esac
  [ "$(size "$TP/$1")" = "$2" ] || { rm -f "$TP/$1"; fail "$1 does not match the checksum in slicer.txt." "Run this again."; }
  P_DONE=$((P_DONE + $2))
  progress "$P_DONE"
  {
    echo "OrcaSlicer $ORCA_VERSION, the official AppImage, fetched by printfarm-stick from $ORCA_RELEASE"
    echo "SHA256: $3  $1"
    echo "OrcaSlicer is AGPL-3.0. The installer puts it in the slicer's data folder, which unpacks it unchanged."
    echo "It is OrcaSlicer's own file, fetched by you from its source. printfarm does not distribute it."
  } > "$TP/OrcaSlicer-$A.txt"
done

# --- the camera add-on ------------------------------------------------------------------------------------------
P_LABEL="camera add-on"
for A in $CAM_TODO; do
  # shellcheck disable=SC2046
  set -- $(fftxt "$A")
  step "Fetching ffmpeg $FF_VERSION for $A ($(($2 / 1048576)) MB)"
  mkdir -p "$TP/ffmpeg/$A"
  # An older build from an earlier run of this tool: only its own files, by their name.
  rm -f "$TP/ffmpeg/$A"/ffmpeg-*.tar.xz "$TP/ffmpeg/$A"/ffmpeg-*.tar.xz.part
  getsum "$FF_RELEASE$1" "$TP/ffmpeg/$A/$1" "$3" "$2" || case $? in
    2) fail "a downloaded file failed its check: $1 does not match the checksum in ffmpeg.txt." "Run this again." ;;
    *) fail_net "$FF_RELEASE" ;;
  esac
  P_DONE=$((P_DONE + $2))
  progress "$P_DONE"
done
# --- Docker Desktop's installer (operator 2026-12-18) ------------------------------------------------------------
# Docker's own file, fetched over HTTPS from desktop.docker.com. Docker gives no checksum for it at a fixed address,
# so only its size is checked; the computer that runs it checks Docker's own signature on it (macOS and Windows do).
if [ "$DD_TODO" = yes ]; then
  P_LABEL="Docker Desktop's installer"
  step "Fetching Docker Desktop's installer for $DD_FOR"
  mkdir -p "$TP/docker-desktop"
  GET_RESUME=no  # no checksum, and a "latest" address: never joined from two downloads (Kvalitet N1)
  get "$DD_URL" "$DD_FILE.part" "$((DD_KB * 1024))" || fail_net "$DD_URL"
  GET_RESUME=yes
  if [ "$DD_SIZE" -gt 0 ] && [ "$(fsize "$DD_FILE.part")" != "$DD_SIZE" ]; then
    rm -f "$DD_FILE.part"; fail "Docker Desktop's installer came incomplete." "Run this again."
  fi
  mv "$DD_FILE.part" "$DD_FILE"
  P_DONE=$((P_DONE + DD_KB * 1024))
  progress "$P_DONE"
  {
    echo "Docker Desktop's installer, for $DD_FOR, fetched by printfarm-stick from $DD_URL"
    echo "Fetched: $(date -u '+%Y-%m-%d %H:%M') UTC, $(fsize "$DD_FILE") bytes"
    echo "Docker Desktop is Docker's own program, under Docker's own terms. They say who may use it for free and who"
    echo "needs a paid subscription: https://www.docker.com/legal/docker-subscription-service-agreement/"
    echo "It is Docker's file, fetched by you from its source. printfarm does not distribute it."
  } > "$TP/docker-desktop/SOURCE.txt"
fi
progress "$TOTAL_BYTES" force
progress_end
# The files to double-click on a Mac or a Windows PC, at the top of the stick
if [ "$SYSTEM" = desktop ] || [ "$UNIVERSAL" = yes ]; then
  for F in printfarm-install-mac.command printfarm-install-windows.cmd; do cp "$BUNDLE/$F" "$HERE/$F"; done
  chmod +x "$HERE/printfarm-install-mac.command" 2>/dev/null || true
fi
if [ "$CAMERA" = yes ]; then
  for A in $ARCHS; do
    # shellcheck disable=SC2046
    set -- $(fftxt "$A")
    {
      echo "ffmpeg $FF_VERSION, fetched by printfarm-stick from $FF_RELEASE"
      echo "SHA256: $3  $1"
      echo "Licence: $(fftxt LICENCE). The text is LICENSE.txt, inside the archive and beside this file."
      echo "Source code: $(fftxt SOURCE)"
      echo "How it was built: $(fftxt BUILD_SOURCE)"
      echo "It is their file, fetched by you from its source. printfarm does not distribute it."
    } > "$TP/ffmpeg/$A/SOURCE-CODE.txt"
    # The licence text beside it too, where this computer can read the archive (macOS can; Linux needs xz).
    tar -xOf "$TP/ffmpeg/$A/$1" "${1%.tar.xz}/LICENSE.txt" > "$TP/ffmpeg/$A/LICENSE.txt" 2>/dev/null \
      || { rm -f "$TP/ffmpeg/$A/LICENSE.txt"; sed 's/, inside the archive and beside this file/, inside the archive/' "$TP/ffmpeg/$A/SOURCE-CODE.txt" > "$WORK/src.txt" && cat "$WORK/src.txt" > "$TP/ffmpeg/$A/SOURCE-CODE.txt"; }
  done
fi

# --- read back what was written ---------------------------------------------------------------------------------
# Every file read back from where it was written, against its checksum: a stick that loses data is found here.
step "Checking what was written"
: > "$WORK/check"   # <sha256> <file>
[ ! -f "$HERE/SHA256SUMS" ] || [ -z "$(listed "$INSTALLER")" ] || echo "$(listed "$INSTALLER") $HERE/$INSTALLER" >> "$WORK/check"
while read -r SUM F; do echo "$SUM $BUNDLE/${F#\*}" >> "$WORK/check"; done < "$BUNDLE/SHA256SUMS"
for T in "$SL"/printfarm-slicer-*.tar "$TP"/orcaslicer-*.tar; do
  [ -f "$T" ] || continue
  echo "$(sed -n 's/^SHA256: \([0-9a-f]*\) .*/\1/p' "${T%.tar}.txt") $T" >> "$WORK/check"
done
if [ "$CAMERA" = yes ]; then
  for A in $ARCHS; do
    # shellcheck disable=SC2046
    set -- $(fftxt "$A")
    echo "$3 $TP/ffmpeg/$A/$1" >> "$WORK/check"
  done
fi
CHECK_BYTES=0
while read -r SUM F; do CHECK_BYTES=$((CHECK_BYTES + $(fsize "$F"))); done < "$WORK/check"
progress_start "$CHECK_BYTES" "checking what was written to the stick"
while read -r SUM F; do
  [ -f "$F" ] && [ "$(sha "$F")" = "$SUM" ] || fail "$(basename "$F") does not match its checksum when read back." \
    "The stick may be damaged. Use another USB stick."
  P_DONE=$((P_DONE + $(fsize "$F")))
  progress "$P_DONE"
done < "$WORK/check"
progress "$CHECK_BYTES" force
progress_end
note "Read back and checked."
step "Done"
STICK_KB=$(du -sk "$HERE/$INSTALLER" "$BUNDLE" "$OUT" "$TP" "$SL" 2>/dev/null | awk '{s += $1} END {printf "%d", s}')
note "The USB stick needs $((STICK_KB / 1024 + 1)) MB."
MINUTES=$((($(date +%s) - T_START + 30) / 60))
if [ "$MINUTES" -lt 1 ]; then TOOK="It took less than a minute."
elif [ "$MINUTES" = 1 ]; then TOOK="It took 1 minute."
else TOOK="It took $MINUTES minutes."; fi
say ""
if [ "$INFOLDER" = yes ]; then
  say "Done. The files are ready in a folder: $(gb $((STICK_KB * 1024))), checked. $TOOK"
  say ""
  say "Next"
  if [ "$SUB_KNOWN" = yes ] && [ -n "$STICK_SUB" ]; then
    say "  1. Copy all files and folders into the folder $STICK_SUB on an exFAT or FAT32 USB stick:"
  elif [ "$SUB_KNOWN" = yes ]; then
    say "  1. Copy all files and folders directly onto an exFAT or FAT32 USB stick (at its top):"
  else
    say "  1. Copy all files and folders onto an exFAT or FAT32 USB stick (to its top, or into a folder of their own):"
  fi
  say "       $HERE"
  if [ "$SYSTEM" = desktop ]; then
    say "     READ-ME-FIRST.txt, printfarm-install-mac.command, printfarm-install-windows.cmd, $(basename "$BUNDLE")$([ -d "$SL" ] && printf ', slicer')$([ -d "$TP" ] && printf ', third-party')"
  else
    say "     READ-ME-FIRST.txt, $INSTALLER$([ "$UNIVERSAL" = no ] || printf ', printfarm-install-mac.command, printfarm-install-windows.cmd'), $(basename "$BUNDLE"), docker$([ -d "$SL" ] && printf ', slicer')$([ -d "$TP" ] && printf ', third-party')"
  fi
  NEXT=2
else
  say "Done. The USB stick is ready: $(gb $((STICK_KB * 1024))), checked. $TOOK"
  say ""
  say "Next"
  case "$(uname -s)" in
    Darwin) say "  1. Eject $(basename "$V_ROOT") in Finder before you pull it out." ;;
    *) say "  1. Eject $(basename "$V_ROOT") in the file manager before you pull it out." ;;
  esac
  NEXT=2
fi
# Where the files are on the stick, for the steps below (operator 2026-12-20: printfarm in a subfolder of a course
# folder). linux_line: the line to type; at the top it is the same line as always. A folder name of letters, digits
# and ._/+,:@%- only (any non-ASCII letter too) is written bare; another is put in double quotes, unless it has one of
# " $ ` \ ! or a control character; that one, or a folder not known, gets a line that finds the installer wherever it
# is on the stick, never in a trash folder (Kvalitet 2 L1, L2). So does a name with a space or an invisible
# character that is not ASCII (a no-break space, a zero-width space, a byte order mark): a person types an ordinary
# space there, and quotes do not help (Kvalitet 2 N2). The control characters are looked for in the name itself, with
# a sentinel, since $(...) drops a newline at the end (Kvalitet 2 N1). on_stick <slash>: "on the stick", or "in the folder X
# on the stick".
linux_line() {
  if [ "$SUB_KNOWN" = yes ] && [ -z "$STICK_SUB" ]; then echo "sudo sh /media/*/*/$INSTALLER"; return 0; fi
  if [ "$SUB_KNOWN" = yes ] \
    && [ "$(printf '%s' "$STICK_SUB" | LC_ALL=C tr -d -c '\001-\037\177'; echo x)" = x ] \
    && ! printf '%s\n' "$STICK_SUB" | LC_ALL=C grep -Eq "$(printf '\302\240|\342\200[\200-\217\250\251\257]|\342\201[\237\240]|\343\200\200|\357\273\277')"; then
    LL_REST=$(printf '%s' "$STICK_SUB" | LC_ALL=C tr -d 'A-Za-z0-9._/+,:@%-' | LC_ALL=C tr -d '\200-\377')
    if [ -z "$LL_REST" ]; then echo "sudo sh /media/*/*/$STICK_SUB/$INSTALLER"; return 0; fi
    case "$LL_REST" in
      *[\"\$\`\\!]*) ;;
      *) echo "sudo sh /media/*/*/\"$STICK_SUB\"/$INSTALLER"; return 0 ;;
    esac
  fi
  echo "sudo sh \"\$(find /media /run/media -path '*/.Trash*' -prune -o -name $INSTALLER -print 2>/dev/null | head -n 1)\""
}
on_stick() {
  if [ "$SUB_KNOWN" = yes ] && [ -z "$STICK_SUB" ]; then echo "on the stick"
  elif [ "$SUB_KNOWN" = yes ]; then
    if [ "$1" = win ]; then echo "in the folder $(printf '%s' "$STICK_SUB" | tr / '\\') on the stick"
    else echo "in the folder $STICK_SUB on the stick"; fi
  else echo "on the stick, in the same folder as READ-ME-FIRST.txt"; fi
}
# target_steps <first number>: what to do on the printfarm machine, for the computer chosen. On the screen after the
# first step here, and in READ-ME-FIRST.txt on the stick (operator 2026-12-20: which stick is for which computer).
target_steps() {
  TS=$1
  if [ "$UNIVERSAL" = yes ]; then
    echo "  $TS. Put it in the computer that will run printfarm. Then:"
    echo ""
    echo "     On Linux: open Terminal, and type:"
    echo "       $(linux_line)"
    echo "     It asks before it installs anything. It brings Docker too."
    echo ""
    echo "     On a Mac: Docker Desktop must be installed and running. Double-click printfarm-install-mac.command"
    echo "     $(on_stick /)."
    echo ""
    echo "     On a Windows PC: Docker Desktop must be installed and running. Double-click printfarm-install-windows.cmd"
    echo "     $(on_stick win)."

    echo ""
    echo "     It needs no internet. Docker Desktop is not on the stick: get it from docker.com first."
    return 0
  fi
  case "$SYSTEM $DESKTOP" in
    "desktop mac-"*)
      echo "  $TS. Put it in the Mac. Docker Desktop must be installed and running there."
      [ "$DD" = no ] || echo "     Its installer is on the stick: third-party/docker-desktop/$DD_NAME"
      echo "  $((TS + 1)). Double-click printfarm-install-mac.command $(on_stick /)." ;;
    "desktop windows")
      echo "  $TS. Put it in the Windows PC. Docker Desktop must be installed and running there."
      [ "$DD" = no ] || echo "     Its installer is on the stick: third-party/docker-desktop/$DD_NAME"
      echo "  $((TS + 1)). Double-click printfarm-install-windows.cmd $(on_stick win)." ;;
    desktop*)
      echo "  $TS. Put it in the Mac or the Windows PC. Docker Desktop must be installed and running there."
      [ "$DD" = no ] || echo "     Its installer is on the stick: third-party/docker-desktop/$DD_NAME"
      echo "  $((TS + 1)). Double-click printfarm-install-mac.command $(on_stick /) (on a Mac),"
      echo "     or printfarm-install-windows.cmd (on a Windows PC)." ;;
    *)
      echo "  $TS. Put it in the Linux computer. Open Terminal there, and type:"
      echo ""
      echo "       $(linux_line)"
      echo ""
      echo "     It asks before it installs anything." ;;
  esac
  if [ "$SYSTEM" = desktop ]; then
    echo ""
    echo "     It asks who must log in, then installs printfarm. It needs no internet."
  fi
}
target_steps "$NEXT" | while IFS= read -r TL; do say "$TL"; done
# What the stick is for, on the stick itself: a stick in a drawer, or handed to someone else, says which computer it
# installs on and what to do, and that another computer needs another stick.
{
  echo "printfarm ${RELEASE_TAG:-$(basename "$BUNDLE")}: an installer USB stick"
  echo "Made $(date '+%Y-%m-%d %H:%M') by printfarm-stick."
  echo ""
  echo "This stick installs printfarm on: $FOR_TEXT."
  echo "Add-ons on it: ${ADDONS_TEXT:-none}."
  if [ "$SYSTEM" = desktop ]; then
    echo "It is not for a Linux computer$([ "$DESKTOP" = any ] || printf ', or another kind of Mac or PC'). For one, make another stick with printfarm-stick."
  elif [ "$UNIVERSAL" = no ]; then
    echo "It is not for a Mac or a Windows PC. For one, make another stick with printfarm-stick (choice 1 or 3)."
  fi
  echo ""
  echo "What to do"
  target_steps 1
  echo ""
  echo "The guide, step by step: $GUIDE"
  echo "What was downloaded and checked: printfarm-stick.txt"
} > "$HERE/READ-ME-FIRST.txt" 2>/dev/null || note "could not write READ-ME-FIRST.txt"
say ""
say "The guide, step by step: $GUIDE"
if [ "$LOGHOME" = "$HERE" ]; then
  if [ "$INFOLDER" = yes ]; then say "What was downloaded and checked: printfarm-stick.txt in that folder"
  else say "What was downloaded and checked: printfarm-stick.txt $(on_stick /)"; fi
fi
