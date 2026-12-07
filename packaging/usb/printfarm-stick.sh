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
# from its registry, without Docker, into the folder third-party/ (step I3c).
#
# Needs only what macOS and Linux come with: sh, curl, awk, sed, sort, tar, gzip and sha256sum or shasum.
# Without a keyboard: PRINTFARM_STICK_SYSTEM (ubuntu-24.04, ubuntu-26.04, debian-12, debian-13, pios or all),
# PRINTFARM_STICK_ARCH (amd64, arm64 or both), PRINTFARM_STICK_ORCA (no or yes, default no) and
# PRINTFARM_STICK_YES=1.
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

HERE=$(cd "$(dirname "$0")" && pwd)
OUT=$HERE/docker
TP=$HERE/third-party
size() { wc -c < "$1" | tr -d ' '; }
if command -v sha256sum >/dev/null 2>&1; then sha() { sha256sum "$1" | cut -d' ' -f1; }
else sha() { shasum -a 256 "$1" | cut -d' ' -f1; }; fi
command -v curl >/dev/null 2>&1 || fail "This needs the program curl, and it is not on this machine."
TTY=no
if [ -t 0 ]; then TTY=yes; fi

ask() {  # ask <highest number> <default>
  while :; do
    printf '    Type the number and press Enter (Enter alone gives %s): ' "$2"
    read -r ANSWER || ANSWER=
    [ -n "$ANSWER" ] || ANSWER=$2
    case "$ANSWER" in *[!0-9]*) ;; *) [ "$ANSWER" -ge 1 ] && [ "$ANSWER" -le "$1" ] && return 0 ;; esac
    note "Type a number from 1 to $1."
  done
}

step "printfarm-stick: a USB stick for a printfarm machine without a network"
note "Folder: $HERE"
[ -f "$HERE/printfarm-installer.sh" ] || fail "printfarm-installer.sh is not in this folder." \
  "Download it, put this file in the same folder, and run it again."
BUNDLE=
for d in "$HERE"/printfarm-docker-*/; do [ -f "${d}SHA256SUMS" ] && BUNDLE=${d%/}; done
[ -n "$BUNDLE" ] || fail "The folder printfarm-docker-<version> is not in this folder." \
  "Docker is only needed for printfarm in Docker. Download that folder too, put it here, and run this again." \
  "For the simple installation, copy printfarm-installer.sh to the USB stick as it is: it needs nothing more."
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

