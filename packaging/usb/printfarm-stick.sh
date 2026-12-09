#!/bin/sh
# printfarm-stick: makes a USB stick for a printfarm machine that has no network (scenario B in
# docs/design/installer-docker.md, step I3b). Run it on a Mac or a Linux PC that is online, in the folder
# that holds printfarm-installer.sh and the folder printfarm-docker-<version>:
#
#   sh printfarm-stick.sh
#
# It asks what the printfarm machine is, fetches Docker's own packages for it from download.docker.com,
# checks each against the checksum in Docker's package list, and puts them in the folder docker/ next to
# the installer. Copy everything in the folder to the USB stick afterwards. The installer checks Docker's
# signature on the list before it installs anything.
#
# It can also fetch the full OrcaSlicer for the browser (the image lscr.io/linuxserver/orcaslicer) straight
# from its registry, without Docker, into the folder third-party/ (step I3c). And, for automatic slicing with
# no internet, printfarm's slicer image for the farm's processor from ghcr.io into slicer/, and the OrcaSlicer
# AppImage it uses, locked in slicer.txt, into third-party/.
#
# Needs only what macOS and Linux come with: sh, curl, awk, sed, sort, tar, gzip and sha256sum or shasum.
# Without a keyboard: PRINTFARM_STICK_SYSTEM (ubuntu-24.04, ubuntu-26.04, debian-12, debian-13, pios or all),
# PRINTFARM_STICK_ARCH (amd64, arm64 or both), PRINTFARM_STICK_SLICER (yes or no, default yes),
# PRINTFARM_STICK_ORCA (no or yes, default no) and PRINTFARM_STICK_YES=1. "sh printfarm-stick.sh --help" says
# what it does.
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

step() { printf '\n==> %s\n' "$*"; }
note() { printf '    %s\n' "$*"; }
fail() { printf '\n!!  %s\n' "$1" >&2; shift; for l in "$@"; do printf '    %s\n' "$l" >&2; done; exit 1; }

case "${1:-}" in
  --help|-h)
    cat <<'HELP'
printfarm-stick: makes a USB stick for a printfarm machine that has no internet, for printfarm in Docker.

  sh printfarm-stick.sh

Run it on a Mac or a Linux PC that is online, in a folder that holds printfarm-installer.sh and the folder
printfarm-docker-<version> (unpacked from printfarm-docker-<version>.tar.gz). It asks which system and
processor the printfarm machine has, and fetches, checked against their checksums:
  docker/        Docker's own packages for that system (and iptables and nftables for Debian)
  slicer/        printfarm's slicer for automatic slicing, from ghcr.io (asked, default yes)
  third-party/   the OrcaSlicer it uses, from GitHub, and the full OrcaSlicer for the browser (asked, default no)
Making the stick is the only step that uses the internet. It says how large the stick must be; copy
everything in the folder to it. The simple installation needs none of this: printfarm-installer.sh alone.

Without a keyboard: PRINTFARM_STICK_SYSTEM (ubuntu-24.04, ubuntu-26.04, debian-12, debian-13, pios or all),
PRINTFARM_STICK_ARCH (amd64, arm64 or both), PRINTFARM_STICK_SLICER (yes or no), PRINTFARM_STICK_ORCA
(no or yes) and PRINTFARM_STICK_YES=1.
HELP
    exit 0 ;;
esac

TOOLDIR=$(cd "$(dirname "$0")" && pwd)
# The release this copy belongs to, and its key, filled in by packaging/usb/build.py. The tool fetches that
# release's files, never "latest", so the stick holds the version the tool came with.
RELEASE_TAG="@RELEASE_TAG@"
RELEASE_KEY='@RELEASE_KEY@'
# PRINTFARM_STICK_RELEASE, PRINTFARM_STICK_VOLUMES, PRINTFARM_STICK_SLICER_REGISTRY and PRINTFARM_STICK_ORCA_RELEASE
# are for the tests, which read from folders instead.
RELEASE=${PRINTFARM_STICK_RELEASE:-https://github.com/graabror/printfarm/releases/download/$RELEASE_TAG}
SREGISTRY=${PRINTFARM_STICK_SLICER_REGISTRY:-https://ghcr.io}
size() { wc -c < "$1" | tr -d ' '; }
if command -v sha256sum >/dev/null 2>&1; then sha() { sha256sum "$1" | cut -d' ' -f1; }
else sha() { shasum -a 256 "$1" | cut -d' ' -f1; }; fi
command -v curl >/dev/null 2>&1 || fail "This needs the program curl, and it is not on this machine."
TTY=no
if [ -t 0 ]; then TTY=yes; fi
fetch() { curl -fsSL --retry 2 -o "$2" "$1"; }

ask() {  # ask <highest number> <default, or "" for none> [<lowest number, 1 unless given>]
  while :; do
    if [ -n "$2" ]; then printf '    Type the number and press Enter (Enter alone gives %s): ' "$2"
    else printf '    Type the number and press Enter: '; fi
    read -r ANSWER || ANSWER=
    [ -n "$ANSWER" ] || ANSWER=$2
    case "$ANSWER" in ''|*[!0-9]*) ;; *) [ "$ANSWER" -ge "${3:-1}" ] && [ "$ANSWER" -le "$1" ] && return 0 ;; esac
    note "Type a number from the list."
  done
}
free_mb() { df -Pk "$1" | awk 'NR == 2 {printf "%d", $4 / 1024}'; }

