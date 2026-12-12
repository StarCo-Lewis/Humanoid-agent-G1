#!/usr/bin/env bash
# Native Linux launcher for the 619 G1 V5 field console (no WSL).
#   bash start_619_linux.sh                  open the workbench (no connection, no send)
#   bash start_619_linux.sh --check          offline self-check (Tk, Chinese fonts, deps, planner)
#   bash start_619_linux.sh --build-planner  optional: rebuild deps/fast-downward from source
#   bash start_619_linux.sh --smoke-test     other arguments go to field-console unchanged
# Never installs packages, compiles, connects or dispatches on a normal start.
set -u

ROOT="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"

# Interpreter: explicit FIELD_UI_PYTHON, else an active venv, else Ubuntu's system
# python3 (its python3-tk has Xft/CJK fonts; some conda Tk builds only show 'fixed').
if [ -n "${FIELD_UI_PYTHON:-}" ]; then
    PY="$FIELD_UI_PYTHON"
elif [ -n "${VIRTUAL_ENV:-}" ] && [ -x "$VIRTUAL_ENV/bin/python" ]; then
    PY="$VIRTUAL_ENV/bin/python"
elif [ -x /usr/bin/python3 ]; then
    PY=/usr/bin/python3
else
    PY="$(command -v python3 || true)"
fi
if [ -z "$PY" ] || ! command -v "$PY" >/dev/null 2>&1; then
    echo "找不到 python3。请先: sudo apt install python3 python3-tk fonts-noto-cjk" >&2
    exit 2
fi
PY="$(command -v "$PY")"

# Portable package layout: deps/ next to this script, unless already configured.
if [ -z "${V5_REPO:-}" ] && [ -d "$ROOT/deps/ha_v5_hypothesis_619" ]; then
    export V5_REPO="$ROOT/deps/ha_v5_hypothesis_619"
fi
if [ -z "${V5_HUME_ROOT:-}" ] && [ -d "$ROOT/deps/HUME-upstream" ]; then
    export V5_HUME_ROOT="$ROOT/deps/HUME-upstream"
fi
if [ -z "${V5_FAST_DOWNWARD:-}" ] && [ -f "$ROOT/deps/fast-downward/fast-downward.py" ]; then
    export V5_FAST_DOWNWARD="$ROOT/deps/fast-downward/fast-downward.py"
fi
# Paid V4 planning runs as a native child of this same interpreter (never wsl.exe).
export FIELD_WSL_PYTHON="${FIELD_WSL_PYTHON:-$PY}"
export PYTHONIOENCODING="${PYTHONIOENCODING:-utf-8}"

cd "$ROOT" || exit 2

case "${1:-}" in
    --check)
        shift
        echo "Python: $PY"
        echo "V5_REPO=${V5_REPO:-<未设置>}"
        echo "V5_HUME_ROOT=${V5_HUME_ROOT:-<未设置>}"
        echo "V5_FAST_DOWNWARD=${V5_FAST_DOWNWARD:-<未设置>}"
        exec "$PY" -B -m embodied_pipeline.ui.linux_check "$@"
        ;;
    --build-planner)
        shift
        if [ -n "${V5_FAST_DOWNWARD:-}" ]; then
            FD_DIR="$(dirname "$V5_FAST_DOWNWARD")"
        else
            FD_DIR="$ROOT/deps/fast-downward"
        fi
        if [ ! -f "$FD_DIR/build.py" ] || [ ! -d "$FD_DIR/src" ]; then
            echo "未找到 Fast Downward 源码（$FD_DIR/build.py 与 src/）" >&2
            exit 2
        fi
        for tool in cmake make g++; do
            if ! command -v "$tool" >/dev/null 2>&1; then
                echo "缺少编译工具 $tool。请先: sudo apt install cmake g++ make" >&2
                exit 2
            fi
        done
        echo "在 $FD_DIR 重新编译（release，2 线程）；现有 builds/release 会被覆盖"
        (cd "$FD_DIR" && "$PY" build.py release -j2) || exit $?
        export V5_FAST_DOWNWARD="$FD_DIR/fast-downward.py"
        exec "$PY" -B -m embodied_pipeline.ui.linux_check --planner
        ;;
esac

exec "$PY" -B -m embodied_pipeline field-console --g1-619 "$@"
