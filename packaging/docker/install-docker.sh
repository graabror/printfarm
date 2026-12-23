#!/bin/sh
# Installs printfarm with Docker Compose on Linux or a Mac, from the images on ghcr.io
# (docs/operations/install-docker.md). One line in Terminal:
#
#   curl -fsSL https://raw.githubusercontent.com/graabror/printfarm/main/packaging/docker/install-docker.sh | sh
#
# It needs Docker with Docker Compose 2.24 or newer. It makes the folder ~/printfarm, puts compose.yaml and
# printfarm.env there, fetches the image and starts printfarm on port 8000. On a new install it asks who must log
# in, with the same choices and default as the Linux installer (only from outside the local network), and makes
# the first administrator. Without a keyboard (piped with no terminal) it takes that default and says so. Run
# again, it fetches the newest image and starts it; compose.yaml, printfarm.env and the data are left as they are.
#
# Other choices, set in front of "sh": PRINTFARM_DIR (the folder), PRINTFARM_HOST_PORT (the port on this
# machine), PRINTFARM_TAG (a version instead of the newest), and for a new install without a keyboard
# PRINTFARM_INSTALL_LOGIN (off, remote or all), PRINTFARM_INSTALL_ADMIN and PRINTFARM_ADMIN_PASSWORD.
#
# Added later: automatic slicing, with "| sh -s -- --add slicing" after the same line (docs/operations/docker.md); the
# camera add-on (ffmpeg) with "--add camera", and the full OrcaSlicer in the browser with "--add orca". Those two go
# in compose.override.yaml (compose.addons.yaml), so compose.yaml stays as the line gives it; on Docker Desktop too.
#
# Without internet, from a USB stick made by printfarm-stick for a Mac or a Windows PC: --from <the stick's folder>
# (printfarm-install-mac.command on the stick runs that). The image is loaded from the stick (docker load) instead of
# fetched, and automatic slicing, the camera add-on and the full OrcaSlicer are added from the stick when they are there. It installs the same way as the line, so
# a later run of the line updates it.
#
# Under Docker Desktop (a Mac here; Windows in install-docker.ps1) every device may look like part of the local
# network to printfarm, so the default there is Login required (operator 2026-12-18). The first administrator is made
# as on every new farm: by whoever opens printfarm first, in the setup.
# Keep it in step with install-docker.ps1.
set -eu

ADD=
FROM=${PRINTFARM_INSTALL_FROM:-}
while [ $# -gt 0 ]; do
  case "$1" in
    --add) ADD=${2:-}; shift ;;
    --add=*) ADD=${1#--add=} ;;
    --from) FROM=${2:-}; shift ;;
    --from=*) FROM=${1#--from=} ;;
    *) printf 'Unknown option: %s\n' "$1" >&2; exit 1 ;;
  esac
  shift
done
case "$ADD" in ''|slicing|camera|orca) ;; *) printf '%s\n' "--add knows these add-ons: slicing, camera, orca (got: $ADD)." >&2; exit 1 ;; esac

# PRINTFARM_INSTALL_SOURCE is for the tests, which read from a folder instead.
SOURCE=${PRINTFARM_INSTALL_SOURCE:-https://raw.githubusercontent.com/graabror/printfarm/main/packaging/docker}
DIR=${PRINTFARM_DIR:-$HOME/printfarm}
PORT=${PRINTFARM_HOST_PORT:-8000}
UID_IN_IMAGE=10001
# Docker Desktop: a Mac (this script never runs on Windows; install-docker.ps1 does), or Docker Desktop for Linux,
# which main finds from docker info once Docker answers (Kvalitet N2)
DESKTOP=no
[ "$(uname -s)" = Linux ] || DESKTOP=yes
WANT_SLICING=no WANT_CAM=no WANT_ORCA=no

step() { printf '\n==> %s\n' "$*"; }
note() { printf '    %s\n' "$*"; }
# .env as it was before this run, until the new image is in place (Kvalitet 2 L1, 2026-12-22): on a stop and on
# Ctrl-C (the trap set where the copy is made)
restore_env() {
  if [ -n "${ENV_KEEP:-}" ] && [ -f "$ENV_KEEP" ]; then mv -f "$ENV_KEEP" "${ENV_KEEP%.before-install}"; fi
  ENV_KEEP=
}
fail() {
  restore_env
  printf '\n!!  %s\n' "$1" >&2; shift; for l in "$@"; do printf '    %s\n' "$l" >&2; done; exit 1
}
# The new image is in place: .env stays as this run made it, and a hold it took out is named.
env_done() {
  trap - INT TERM HUP
  [ -z "${ENV_KEEP:-}" ] || rm -f "$ENV_KEEP"
  ENV_KEEP=
  [ -z "${OLD_TAG_GONE:-}" ] || note "Removed PRINTFARM_TAG=$OLD_TAG_GONE from .env: printfarm is no longer held at version $OLD_TAG_GONE."
}

LOGIN= ADMIN= ADMIN_OK=no HAVE_TTY=no
ENV_KEEP= OLD_TAG_GONE=  # never from the caller's environment (Kvalitet 2 N1)
# "curl ... | sh" reads the script from the pipe: the questions are read from the terminal when there is one.
( : < /dev/tty ) 2>/dev/null && HAVE_TTY=yes

ask_admin_name() {
  # Enter alone skips it: the end says how to make one later (Kvalitet round 3).
  ADMIN=${PRINTFARM_INSTALL_ADMIN:-}
  [ -z "$ADMIN" ] && [ "$HAVE_TTY" = yes ] || return 0
  while :; do
    printf '    First administrator'\''s username (press Enter to create the account later): '
    read -r ADMIN < /dev/tty || ADMIN=
    case "$ADMIN" in
      '') return 0 ;;
      ?|*[!A-Za-z0-9._@-]*) note "Use 2 to 64 letters, digits, dot, dash, underscore or @, without spaces." ;;
      *) return 0 ;;
    esac
  done
}

# keep_admin: the administrator's name, for install-log.txt to leave out (the log is written outside main's subshell)
keep_admin() { [ -z "${LOGDIR:-}" ] || [ -z "$ADMIN" ] || printf '%s\n' "$ADMIN" > "$LOGDIR/admin"; }

# Who must log in, new install only: the same choices and default as the Linux installer
# (packaging/usb/installer.sh, ask_login). The administrator is made at the end by "printfarm create-admin" in the
# container, which asks for the password itself, without echo.
ask_login() {
  step "Who must log in to printfarm?"
  LOGIN=${PRINTFARM_INSTALL_LOGIN:-}
  case "$LOGIN" in
    ''|off|remote|all) ;;
    *) fail "PRINTFARM_INSTALL_LOGIN must be off, remote or all (got: $LOGIN)." ;;
  esac
  # Two questions, as under Settings › Remote access: from outside (Off here, always), and on the local network.
  # Docker Desktop: Login required by default, since every device may look local there (operator 2026-12-18).
  DEF=1 DEFLOGIN=off
  [ "$DESKTOP" = no ] || DEF=2 DEFLOGIN=all
  if [ -z "$LOGIN" ] && [ "$HAVE_TTY" = yes ]; then
    note "Access from outside the local network: Off. Only devices on the local network can connect."
    note "To allow access from outside, open Settings › Remote access. Each remote user must log in."
    note "On the local network:"
    if [ "$DESKTOP" = yes ]; then
      note "1) No login. Every device treated as local has full administrator access."
      note "2) Login required. Each user's role controls access. Recommended with Docker Desktop, where even a device"
      note "   outside the local network may appear local."
    else
      note "1) No login. Every device treated as local has full administrator access."
      note "2) Login required. Each user's role controls access."
    fi
    while :; do
      printf '    Type a number and press Enter, or press Enter for %s: ' "$DEF"
      read -r CHOICE < /dev/tty || CHOICE=
      [ -n "$CHOICE" ] || CHOICE=$DEF
      case "$CHOICE" in
        1) LOGIN=off ;;
        2) LOGIN=all ;;
        *) note "Type 1 or 2."; continue ;;
      esac
      break
    done
  elif [ -z "$LOGIN" ]; then
    LOGIN=$DEFLOGIN
    if [ "$LOGIN" = all ]; then note "Cannot ask (no keyboard). Using: Login required on the local network."
    else note "Cannot ask (no keyboard). Using: No login on the local network."; fi
  fi
  [ "$LOGIN" = off ] || { ask_admin_name; keep_admin; }
  case "$LOGIN" in
    off|remote) note "Chosen: No login. Every device treated as local has full administrator access." ;;
    all) note "Chosen: Login required. Each user's role controls access." ;;
  esac
  [ -z "$ADMIN" ] || note "The administrator \"$ADMIN\" is made at the end."
}

