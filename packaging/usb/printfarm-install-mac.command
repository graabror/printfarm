#!/bin/sh
# printfarm-install-mac.command: installs printfarm in Docker Desktop on this Mac, from the USB stick it is on, with
# no internet (docs/operations/install-usb.md, "Install from the stick on a Mac or Windows PC"). printfarm-stick puts it on the stick for a
# Mac or a Windows PC. Double-click it in Finder. Docker Desktop must be installed and running. It runs
# install-docker.sh from the printfarm folder on the stick with --from, and keeps the window open at the end.
HERE=$(cd "$(dirname "$0")" && pwd) || exit 1
B=$(ls -d "$HERE"/printfarm-docker-*/ 2>/dev/null | sed 's|/$||' | sort -V | tail -n 1)
if [ -z "$B" ] || [ ! -f "$B/install-docker.sh" ]; then
  echo "printfarm's files are not on this USB stick. Make it again with printfarm-stick, for a Mac or a Windows PC."
  RC=1
else
  sh "$B/install-docker.sh" --from "$HERE"
  RC=$?
fi
printf '\nPress Enter to close this window.'
read -r _ || true
exit $RC
