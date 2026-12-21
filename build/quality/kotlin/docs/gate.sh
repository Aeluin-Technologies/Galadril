#!/usr/bin/env bash
set -euo pipefail

dokka="$1"
plugins="$2"
classpath="${3// /;}"
shift 3
if (( $# == 0 )); then
    echo "Dokka requires at least one Kotlin source" >&2
    exit 1
fi

# Copy only declared inputs. A runfiles directory can contain unrelated fixtures.
sources="$(mktemp -d "$TEST_TMPDIR/sources.XXXXXXXX")"
for file in "$@"; do
    mkdir -p "$sources/$(dirname "$file")"
    cp "$file" "$sources/$file"
done

output="$TEST_UNDECLARED_OUTPUTS_DIR/dokka"
mkdir -p "$output"
"$dokka" -moduleName intake-kotlin -offlineMode -failOnWarning -suppressInheritedMembers \
    -pluginsClasspath "$plugins" -outputDir "$output" \
    -sourceSet "-src $sources -classpath $classpath -noStdlibLink -noJdkLink -documentedVisibilities PUBLIC -reportUndocumented"

test -s "$output/index.html"
mapfile -t manifests < <(find "$output" -name package-list -type f -size +0c)
[[ ${#manifests[@]} == 1 ]] || { find "$output" -maxdepth 2 -type f; exit 1; }