step "printfarm-stick: a USB stick for a printfarm machine without a network"
note "This tool fetches from the internet, on this computer and only now: printfarm's files from its release"
note "page on GitHub, and for the Docker way Docker's packages and the slicer. The printfarm machine needs none."
note "This is for a printfarm machine (the computer that will run printfarm) with no internet. If it has internet,"
note "install there with one line instead: see Install in printfarm's README."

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
          M=$(printf '%b' "$M")
          case "$M" in /|/boot|/boot/*) continue ;; esac
          echo "$M"
        done ;;
  esac
}
vol_line() {  # what a person sees for a volume: its name and size
  printf '%s, %s GB' "$(basename "$1")" "$(df -Pk "$1" 2>/dev/null | awk 'NR == 2 {printf "%.1f", $2 / 1048576}')"
}
DEST=${PRINTFARM_STICK_DEST:-}
if [ -z "$DEST" ]; then
  VOLS="${TMPDIR:-/tmp}/printfarm-stick.vols.$$"
  removable > "$VOLS.all" || true
  : > "$VOLS"
  while read -r V; do
    if [ -w "$V" ]; then echo "$V" >> "$VOLS"
    else note "Found $(vol_line "$V") at $V, but it is read-only and cannot be used."; fi  # round 4, N4
  done < "$VOLS.all"
  N=$(wc -l < "$VOLS" | tr -d ' ')
  if [ "$N" = 0 ]; then
    DEST=$TOOLDIR
    note "No USB stick found. The files go to this folder: $DEST"
    note "Copy everything in it to a USB stick afterwards."
  elif [ "$TTY" = yes ]; then
    step "Which USB stick?"
    I=0
    while read -r V; do I=$((I + 1)); note "$I) $(vol_line "$V"), $(free_mb "$V") MB free: $V"; done < "$VOLS"
    note "0) None: write to this folder ($TOOLDIR) and copy it myself"
    if [ "$N" = 1 ]; then ask 1 1 0; else ask "$N" "" 0; fi  # no default when there is more than one
    if [ "$ANSWER" = 0 ]; then DEST=$TOOLDIR; else DEST=$(sed -n "${ANSWER}p" "$VOLS"); fi
  elif [ "$N" = 1 ]; then
    DEST=$(cat "$VOLS")
  else
    rm -f "$VOLS" "$VOLS.all"
    fail "More than one USB stick is in, and nobody is at the keyboard. Set PRINTFARM_STICK_DEST to the one to use."
  fi
  rm -f "$VOLS" "$VOLS.all"
fi
[ -d "$DEST" ] && [ -w "$DEST" ] || fail "Cannot write to $DEST."
HERE=$(cd "$DEST" && pwd)
# The stick's file system (1.0.14): a Mac writes happily to a volume formatted for Macs only, which a Linux printfarm
# machine cannot read. The volume holding the destination is checked (a folder on a stick too), only one under
# /Volumes, and nothing is ever formatted here.
if [ "$(uname -s)" = Darwin ]; then
  VOL=$(df -P "$HERE" 2>/dev/null | sed -n '2s/^.*%[[:space:]]*//p')
  case "$VOL" in
    "${VOLROOT:-/Volumes}"/*)
      FS=$(diskutil info "$VOL" 2>/dev/null | sed -n 's/^ *File System Personality: *//p' | head -n 1)
      case "$FS" in
        *APFS*|*HFS*) fail "$(basename "$VOL") is formatted for Macs only ($FS), and the printfarm machine (Linux) cannot read it." \
          "To use this stick: open Disk Utility, choose the stick in the list, press Erase, and choose the format ExFAT." \
          "Erasing deletes everything on the stick. This tool never formats a stick itself. Then run it again." ;;
      esac ;;
  esac
fi
OUT=$HERE/docker
TP=$HERE/third-party
SL=$HERE/slicer
note "Writing to: $HERE ($(free_mb "$HERE") MB free). Nothing there is deleted, and nothing is formatted."

