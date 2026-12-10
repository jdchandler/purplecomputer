#!/bin/bash
# Builds the Chromebook stick bundle (~190 MB of downloads) into a folder outside the repo:
# the probe, and Purple itself for the stage 1 install. Downloads already there are kept.
# Usage: scripts/chromebook/build-bundle.sh [dest]   (default ~/purple-chromebook)
# Then copy the folder to a FAT32 stick. Run steps: docs/plans/chromebook-dev-mode.md
set -euo pipefail
SRC="$(cd "$(dirname "$0")" && pwd)"
REPO="$SRC/../.."
DEST="${1:-$HOME/purple-chromebook}"
source "$REPO/scripts/voice_model.sh"
EMOJI_URL=https://github.com/googlefonts/noto-emoji/raw/main/2D/fonts/NotoColorEmoji.ttf
# Same voice and pinned hash as the golden image (festvox serves plain http only).
FLITE_VOICE=cmu_us_lnh.flitevox
FLITE_VOICE_URL=http://festvox.org/flite/packed/flite-2.3/voices/$FLITE_VOICE
FLITE_VOICE_SHA=d3fb6b1c4f781fc5c9b1ea5efdc8c46c1ce5e74cf349cd78c1fae3c0e19d7c9f
# Pinned conda-forge GCC 12.2 runtime DSOs (libstdc++ GLIBCXX_3.4.30 / libgcc_s) for ChromeOS
# glibc/libstdc++ compatibility (onnxruntime / piper).
LIBGCC_URL=https://conda.anaconda.org/conda-forge/linux-64/libgcc-ng-12.2.0-h65d4601_19.tar.bz2
LIBGCC_SHA=32c1665e07d55c9e26e5f2c6a58228d86d7fd0c7417d0b050c567a7bfd3fc798
LIBSTDCXX_URL=https://conda.anaconda.org/conda-forge/linux-64/libstdcxx-ng-12.2.0-h46fd767_19.tar.bz2
LIBSTDCXX_SHA=672d7b4184f6a50354701fe689d11d9f385efaee30e6a9342a04064963229b41
COPYING3_URL=https://raw.githubusercontent.com/gcc-mirror/gcc/releases/gcc-12.2.0/COPYING3
COPYING_RUNTIME_URL=https://raw.githubusercontent.com/gcc-mirror/gcc/releases/gcc-12.2.0/COPYING.RUNTIME
PYTHON_PATTERN='cpython-3\\.12.*x86_64-unknown-linux-gnu-install_only_stripped'

fetch() { [ -s "$1" ] || curl -fsSL -o "$1" "$2"; }

# The Quick voice. ChromeOS has no flite, and a binary linked against a newer glibc than the
# Chromebook's will not run there, so it is built static. flite's makefiles break under make -j.
build_flite() {
    local work build='./configure --with-audio=none --disable-shared LDFLAGS=-static >/dev/null && make >/dev/null'
    work="$(mktemp -d)"
    git clone -q --depth 1 https://github.com/festvox/flite.git "$work"
    if command -v nix-shell >/dev/null; then
        (cd "$work" && nix-shell -p gcc gnumake glibc.static --run "$build")
    else
        (cd "$work" && sh -c "$build")
    fi
    strip -o "$DEST/flite" "$work/bin/flite"
    rm -rf "$work"
}

fetch_gcc_runtime() {
    local work
    mkdir -p "$DEST/lib" "$DEST/licenses/gcc-runtime"
    if [ ! -s "$DEST/lib/libgcc_s.so.1" ] || [ ! -s "$DEST/lib/libstdc++.so.6" ] \
        || [ ! -s "$DEST/licenses/gcc-runtime/libgcc-runtime-exception.txt" ] \
        || [ ! -s "$DEST/licenses/gcc-runtime/libstdc++-runtime-exception.txt" ]; then
        work="$(mktemp -d)"
        curl -fsSL -o "$work/libgcc.tar.bz2" "$LIBGCC_URL"
        curl -fsSL -o "$work/libstdcxx.tar.bz2" "$LIBSTDCXX_URL"
        tar -xjf "$work/libgcc.tar.bz2" -C "$work" lib/libgcc_s.so.1 share/licenses/gcc-libs/RUNTIME.LIBRARY.EXCEPTION
        tar -xjf "$work/libstdcxx.tar.bz2" -C "$work" lib/libstdc++.so.6 share/licenses/libstdc++/RUNTIME.LIBRARY.EXCEPTION
        cp -L "$work/lib/libgcc_s.so.1" "$DEST/lib/libgcc_s.so.1"
        cp -L "$work/lib/libstdc++.so.6" "$DEST/lib/libstdc++.so.6"
        cp "$work/share/licenses/gcc-libs/RUNTIME.LIBRARY.EXCEPTION" "$DEST/licenses/gcc-runtime/libgcc-runtime-exception.txt"
        cp "$work/share/licenses/libstdc++/RUNTIME.LIBRARY.EXCEPTION" "$DEST/licenses/gcc-runtime/libstdc++-runtime-exception.txt"
        rm -rf "$work"
    fi
    echo "$LIBGCC_SHA  $DEST/lib/libgcc_s.so.1" | sha256sum -c --quiet -
    echo "$LIBSTDCXX_SHA  $DEST/lib/libstdc++.so.6" | sha256sum -c --quiet -
    fetch "$DEST/licenses/gcc-runtime/COPYING3" "$COPYING3_URL"
    fetch "$DEST/licenses/gcc-runtime/COPYING.RUNTIME" "$COPYING_RUNTIME_URL"
}

mkdir -p "$DEST/wheels" "$DEST/voice"
cp "$SRC"/*.sh "$SRC/probe.py" "$REPO/purplecomputer/kms.py" "$DEST/"
rm "$DEST/build-bundle.sh"
gcc -shared -fPIC -O2 -o "$DEST/libf128shim.so" "$SRC/f128shim.c"
tar -czf "$DEST/purple-app.tar.gz" -C "$REPO" --exclude=__pycache__ --exclude='*.purplepack' purplecomputer packs

# pygame-ce, not pygame: see the guide. Versions are pinned because `just` eats "numpy<2" as a redirect.
# evdev-binary is python-evdev prebuilt (evdev itself is sdist only); it needs glibc 2.2.5.
# rich: play_eval validates its markup with it, and without it every answer falls back to letter blocks.
(cd "$REPO" && just python -m pip download --only-binary=:all: \
    --platform manylinux2014_x86_64 --platform manylinux_2_17_x86_64 --platform manylinux_2_28_x86_64 \
    --platform manylinux1_x86_64 --python-version 3.12 --implementation cp --abi cp312 --abi none \
    -d "$DEST/wheels" pygame-ce==2.5.8 numpy==1.26.4 piper-tts==1.3.0 evdev-binary==2.0.0 rich==14.2.0)

if [ ! -s "$DEST/python-x86_64.tar.gz" ]; then
    python_url=$(gh api repos/astral-sh/python-build-standalone/releases/latest \
        --jq ".assets[] | select(.name|test(\"$PYTHON_PATTERN\")) | .browser_download_url")
    fetch "$DEST/python-x86_64.tar.gz" "$python_url"
fi
fetch "$DEST/NotoColorEmoji.ttf" "$EMOJI_URL"
fetch "$DEST/voice/$FLITE_VOICE" "$FLITE_VOICE_URL"
echo "$FLITE_VOICE_SHA  $DEST/voice/$FLITE_VOICE" | sha256sum -c --quiet -
fetch_gcc_runtime
[ -x "$DEST/flite" ] || build_flite
fetch_en_voice "$DEST/voice"
du -sh "$DEST"
