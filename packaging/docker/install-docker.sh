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
# Added later: automatic slicing, with "| sh -s -- --add slicing" after the same line (docs/operations/docker.md).
# Keep it in step with install-docker.ps1.
set -eu

ADD=
while [ $# -gt 0 ]; do
  case "$1" in
    --add) ADD=${2:-}; shift ;;
    --add=*) ADD=${1#--add=} ;;
    *) printf 'Unknown option: %s\n' "$1" >&2; exit 1 ;;
  esac
  shift
done
case "$ADD" in ''|slicing) ;; *) printf '%s\n' "--add knows one add-on: slicing (got: $ADD)." >&2; exit 1 ;; esac

# PRINTFARM_INSTALL_SOURCE is for the tests, which read from a folder instead.
SOURCE=${PRINTFARM_INSTALL_SOURCE:-https://raw.githubusercontent.com/graabror/printfarm/main/packaging/docker}
DIR=${PRINTFARM_DIR:-$HOME/printfarm}
PORT=${PRINTFARM_HOST_PORT:-8000}
UID_IN_IMAGE=10001

step() { printf '\n==> %s\n' "$*"; }
note() { printf '    %s\n' "$*"; }
fail() { printf '\n!!  %s\n' "$1" >&2; shift; for l in "$@"; do printf '    %s\n' "$l" >&2; done; exit 1; }

LOGIN= ADMIN= ADMIN_OK=no HAVE_TTY=no
# "curl ... | sh" reads the script from the pipe: the questions are read from the terminal when there is one.
( : < /dev/tty ) 2>/dev/null && HAVE_TTY=yes

ask_admin_name() {
  # Enter alone skips it: the end says how to make one later (Kvalitet round 3).
  ADMIN=${PRINTFARM_INSTALL_ADMIN:-}
  [ -z "$ADMIN" ] && [ "$HAVE_TTY" = yes ] || return 0
  while :; do
    printf '    User name for the first administrator (Enter alone: none now, make one later): '
    read -r ADMIN < /dev/tty || ADMIN=
    case "$ADMIN" in
      '') return 0 ;;
      ?|*[!A-Za-z0-9._@-]*) note "Use 2 to 64 letters, digits, dot, dash, underscore or @, without spaces." ;;
      *) return 0 ;;
    esac
  done
}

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
  if [ "$(uname -s)" != Linux ]; then
    note "On Docker Desktop every device may look like part of the local network. If printfarm can be"
    note "reached from outside your network, choose 3."
  fi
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
  [ "$LOGIN" = off ] || ask_admin_name
  case "$LOGIN" in
    off) note "Chosen: nobody logs in. Every device on the network is an administrator and can change everything." ;;
    remote) note "Chosen: login only from outside the local network." ;;
    all) note "Chosen: everyone logs in." ;;
  esac
  [ -z "$ADMIN" ] || note "The administrator \"$ADMIN\" is made at the end."
}