# --- Docker's package lists, and what to fetch ------------------------------------------------------------
WORK=$(mktemp -d "${TMPDIR:-/tmp}/printfarm-stick.XXXXXX")
trap 'rm -rf "$WORK"' EXIT
fetch() { curl -fsSL --retry 2 -o "$2" "$1"; }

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
ORCA_KB=0
ORCA_TODO=
if [ "$ORCA" = yes ]; then
  step "Reading what the full OrcaSlicer is made of, from ${REGISTRY#https://}"
  RBASE=$REGISTRY/v2/$ORCA_REPO
  # The registry says where to ask for a token in the WWW-Authenticate header of a 401. No account is needed.
  : > "$WORK/h"
  curl -sS -o /dev/null -D "$WORK/h" -H "$ACCEPT" "$RBASE/manifests/$ORCA_TAG" || fail "Could not reach ${REGISTRY#https://}."
  if grep -qi '^HTTP/[0-9.]* 401' "$WORK/h"; then
    CH=$(grep -i '^www-authenticate:' "$WORK/h" | tr -d '\r')
    REALM=$(echo "$CH" | sed -n 's/.*realm="\([^"]*\)".*/\1/p')
    SERVICE=$(echo "$CH" | sed -n 's/.*service="\([^"]*\)".*/\1/p')
    [ -n "$REALM" ] || fail "The registry asked for a login this tool does not know."
    curl -fsS -o "$WORK/token" "$REALM?service=$SERVICE&scope=repository:$ORCA_REPO:pull" || fail "Could not get a token from $REALM."
    TOKEN=$(tr -d ' \n\r\t' < "$WORK/token" | field token)
    [ -n "$TOKEN" ] || fail "The answer from $REALM had no token."
    AUTH="Authorization: Bearer $TOKEN"
  fi
  rget -H "$ACCEPT" -o "$WORK/orca.top" "$RBASE/manifests/$ORCA_TAG" || fail "Could not read $ORCA_IMAGE."
  for A in $ARCHS; do
    MDIGEST=$(flat "$WORK/orca.top" | tr '}' '\n' | grep '"os":"linux"' | grep "\"architecture\":\"$A\"" | head -n 1 | field digest)
    [ -n "$MDIGEST" ] || fail "$ORCA_IMAGE has no image for $A."
    rget -H "$ACCEPT" -o "$WORK/orca.$A.manifest" "$RBASE/manifests/$MDIGEST" || fail "Could not read the image for $A."
    [ "sha256:$(sha "$WORK/orca.$A.manifest")" = "$MDIGEST" ] || fail "The description of the image for $A does not match its checksum."
    echo "$MDIGEST" > "$WORK/orca.$A.digest"
    # One line per part: <digest> <size>. The config first, then the layers in order.
    {
      flat "$WORK/orca.$A.manifest" | sed -n 's/.*"config":{\([^}]*\)}.*/\1/p'
      echo   # sed on macOS ends its output without a line break when its input has none
      flat "$WORK/orca.$A.manifest" | sed 's/.*"layers":\[\([^]]*\)\].*/\1/' | tr '}' '\n'
    } | while read -r PART; do
      D=$(echo "$PART" | sed -n 's/.*"digest":"\(sha256:[0-9a-f]*\)".*/\1/p')
      Z=$(echo "$PART" | sed -n 's/.*"size":\([0-9]*\).*/\1/p')
      [ -n "$D" ] && echo "$D ${Z:-0}"
    done > "$WORK/orca.$A.blobs"
    [ "$(wc -l < "$WORK/orca.$A.blobs" | tr -d ' ')" -ge 2 ] || fail "Could not read the parts of the image for $A."
    KB=$(awk '{s += $2} END {printf "%d", s / 1024}' "$WORK/orca.$A.blobs")
    if [ -f "$TP/orcaslicer-$A.tar" ] && grep -q "^Manifest: $MDIGEST\$" "$TP/orcaslicer-$A.txt" 2>/dev/null; then
      note "$A: already here, and still the newest ($((KB / 1024)) MB)"
    else
      note "$A: $(($(wc -l < "$WORK/orca.$A.blobs") - 1)) layers, $((KB / 1024)) MB"
      ORCA_KB=$((ORCA_KB + KB))
      ORCA_TODO="$ORCA_TODO $A"
    fi
  done
fi