login_result() {
  ADMIN_CMD="cd $DIR && $DSHOW compose exec printfarm printfarm create-admin"
  case "$LOGIN" in
    off|remote) note "On the local network: No login, full access. Outside: Blocked." ;;
    all) note "On the local network: Login required. Outside: Blocked." ;;
    *) return 0 ;;
  esac
  if [ "$ADMIN_OK" = yes ]; then
    note "Administrator: $ADMIN (with the password you chose)."
  elif [ "${HAS_ADMIN:-}" = yes ]; then
    :
  elif [ "$LOGIN" = all ]; then
    # The first account is made in the browser (operator 2026-12-11, and for Docker Desktop 2026-12-18)
    note "Open the address above in a browser and create the first administrator now."
    note "Anyone who can open the address can do this until an account exists."
    note "In Terminal instead: $ADMIN_CMD"
  else
    note "No administrator was made. Settings for the whole farm need one: $ADMIN_CMD"
  fi
  # Or in the browser, with the one-time setup code (app/setup_code.py), where printfarm asks for it.
  [ "$ADMIN_OK" = yes ] || [ "${HAS_ADMIN:-}" = yes ] || [ "$LOGIN" = all ] || \
    note "Or in a browser: Log in, then \"Make the first administrator\" with the code from: ${ADMIN_CMD%create-admin}setup-code"
  note "To turn on access from outside, or change this: Settings › Remote access in printfarm."
}

# --add slicing: automatic slicing added to printfarm installed with this line (docs/operations/docker.md). The
# folder's data, printfarm.env and compose.yaml are kept; only the slicer's address and key, the slicer profile and
# the folder slicer-data are added. The slicer image is the one pinned by its ID in slicer.version (fetched with
# compose.yaml from the same place), pulled from ghcr.io because the person runs this line; one that is not the
# pinned image is removed again. OrcaSlicer is fetched by the slicer at its first start and checked against the
# lock inside the pinned image. Checks first; a stop says nothing was changed; a second run changes nothing.
add_slicing() {
  step "Adding automatic slicing to printfarm in $DIR"
  [ -f "$DIR/compose.yaml" ] || fail "printfarm is not installed in $DIR." \
    "Install it first with the same line without \"-s -- --add slicing\", or set PRINTFARM_DIR to its folder." \
    "Nothing was changed."
  cd "$DIR"
  grep -Eq '^[[:space:]]*image:[[:space:]]*"?ghcr\.io/graabror/printfarm:' compose.yaml || fail \
    "printfarm in $DIR was installed from files, not with this line." \
    "Add slicing with the installer of that installation: sudo sh printfarm-install-linux.sh --add slicer" "Nothing was changed."
  WANT=$(sed -n 's|^ *image: *ghcr\.io/graabror/printfarm-slicer:\([^ #]*\).*|\1|p' compose.yaml | head -n 1)
  [ -n "$WANT" ] || fail "$DIR/compose.yaml has no slicer: it is from an older version." \
    "Move it aside (mv compose.yaml compose.yaml.old), paste the install line again, then this line." "Nothing was changed."
  # The pin of the slicer compose.yaml names, from that version's tag, never from main (Kvalitet L1). Updates never
  # change the slicer line in compose.yaml, so that is the version this installation runs.
  TAGSOURCE=$(printf '%s' "$SOURCE" | sed "s|/main/|/v$WANT/|")
  # The pin fetched with compose.yaml at install (since 1.0.13), kept beside it, is read first.
  if [ -f slicer.version ] && [ "$(tr -d ' \n\r\t' < slicer.version | sed -n 's/.*"version":"\([^"]*\)".*/\1/p')" = "$WANT" ]; then
    cp slicer.version "$DIR/.slicer.version.part"
    CODE=200
  else
  CODE=$(curl -sSL -o "$DIR/.slicer.version.part" -w '%{http_code}' "$TAGSOURCE/slicer.version" 2>/dev/null) || CODE=error
  case "$TAGSOURCE" in file://*) [ -s "$DIR/.slicer.version.part" ] && CODE=200 || CODE=404 ;; esac
  fi
  if [ "$CODE" = 404 ] && [ "$(printf '%s\n%s\n' "$WANT" 1.0.13 | sort -V | head -n 1)" = 1.0.13 ]; then
    rm -f "$DIR/.slicer.version.part"
    # 1.0.13 or later: the tag should have it. Said as it is, with no advice to change anything (Kvalitet L1).
    fail "The release tag v$WANT has no slicer.version, so slicer $WANT cannot be checked here." \
      "It may not be published yet: try again later. Tried: $TAGSOURCE/slicer.version" "Nothing was changed."
  fi
  if [ "$CODE" = 404 ]; then
    rm -f "$DIR/.slicer.version.part"
    HOLD=$(sed -n 's/^PRINTFARM_TAG=//p' .env 2>/dev/null | tail -n 1)
    fail "Slicer $WANT, which this installation's compose.yaml names, has no pinned image (it is from before 1.0.13)." \
      "Adding slicing needs a newer printfarm first. That means an update: move compose.yaml aside" \
      "(mv compose.yaml compose.yaml.old) and paste the install line again; it fetches the newest printfarm and its compose.yaml." \
      "${HOLD:+.env holds printfarm at version $HOLD (PRINTFARM_TAG): change that yourself first if you want the update.}" \
      "Then paste this line again. Nothing was changed."
  fi
  [ "$CODE" = 200 ] || { rm -f "$DIR/.slicer.version.part"; fail "Could not fetch slicer.version for slicer $WANT ($CODE)." \
    "Is this machine online? Tried: $TAGSOURCE/slicer.version" "Nothing was changed."; }
  FLAT=$(tr -d ' \n\r\t' < "$DIR/.slicer.version.part"); rm -f "$DIR/.slicer.version.part"
  SV=$(echo "$FLAT" | sed -n 's/.*"version":"\([^"]*\)".*/\1/p')
  case "$($DOCKER info --format '{{.Architecture}}' 2>/dev/null)" in
    x86_64|amd64) ARCH=amd64 ;; aarch64|arm64) ARCH=arm64 ;;
    *) fail "Docker runs on a processor printfarm's slicer is not made for." "Nothing was changed." ;;
  esac
  PIN=$(echo "$FLAT" | sed -n "s/.*\"images\":{[^}]*\"$ARCH\":\"\(sha256:[0-9a-f]*\)\".*/\1/p")
  [ -n "$PIN" ] || fail "slicer.version pins no slicer image for $ARCH." "Nothing was changed."
  [ "$WANT" = "$SV" ] || fail "The tag v$WANT pins slicer $SV, not $WANT, so the slicer cannot be matched." \
    "Adding slicing needs a newer printfarm first: move compose.yaml aside (mv compose.yaml compose.yaml.old) and paste" \
    "the install line again, which updates printfarm. Nothing was changed."
  SIMG=ghcr.io/graabror/printfarm-slicer:$SV
  PROFILES=$(sed -n 's/^COMPOSE_PROFILES=//p' .env 2>/dev/null | tail -n 1)
  ONPROFILE=no
  case ",$PROFILES," in *,slicer,*) ONPROFILE=yes ;; esac
  HAVE=no
  is_pinned "$SIMG" "$PIN" && HAVE=yes
  if [ "$HAVE" = yes ] && [ "$ONPROFILE" = yes ] && grep -q '^PRINTFARM_SLICER_URL=' printfarm.env 2>/dev/null; then
    note "Automatic slicing is added already (slicer $SV). Nothing was changed."
    exit 0
  fi
  [ "${IN_INSTALL:-}" = yes ] || note "Adding the slicer restarts printfarm for about a minute. Prints in progress carry on at the printers."
  if [ "$HAVE" = no ]; then
    note "Fetching the slicer image $SIMG (about 230 MB)"
    $DOCKER compose --profile slicer pull slicer || fail "Could not fetch the slicer image $SIMG from ghcr.io." \
      "Either this machine is not online, or this slicer is not published yet (just after a new version is made, it" \
      "can take a while): try again later. Nothing was changed."
    if ! is_pinned "$SIMG" "$PIN"; then
      $DOCKER image rm "$SIMG" >/dev/null 2>&1 || true
      fail "The downloaded slicer image did not match the expected image ($PIN). The installer removed the download." "Nothing else was changed."
    fi
  fi
  mkdir -p slicer-data
  if [ "$(uname -s)" = Linux ] && [ "$(stat -c %u slicer-data 2>/dev/null || echo "")" != "$UID_IN_IMAGE" ]; then
    note "Giving the slicer's data folder to the slicer's user (asks for your password if sudo needs it)."
    if [ "$(id -u)" = 0 ]; then chown "$UID_IN_IMAGE:$UID_IN_IMAGE" slicer-data
    else sudo chown "$UID_IN_IMAGE:$UID_IN_IMAGE" slicer-data || fail "Could not change the owner of $DIR/slicer-data." \
      "Run: sudo chown $UID_IN_IMAGE:$UID_IN_IMAGE $DIR/slicer-data   and paste the line again."
    fi
  fi
  # The address and the key each on their own: a key set by hand is kept, an address commented out is added (L2).
  { grep -v '^PRINTFARM_SLICER_URL=' printfarm.env || true; } > printfarm.env.part
  [ -z "$(tail -c 1 printfarm.env.part)" ] || echo >> printfarm.env.part
  echo "PRINTFARM_SLICER_URL=http://slicer:8091" >> printfarm.env.part
  if ! grep -q '^PRINTFARM_SLICER_KEY=..' printfarm.env; then
    # The shared key between the app and the slicer is made here and never shown.
    grep -v '^PRINTFARM_SLICER_KEY=' printfarm.env.part > printfarm.env.k || true
    printf 'PRINTFARM_SLICER_KEY=%s\n' "$(head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n')" >> printfarm.env.k
    mv printfarm.env.k printfarm.env.part
  fi
  chmod 600 printfarm.env.part  # it holds the key
  mv printfarm.env.part printfarm.env
  if [ "$ONPROFILE" = no ]; then
    NEW=${PROFILES:+$PROFILES,}slicer
    { grep -v '^COMPOSE_PROFILES=' .env 2>/dev/null || true; } > .env.part
    [ -z "$(tail -c 1 .env.part)" ] || echo >> .env.part
    echo "COMPOSE_PROFILES=$NEW" >> .env.part
    mv .env.part .env
  fi
  note "Starting the slicer, and restarting printfarm to use it"
  $DOCKER compose up -d || fail "Docker Compose could not start the slicer. See: cd $DIR && $DSHOW compose logs slicer"
  step "Automatic slicing is added"
  note "Slicer $SV (image ${PIN#sha256:}) in $DIR, with its data in $DIR/slicer-data."
  if [ "${IN_INSTALL:-}" != yes ]; then
    note "Added: the slicer's address and key in printfarm.env, and the slicer profile in .env."
    note "Nothing else was changed: your printers, jobs, files, users and settings are as they were."
  fi
  note "The first start of the slicer fetches OrcaSlicer from GitHub (about 200 MB), which takes a few minutes."
  note "Settings › Slicing shows when the slicer is ready."
  exit 0
}