# --- the way: one file, or Docker with automatic slicing -------------------------------------------------------
WAY=${PRINTFARM_STICK_WAY:-}
if [ -z "$WAY" ] && ls -d "$HERE"/printfarm-docker-*/ >/dev/null 2>&1; then WAY=docker; fi
if [ -z "$WAY" ]; then
  [ "$TTY" = yes ] || fail "Nobody is at the keyboard, and PRINTFARM_STICK_WAY (simple or docker) is not set."
  step "Simple, or with automatic slicing?"
  note "Automatic slicing: printfarm makes the print file itself from a 3D model (STL, or 3MF without print settings)."
  note "Without it you send files you sliced yourself in OrcaSlicer, Bambu Studio or PrusaSlicer."
  note "1) Simple: printfarm itself, one file of about 50 MB. No automatic slicing."
  note "2) With automatic slicing: printfarm in Docker, Docker itself and the slicer for the printfarm machine."
  note "   Automatic slicing needs Docker, also without a network. Plan on 1.5 to 3 GB; the size is shown before"
  note "   anything big is fetched."
  note "Unsure? Choose 1. Automatic slicing can be added later with a new stick made with it."
  ask 2 1
  case "$ANSWER" in 1) WAY=simple ;; 2) WAY=docker ;; *) WAY=simple ;; esac
fi
case "$WAY" in simple|docker) ;; *) fail "PRINTFARM_STICK_WAY must be simple or docker (got: $WAY)." ;; esac
# The simple way needs about 50 MB; the Docker way's need is counted and checked before anything big is fetched.
[ "$WAY" = docker ] || [ "$(free_mb "$HERE")" -ge 60 ] || fail "There is too little free space on $HERE (the simple way needs about 60 MB)."

