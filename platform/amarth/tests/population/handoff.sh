#!/bin/bash
# Reproduce the upstream producer's own scientific profile on the RBE worker.
set -euo pipefail

export PATH=/usr/local/cargo/bin:/usr/local/bin:/usr/bin:/bin
export RUSTUP_HOME=/usr/local/rustup
export CARGO_HOME="$TEST_TMPDIR/cargo"
export CARGO_TARGET_DIR="$TEST_TMPDIR/target"
export CARGO_PROFILE_DEV_DEBUG=0 CARGO_INCREMENTAL=0 CARGO_BUILD_JOBS=6
export RUSTFLAGS="-D warnings"

root="$TEST_TMPDIR/producer"
mkdir "$root" "$root/gol-source"
tar xzf "$1" --strip-components=1 -C "$root"
tar xzf "$2" --strip-components=1 -C "$root/gol-source"
cd "$root"
rustc --version
cargo --version
exec cargo test --locked --manifest-path qualification/gol/Cargo.toml --test exchange -- --nocapture