# --- the camera add-on and the full OrcaSlicer in the browser (operator 2026-12-18) -----------------------------------
# Their place is compose.override.yaml, made from compose.addons.yaml, which Docker Compose reads with compose.yaml.
# Each comes from a USB stick (--from) or from its source (--add camera, --add orca). A problem with either never stops
# an installation from a stick: printfarm starts without it, and the end says why. Each helper answers 1, with WHY.
OVERRIDE_MARK='# The add-ons for printfarm installed with the one-line Docker installer'
own_dirs() {  # on Linux the app's user (10001) must be able to write these; Docker Desktop handles the owner itself
  mkdir -p "$@" || return 1
  [ "$(uname -s)" = Linux ] || return 0
  for D in "$@"; do
    [ "$(stat -c %u "$D" 2>/dev/null || echo)" = "$UID_IN_IMAGE" ] && continue
    if [ "$(id -u)" = 0 ]; then chown "$UID_IN_IMAGE:$UID_IN_IMAGE" "$D" || return 1
    else sudo chown "$UID_IN_IMAGE:$UID_IN_IMAGE" "$D" || return 1; fi
  done
}
put_override() {
  if [ -f compose.override.yaml ] && ! grep -q "^$OVERRIDE_MARK" compose.override.yaml; then
    WHY="compose.override.yaml in $DIR is your own, so it was left as it is. Add the lines of compose.addons.yaml to it: $SOURCE/compose.addons.yaml"
    return 1
  fi
  if [ -n "$FROM" ]; then
    sum_ok "$BUNDLE/compose.addons.yaml" || { WHY="compose.addons.yaml on the USB stick is missing or damaged"; return 1; }
    cp "$BUNDLE/compose.addons.yaml" compose.override.yaml.part
  else
    curl -fsSL "$SOURCE/compose.addons.yaml" -o compose.override.yaml.part \
      || { rm -f compose.override.yaml.part; WHY="compose.addons.yaml could not be fetched (is this machine online?)"; return 1; }
  fi
  mv compose.override.yaml.part compose.override.yaml
  mkdir -p addons
  own_dirs orca-exchange || { WHY="the folder orca-exchange could not be given to printfarm's user"; return 1; }
}
sum_ok() { W=$(listed "$BUNDLE/SHA256SUMS" "$(basename "$1")"); [ -n "$W" ] && [ -f "$1" ] && [ "$(sha "$1")" = "$W" ]; }
img_tag() { T=$(sed -n 's/^PRINTFARM_TAG=//p' .env 2>/dev/null | tail -n 1); echo "ghcr.io/graabror/printfarm:${T:-latest}"; }
# ffmpeg's lock as FFMPEG_<key>= lines: ffmpeg.txt from the stick, or ffmpeg.lock fetched beside the line
ff_lines() {
  if [ -n "$FROM" ]; then sum_ok "$BUNDLE/ffmpeg.txt" && cat "$BUNDLE/ffmpeg.txt"; return; fi
  FL=$(curl -fsSL "$SOURCE/ffmpeg.lock" 2>/dev/null | tr -d '\n\r\t') || return 1
  for K in version release source build_source licence; do
    printf 'FFMPEG_%s=%s\n' "$(echo "$K" | tr a-z A-Z)" "$(echo "$FL" | sed -n "s/.*\"$K\": *\"\([^\"]*\)\".*/\1/p")"
  done
  for A in amd64 arm64; do
    echo "$FL" | sed -n "s/.*\"$A\": *{ *\"name\": *\"\([^\"]*\)\", *\"size\": *\([0-9]*\), *\"sha256\": *\"\([0-9a-f]*\)\", *\"ffmpeg_sha256\": *\"\([0-9a-f]*\)\".*/FFMPEG_$A=\1 \2 \3 \4/p"
  done
}
# add_camera <archive on the stick, or "" to fetch it>: ffmpeg in addons/, which printfarm sees as /opt/addons/ffmpeg.
# Checked against the lock: the archive, then the program in it, unpacked with the Python in printfarm's own image (a
# Mac or Windows may lack xz), and run once in the container before it is put in use.
add_camera() {
  WHY=
  FFT=$(ff_lines) || { WHY="ffmpeg's lock could not be read (on the USB stick: ffmpeg.txt damaged; else: is this machine online?)"; return 1; }
  ffv() { printf '%s\n' "$FFT" | sed -n "s/^FFMPEG_$1=//p" | head -n 1; }
  # shellcheck disable=SC2046
  set -- "$1" $(ffv "$ARCH")
  [ $# -eq 5 ] || { WHY="ffmpeg's lock names nothing for this computer's processor ($ARCH)"; return 1; }
  case "$2" in */*|.*|*..*|'') WHY="ffmpeg's lock names an odd file"; return 1 ;; esac
  FFFILE=$1 FFNAME=$2 FFSUM=$4 FFBIN=$5
  if [ -z "$FFFILE" ]; then
    FFFILE=$DIR/.ffmpeg.part
    note "Fetching ffmpeg $(ffv VERSION) ($(($3 / 1048576)) MB) from its release page on GitHub"
    curl -fsSL "$(ffv RELEASE)$FFNAME" -o "$FFFILE" || { rm -f "$FFFILE"; WHY="ffmpeg could not be fetched from GitHub (is this machine online?)"; return 1; }
  fi
  [ -f "$FFFILE" ] && [ "$(sha "$FFFILE")" = "$FFSUM" ] || { WHY="$FFNAME does not match its checksum, so it is not used"; return 1; }
  mkdir -p addons
  rm -f addons/ffmpeg.part addons/LICENSE.part
  for F in bin/ffmpeg LICENSE.txt; do
    T=addons/ffmpeg.part; [ "$F" = bin/ffmpeg ] || T=addons/LICENSE.part
    $DOCKER run --rm -i --network none --read-only --cap-drop ALL --entrypoint /opt/printfarm/python/bin/python3 "$(img_tag)" -I -c '
import shutil, sys, tarfile
with tarfile.open(fileobj=sys.stdin.buffer, mode="r|xz") as t:
    for m in t:
        if m.isfile() and m.name.split("/", 1)[-1] == sys.argv[1]:
            shutil.copyfileobj(t.extractfile(m), sys.stdout.buffer)
            sys.exit(0)
sys.exit(1)' "$F" < "$FFFILE" > "$T" 2>/dev/null || { rm -f addons/*.part; WHY="$FFNAME could not be unpacked"; return 1; }
  done
  [ "$FFFILE" != "$DIR/.ffmpeg.part" ] || rm -f "$FFFILE"
  [ "$(sha addons/ffmpeg.part)" = "$FFBIN" ] || { rm -f addons/*.part; WHY="the program in $FFNAME does not match its checksum"; return 1; }
  chmod 0755 addons/ffmpeg.part
  $DOCKER run --rm --network none --read-only --cap-drop ALL -v "$DIR/addons:/opt/addons:ro" --entrypoint /opt/addons/ffmpeg.part \
    "$(img_tag)" -hide_banner -version >/dev/null 2>&1 || { rm -f addons/*.part; WHY="ffmpeg does not run in printfarm's container"; return 1; }
  mv -f addons/ffmpeg.part addons/ffmpeg
  mv -f addons/LICENSE.part addons/ffmpeg-LICENSE.txt
  { echo "ffmpeg $(ffv VERSION) ($FFNAME), not part of printfarm"
    echo "Licence: $(ffv LICENCE), in ffmpeg-LICENSE.txt"
    echo "Source code: $(ffv SOURCE)"
    echo "How it was built: $(ffv BUILD_SOURCE)"; } > addons/ffmpeg-SOURCE-CODE.txt
  CAM_VER=$(ffv VERSION)
}
# add_orca <image archive on the stick, or "" to fetch it>: the full OrcaSlicer for this computer's processor, its
# gate's key in printfarm.env and the orca-gui profile. It needs about 4 GB of memory in Docker.
ORCA_MEM_GB=4
# The room each add-on takes where Docker keeps its images, with the same numbers as printfarm-install-linux.sh.
# Slicing: the slicer image is about 1.9 GB in Docker once loaded (slicer 1.0.13, measured under Docker's containerd
# store: 469 MB packed, 1.91 GB on the disk), OrcaSlicer's AppImage about 190 MB, and room for a model and its print
# file. The full OrcaSlicer: LinuxServer.io's image, about 1.3 GB packed, is about 5 GB on the disk. The camera: ffmpeg.
SLICING_ROOM_KB=2500000 ORCA_ROOM_KB=5000000 CAM_ROOM_KB=100000
# docker_free_kb: the free room where Docker keeps its images, seen from inside a container from printfarm's image. On
# a Mac or a Windows PC that is Docker Desktop's own disk, not the folder's drive. Empty when it cannot be read.
docker_free_kb() {
  $DOCKER run --rm --pull never --network none --entrypoint df "$(img_tag)" -Pk / 2>/dev/null | awk 'NR == 2 {print $4}'
}
# have_addon <orca|slicing|camera>: in place already, so it takes no new room. The camera is ffmpeg in addons/, on
# the folder's drive, not in Docker.
have_addon() {
  case "$1" in
    orca) $DOCKER image inspect "${ORCA_GUI_IMAGE:-lscr.io/linuxserver/orcaslicer:latest}" >/dev/null 2>&1 ;;
    slicing)
      HA=$(sed -n 's|^ *image: *\(ghcr\.io/graabror/printfarm-slicer:[^ #]*\).*|\1|p' "$DIR/compose.yaml" 2>/dev/null | head -n 1)
      [ -n "$HA" ] && $DOCKER image inspect "$HA" >/dev/null 2>&1 ;;
    camera) [ -x "$DIR/addons/ffmpeg" ] ;;
    *) return 1 ;;
  esac
}
# Under Docker Desktop the slicer also keeps OrcaSlicer's AppImage and its unpacked files in slicer-data, on the
# folder's drive (a few hundred MB), which is not Docker's disk.
SLICING_HOST_KB=600000
# room_check: when printfarm's image is in place, before any add-on is loaded. An add-on that does not fit is left
# out and said, the full OrcaSlicer first, then slicing, then the camera. Nothing here stops the installation.
room_check() {
  if [ "$DESKTOP" = yes ] && [ "$WANT_SLICING" = yes ] && [ ! -d "$DIR/slicer-data/orca" ]; then
    HFREE=$(df -Pk "$DIR" 2>/dev/null | awk 'NR == 2 {print $4}')
    case "$HFREE" in ''|*[!0-9]*) ;; *)
      if [ "$HFREE" -lt "$SLICING_HOST_KB" ]; then
        WANT_SLICING=no
        note "Automatic slicing is left out: the drive of $DIR has $(kb_gb "$HFREE") free, and OrcaSlicer's files need about $(kb_gb "$SLICING_HOST_KB") there."
        note "  With more room, add it later with --add slicing."
      fi ;;
    esac
  fi
  RFREE=$(docker_free_kb)
  case "$RFREE" in ''|*[!0-9]*) note "Could not see how much room Docker has, so the add-ons are tried as they are."; return 0 ;; esac
  for R in orca slicing camera; do
    RNEED=0
    # Only what is not in place yet takes new room
    [ "$WANT_ORCA" != yes ] || have_addon orca || RNEED=$((RNEED + ORCA_ROOM_KB))
    [ "$WANT_SLICING" != yes ] || have_addon slicing || RNEED=$((RNEED + SLICING_ROOM_KB))
    [ "$WANT_CAM" != yes ] || have_addon camera || RNEED=$((RNEED + CAM_ROOM_KB))
    [ "$RNEED" -gt "$RFREE" ] || return 0
    case "$R" in
      orca) [ "$WANT_ORCA" = yes ] || continue; WANT_ORCA=no; RWHAT="The full OrcaSlicer"; RADD=orca ;;
      slicing) [ "$WANT_SLICING" = yes ] || continue; WANT_SLICING=no; RWHAT="Automatic slicing"; RADD=slicing ;;
      camera) [ "$WANT_CAM" = yes ] || continue; WANT_CAM=no; RWHAT="The camera add-on"; RADD=camera ;;
    esac
    note "$RWHAT is left out: Docker has $(kb_gb "$RFREE") free, and the add-ons chosen need about $(kb_gb "$RNEED")."
    if [ "$DESKTOP" = yes ]; then note "  Give Docker Desktop more room under Settings > Resources, then add it with --add $RADD."
    else note "  With more room, add it later with --add $RADD."; fi
  done
}
kb_gb() { awk -v k="$1" 'BEGIN { printf "%.1f GB", k / 1048576 }'; }
add_orca() {
  WHY=
  # Also for --add orca: the room where Docker keeps its images, before anything is fetched or loaded
  OFREE=; have_addon orca || OFREE=$(docker_free_kb)
  case "$OFREE" in ''|*[!0-9]*) ;; *)
    if [ "$OFREE" -lt "$ORCA_ROOM_KB" ]; then
      WHY="Docker has $(kb_gb "$OFREE") free, and it needs about $(kb_gb "$ORCA_ROOM_KB")"
      [ "$DESKTOP" != yes ] || WHY="$WHY (Docker Desktop: Settings > Resources)"
      return 1
    fi ;;
  esac
  MEM=$($DOCKER info --format '{{.MemTotal}}' 2>/dev/null || true)
  case "$MEM" in ''|*[!0-9]*) ;; *)
    if [ "$MEM" -lt $((ORCA_MEM_GB * 1000000000 - 300000000)) ]; then
      note "Note: the full OrcaSlicer needs about $ORCA_MEM_GB GB of memory in Docker, and Docker has $((MEM / 1000000000)) GB."
      if [ "$DESKTOP" = yes ]; then note "Give Docker Desktop more under Settings > Resources > Memory, or it may be slow or stop."; fi
    fi ;;
  esac
  if [ -n "$1" ]; then
    W=$(sed -n 's/^SHA256: \([0-9a-f]\{64\}\) .*/\1/p' "${1%.tar}.txt" 2>/dev/null | head -n 1)
    [ -n "$W" ] && [ "$(sha "$1")" = "$W" ] || { WHY="$(basename "$1") on the USB stick does not match its checksum"; return 1; }
    note "Loading the full OrcaSlicer from the USB stick (several minutes)"
    $DOCKER load -i "$1" >/dev/null || { WHY="Docker could not load $(basename "$1")"; return 1; }
  else
    note "Fetching the full OrcaSlicer from lscr.io for $ARCH (about 1.3 GB)"
    $DOCKER compose --profile orca-gui pull orca-gui || { WHY="the full OrcaSlicer could not be fetched (is this machine online?)"; return 1; }
  fi
  own_dirs orca-gui-data orca-gate-data orca-exchange || { WHY="OrcaSlicer's folders could not be given to printfarm's user"; return 1; }
  { grep -v -e '^PRINTFARM_ORCA_GATE_PORT=' -e '^PRINTFARM_ORCA_EXCHANGE=' printfarm.env || true; } > printfarm.env.part
  [ -z "$(tail -c 1 printfarm.env.part)" ] || echo >> printfarm.env.part
  if ! grep -q '^PRINTFARM_ORCA_GATE_KEY=..' printfarm.env.part; then
    # The key between the app and the gate is made here and never shown.
    grep -v '^#*PRINTFARM_ORCA_GATE_KEY=' printfarm.env.part > printfarm.env.k || true
    printf 'PRINTFARM_ORCA_GATE_KEY=%s\n' "$(head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n')" >> printfarm.env.k
    mv printfarm.env.k printfarm.env.part
  fi
  printf 'PRINTFARM_ORCA_GATE_PORT=8443\nPRINTFARM_ORCA_EXCHANGE=/exchange\n' >> printfarm.env.part
  chmod 600 printfarm.env.part
  mv printfarm.env.part printfarm.env
  add_profile orca-gui
}
add_profile() {
  PROFILES=$(sed -n 's/^COMPOSE_PROFILES=//p' .env 2>/dev/null | tail -n 1)
  case ",$PROFILES," in *",$1,"*) return 0 ;; esac
  { grep -v '^COMPOSE_PROFILES=' .env 2>/dev/null || true; echo "COMPOSE_PROFILES=${PROFILES:+$PROFILES,}$1"; } > .env.part
  mv .env.part .env
}
# --add camera, --add orca: to printfarm installed with this line. Checks first; a stop says nothing was changed.
add_later() {
  case "$ADD" in camera) WHAT="the camera add-on" ;; *) WHAT="the full OrcaSlicer in the browser" ;; esac
  step "Adding $WHAT to printfarm in $DIR"
  [ -f "$DIR/compose.yaml" ] || fail "printfarm is not installed in $DIR." \
    "Install it first with the same line without \"-s -- --add $ADD\", or set PRINTFARM_DIR to its folder." "Nothing was changed."
  cd "$DIR"
  grep -Eq '^[[:space:]]*image:[[:space:]]*"?ghcr\.io/graabror/printfarm:' compose.yaml || fail \
    "printfarm in $DIR was installed from files, not with this line." \
    "Add it with the installer of that installation: sudo sh printfarm-install-linux.sh --add $ADD" "Nothing was changed."
  case "$($DOCKER info --format '{{.Architecture}}' 2>/dev/null)" in
    x86_64|amd64) ARCH=amd64 ;; aarch64|arm64) ARCH=arm64 ;;
    *) fail "Docker runs on a processor printfarm is not made for." "Nothing was changed." ;;
  esac
  put_override || fail "$WHY" "Nothing was changed."
  if [ "$ADD" = camera ]; then
    add_camera "" || fail "$WHY" "printfarm is as it was, with compose.override.yaml beside it for the add-ons."
  else
    add_orca "" || fail "$WHY" "printfarm is as it was, with compose.override.yaml beside it for the add-ons."
  fi
  note "Restarting printfarm to use the add-on"
  $DOCKER compose up -d || fail "Docker Compose could not start it. See: cd $DIR && $DSHOW compose logs"
  step "$(echo "$WHAT" | sed 's/^t/T/') is added"
  if [ "$ADD" = camera ]; then note "ffmpeg $CAM_VER in $DIR/addons. Pictures from X1, H2 and P2S cameras now work."
  else note "OrcaSlicer opens from printfarm, behind its login, at https://<this computer's address>:8443. The browser warns about its certificate the first time: expected for that address and port 8443."; fi
  note "Nothing else was changed: your printers, jobs, files, users and settings are as they were."
  exit 0
}
# A new install with the line asks for the camera add-on and the full OrcaSlicer, with the Linux installer's texts and
# defaults: the camera yes, the full OrcaSlicer no; Enter alone gives the recommended. Without a keyboard the
# recommended choices apply and nothing is asked. --add skips the question (operator 2026-12-18).
yn() {  # yn <y or n, what Enter alone gives> <question>: ANSWER=yes or no
  while :; do
    printf '    %s Type y or n and press Enter, or press Enter for %s: ' "$2" "$( [ "$1" = y ] && echo yes || echo no)"
    read -r A < /dev/tty || A=
    case "$A" in '') [ "$1" = y ] && ANSWER=yes || ANSWER=no ;; y|Y|yes) ANSWER=yes ;; n|N|no) ANSWER=no ;;
      *) note "Type y or n."; continue ;; esac
    return 0
  done
}
ask_addons() {
  # Automatic slicing is the default only where it fits, as on Linux: 2 GB of memory in Docker and 2.5 GB free
  SL_WHY=
  MEM=$($DOCKER info --format '{{.MemTotal}}' 2>/dev/null || true)
  FREE_KB=$(df -Pk "$DIR" 2>/dev/null | awk 'NR == 2 {print $4}')
  case "$MEM" in ''|*[!0-9]*) MEM= ;; esac
  case "$FREE_KB" in ''|*[!0-9]*) FREE_KB= ;; esac
  # Under Docker Desktop the folder's drive is not where Docker keeps its images: room_check sees that one later
  [ "$DESKTOP" != yes ] || FREE_KB=
  if [ -n "$FREE_KB" ] && [ "$FREE_KB" -lt "$SLICING_ROOM_KB" ]; then
    SL_WHY="it needs about 2.5 GB free, and this machine has $(awk -v k="$FREE_KB" 'BEGIN { printf "%.1f GB", k / 1048576 }')."
  elif [ -n "$MEM" ] && [ "$MEM" -lt 1800000000 ]; then
    SL_WHY="it needs at least 2 GB of memory in Docker, and Docker has $(awk -v b="$MEM" 'BEGIN { printf "%.1f GB", b / 1000000000 }')."
  fi
  SL_DEF=yes; [ -z "$SL_WHY" ] || SL_DEF=no
  WANT_SLICING=$SL_DEF WANT_CAM=yes WANT_ORCA=no
  # PRINTFARM_ADDONS answers it ahead: none, camera, orca, or camera,orca
  if [ -n "${PRINTFARM_ADDONS+x}" ]; then
    WANT_SLICING=no WANT_CAM=no
    for A in $(printf '%s' "$PRINTFARM_ADDONS" | tr ',' ' '); do
      case "$A" in slicing) WANT_SLICING=yes ;; camera) WANT_CAM=yes ;; orca) WANT_ORCA=yes ;; none) ;;
        *) fail "PRINTFARM_ADDONS knows: none, slicing, camera, orca (got: $A)." "Nothing was installed." ;; esac
    done
    return 0
  fi
  if [ "$HAVE_TTY" = no ]; then
    if [ "$WANT_SLICING" = yes ]; then note "Add-ons: automatic slicing and the camera, as recommended (nobody is at the keyboard, so nothing is asked)."
    else note "Add-ons: the camera, as recommended (nobody is at the keyboard, so nothing is asked). Not automatic slicing: $SL_WHY"; fi
    return 0
  fi
  step "Add-ons"
  note "printfarm works without add-ons, and each can be added later with this line and --add. Recommended:"
  note "  Automatic slicing: $SL_DEF. printfarm makes the print file itself from a 3D model."
  [ -z "$SL_WHY" ] || note "    Why not: $SL_WHY"
  note "  The camera: yes. Pictures from X1, H2 and P2S printers (P1 and A1 do not need it)."
  note "  The full OrcaSlicer in the browser: no. For those who want to fix a model by hand."
  note "    It needs about $ORCA_MEM_GB GB of memory in Docker."
  note "1) Use the recommended choices"
  note "2) Let me choose"
  while :; do
    printf '    Type a number and press Enter, or press Enter for 1: '
    read -r CHOICE < /dev/tty || CHOICE=
    case "$CHOICE" in ''|1) return 0 ;; 2) break ;; *) note "Type 1 or 2." ;; esac
  done
  yn "$(echo "$SL_DEF" | cut -c1)" "Add automatic slicing (about 230 MB, and OrcaSlicer about 200 MB at its first start)?"
  WANT_SLICING=$ANSWER
  yn y "Add the camera (ffmpeg, about 60 MB)?"; WANT_CAM=$ANSWER
  yn n "Add the full OrcaSlicer in the browser (about 1.3 GB, and about $ORCA_MEM_GB GB of memory)?"; WANT_ORCA=$ANSWER
}
# After the image is fetched: what ask_addons chose. A problem with an add-on never stops the installation.
net_extras() {
  room_check
  if [ "$WANT_SLICING" = yes ]; then
    # add_slicing is the --add slicing of a printfarm already installed: run apart, so that its end or a stop of
    # its own never ends this installation (it says itself what went wrong)
    if (IN_INSTALL=yes; add_slicing); then :
    else note "Automatic slicing was not added. printfarm is installed without it. Later: --add slicing"; fi
  fi
  [ "$WANT_CAM$WANT_ORCA" != nono ] || return 0
  case "$($DOCKER info --format '{{.Architecture}}' 2>/dev/null)" in
    x86_64|amd64) ARCH=amd64 ;; aarch64|arm64) ARCH=arm64 ;;
    *) note "Docker runs on a processor the add-ons are not made for, so none was added."; return 0 ;;
  esac
  if ! put_override; then note "$WHY"; note "The add-ons were not added."; return 0; fi
  if [ "$WANT_CAM" = yes ]; then
    step "Adding the camera add-on"
    if add_camera ""; then note "ffmpeg $CAM_VER is in $DIR/addons."; CAM_DONE=yes
    else note "The camera add-on was not added: $WHY. printfarm is installed without it. Later: --add camera"; fi
  fi
  if [ "$WANT_ORCA" = yes ]; then
    step "Adding the full OrcaSlicer in the browser"
    if add_orca ""; then ORCA_DONE=yes
    else note "The full OrcaSlicer was not added: $WHY. printfarm is installed without it. Later: --add orca"; fi
  fi
}
# From a USB stick: the camera add-on and the full OrcaSlicer, when the stick carries them for this processor
stick_extras() {
  FFN=$(sed -n "s/^FFMPEG_$ARCH=\([^ ]*\) .*/\1/p" "$BUNDLE/ffmpeg.txt" 2>/dev/null | head -n 1)
  CAMTAR=$FROM/third-party/ffmpeg/$ARCH/$FFN
  OTAR=$FROM/third-party/orcaslicer-$ARCH.tar
  [ -n "$FFN" ] && [ -f "$CAMTAR" ] || CAMTAR=
  [ -f "$OTAR" ] || OTAR=
  [ "$WANT_ORCA" != no ] || OTAR=
  [ "$WANT_CAM" != no ] || CAMTAR=
  [ -n "$CAMTAR$OTAR" ] || return 0
  if ! put_override; then note "$WHY"; note "The camera add-on and the full OrcaSlicer were not added."; return 0; fi
  if [ -n "$CAMTAR" ]; then
    step "Adding the camera add-on from the USB stick"
    if add_camera "$CAMTAR"; then note "ffmpeg $CAM_VER is in $DIR/addons."; CAM_DONE=yes
    else note "The camera add-on was not added: $WHY. printfarm is installed without it."; fi
  fi
  if [ -n "$OTAR" ]; then
    step "Adding the full OrcaSlicer in the browser from the USB stick"
    if add_orca "$OTAR"; then ORCA_DONE=yes
    else note "The full OrcaSlicer was not added: $WHY. printfarm is installed without it."; fi
  fi
}

