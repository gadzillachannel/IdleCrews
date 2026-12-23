#!/bin/bash
# Zero-install macOS launcher (works on 2019 Intel Mac & Apple Silicon, Python 3.9+!)
set -e

# Resolve symlinks so double-clicking a Desktop alias/symlink still finds the IdleCrews folder
CDPATH=''
SOURCE="$0"
while [ -L "$SOURCE" ]; do
  DIR="$(CDPATH='' cd -P "$(dirname "$SOURCE")" && pwd)"
  SOURCE="$(readlink "$SOURCE")"
  case "$SOURCE" in
    /*) ;;
    *) SOURCE="$DIR/$SOURCE" ;;
  esac
done
APP_DIR="$(CDPATH='' cd -P "$(dirname "$SOURCE")" && pwd)"
cd "$APP_DIR" || exit 1

# Preserve user PATH priority (pyenv/conda/nvm/custom shims) while appending standard macOS Python fallback dirs
export PATH="$PATH:/opt/homebrew/bin:/usr/local/bin:/Library/Frameworks/Python.framework/Versions/Current/bin"
export PYTHONUTF8=1
export PYTHONPATH="$PWD/src${PYTHONPATH:+:$PYTHONPATH}"

# Locate a real Python 3.9+ honoring user PATH first, without triggering Apple's /usr/bin/python3 Xcode CLT popup stub
PY_BIN=""
for cand in \
  "$(command -v python3 2>/dev/null || true)" \
  /opt/homebrew/bin/python3 \
  /opt/homebrew/opt/python@3.*/bin/python3.* \
  /usr/local/bin/python3 \
  /usr/local/opt/python@3.*/bin/python3.* \
  /Library/Frameworks/Python.framework/Versions/Current/bin/python3 \
  /Library/Frameworks/Python.framework/Versions/3.*/bin/python3; do
  [ -n "$cand" ] && [ -x "$cand" ] || continue
  case "$(basename "$cand")" in
    *-config) continue ;;
  esac
  if [ "$cand" = "/usr/bin/python3" ]; then
    if ! xcode-select -p >/dev/null 2>&1; then
      continue
    fi
  fi
  if "$cand" -c "import sys; raise SystemExit(0 if sys.version_info >= (3,9) else 1)" >/dev/null 2>&1; then
    PY_BIN="$cand"
    break
  fi
done

if [ -z "$PY_BIN" ]; then
  echo "IdleCrews requires Python 3.9 or newer."
  echo "Install from https://www.python.org/downloads/ or run: brew install python"
  echo "Tip: For the native 0-TCC floating macOS overlay, run: brew install gadzillachannel/tap/idlecrews"
  read -r -p "Press Enter to close..." _
  exit 1
fi

echo "Tip: For the native floating macOS overlay (zero privacy prompts), install via Homebrew: brew install gadzillachannel/tap/idlecrews"
set +e
"$PY_BIN" -m idlecrews "$@"
RC=$?
if [ "$RC" -ne 0 ]; then
  echo ""
  read -r -p "IdleCrews exited with code $RC. Press Enter to close..." _
fi
exit "$RC"
