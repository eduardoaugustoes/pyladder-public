#!/usr/bin/env bash
# Build PyLadder and install it to /Applications in ONE step -- so the app you
# open is always the app you just built. The bundle is assembled by dropping the
# freshly-built release binary into the tracked PyLadder.app template, copying it
# to /Applications, and ad-hoc re-signing (the bundle id is code-signed, so macOS
# refuses to launch an unsigned replacement). Relaunches the installed copy.
#
# Why this exists: "build" was a 4-step hand dance (swift build -> cp into bundle
# -> cp to /Applications -> codesign). Doing one and opening another left a stale
# app with the old UI. One command removes that footgun.
#
#   Usage:  ./install.sh          # build, install, relaunch
#           ./install.sh --no-run # build + install, don't relaunch
set -euo pipefail

cd "$(dirname "$0")"
APP_NAME="PyLadder"
TEMPLATE="${APP_NAME}.app"
INSTALLED="/Applications/${APP_NAME}.app"

echo "[1/6] Building release..."
swift build -c release
BIN="$(swift build -c release --show-bin-path)/${APP_NAME}App"
[ -f "${BIN}" ] || { echo "FAIL: built binary not found at ${BIN}"; exit 1; }

echo "[2/6] Refreshing bundle binary..."
# MacOS/ holds only the built binary, which is gitignored -- so git cannot carry
# the directory and a fresh clone arrives without it. Create it rather than
# failing the copy.
mkdir -p "${TEMPLATE}/Contents/MacOS"
cp "${BIN}" "${TEMPLATE}/Contents/MacOS/${APP_NAME}"

echo "[3/6] Stopping any running instance..."
pkill -f "MacOS/${APP_NAME}" 2>/dev/null || true
pkill -f "${APP_NAME}App" 2>/dev/null || true
pkill -f "pyladderd" 2>/dev/null || true
sleep 1

echo "[4/6] Installing to ${INSTALLED}..."
rm -rf "${INSTALLED}"
cp -R "${TEMPLATE}" "${INSTALLED}"

echo "[5/6] Ad-hoc re-signing..."
codesign --force --deep --sign - "${INSTALLED}" >/dev/null 2>&1

# The repo TEMPLATE (${TEMPLATE}) shares the installed app's bundle id, so
# LaunchServices can resolve a click/Launchpad launch to the template instead of
# /Applications — meaning "the app you click" was a DIFFERENT binary than the one
# you built+installed. Unregister the template and force /Applications as the
# canonical copy, so a manual launch ALWAYS opens what we just installed.
LSREG="/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister"
if [ -x "${LSREG}" ]; then
  "${LSREG}" -u "${PWD}/${TEMPLATE}" >/dev/null 2>&1 || true
  "${LSREG}" -f "${INSTALLED}" >/dev/null 2>&1 || true
fi

echo "[6/6] Installed $(ls -la "${INSTALLED}/Contents/MacOS/${APP_NAME}" | awk '{print $6, $7, $8}') build; launch target = ${INSTALLED}"

if [ "${1:-}" != "--no-run" ]; then
  echo "Launching..."
  open "${INSTALLED}"
fi