# A new printfarm.env: who logs in.
new_env() {
  if [ -n "$LOGIN" ]; then
    awk -v v="$LOGIN" 'BEGIN{d=0} /^PRINTFARM_REQUIRE_LOGIN=/{print "PRINTFARM_REQUIRE_LOGIN=" v; d=1; next} {print}
      END{if(!d) print "PRINTFARM_REQUIRE_LOGIN=" v}' printfarm.env > printfarm.env.part && mv printfarm.env.part printfarm.env
  fi
}

# The update helper on a Mac (printfarm-update-desktop, docs/operations/update.md): with it, Settings › Update takes a
# signed update file from a USB stick or an upload, as on Linux. A LaunchAgent for this user; no root. From the stick,
# checked against its list, or fetched beside compose.yaml. A problem with it never stops the installation.
setup_helper() {
  [ "$(uname -s)" = Darwin ] || return 0
  step "Setting up the update helper"
  HFAIL="Could not set up the update helper. Settings › Update shows docker compose pull instead; run this again to add it."
  if [ -n "$FROM" ]; then
    W=$(listed "$BUNDLE/SHA256SUMS" printfarm-update-desktop 2>/dev/null) || W=
    if [ -z "$W" ] || [ "$(sha "$BUNDLE/printfarm-update-desktop" 2>/dev/null || true)" != "$W" ]; then
      note "The USB stick has no update helper (it is from before 1.0.27). Settings › Update shows docker compose pull instead."
      return 0
    fi
    cp "$BUNDLE/printfarm-update-desktop" printfarm-update-desktop.part || { rm -f printfarm-update-desktop.part; note "$HFAIL"; return 0; }
  elif ! curl -fsSL "$SOURCE/files/printfarm-update-desktop" -o printfarm-update-desktop.part; then
    rm -f printfarm-update-desktop.part
    note "Could not fetch the update helper. Settings › Update shows docker compose pull instead; run this again to add it."
    return 0
  fi
  # printfarm runs already: a failure from here on is only a note, never a stop (set -e)
  chmod 0755 printfarm-update-desktop.part || { rm -f printfarm-update-desktop.part; note "$HFAIL"; return 0; }
  mv printfarm-update-desktop.part printfarm-update-desktop || { rm -f printfarm-update-desktop.part; note "$HFAIL"; return 0; }
  if sh ./printfarm-update-desktop install >/dev/null 2>&1; then
    note "Settings › Update can now install an update file from a USB stick or an upload."
  else
    note "Could not set up the update helper. Do it later: sh $DIR/printfarm-update-desktop install"
  fi
}