# --- printfarm's own files, from the release of this tool's version --------------------------------------------
RELEASED=yes
case "$RELEASE_TAG" in ''|*@*) RELEASED=no ;; esac  # a development build, or a copy from the repository
WORK0=$(mktemp -d "${TMPDIR:-/tmp}/printfarm-stick0.XXXXXX")
trap 'rm -rf "$WORK0"' EXIT
listed() { awk -v f="$1" '$2 == f || $2 == "*" f {print $1; exit}' "$HERE/SHA256SUMS"; }
release_file() {  # release_file <name>: fetch it unless it is here and matches SHA256SUMS
  # A name from SHA256SUMS is only ever a plain file name here (round 4, L4).
  case "$1" in ''|*/*|*\\*|.*|*..*) fail "The release's SHA256SUMS names a file oddly: $1" ;; esac
  WANT=$(listed "$1")
  [ -n "$WANT" ] || fail "The release's SHA256SUMS does not list $1."
  if [ -f "$HERE/$1" ] && [ "$(sha "$HERE/$1")" = "$WANT" ]; then note "already here and checked: $1"; return 0; fi
  note "fetching $1"
  fetch "$RELEASE/$1" "$HERE/$1.part" || fail "Could not fetch $1 from $RELEASE." "Is this computer online? Run this again: what is fetched is kept."
  [ "$(sha "$HERE/$1.part")" = "$WANT" ] || { rm -f "$HERE/$1.part"; fail "$1 does not match the release's SHA256SUMS. Run this again."; }
  mv "$HERE/$1.part" "$HERE/$1"
}
if [ "$RELEASED" = yes ]; then
  step "Fetching printfarm $RELEASE_TAG from its release page"
  fetch "$RELEASE/SHA256SUMS" "$WORK0/SHA256SUMS" || fail "Could not fetch SHA256SUMS from $RELEASE." "Is this computer online?"
  # A release without a signature answers 404; any other failure is said as such, not as "no signature" (N1).
  SIGCODE=$(curl -sSL --retry 2 -o "$WORK0/SHA256SUMS.sig" -w '%{http_code}' "$RELEASE/SHA256SUMS.sig" 2>/dev/null) && RC=0 || RC=$?
  case "$RELEASE" in file://*) if [ "$RC" = 0 ]; then SIGCODE=200; else SIGCODE=404; fi ;; esac  # a folder (the tests)
  case "$SIGCODE" in
    200) ;;
    404) : > "$WORK0/SHA256SUMS.sig" ;;
    *) fail "Could not fetch SHA256SUMS.sig from $RELEASE (${SIGCODE:-no answer})." "Is this computer online? Run this again." ;;
  esac
  # The release key's signature over the list, where this computer can check it (OpenSSL 3).
  MAJOR=$(openssl version 2>/dev/null | sed -n 's/^OpenSSL \([0-9][0-9]*\)\..*/\1/p')
  if [ ! -s "$WORK0/SHA256SUMS.sig" ]; then
    note "The release has no SHA256SUMS.sig: the files are checked against SHA256SUMS only."
  elif [ -n "$MAJOR" ] && [ "$MAJOR" -ge 3 ]; then
    printf '%s\n' "$RELEASE_KEY" > "$WORK0/key.pem"
    openssl pkeyutl -verify -pubin -inkey "$WORK0/key.pem" -rawin -in "$WORK0/SHA256SUMS" -sigfile "$WORK0/SHA256SUMS.sig" >/dev/null 2>&1 \
      || fail "The signature on the release's SHA256SUMS does not match printfarm's release key. Nothing was written."
    note "SHA256SUMS: the release key's signature matches."
  else
    note "This computer has no OpenSSL 3, so the signature on SHA256SUMS is not checked here. Every file is still"
    note "checked against SHA256SUMS (from GitHub over HTTPS), and the installer checks it again on the printfarm machine."
  fi
  cp "$WORK0/SHA256SUMS" "$HERE/SHA256SUMS"
  # A signature from an earlier release must not stay beside the new list: the installer would stop on it (L6).
  if [ -s "$WORK0/SHA256SUMS.sig" ]; then cp "$WORK0/SHA256SUMS.sig" "$HERE/SHA256SUMS.sig"
  elif [ -f "$HERE/SHA256SUMS.sig" ]; then
    rm -f "$HERE/SHA256SUMS.sig"
    note "Removed SHA256SUMS.sig from an earlier release: it does not belong to the new SHA256SUMS."
  fi
  release_file printfarm-installer.sh
  if [ "$WAY" = docker ]; then
    TGZ=$(awk '$2 ~ /^\*?printfarm-docker-[A-Za-z0-9.+_-]*\.tar\.gz$/ {sub(/^\*/, "", $2); print $2; exit}' "$HERE/SHA256SUMS")
    [ -n "$TGZ" ] || fail "The release's SHA256SUMS lists no printfarm-docker-<version>.tar.gz."
    THIS=$HERE/${TGZ%.tar.gz}
    # Unpacked and complete already (checked against the folder's own SHA256SUMS): the archive is not needed.
    if [ -d "$THIS" ] && (cd "$THIS" && while read -r SUM F; do F=${F#\*}; [ -f "$F" ] && [ "$(sha "$F")" = "$SUM" ] || exit 1; done < SHA256SUMS) 2>/dev/null; then
      note "already here and checked: ${TGZ%.tar.gz}"
    else
      release_file "$TGZ"
      note "unpacking $TGZ"
      tar -xzf "$HERE/$TGZ" -C "$HERE" || fail "Could not unpack $TGZ."
    fi
    # The archive is not used on the machine: it goes once the folder is unpacked (round 4, N2).
    rm -f "$HERE/$TGZ"
    THIS_BUNDLE=$THIS
  fi
else
  note "This copy of printfarm-stick is not from a release, so it fetches no printfarm files: it uses the ones here."
  [ -f "$HERE/printfarm-installer.sh" ] || fail "printfarm-installer.sh is not in $HERE." \
    "Use printfarm-stick from a release, or put the file there yourself, and run it again."
fi

if [ "$WAY" = simple ]; then
  step "Checking what was written"
  if [ -f "$HERE/SHA256SUMS" ] && [ -n "$(listed printfarm-installer.sh)" ]; then
    [ "$(sha "$HERE/printfarm-installer.sh")" = "$(listed printfarm-installer.sh)" ] \
      || fail "printfarm-installer.sh on $HERE does not match SHA256SUMS when read back. Use another USB stick."
    note "printfarm-installer.sh: read back and checked."
  fi
  step "Done"
  note "$HERE has printfarm-installer.sh$([ -f "$HERE/SHA256SUMS" ] && printf ', SHA256SUMS')$([ -f "$HERE/SHA256SUMS.sig" ] && printf ' and SHA256SUMS.sig')."
  [ "$HERE" = "$TOOLDIR" ] && note "Copy them to the top of a USB stick, not inside a folder."
  note "Eject the USB stick before you remove it. On the printfarm machine, open Terminal and paste:"
  note "    sudo sh /media/*/*/printfarm-installer.sh"
  exit 0
fi

[ -f "$HERE/printfarm-installer.sh" ] || fail "printfarm-installer.sh is not in $HERE."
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
[ -n "$BUNDLE" ] || fail "The folder printfarm-docker-<version> is not in $HERE." \
  "Use printfarm-stick from a release, which fetches it, or unpack printfarm-docker-<version>.tar.gz there."
note "Found printfarm-installer.sh and $(basename "$BUNDLE")."

# --- what the printfarm machine is ------------------------------------------------------------------------
SYSTEM=${PRINTFARM_STICK_SYSTEM:-}
if [ -z "$SYSTEM" ]; then
  [ "$TTY" = yes ] || fail "Nobody is at the keyboard, and PRINTFARM_STICK_SYSTEM is not set."
  step "Which system does the printfarm machine have?"
  note "1) Ubuntu 24.04"
  note "2) Ubuntu 26.04"
  note "3) Debian 12"
  note "4) Debian 13"
  note "5) Raspberry Pi OS (64-bit)"
  note "6) I do not know: take everything"
  ask 6 6
  case "$ANSWER" in 1) SYSTEM=ubuntu-24.04 ;; 2) SYSTEM=ubuntu-26.04 ;; 3) SYSTEM=debian-12 ;;
                    4) SYSTEM=debian-13 ;; 5) SYSTEM=pios ;; 6) SYSTEM=all ;; esac