login_result() {
  ADMIN_CMD="cd $DIR && $DSHOW compose exec printfarm printfarm create-admin"
  case "$LOGIN" in
    off) note "Login: nobody logs in. Every device on the network can use printfarm." ;;
    remote) note "Login: only from outside the local network." ;;
    all) note "Login: everyone logs in." ;;
    *) return 0 ;;
  esac
  if [ "$ADMIN_OK" = yes ]; then
    note "Administrator: $ADMIN (with the password you chose)."
  elif [ "${HAS_ADMIN:-}" = yes ]; then
    :
  elif [ "$LOGIN" = all ]; then
    note "NOTE: no administrator was made, so nobody can log in yet. Make one: $ADMIN_CMD"
  elif [ "$LOGIN" = remote ]; then
    note "No administrator was made. To log in from outside, make one: $ADMIN_CMD"
  else
    note "No administrator was made. Settings for the whole farm need one: $ADMIN_CMD"
  fi
  # Or in the browser, with the one-time setup code (app/setup_code.py).
  [ "$ADMIN_OK" = yes ] || [ "${HAS_ADMIN:-}" = yes ] || \
    note "Or in a browser: Log in, then \"Make the first administrator\" with the code from: ${ADMIN_CMD%create-admin}setup-code"
  note "To change who must log in: PRINTFARM_REQUIRE_LOGIN in $DIR/printfarm.env, then: $DSHOW compose up -d"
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
  HAVE=$($DOCKER image inspect --format '{{.Id}}' "$SIMG" 2>/dev/null || true)
  if [ "$HAVE" = "$PIN" ] && [ "$ONPROFILE" = yes ] && grep -q '^PRINTFARM_SLICER_URL=' printfarm.env 2>/dev/null; then
    note "Automatic slicing is added already (slicer $SV). Nothing was changed."
    exit 0
  fi
  note "Adding the slicer restarts printfarm for about a minute. Prints in progress carry on at the printers."
  if [ "$HAVE" != "$PIN" ]; then
    note "Fetching the slicer image $SIMG (about 230 MB)"
    $DOCKER compose --profile slicer pull slicer || fail "Could not fetch the slicer image $SIMG from ghcr.io." \
      "Either this machine is not online, or this slicer is not published yet (just after a new version is made, it" \
      "can take a while): try again later. Nothing was changed."
    if [ "$($DOCKER image inspect --format '{{.Id}}' "$SIMG" 2>/dev/null || true)" != "$PIN" ]; then
      $DOCKER image rm "$SIMG" >/dev/null 2>&1 || true
      fail "The slicer image fetched is not the one pinned ($PIN), so it was removed again." "Nothing else was changed."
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
  note "Starting the slicer, and restarting printfarm so that it uses it"
  $DOCKER compose up -d || fail "Docker Compose could not start the slicer. See: cd $DIR && $DSHOW compose logs slicer"
  step "Automatic slicing is added"
  note "Slicer $SV (image ${PIN#sha256:}) in $DIR, with its data in $DIR/slicer-data."
  note "Added: the slicer's address and key in printfarm.env, and the slicer profile in .env."
  note "Nothing else was changed: your printers, jobs, files, users and settings are as they were."
  note "The first start of the slicer fetches OrcaSlicer from GitHub (about 200 MB), which takes a few minutes."
  note "Settings > Slicing shows when it is ready."
  exit 0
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
  VERSION=$($DOCKER compose version --short 2>/dev/null | sed 's/^v//') || VERSION=
  [ -n "$VERSION" ] || fail "Docker Compose is missing." \
    "On Ubuntu and Debian with Docker's own packages: sudo apt install docker-compose-plugin"
  MAJOR=${VERSION%%.*}; REST=${VERSION#*.}; MINOR=${REST%%.*}
  case "$MAJOR$MINOR" in *[!0-9]*) MAJOR=0; MINOR=0 ;; esac
  if [ "$MAJOR" -lt 2 ] || { [ "$MAJOR" -eq 2 ] && [ "$MINOR" -lt 24 ]; }; then
    fail "Docker Compose $VERSION is too old. printfarm needs 2.24 or newer." "Update Docker and paste the same line again."
  fi
  note "Docker Compose $VERSION"

  [ -z "$ADD" ] || add_slicing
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
  # A new install is one without printfarm.env: only then is the login asked, before anything is fetched.
  [ -f printfarm.env ] || ask_login
  FETCHED_COMPOSE=no
  for f in compose.yaml printfarm.env slicer.version; do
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
      if [ "$f" = printfarm.env ] && [ -n "$LOGIN" ]; then
        awk -v v="$LOGIN" 'BEGIN{d=0} /^PRINTFARM_REQUIRE_LOGIN=/{print "PRINTFARM_REQUIRE_LOGIN=" v; d=1; next} {print}
          END{if(!d) print "PRINTFARM_REQUIRE_LOGIN=" v}' printfarm.env > printfarm.env.part && mv printfarm.env.part printfarm.env
      fi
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
  if [ "$PORT" != 8000 ] || [ -n "${PRINTFARM_TAG:-}" ]; then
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

  step "Fetching printfarm"
  $DOCKER compose pull printfarm || fail "Could not fetch the image from ghcr.io." "Is this machine online?"

  step "Starting printfarm"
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
           ask_admin_name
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
  step "printfarm is running"
  note "On this machine:         http://localhost:$PORT"
  [ -z "$ADDR" ] || note "From other devices:      http://$ADDR:$PORT"
  login_result
  note "Next: open the address and add printers under Settings > Printers."
  note "Everything is in $DIR. Your data is in $DIR/data: keep it."
}

main "$@"