# --- from a USB stick (--from): the files and images printfarm-stick put there, checked against their lists ------
# Is the local image the pinned slicer? The pin is the image's config ID. Docker's classic image store gives that as
# the image's ID; the containerd image store (Docker Desktop, and new installs of Docker Engine 29) gives the ID of the
# index or manifest instead, so there the config is read from what "docker save" writes (manifest.json), for this
# processor. Nothing is written to disk. Only one config, the pinned one, passes.
is_pinned() {  # is_pinned <image> <config ID>
  [ -n "$2" ] || return 1
  [ "$($DOCKER image inspect --format '{{.Id}}' "$1" 2>/dev/null || true)" = "$2" ] && return 0
  $DOCKER image inspect "$1" >/dev/null 2>&1 || return 1
  PINNED_CFG=$({ $DOCKER save --platform "linux/$ARCH" "$1" 2>/dev/null || $DOCKER save "$1" 2>/dev/null; } | tar xOf - manifest.json 2>/dev/null \
    | grep -o '"Config": *"[^"]*"' | sed 's/.*\([0-9a-f]\{64\}\)[^"]*"$/sha256:\1/' | sort -u)
  [ "$PINNED_CFG" = "$2" ]
}
sha() { if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | cut -d' ' -f1; else shasum -a 256 "$1" | cut -d' ' -f1; fi; }
listed() {  # listed <SHA256SUMS> <name>: the checksum the list gives the file
  awk -v n="$2" '$2 == n || $2 == "*" n {print $1; exit}' "$1"
}
checked() {  # checked <file> <SHA256SUMS>: stops unless the file is there and matches the list
  W=$(listed "$2" "$(basename "$1")")
  [ -n "$W" ] && [ -f "$1" ] && [ "$(sha "$1")" = "$W" ] || fail "$(basename "$1") on the USB stick is missing or damaged." \
    "Make the stick again with printfarm-stick, or use another USB stick. Nothing was installed."
}
stick_files() {
  FETCHED_COMPOSE=no  # a second install from a stick finds compose.yaml there already (Kvalitet M1)
  step "Installing from the USB stick: $FROM"
  [ -d "$FROM" ] || fail "There is no folder $FROM." "Nothing was installed."
  BUNDLE=$(ls -d "$FROM"/printfarm-docker-*/ 2>/dev/null | sed 's|/$||' | sort -V | tail -n 1)
  [ -n "$BUNDLE" ] && [ -f "$BUNDLE/SHA256SUMS" ] || fail "There are no printfarm files on the USB stick ($FROM)." \
    "Make the stick with printfarm-stick, for a Mac or a Windows PC. Nothing was installed."
  case "$($DOCKER info --format '{{.Architecture}}' 2>/dev/null)" in
    x86_64|amd64) ARCH=amd64 ;; aarch64|arm64) ARCH=arm64 ;;
    *) fail "Docker runs on a processor printfarm is not made for." "Nothing was installed." ;;
  esac
  TAG=$(sed -n 's/^ *image: printfarm:\(.*\)$/\1/p' "$BUNDLE/compose.yaml" | head -n 1)
  ITAR=$BUNDLE/printfarm-$TAG-$ARCH.tar
  [ -n "$TAG" ] && [ -f "$ITAR" ] || fail "The USB stick has no printfarm for this computer's processor ($ARCH)." \
    "Make the stick again with printfarm-stick, for a Mac or a Windows PC. Nothing was installed."
  for f in compose.ghcr.yaml printfarm.env slicer.txt; do checked "$BUNDLE/$f" "$BUNDLE/SHA256SUMS"; done
  note "printfarm $TAG, for $ARCH"
  if [ -f compose.yaml ]; then note "compose.yaml is here already and is left as it is."
  else cp "$BUNDLE/compose.ghcr.yaml" compose.yaml; FETCHED_COMPOSE=yes; note "compose.yaml from the USB stick."; fi
  if [ -f printfarm.env ]; then note "printfarm.env is here already and is left as it is."
  else cp "$BUNDLE/printfarm.env" printfarm.env; new_env; note "printfarm.env from the USB stick."; fi
  # slicer.version, as the line fetches it, made from slicer.txt: --add slicing reads it later
  SIMAGE=$(sed -n 's/^SLICER_IMAGE=//p' "$BUNDLE/slicer.txt")
  SV=${SIMAGE##*:}
  if [ "$FETCHED_COMPOSE" = yes ] && [ -n "$SV" ]; then
    A=$(sed -n 's/^SLICER_IMAGE_ID_amd64=//p' "$BUNDLE/slicer.txt"); B=$(sed -n 's/^SLICER_IMAGE_ID_arm64=//p' "$BUNDLE/slicer.txt")
    printf '{\n "version": "%s",\n "images": {\n  "amd64": "%s",\n  "arm64": "%s"\n }\n}\n' "$SV" "$A" "$B" > slicer.version
  fi
  # No PRINTFARM_TAG: the image from the stick is also named "latest" (stick_images), so compose.yaml finds it, and a
  # later update over the internet brings the newest printfarm (operator 2026-12-22). An old hold is gone (main).
  { grep -v '^PRINTFARM_TAG=\|^PRINTFARM_HOST_PORT=' .env 2>/dev/null || true
    [ "$PORT" = 8000 ] || echo "PRINTFARM_HOST_PORT=$PORT"; } > .env.part
  mv .env.part .env
}
stick_images() {
  step "Loading printfarm from the USB stick"
  checked "$ITAR" "$BUNDLE/SHA256SUMS"
  $DOCKER load -i "$ITAR" >/dev/null || fail "Could not load printfarm into Docker from the USB stick." "Nothing was started."
  $DOCKER tag "printfarm:$TAG" "ghcr.io/graabror/printfarm:$TAG" || fail "Could not name the image printfarm $TAG in Docker."
  $DOCKER tag "printfarm:$TAG" "ghcr.io/graabror/printfarm:latest" || fail "Could not name the image printfarm $TAG in Docker."
  note "printfarm $TAG is loaded."
  # What the stick carries for this processor, checked against Docker's room before any of it is loaded
  WANT_SLICING=no WANT_ORCA=no WANT_CAM=yes
  [ ! -f "$FROM/slicer/printfarm-slicer-$SV-$ARCH.tar" ] || WANT_SLICING=yes
  [ ! -f "$FROM/third-party/orcaslicer-$ARCH.tar" ] || WANT_ORCA=yes
  room_check
  if [ "$WANT_SLICING" = no ] && [ -f "$FROM/slicer/printfarm-slicer-$SV-$ARCH.tar" ]; then return 0; fi
  # Automatic slicing, when the stick carries it: the image pinned by its ID in slicer.txt, and OrcaSlicer
  STAR=$FROM/slicer/printfarm-slicer-$SV-$ARCH.tar
  SPIN=$(sed -n "s/^SLICER_IMAGE_ID_$ARCH=//p" "$BUNDLE/slicer.txt")
  set -- $(sed -n "s/^APPIMAGE_$ARCH=//p" "$BUNDLE/slicer.txt")
  APPNAME=${1:-} APPSUM=${3:-}
  case "$APPNAME" in */*|.*|*..*) APPNAME= ;; esac
  [ -f "$STAR" ] && [ -n "$SPIN" ] && [ -n "$APPNAME" ] && [ -f "$FROM/third-party/$APPNAME" ] || {
    note "The stick has no slicer for $ARCH. To add automatic slicing later, rerun the installer with --add slicing."
    return 0; }
  STXT=${STAR%.tar}.txt
  SSUM=$(sed -n 's/^SHA256: \([0-9a-f]*\) .*/\1/p' "$STXT" 2>/dev/null)
  if [ -z "$SSUM" ] || [ "$(sha "$STAR")" != "$SSUM" ] || [ "$(sha "$FROM/third-party/$APPNAME")" != "$APPSUM" ]; then
    note "Automatic slicing on the USB stick is damaged, so it was not added. printfarm is installed without it."
    return 0
  fi
  $DOCKER load -i "$STAR" >/dev/null || { note "Could not load the slicer. printfarm is installed without it."; return 0; }
  if ! is_pinned "$SIMAGE" "$SPIN"; then
    $DOCKER image rm "$SIMAGE" >/dev/null 2>&1 || true
    note "The slicer on the USB stick does not match this printfarm version. Automatic slicing was skipped."
    return 0
  fi
  mkdir -p slicer-data
  cp "$FROM/third-party/$APPNAME" "slicer-data/$APPNAME"
  { grep -v '^PRINTFARM_SLICER_URL=\|^PRINTFARM_SLICER_KEY=' printfarm.env || true; } > printfarm.env.part
  [ -z "$(tail -c 1 printfarm.env.part)" ] || echo >> printfarm.env.part
  echo "PRINTFARM_SLICER_URL=http://slicer:8091" >> printfarm.env.part
  printf 'PRINTFARM_SLICER_KEY=%s\n' "$(head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n')" >> printfarm.env.part
  chmod 600 printfarm.env.part
  mv printfarm.env.part printfarm.env
  PROFILES=$(sed -n 's/^COMPOSE_PROFILES=//p' .env 2>/dev/null | tail -n 1)
  case ",$PROFILES," in *,slicer,*) ;; *)
    { grep -v '^COMPOSE_PROFILES=' .env 2>/dev/null || true; echo "COMPOSE_PROFILES=${PROFILES:+$PROFILES,}slicer"; } > .env.part
    mv .env.part .env ;;
  esac
  SLICER_ADDED=yes
  note "Automatic slicing is added from the USB stick (slicer $SV)."
}

