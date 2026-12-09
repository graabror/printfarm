#!/bin/sh
# printfarm-stick for macOS, to double-click in Finder (docs/operations/install-usb.md). It runs printfarm-stick.sh
# from the same folder in Terminal, and keeps the window open at the end so the result can be read.
# The first time, macOS may refuse to open it because it is not from the App Store: right-click it and choose
# Open (on newer macOS: System Settings > Privacy & Security > Open Anyway).
cd "$(dirname "$0")" || exit 1
sh ./printfarm-stick.sh
RC=$?
printf '\nPress Enter to close this window.'
read -r _ || true
exit $RC
