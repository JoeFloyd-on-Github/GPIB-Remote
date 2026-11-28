#!/bin/sh
# Build the helper sandbox for the GPIB-Remote server on the Pi: "gpibhelper", a MicroPython
# (unix port) without os, time, files or imports, with a _sandbox module that switches the process
# into seccomp strict mode. Device types' helper code runs in it (docs/device-type-format.md,
# Helpers). Without it, built-in types' helpers run in CPython and helper code from clients is
# refused.
#
#   deploy/build-helper-runtime.sh                       clone MicroPython v1.29.0 from GitHub
#   deploy/build-helper-runtime.sh micropython-1.29.0.tar.xz   or build from a release tarball
#                                                        (download it on a PC and copy it over)
#
# Run as the pi user (not root): it asks for sudo only to install. Takes about 10 minutes on a Pi 2.
# Installs /opt/gpibremote/helper/gpibhelper; then: sudo systemctl restart gpibremote
#
# Needs gcc and make (build-essential), and Python 3.8+ for MicroPython's build scripts: the
# server's venv Python by default, or PYTHON=/path/to/python3.
set -eu

VERSION=v1.29.0
SRC=$(cd "$(dirname "$0")/.." && pwd)
HERE=$SRC/deploy/helper-runtime
PREFIX=${PREFIX:-/opt/gpibremote/helper}
WORK=${WORK:-$HOME/build/micropython}
PY=${PYTHON:-/opt/gpibremote/venv/bin/python}

say() { echo "build-helper-runtime: $*"; }
die() { echo "build-helper-runtime: $*" >&2; exit 1; }

[ -d "$HERE/variant/gpibhelper" ] || die "$HERE/variant/gpibhelper is missing"
"$PY" -c 'import sys; sys.exit(sys.version_info < (3, 8))' 2>/dev/null \
    || die "MicroPython's build needs Python 3.8+: $PY isn't one (set PYTHON=/path/to/python3)"
[ "$(uname -s)" = Linux ] || die "the sandbox is Linux only (seccomp)"
grep -q '^Seccomp:' /proc/self/status 2>/dev/null || die "this kernel has no seccomp (CONFIG_SECCOMP)"

# ---- MicroPython source ---------------------------------------------------------------------
mkdir -p "$WORK"
if [ $# -ge 1 ]; then
    TARBALL=$(cd "$(dirname "$1")" && pwd)/$(basename "$1")
    TOP=$WORK/$(basename "$TARBALL" | sed 's/\.tar\.[a-z0-9]*$//; s/\.tgz$//')
    if [ ! -d "$TOP" ]; then
        say "unpacking $TARBALL"
        (cd "$WORK" && tar xf "$TARBALL")
    fi
else
    TOP=$WORK/micropython-$VERSION
    if [ ! -d "$TOP" ]; then
        say "cloning MicroPython $VERSION"
        git clone --depth 1 --branch "$VERSION" https://github.com/micropython/micropython "$TOP"
    fi
fi
[ -d "$TOP/ports/unix" ] || die "$TOP doesn't look like MicroPython (no ports/unix)"

# ---- Build ------------------------------------------------------------------------------------
rm -rf "$TOP/ports/unix/variants/gpibhelper"
cp -R "$HERE/variant/gpibhelper" "$TOP/ports/unix/variants/"
# The module table isn't rebuilt when the variant's module list changes, so always start clean.
rm -rf "$TOP/ports/unix/build-gpibhelper"
say "building mpy-cross"
make -C "$TOP/mpy-cross" PYTHON="$PY" -j4 >/dev/null
say "building gpibhelper"
make -C "$TOP/ports/unix" VARIANT=gpibhelper USER_C_MODULES="$HERE/cmod" PYTHON="$PY" -j4 >/dev/null
BIN=$TOP/ports/unix/build-gpibhelper/micropython
[ -x "$BIN" ] || die "the build made no $BIN"

# ---- Check: the sandbox switches on, and what it must not have is absent -----------------------
out=$("$BIN" -c 'import _sandbox; _sandbox.enter(); print("sandboxed", _sandbox.active()); _sandbox.exit(0)' </dev/null) \
    || die "the sandbox check failed (exit $?): $out"
[ "$out" = "sandboxed True" ] || die "the sandbox check printed: $out"
for m in os time select socket ffi uctypes; do
    if "$BIN" -c "import $m" </dev/null >/dev/null 2>&1; then die "module $m is importable: the variant isn't the gpibhelper one"; fi
done
# A forbidden call after enter() must kill the process (SIGKILL: exit status 137).
set +e
"$BIN" -c 'import _sandbox; _sandbox.enter(); open("/etc/hostname")' </dev/null >/dev/null 2>&1
st=$?
set -e
[ "$st" -eq 137 ] || die "a file open inside the sandbox wasn't killed (exit status $st)"
# The server's runner (server/gpibremote/helper_runner.py) must load a module and answer a call.
RUNNER=$SRC/server/gpibremote/helper_runner.py
MOD='{"source": "def f(x, ctx):\n    return x + 1\n"}'
out=$( { printf '%s\n%s' "$(printf %s "$MOD" | wc -c)" "$MOD"; echo '{"id": 1, "fn": "f", "args": [41, {}]}'; } \
    | "$BIN" -c "$(cat "$RUNNER")" 2>&1) || die "the runner failed in the sandbox (exit $?): $out"
echo "$out" | grep -q '"id": 1, "ok": true, "value": 42' || die "the runner's answer in the sandbox: $out"
say "check passed: seccomp strict mode on, no os/time/select/socket/ffi/uctypes, open() killed, runner answers"

# ---- Install ----------------------------------------------------------------------------------
sudo install -d -m 755 "$PREFIX"
sudo install -m 755 "$BIN" "$PREFIX/gpibhelper"
say "installed $PREFIX/gpibhelper (MicroPython $VERSION)"
say "now: sudo systemctl restart gpibremote   (its log then says: device helpers: sandboxed)"
