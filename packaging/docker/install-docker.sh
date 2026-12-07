#!/bin/sh
# Installs printfarm with Docker Compose on Linux or a Mac, from the images on ghcr.io
# (docs/operations/install-docker.md). One line in Terminal:
#
#   curl -fsSL https://raw.githubusercontent.com/graabror/printfarm/main/packaging/docker/install-docker.sh | sh
#
# It needs Docker with Docker Compose 2.24 or newer, and asks nothing. It makes the folder ~/printfarm, puts
# compose.yaml and printfarm.env there, fetches the image and starts printfarm on port 8000. Run again, it
# fetches the newest image and starts it; compose.yaml, printfarm.env and the data are left as they are.
#
# Other choices, set in front of "sh": PRINTFARM_DIR (the folder), PRINTFARM_HOST_PORT (the port on this
# machine) and PRINTFARM_TAG (a version instead of the newest).
# Keep it in step with install-docker.ps1.
set -eu

# PRINTFARM_INSTALL_SOURCE is for the tests, which read from a folder instead.
SOURCE=${PRINTFARM_INSTALL_SOURCE:-https://raw.githubusercontent.com/graabror/printfarm/main/packaging/docker}
DIR=${PRINTFARM_DIR:-$HOME/printfarm}
PORT=${PRINTFARM_HOST_PORT:-8000}
UID_IN_IMAGE=10001

step() { printf '\n==> %s\n' "$*"; }
note() { printf '    %s\n' "$*"; }
fail() { printf '\n!!  %s\n' "$1" >&2; shift; for l in "$@"; do printf '    %s\n' "$l" >&2; done; exit 1; }

main() {
  case "$PORT" in ''|*[!0-9]*) fail "PRINTFARM_HOST_PORT must be a number, for example 8000." ;; esac
  command -v curl >/dev/null 2>&1 || fail "This needs the program curl, and it is not on this machine." \
    "On Ubuntu and Debian: sudo apt install curl"

  step "Checking Docker"
  command -v docker >/dev/null 2>&1 || fail "Docker is not installed on this machine." \
    "Install it first: https://docs.docker.com/get-started/get-docker/" \
    "Then paste the same line again."
  DOCKER=docker
  if ! docker info >/dev/null 2>&1; then
    if [ "$(uname -s)" = Linux ] && command -v sudo >/dev/null 2>&1 && sudo docker info >/dev/null 2>&1; then
      DOCKER="sudo docker"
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

  step "Folder: $DIR"
  mkdir -p "$DIR"
  cd "$DIR"
  # Never take over a printfarm that is installed another way or in another folder.
  if [ -f compose.yaml ] && ! grep -q 'ghcr.io/graabror/printfarm' compose.yaml; then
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
  for f in compose.yaml printfarm.env; do
    if [ -f "$f" ]; then
      note "$f is here already and is left as it is."
    else
      src=$f; [ "$f" = compose.yaml ] && src=compose.ghcr.yaml
      curl -fsSL "$SOURCE/$src" -o "$f.part" || fail "Could not fetch $src." "Is this machine online? Tried: $SOURCE/$src"
      mv "$f.part" "$f"
      note "$f fetched."
    fi
  done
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
    "See what it says: cd $DIR && $DOCKER compose logs --tail 50 printfarm"

  ADDR=
  if [ "$(uname -s)" = Darwin ]; then
    for n in en0 en1; do ADDR=$(ipconfig getifaddr "$n" 2>/dev/null || true); [ -z "$ADDR" ] || break; done
  else
    ADDR=$(ip -4 route get 1.1.1.1 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p' | head -n 1)
  fi
  step "printfarm is running"
  note "On this machine:         http://localhost:$PORT"
  [ -z "$ADDR" ] || note "From other devices:      http://$ADDR:$PORT"
  note "Next: open the address and add printers under Settings > Printers."
  note "Everything is in $DIR. Your data is in $DIR/data: keep it."
}

main "$@"