fi
# Raspberry Pi OS uses Docker's packages for Debian, and can be built on Debian 12 or 13.
case "$SYSTEM" in
  ubuntu-24.04) SETS="ubuntu-noble" ;;
  ubuntu-26.04) SETS="ubuntu-resolute" ;;
  debian-12) SETS="debian-bookworm" ;;
  debian-13) SETS="debian-trixie" ;;
  pios) SETS="debian-bookworm debian-trixie" ;;
  all) SETS="ubuntu-noble ubuntu-resolute debian-bookworm debian-trixie" ;;
  *) fail "PRINTFARM_STICK_SYSTEM must be ubuntu-24.04, ubuntu-26.04, debian-12, debian-13, pios or all (got: $SYSTEM)." ;;
esac

ARCHS=${PRINTFARM_STICK_ARCH:-}
[ "$SYSTEM" = pios ] && ARCHS=arm64
if [ -z "$ARCHS" ]; then
  [ "$TTY" = yes ] || fail "Nobody is at the keyboard, and PRINTFARM_STICK_ARCH is not set."
  step "Which processor does the printfarm machine have?"
  note "1) An ordinary PC (Intel or AMD)"
  note "2) A Raspberry Pi or another ARM machine"
  note "3) I do not know: take both"
  ask 3 3
  case "$ANSWER" in 1) ARCHS=amd64 ;; 2) ARCHS=arm64 ;; 3) ARCHS=both ;; esac
fi
case "$ARCHS" in
  amd64|arm64) ;;
  both) ARCHS="amd64 arm64" ;;
  *) fail "PRINTFARM_STICK_ARCH must be amd64, arm64 or both (got: $ARCHS)." ;;
esac
for A in $ARCHS; do
  ls "$BUNDLE"/printfarm-*-"$A".tar >/dev/null 2>&1 || {
    note "Note: $(basename "$BUNDLE") has no printfarm image for $A, so the stick will not work with Docker"
    note "on such a machine. Download the folder with the image for $A to fix that."
  }
done

ORCA=${PRINTFARM_STICK_ORCA:-}
if [ -z "$ORCA" ] && [ "$TTY" = yes ]; then
  step "Bring the full OrcaSlicer for the browser?"
  note "It is a separate program from LinuxServer.io, about 1.3 GB for each processor, fetched from lscr.io."
  note "The installer asks about it in the Docker way, and runs it behind printfarm's login."
  note "1) No"
  note "2) Yes"
  ask 2 1
  case "$ANSWER" in 1) ORCA=no ;; 2) ORCA=yes ;; esac
fi
[ -n "$ORCA" ] || ORCA=no
case "$ORCA" in no|yes) ;; *) fail "PRINTFARM_STICK_ORCA must be no or yes (got: $ORCA)." ;; esac

# Automatic slicing: printfarm's slicer and the OrcaSlicer it runs, so that the installer can add it with no
# internet on the printfarm machine (operator 2026-12-09).
SLICER=${PRINTFARM_STICK_SLICER:-}
if [ -f "$BUNDLE/slicer.txt" ]; then
  # slicer.txt says which slicer to fetch: it must be the one the folder's SHA256SUMS lists (Kvalitet round 3).
  WANT=$(awk '$2 == "slicer.txt" || $2 == "*slicer.txt" {print $1; exit}' "$BUNDLE/SHA256SUMS")
  [ -z "$WANT" ] || [ "$(sha "$BUNDLE/slicer.txt")" = "$WANT" ] \
    || fail "slicer.txt in $(basename "$BUNDLE") does not match the folder's SHA256SUMS. Unpack the Docker folder again."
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
if [ -z "$SLICER" ] && [ "$TTY" = yes ]; then
  step "Bring automatic slicing?"
  note "printfarm's slicer ($SLICER_IMAGE, from ghcr.io) and OrcaSlicer $ORCA_VERSION (from GitHub), about"
  note "400 MB for each processor. With them the installer can add automatic slicing with no internet."
  note "1) Yes"
  note "2) No"
  ask 2 1
  case "$ANSWER" in 1) SLICER=yes ;; 2) SLICER=no ;; esac
