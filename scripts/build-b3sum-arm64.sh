#!/usr/bin/env bash
# Cross-compile on Linux amd64 and exercise the resulting binary under QEMU.
set -euo pipefail
cd "$(dirname "$0")/.."
version=1.8.9
out=$(mktemp -d)
trap 'rm -rf "$out"' EXIT
docker run --rm --platform linux/amd64 \
    -e VERSION="$version" -v "$out:/out" "${BUILD_IMAGE:-rust:1.93.1-slim-bookworm}" bash -euc '
    sed -i "s|http://|https://|g" /etc/apt/sources.list.d/*.sources
    apt-get update
    apt-get install -y --no-install-recommends gcc libc6-dev gcc-aarch64-linux-gnu libc6-dev-arm64-cross qemu-user
    if ! command -v rustup >/dev/null; then
        curl -fsSL https://sh.rustup.rs -o /tmp/rustup.sh
        sh /tmp/rustup.sh -y --profile minimal --default-toolchain 1.93.1
        source "$HOME/.cargo/env"
    fi
    target=aarch64-unknown-linux-musl
    rustup target add "$target"
    export CC_aarch64_unknown_linux_musl=aarch64-linux-gnu-gcc
    export CARGO_TARGET_AARCH64_UNKNOWN_LINUX_MUSL_LINKER=aarch64-linux-gnu-gcc
    cargo install --locked --target "$target" --version "=$VERSION" --root /tmp/install b3sum
    bin=/tmp/install/bin/b3sum
    aarch64-linux-gnu-strip "$bin"
    test "$(qemu-aarch64 "$bin" --version)" = "b3sum $VERSION"
    test "$(printf abc | qemu-aarch64 "$bin" --no-names)" = 6437b3ac38465133ffb63b75273a8db548c558465d79db03fd359c6cd5bd9d85
    install -m 755 "$bin" /out/b3sum
'
install -m 755 "$out/b3sum" app/server/bin/b3sum-aarch64