TOTAL_KB=$(awk '{s += $3} END {printf "%d", s / 1024}' "$WORK/plan")
FREE_KB=$(df -Pk "$HERE" | awk 'NR == 2 {print $4}')
COUNT=$(wc -l < "$WORK/plan" | tr -d ' ')
step "What will be fetched"
note "$COUNT files, $((TOTAL_KB / 1024)) MB in all, to the folder docker in $HERE."
[ -z "$ORCA_TODO" ] || note "The full OrcaSlicer, $((ORCA_KB / 1024)) MB, to the folder third-party. It needs twice that while it is put together."
note "Free space there: $((FREE_KB / 1024)) MB."
[ "$FREE_KB" -gt $((TOTAL_KB + ORCA_KB * 2 + 10240)) ] || fail "There is too little free space in this folder."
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
for A in $ORCA_TODO; do
  step "Fetching the full OrcaSlicer for $A"
  PARTS=$TP/orcaslicer-$A.parts
  mkdir -p "$PARTS/blobs/sha256"
  MDIGEST=$(cat "$WORK/orca.$A.digest")
  N=$(($(wc -l < "$WORK/orca.$A.blobs") - 1))
  I=0
  while read -r D Z; do
    F=$PARTS/blobs/sha256/${D#sha256:}
    if [ -f "$F" ] && [ "sha256:$(sha "$F")" = "$D" ]; then
      note "$I/$N  already here"
    else
      note "$I/$N  $((Z / 1048576)) MB"
      rget -o "$F.part" "$RBASE/blobs/$D" || fail "Could not fetch a part of OrcaSlicer. Run this again: what is fetched is kept."
      [ "sha256:$(sha "$F.part")" = "$D" ] || fail "A part of OrcaSlicer does not match its checksum. Run this again."
      mv "$F.part" "$F"
    fi
    I=$((I + 1))
  done < "$WORK/orca.$A.blobs"
  CONFIG=$(head -n 1 "$WORK/orca.$A.blobs" | cut -d' ' -f1)
  grep -q "\"architecture\": *\"$A\"" "$PARTS/blobs/sha256/${CONFIG#sha256:}" || fail "The image is not built for $A."
  cp "$WORK/orca.$A.manifest" "$PARTS/blobs/sha256/${MDIGEST#sha256:}"
  MTYPE=$(flat "$WORK/orca.$A.manifest" | sed 's/"config":.*//; s/"layers":.*//' | field mediaType)
  [ -n "$MTYPE" ] || MTYPE=application/vnd.oci.image.manifest.v1+json
  printf '{"imageLayoutVersion":"1.0.0"}' > "$PARTS/oci-layout"
  printf '{"schemaVersion":2,"mediaType":"application/vnd.oci.image.index.v1+json","manifests":[{"mediaType":"%s","digest":"%s","size":%s,"annotations":{"io.containerd.image.name":"%s","org.opencontainers.image.ref.name":"%s"},"platform":{"architecture":"%s","os":"linux"}}]}' \
    "$MTYPE" "$MDIGEST" "$(size "$WORK/orca.$A.manifest")" "$ORCA_IMAGE" "$ORCA_TAG" "$A" > "$PARTS/index.json"
  LIST=$(tail -n +2 "$WORK/orca.$A.blobs" | while read -r D Z; do printf '"blobs/sha256/%s",' "${D#sha256:}"; done)
  printf '[{"Config":"blobs/sha256/%s","RepoTags":["%s"],"Layers":[%s]}]' "${CONFIG#sha256:}" "$ORCA_IMAGE" "${LIST%,}" > "$PARTS/manifest.json"
  note "Putting the file together"
  # Plain ustar: tar on macOS otherwise adds attributes that Docker refuses.
  COPYFILE_DISABLE=1 tar --format=ustar -cf "$TP/orcaslicer-$A.tar.part" -C "$PARTS" oci-layout index.json blobs manifest.json \
    || fail "Could not write the file for OrcaSlicer."
  mv "$TP/orcaslicer-$A.tar.part" "$TP/orcaslicer-$A.tar"
  {
    echo "The full OrcaSlicer for the browser, fetched by printfarm-stick"
    echo "Image: $ORCA_IMAGE"
    echo "Manifest: $MDIGEST"
    echo "Processor: $A"
    echo "Fetched: $(date -u '+%Y-%m-%d %H:%M') UTC, from ${REGISTRY#https://}"
    echo "SHA256: $(sha "$TP/orcaslicer-$A.tar")  orcaslicer-$A.tar"
    echo "Load it with: docker load -i orcaslicer-$A.tar"
    echo
    echo "The image is LinuxServer.io's (its packaging is GPL-3.0) with OrcaSlicer (AGPL-3.0) inside."
    echo "It is their file, fetched by you from its source. printfarm does not distribute it."
  } > "$TP/orcaslicer-$A.txt"
  rm -rf "${TP:?}/orcaslicer-$A.parts"
  note "Done: third-party/orcaslicer-$A.tar ($(($(size "$TP/orcaslicer-$A.tar") / 1048576)) MB)"
done

step "Done"
note "Copy everything in this folder to the USB stick:"
if [ -d "$TP" ]; then note "    printfarm-installer.sh, $(basename "$BUNDLE"), docker and third-party"
else note "    printfarm-installer.sh, $(basename "$BUNDLE") and docker"; fi
note "On the printfarm machine, run printfarm-installer.sh as the guide says and choose \"With Docker\"."
note "The installer checks Docker's signature, and that the machine has what Docker needs, before it installs."
