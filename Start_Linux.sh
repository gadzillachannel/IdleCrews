#!/usr/bin/env bash
# Zero-install Linux launcher (pure Python stdlib, Python 3.8+!)
set -e

# Resolve symlinks so symlinking into ~/.local/bin still locates the IdleCrews folder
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

export PYTHONUTF8=1
export PYTHONPATH="$PWD/src${PYTHONPATH:+:$PYTHONPATH}"

if ! command -v python3 >/dev/null 2>&1; then
  echo "IdleCrews requires Python 3.8+ (e.g. sudo apt install python3)."
  exit 1
fi

if ! python3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3,8) else 1)"; then
  echo "IdleCrews requires Python 3.8 or newer (found: $(python3 --version 2>&1))."
  exit 1
fi

exec python3 -m idlecrews "$@"
