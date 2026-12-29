#!/bin/bash
# Provision an isolated, pinned Verus installation for this BuildBuddy test.
set -euo pipefail

export CARGO_HOME="$TEST_TMPDIR/cargo"
export RUSTUP_HOME="$TEST_TMPDIR/rustup"
export PATH="$CARGO_HOME/bin:/usr/local/bin:/usr/bin:/bin"
# Firecracker mounts the Bazel workspace on a separate 2 GiB volume.
verifier_root="$(mktemp -d /tmp/eskg-verus.XXXXXXXX)"
trap 'rm -rf -- "$verifier_root"' EXIT
export VERUS_BIN="$verifier_root/verus-x86-linux/verus"

version=0.2026.10.04.426d8b0
cd "$TEST_TMPDIR"
getconf GNU_LIBC_VERSION
df -h . "$verifier_root"
curl -fsSL --retry 3 'https://static.rust-lang.org/rustup/archive/1.28.2/x86_64-unknown-linux-gnu/rustup-init' -o rustup-init
echo '20a06e644b0d9bd2fbdbfd52d42540bdde820ea7df86e92e533c073da0cdd43c  rustup-init' | sha256sum -c -
install -D -m 755 rustup-init "$CARGO_HOME/bin/rustup"
rustup set auto-self-update disable
rustup toolchain install 1.98.1 --profile minimal
compiler="$(rustup which rustc)"
export PATH="${compiler%/*}:$PATH"
df -h .

curl -fsSL --retry 3 "https://github.com/verus-lang/verus/releases/download/release/$version/verus-$version-x86-linux.zip" -o verus.zip
echo '624018662868563a7bec0dd07be5e4dd0c3d61124b4b55105765884bf2d4d1a0  verus.zip' | sha256sum -c -
curl -fsSL --retry 3 'https://deb.debian.org/debian/pool/main/u/unzip/unzip_6.0-29+deb13u1_amd64.deb' -o unzip.deb
echo 'fc11f8736bdec6fc46a6864f75bce0c8206a790df37dbcab5ddb25b1bf0f58f0  unzip.deb' | sha256sum -c -
dpkg-deb --extract unzip.deb tools
tools/usr/bin/unzip -q verus.zip -d "$verifier_root"
df -h . "$verifier_root"
bash "$TEST_SRCDIR/$TEST_WORKSPACE/platform/eskg/core/proofs/verify.sh"