main() {
  case "$PORT" in ''|*[!0-9]*) fail "PRINTFARM_HOST_PORT must be a number, for example 8000." ;; esac
  command -v curl >/dev/null 2>&1 || fail "This needs the program curl, and it is not on this machine." \
    "On Ubuntu and Debian: sudo apt install curl"

  step "Checking Docker"
  command -v docker >/dev/null 2>&1 || fail "Docker is not installed on this machine." \
    "Install it first: https://docs.docker.com/get-started/get-docker/" \
    "Then paste the same line again."
  DOCKER=docker DSHOW=docker   # DSHOW is what a person types
  if ! docker info >/dev/null 2>&1; then
    if [ "$(uname -s)" = Linux ] && command -v sudo >/dev/null 2>&1 && sudo docker info >/dev/null 2>&1; then
      # sudo drops the environment: the administrator's password is passed on by name (Kvalitet L2)
      DOCKER="sudo --preserve-env=PRINTFARM_ADMIN_PASSWORD docker" DSHOW="sudo docker"
      note "Docker needs sudo for this user, so sudo is used."
    else
      fail "Docker is installed, but it does not answer." \
        "On a Mac or in Windows: start Docker Desktop and wait until it says it is running." \
        "On Linux: sudo systemctl start docker"
    fi
  fi
  case "$($DOCKER info --format '{{.OperatingSystem}}' 2>/dev/null)" in *"Docker Desktop"*) DESKTOP=yes ;; esac
  VERSION=$($DOCKER compose version --short 2>/dev/null | sed 's/^v//') || VERSION=
  [ -n "$VERSION" ] || fail "Docker Compose is missing." \
    "On Ubuntu and Debian with Docker's own packages: sudo apt install docker-compose-plugin"
  MAJOR=${VERSION%%.*}; REST=${VERSION#*.}; MINOR=${REST%%.*}
  case "$MAJOR$MINOR" in *[!0-9]*) MAJOR=0; MINOR=0 ;; esac
  if [ "$MAJOR" -lt 2 ] || { [ "$MAJOR" -eq 2 ] && [ "$MINOR" -lt 24 ]; }; then
    fail "Docker Compose $VERSION is too old. printfarm needs 2.24 or newer." "Update Docker and paste the same line again."
  fi
  note "Docker Compose $VERSION"

  [ "$ADD" != slicing ] || add_slicing
  [ -z "$ADD" ] || add_later
  step "Folder: $DIR"
  mkdir -p "$DIR"
  cd "$DIR"
  # Never take over a printfarm that is installed another way or in another folder. The app's own image line
  # decides: the files' compose.yaml names the slicer on ghcr.io too, so "ghcr.io/graabror/printfarm" alone is
  # not enough (quality review of the install methods, M1).
  if [ -f compose.yaml ] && ! grep -Eq '^[[:space:]]*image:[[:space:]]*"?ghcr\.io/graabror/printfarm:' compose.yaml; then
    fail "There is a printfarm in $DIR already, installed from files." \
      "It is updated under Settings > Update in the app, not with this line." \
      "To install a second one beside it, choose another folder and port with PRINTFARM_DIR and PRINTFARM_HOST_PORT."
  fi
  PROJECT=${COMPOSE_PROJECT_NAME:-printfarm}
  ELSEWHERE=$($DOCKER ps -a --filter "label=com.docker.compose.project=$PROJECT" \
    --format '{{.Label "com.docker.compose.project.working_dir"}}' 2>/dev/null | head -n 1)
  if [ -n "$ELSEWHERE" ] && [ "$ELSEWHERE" != "$(pwd)" ] && [ "$ELSEWHERE" != "$(pwd -P)" ]; then
    fail "Docker already runs a printfarm from another folder: $ELSEWHERE" \
      "This line would replace it, so nothing was done." \
      "To update that one, use PRINTFARM_DIR=$ELSEWHERE, or Settings > Update in the app if it was installed from files."
  fi
  mkdir -p data
  # A port set in .env stays when none is given here, and the health check uses it (Kvalitet 2 L1); the last
  # PRINTFARM_HOST_PORT line counts, as for Docker Compose, and one that is not a number stops the run here.
  if [ -z "${PRINTFARM_HOST_PORT:-}" ]; then
    P=$(sed -n 's/^PRINTFARM_HOST_PORT=//p' .env 2>/dev/null | tail -n 1)
    case "$P" in
      '') ;;
      *[!0-9]*) fail "PRINTFARM_HOST_PORT in .env is not a number: $P." "Correct it and run this again." "Nothing was changed." ;;
      *) PORT=$P ;;
    esac
  fi
  # .env is kept as it was until the new image is in place: fail puts it back (Kvalitet 2 L1).
  ENV_KEEP= OLD_TAG_GONE=
  if [ -f .env ]; then
    cp .env .env.before-install; ENV_KEEP="$(pwd)/.env.before-install"
    trap 'restore_env; exit 130' INT TERM HUP
  fi
  # A version hold (PRINTFARM_TAG) this run was not given is taken out (operator 2026-12-22), so the newest is
  # fetched; env_done names it once the image is in place.
  OLD_TAG=$(sed -n 's/^PRINTFARM_TAG=//p' .env 2>/dev/null | tail -n 1)
  if [ -n "$OLD_TAG" ] && { [ -n "$FROM" ] || [ -z "${PRINTFARM_TAG:-}" ]; }; then
    { grep -v '^PRINTFARM_TAG=' .env || true; } > .env.part
    mv .env.part .env
    OLD_TAG_GONE=$OLD_TAG
  fi
  # A new install is one without printfarm.env: only then is the login asked, before anything is fetched.
  if [ ! -f printfarm.env ]; then ask_login; [ -n "$FROM" ] || ask_addons; fi
  [ -z "$FROM" ] || stick_files
  FETCHED_COMPOSE=no
  for f in compose.yaml printfarm.env slicer.version; do
    [ -z "$FROM" ] || break
    # slicer.version: the pin of the slicer this compose.yaml names, for --add slicing later. It goes with
    # compose.yaml: fetched, and replaced if there, only when compose.yaml is fetched new, so it is never stale.
    if [ "$f" = slicer.version ] && [ "$FETCHED_COMPOSE" = no ]; then continue; fi
    if [ -f "$f" ] && [ "$f" != slicer.version ]; then
      note "$f is here already and is left as it is."
    else
      src=$f; [ "$f" = compose.yaml ] && src=compose.ghcr.yaml
      curl -fsSL "$SOURCE/$src" -o "$f.part" || fail "Could not fetch $src." "Is this machine online? Tried: $SOURCE/$src"
      [ "$f" != compose.yaml ] || FETCHED_COMPOSE=yes
      mv "$f.part" "$f"
      note "$f fetched."
      [ "$f" != printfarm.env ] || new_env
    fi
  done
  # Before 1.0.16 compose.yaml published the port on IPv6 as well, where Docker hands connections on from its own
  # gateway, a local address (security review 2026-12-10, M3). The line as it was shipped becomes IPv4 only; a line
  # someone changed is left alone.
  OLD_PORT_LINE='^[[:space:]]*-[[:space:]]*"(\$\{PRINTFARM_HOST_PORT:-8000\}|8000):8000"[[:space:]]*$'
  if grep -Eq "$OLD_PORT_LINE" compose.yaml; then
    sed -E 's/^([[:space:]]*-[[:space:]]*")(\$\{PRINTFARM_HOST_PORT:-8000\}|8000):8000"[[:space:]]*$/\10.0.0.0:\2:8000"/' \
      compose.yaml > compose.yaml.part && mv compose.yaml.part compose.yaml
    note "compose.yaml: the port is now published on IPv4 only (0.0.0.0), as since 1.0.16."
  fi
  if [ -z "$FROM" ] && { [ "$PORT" != 8000 ] || [ -n "${PRINTFARM_TAG:-}" ]; }; then
    : > .env.part
    [ "$PORT" = 8000 ] || echo "PRINTFARM_HOST_PORT=$PORT" >> .env.part
    [ -z "${PRINTFARM_TAG:-}" ] || echo "PRINTFARM_TAG=$PRINTFARM_TAG" >> .env.part
    if [ -f .env ]; then grep -v '^PRINTFARM_HOST_PORT=\|^PRINTFARM_TAG=' .env >> .env.part || true; fi
    mv .env.part .env
  fi
  # On Linux the app in the container is user 10001 and must own the data folder. Docker Desktop (Mac)
  # handles the owner itself.
  if [ "$(uname -s)" = Linux ]; then
    OWNER=$(stat -c %u data 2>/dev/null || echo "")
    if [ "$OWNER" != "$UID_IN_IMAGE" ]; then
      note "Giving the data folder to the app's user (asks for your password if sudo needs it)."
      if [ "$(id -u)" = 0 ]; then chown "$UID_IN_IMAGE:$UID_IN_IMAGE" data
      else sudo chown "$UID_IN_IMAGE:$UID_IN_IMAGE" data || fail "Could not change the owner of $DIR/data." \
        "Run: sudo chown $UID_IN_IMAGE:$UID_IN_IMAGE $DIR/data   and paste the line again."
      fi
    fi
  fi

  if [ -n "$FROM" ]; then
    stick_images
    env_done
    stick_extras
  else
    step "Fetching printfarm"
    $DOCKER compose pull printfarm || fail "Could not fetch the image from ghcr.io." "Is this machine online?"
    env_done
    net_extras
  fi

  step "Starting printfarm"
  [ "${SLICER_ADDED:-}" != yes ] || $DOCKER compose up -d slicer || note "The slicer did not start. See: cd $DIR && $DSHOW compose logs slicer"
  if [ "${ORCA_DONE:-}" = yes ]; then
    $DOCKER compose up -d orca-gui orca-gate || note "The full OrcaSlicer did not start. See: cd $DIR && $DSHOW compose logs orca-gui"
  fi
  $DOCKER compose up -d printfarm || fail "printfarm did not start." \
    "If the message above says the port is in use, choose another, for example:" \
    "curl -fsSL $SOURCE/install-docker.sh | PRINTFARM_HOST_PORT=8080 sh"
  OK=no
  i=0
  while [ "$i" -lt 60 ]; do
    if curl -fs "http://127.0.0.1:$PORT/healthz" >/dev/null 2>&1; then OK=yes; break; fi
    i=$((i + 1)); sleep 2
  done
  [ "$OK" = yes ] || fail "printfarm was started, but did not answer within two minutes." \
    "See what it says: cd $DIR && $DSHOW compose logs --tail 50 printfarm"

  # A first run that stopped after printfarm.env was written (the port in use, say) leaves no administrator; the
  # next run is then not a new install by printfarm.env alone. The app says whether there is one (Kvalitet L1).
  HAS_ADMIN=unknown
  if [ -z "$LOGIN" ]; then
    LOGIN=$(sed -n 's/^PRINTFARM_REQUIRE_LOGIN=//p' printfarm.env 2>/dev/null | tail -n 1)
    case "$LOGIN" in off|remote|all) ;; *) LOGIN= ;; esac
  fi
  if [ -n "$LOGIN" ] && [ "$LOGIN" != off ]; then
    RC=0
    $DOCKER compose exec -T printfarm printfarm has-admin >/dev/null 2>&1 || RC=$?
    case $RC in
      0) HAS_ADMIN=yes ;;
      1) HAS_ADMIN=no
         if [ -z "$ADMIN" ]; then
           step "printfarm has no administrator yet"
           ask_admin_name; keep_admin
         fi ;;
    esac
  fi
  if [ -n "$ADMIN" ] && [ "$HAS_ADMIN" != yes ]; then
    if [ -n "${PRINTFARM_ADMIN_PASSWORD:-}" ]; then
      step "Making the administrator \"$ADMIN\""
      $DOCKER compose exec -T -e PRINTFARM_ADMIN_PASSWORD printfarm printfarm create-admin --username "$ADMIN" && ADMIN_OK=yes
    elif [ "$HAVE_TTY" = yes ]; then
      step "Making the administrator \"$ADMIN\""
      note "Choose a password of at least 10 characters. Nothing is shown while you type."
      tries=0
      while [ "$tries" -lt 3 ]; do
        if $DOCKER compose exec printfarm printfarm create-admin --username "$ADMIN" < /dev/tty; then ADMIN_OK=yes; break; fi
        tries=$((tries + 1))
        [ "$tries" -lt 3 ] && note "Try again."
      done
    fi
  fi

  ADDR=
  if [ "$(uname -s)" = Darwin ]; then
    for n in en0 en1; do ADDR=$(ipconfig getifaddr "$n" 2>/dev/null || true); [ -z "$ADDR" ] || break; done
  else
    ADDR=$(ip -4 route get 1.1.1.1 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p' | head -n 1)
  fi
  setup_helper
  step "printfarm is running"
  note "On this machine:         http://localhost:$PORT"
  [ -z "$ADDR" ] || note "From other devices:      http://$ADDR:$PORT"
  login_result
  note "Open the address above. Go to Settings › Printers to add printers."
  note "Everything is in $DIR. Your data is in $DIR/data: keep it."
}