fi
[ -n "$SLICER" ] || SLICER=yes
case "$SLICER" in no|yes) ;; *) fail "PRINTFARM_STICK_SLICER must be no or yes (got: $SLICER)." ;; esac

# --- Docker's package lists, and what to fetch ------------------------------------------------------------
WORK=$(mktemp -d "${TMPDIR:-/tmp}/printfarm-stick.XXXXXX")
trap 'rm -rf "$WORK" "$WORK0"' EXIT

step "Reading Docker's package lists from download.docker.com"
: > "$WORK/plan"   # one line per file: <set> <arch> <size> <sha256> <path in the source> <docker|system>
for S in $SETS; do
  DIST=${S%%-*}; CODE=${S#*-}
  fetch "$SOURCE/$DIST/dists/$CODE/InRelease" "$WORK/$S.InRelease" \
    || fail "Could not reach download.docker.com. Is this machine connected to the internet?"
  for A in $ARCHS; do
    fetch "$SOURCE/$DIST/dists/$CODE/stable/binary-$A/Packages" "$WORK/$S.$A.Packages" \
      || fail "Could not fetch Docker's package list for $DIST $CODE ($A)."
    WANT=$(awk -v f="stable/binary-$A/Packages" '
      /^-----BEGIN PGP SIGNATURE-----/ {exit}
      /^SHA256:/ {s = 1; next}
      /^[^ ]/ {s = 0}
      s && $3 == f {print $1; exit}' "$WORK/$S.InRelease")
    [ -n "$WANT" ] && [ "$(sha "$WORK/$S.$A.Packages")" = "$WANT" ] \
      || fail "Docker's package list for $DIST $CODE ($A) does not match its checksum. Try again."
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
    || fail "Could not reach $SYSSOURCE for Debian's package list."
  for A in $ARCHS; do
    fetch "$SYSSOURCE/dists/$CODE/main/binary-$A/Packages.gz" "$WORK/sys.$S.$A.Packages.gz" \
      || fail "Could not fetch Debian's package list for $CODE ($A)."
    WANT=$(awk -v f="main/binary-$A/Packages.gz" '
      /^-----BEGIN PGP SIGNATURE-----/ {exit}
      /^SHA256:/ {s = 1; next}
      /^[^ ]/ {s = 0}
      s && $3 == f {print $1; exit}' "$WORK/sys.$CODE.InRelease")
    [ -n "$WANT" ] && [ "$(sha "$WORK/sys.$S.$A.Packages.gz")" = "$WANT" ] \
      || fail "Debian's package list for $CODE ($A) does not match its checksum. Try again."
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
rget() { if [ -n "$AUTH" ]; then curl -fsSL --retry 2 -H "$AUTH" "$@"; else curl -fsSL --retry 2 "$@"; fi; }

# img_plan <key> <registry> <repo> <tag> <image name> <file base>: read from the registry what the image for each
# processor is made of, without Docker (I3a). Writes $WORK/<key>.todo (the processors still to fetch) and
# $WORK/<key>.kb. An image already fetched, with the same manifest, is kept: <file base>-<arch>.tar and .txt.
img_plan() {
  K=$1; RBASE=$2/v2/$3; T=$4; NAME=$5; BASE=$6
  AUTH=
  # The registry says where to ask for a token in the WWW-Authenticate header of a 401. No account is needed.
  : > "$WORK/h"
  curl -sS -o /dev/null -D "$WORK/h" -H "$ACCEPT" "$RBASE/manifests/$T" || fail "Could not reach ${2#https://}."
  if grep -qi '^HTTP/[0-9.]* 401' "$WORK/h"; then
    CH=$(grep -i '^www-authenticate:' "$WORK/h" | tr -d '\r')
    REALM=$(echo "$CH" | sed -n 's/.*realm="\([^"]*\)".*/\1/p')
    SERVICE=$(echo "$CH" | sed -n 's/.*service="\([^"]*\)".*/\1/p')
    [ -n "$REALM" ] || fail "The registry asked for a login this tool does not know."
    curl -fsS -o "$WORK/token" "$REALM?service=$SERVICE&scope=repository:$3:pull" || fail "Could not get a token from $REALM."
    TOKEN=$(tr -d ' \n\r\t' < "$WORK/token" | field token)
    [ -n "$TOKEN" ] || fail "The answer from $REALM had no token."
    AUTH="Authorization: Bearer $TOKEN"
  fi
  printf '%s\n%s\n' "$RBASE" "$AUTH" > "$WORK/$K.reg"
  rget -H "$ACCEPT" -o "$WORK/$K.top" "$RBASE/manifests/$T" || fail "Could not read $NAME."
  KB_ALL=0; TODO=
  for A in $ARCHS; do
    MDIGEST=$(flat "$WORK/$K.top" | tr '}' '\n' | grep '"os":"linux"' | grep "\"architecture\":\"$A\"" | head -n 1 | field digest)
    [ -n "$MDIGEST" ] || fail "$NAME has no image for $A."
    rget -H "$ACCEPT" -o "$WORK/$K.$A.manifest" "$RBASE/manifests/$MDIGEST" || fail "Could not read the image for $A."
    [ "sha256:$(sha "$WORK/$K.$A.manifest")" = "$MDIGEST" ] || fail "The description of the image for $A does not match its checksum."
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
    [ "$(wc -l < "$WORK/$K.$A.blobs" | tr -d ' ')" -ge 2 ] || fail "Could not read the parts of the image for $A."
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
  SLICER_TODO=$(cat "$WORK/slicer.todo"); SLICER_KB=$(cat "$WORK/slicer.kb")
  for A in $ARCHS; do
    # Only the image this version of printfarm names by its ID (slicer.txt, in the folder's SHA256SUMS): a tag on
    # ghcr.io that now points elsewhere is refused before anything big is fetched.
    PIN=$(sed -n "s/^SLICER_IMAGE_ID_$A=//p" "$BUNDLE/slicer.txt")
    GOT=$(head -n 1 "$WORK/slicer.$A.blobs" | cut -d' ' -f1)
    if [ -n "$PIN" ]; then
      [ "$GOT" = "$PIN" ] || fail "The slicer image for $A on ghcr.io is not the one this printfarm names." \
        "Expected the image $PIN, found $GOT. Nothing was fetched."
    else
      note "slicer.txt locks no image for $A (a development build): the image is taken as ghcr.io gives it."
    fi
    set -- $(sed -n "s/^APPIMAGE_$A=//p" "$BUNDLE/slicer.txt")
    [ $# -eq 3 ] || fail "slicer.txt in $(basename "$BUNDLE") has no OrcaSlicer for $A."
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

TOTAL_KB=$(awk '{s += $3} END {printf "%d", s / 1024}' "$WORK/plan")
FREE_KB=$(df -Pk "$HERE" | awk 'NR == 2 {print $4}')
COUNT=$(wc -l < "$WORK/plan" | tr -d ' ')
step "What will be fetched"
note "$COUNT files, $((TOTAL_KB / 1024)) MB in all, to the folder docker in $HERE."
[ -z "$ORCA_TODO" ] || note "The full OrcaSlicer, $((ORCA_KB / 1024)) MB, to the folder third-party. It needs twice that while it is put together."
[ "$SLICER_KB" = 0 ] || note "Automatic slicing, $((SLICER_KB / 1024)) MB, to the folders slicer and third-party."
note "Free space there: $((FREE_KB / 1024)) MB."
[ "$FREE_KB" -gt $((TOTAL_KB + ORCA_KB * 2 + SLICER_KB * 2 + 10240)) ] || fail "There is too little free space in this folder."
note "This is the only step that uses the internet. The printfarm machine needs none."
if [ -z "${PRINTFARM_STICK_YES:-}" ]; then
  [ "$TTY" = yes ] || fail "Nobody is at the keyboard, and PRINTFARM_STICK_YES is not set."
  printf '    Press Enter to fetch, or Ctrl+C to stop: '
  read -r ANSWER || true
fi

# --- fetch and check ---------------------------------------------------------------------------------------
step "Fetching Docker's packages"
mkdir -p "$OUT"
# Docker's key is the same file for Ubuntu and Debian. It is taken from the first system chosen.
FIRST=${SETS%% *}
fetch "$SOURCE/${FIRST%%-*}/gpg" "$OUT/docker.asc" || fail "Could not fetch Docker's key."
I=0
while read -r S A SIZE SUM PATHNAME KIND; do
  I=$((I + 1))
  DIR=$OUT/$S/$A
  FROM=$SOURCE/${S%%-*}
  if [ "$KIND" = system ]; then DIR=$DIR/system; FROM=$SYSSOURCE; fi
  FILE=$DIR/$(basename "$PATHNAME")
  mkdir -p "$DIR"
  if [ -f "$FILE" ] && [ "$(sha "$FILE")" = "$SUM" ]; then
    note "$I/$COUNT  already here: $(basename "$FILE")"
    continue
  fi
  if [ "$SIZE" -ge 1048576 ]; then note "$I/$COUNT  $(basename "$FILE") ($((SIZE / 1048576)) MB)"
  else note "$I/$COUNT  $(basename "$FILE") ($((SIZE / 1024)) KB)"; fi
  fetch "$FROM/$PATHNAME" "$FILE.part" || fail "Could not fetch $(basename "$FILE"). Run this again: what is fetched is kept."
  [ "$(sha "$FILE.part")" = "$SUM" ] || fail "$(basename "$FILE") does not match its checksum. Run this again."
  mv "$FILE.part" "$FILE"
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

# --- the full OrcaSlicer -------------------------------------------------------------------------------------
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
    if [ -f "$F" ] && [ "sha256:$(sha "$F")" = "$D" ]; then
      note "$I/$N  already here"
    else
      note "$I/$N  $((Z / 1048576)) MB"
      rget -o "$F.part" "$RBASE/blobs/$D" || fail "Could not fetch a part of $NAME. Run this again: what is fetched is kept."
      [ "sha256:$(sha "$F.part")" = "$D" ] || fail "A part of $NAME does not match its checksum. Run this again."
      mv "$F.part" "$F"
    fi
    I=$((I + 1))
  done < "$WORK/$K.$A.blobs"
  CONFIG=$(head -n 1 "$WORK/$K.$A.blobs" | cut -d' ' -f1)
  grep -q "\"architecture\": *\"$A\"" "$PARTS/blobs/sha256/${CONFIG#sha256:}" || fail "The image is not built for $A."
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
    || fail "Could not write the file for $NAME."
  mv "$BASE-$A.tar.part" "$BASE-$A.tar"
  rm -rf "${PARTS:?}"
}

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
  fetch "$ORCA_RELEASE$1" "$TP/$1.part" || fail "Could not fetch $1. Run this again."
  [ "$(size "$TP/$1.part")" = "$2" ] && [ "$(sha "$TP/$1.part")" = "$3" ] \
    || fail "$1 does not match the checksum in slicer.txt. Run this again."
  mv "$TP/$1.part" "$TP/$1"
  {
    echo "OrcaSlicer $ORCA_VERSION, the official AppImage, fetched by printfarm-stick from $ORCA_RELEASE"
    echo "SHA256: $3  $1"
    echo "OrcaSlicer is AGPL-3.0. The installer puts it in the slicer's data folder, which unpacks it unchanged."
    echo "It is OrcaSlicer's own file, fetched by you from its source. printfarm does not distribute it."
  } > "$TP/OrcaSlicer-$A.txt"
done

step "Checking what was written"
# Every file read back from where it was written, against its checksum: a stick that loses data is found here.
[ ! -f "$HERE/SHA256SUMS" ] || [ -z "$(listed printfarm-installer.sh)" ] || [ "$(sha "$HERE/printfarm-installer.sh")" = "$(listed printfarm-installer.sh)" ] \
  || fail "printfarm-installer.sh does not match SHA256SUMS when read back. Use another USB stick."
(cd "$BUNDLE" && while read -r SUM F; do F=${F#\*}; [ "$(sha "$F")" = "$SUM" ] || exit 1; done < SHA256SUMS) \
  || fail "$(basename "$BUNDLE") does not match its SHA256SUMS when read back. Use another USB stick."
for T in "$SL"/printfarm-slicer-*.tar "$TP"/orcaslicer-*.tar; do
  [ -f "$T" ] || continue
  [ "$(sha "$T")" = "$(sed -n 's/^SHA256: \([0-9a-f]*\) .*/\1/p' "${T%.tar}.txt")" ] || fail "$(basename "$T") does not match its checksum when read back."
done
note "Read back and checked."
step "Done"
STICK_KB=$(du -sk "$HERE/printfarm-installer.sh" "$BUNDLE" "$OUT" "$TP" "$SL" 2>/dev/null | awk '{s += $1} END {printf "%d", s}')
note "The USB stick needs $((STICK_KB / 1024 + 1)) MB."
if [ "$HERE" = "$TOOLDIR" ]; then
  note "Copy everything in this folder to the top of a USB stick:"
  note "    printfarm-installer.sh, $(basename "$BUNDLE"), docker$([ -d "$SL" ] && printf ', slicer')$([ -d "$TP" ] && printf ', third-party')"
else
  note "Everything is on $HERE. Eject the USB stick before you remove it."
fi
note "On the printfarm machine, run printfarm-installer.sh as the guide says and choose \"With Docker\"."
note "The installer checks Docker's signature, and that the machine has what Docker needs, before it installs."
