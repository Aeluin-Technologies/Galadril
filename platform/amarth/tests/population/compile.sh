#!/bin/bash
# Reproduce the upstream producer's own scientific profile on the RBE worker.
set -euo pipefail

stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT
export PATH=/usr/local/cargo/bin:/usr/local/bin:/usr/bin:/bin
export RUSTUP_HOME=/usr/local/rustup
export CARGO_HOME="$stage/cargo"
export CARGO_TARGET_DIR="$stage/target"
export CARGO_PROFILE_DEV_DEBUG=0 CARGO_INCREMENTAL=0 CARGO_BUILD_JOBS=6
export RUSTFLAGS="-D warnings"

root="$stage/producer"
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
cp "$6" "$tests/support/pair.rs"
cp "$7" "$tests/support/register.rs"
cp "$8" "$tests/support/triad.rs"
printf '\npub(crate) mod triad;\n' >> "$tests/support/mod.rs"
printf '\npub(crate) mod register;\n' >> "$tests/support/mod.rs"
printf '\npub(crate) mod pair;\n' >> "$tests/support/mod.rs"
printf '\nmod amarth;\n' >> "$tests/exchange.rs"

rustc --version
cargo --version
cargo test --locked --manifest-path "$root/qualification/gol/Cargo.toml" --test exchange --no-run

# A clean Cargo directory must contain exactly one executable integration test.
artifacts=()
for file in "$CARGO_TARGET_DIR"/debug/deps/exchange-*; do
    if [[ -f "$file" && -x "$file" ]]; then
        artifacts+=("$file")
    fi
done
[[ ${#artifacts[@]} == 1 ]]
install -m 755 "${artifacts[0]}" "$9"