# What the installation said goes on the screen and, at the end, into install-log.txt in printfarm's folder, so that
# it can be read afterwards (install test 2026-12-20: "where do I find the log for what was installed?"). Passwords
# are never shown, so never in it; the machine's address on the network is left out.
LOGDIR=$(mktemp -d "${TMPDIR:-/tmp}/printfarm-install.XXXXXX" 2>/dev/null) || LOGDIR=
if [ -n "$LOGDIR" ]; then
  # A stop with Ctrl-C (dash and ksh too) never leaves the unfiltered log or the administrator's name behind
  trap 'rm -rf "$LOGDIR"' EXIT; trap 'exit 130' INT TERM HUP
  # What goes to the screen stays where it went: the output on stdout, the messages of a stop on stderr
  { { ( main "$@" ); echo "$?" > "$LOGDIR/rc"; } 2>&1 1>&3 3>&- | tee -a "$LOGDIR/log" >&2; } 3>&1 | tee -a "$LOGDIR/log"
  RC=$(cat "$LOGDIR/rc" 2>/dev/null || echo 1)
  if [ -d "$DIR" ] && {
    echo "=== printfarm install-docker.sh, $(date '+%Y-%m-%d %H:%M'), on $(uname -s), ended with $RC"
    # Without the user's name: the home folder as ~ (in paths and in Docker's messages), and no administrator's name
    # Docker Desktop writes the home folder its own way (/run/desktop/mnt/host/c/Users/<name>/...), so the folder's
    # last part is also replaced where it stands as /Users/<name> or /home/<name>. The administrator's name is replaced,
    # not its lines dropped, so the log still shows whether one was made.
    PF_ADMIN=$(cat "$LOGDIR/admin" 2>/dev/null || true) awk '
      function swap(s, x, y,   i, out) {
        out = ""
        while ((i = index(s, x)) > 0) { out = out substr(s, 1, i - 1) y; s = substr(s, i + length(x)) }
        return out s
      }
      function ends(c) { return c !~ /[A-Za-z0-9_-]/ }  # anything that cannot be part of a name, or the end
      # the home folder where it stands as a whole path: not inside a longer one, nor after a drive (C:, Docker Desktop)
      function home(s, x,   i, b4, out) {
        out = ""
        while ((i = index(s, x)) > 0) {
          b4 = substr(s, i - 1, 1)
          out = out substr(s, 1, i - 1) ((b4 !~ /[A-Za-z0-9_.:-]/ && ends(substr(s, i + length(x), 1))) ? "~" : x)
          s = substr(s, i + length(x))
        }
        return out s
      }
      function seg(s, pre, name,   p, i, out) {
        p = pre name; out = ""
        while ((i = index(s, p)) > 0) {
          out = out substr(s, 1, i - 1) pre (ends(substr(s, i + length(p), 1)) ? "~" : name)
          s = substr(s, i + length(p))
        }
        return out s
      }
      BEGIN { h = ENVIRON["HOME"]; a = ENVIRON["PF_ADMIN"]; b = h; sub(/.*\//, "", b) }
      /From other devices:/ { next }
      {
        if (length(h) > 1) $0 = home($0, h)
        if (b != "") { $0 = seg($0, "/Users/", b); $0 = seg($0, "/home/", b) }
        if (a != "") { $0 = swap($0, "\"" a "\"", "[name left out]"); $0 = swap($0, "Administrator: " a " ", "Administrator: [name left out] ") }
        print
      }' "$LOGDIR/log"
    echo
  } >> "$DIR/install-log.txt" 2>/dev/null; then
    printf '    The log of this installation: %s\n' "$DIR/install-log.txt"
  fi
  rm -rf "$LOGDIR"
  exit "$RC"
fi
main "$@"
