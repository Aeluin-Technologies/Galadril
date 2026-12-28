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

# Extend only the throwaway test crate. This leaves the producer, codec,
# GOL authority, existing tests and the upstream Cargo lock intact.
tests="$root/qualification/gol/tests"
mkdir "$tests/amarth"
cp "$3" "$tests/amarth/consumer.rs"
cp "$4" "$tests/amarth/mod.rs"
cp "$5" "$tests/amarth/provider.rs"
printf '\nmod amarth;\n' >> "$tests/exchange.rs"
export AMARTH_TEST_PROVIDER="$PWD/$6"
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
cd "$root"
rustc --version
cargo --version
exec cargo test --locked --manifest-path qualification/gol/Cargo.toml --test exchange -- --nocapture
