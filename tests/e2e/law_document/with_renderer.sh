#!/usr/bin/env bash
# Run in a disposable Linux checkout. Only a public synthetic GOL projection
# crosses into the dedicated native executor. Supply one trial per process.
set -euo pipefail
umask 077
root=$(mktemp -d)
export GALADRIL_RENDER_DIR="$root/render"
mkdir "$GALADRIL_RENDER_DIR"
input=tests/e2e/law_document/render-input.json
cleanup() {
    touch "$root/end"
    if [[ -n ${renderer:-} ]]; then wait "$renderer" || true; fi
    if [[ -f "$root/owned" ]] && cmp -s "$input" "$GALADRIL_RENDER_DIR/request.json"; then rm -- "$input"; fi
    if [[ -d "$root/compiler-base" ]]; then
        bazel --output_base="$root/compiler-base" shutdown >/dev/null 2>&1 || true
        find "$root/compiler-base" -type d -exec chmod u+w {} +
    fi
    rm -rf -- "$root"
}
trap cleanup EXIT

render() {
    trap 'touch "$GALADRIL_RENDER_DIR/failed"' ERR
    while [[ ! -s "$GALADRIL_RENDER_DIR/request.json" ]]; do
        if [[ -f "$root/end" ]]; then return 0; fi
        sleep 0.5
    done

    (set -C; cat "$GALADRIL_RENDER_DIR/request.json" > "$input")
    touch "$root/owned"
    bazel --output_base="$root/compiler-base" test --symlink_prefix=/ \
        --config=ci --config=release --config=ci-test --strategy=TestRunner=remote \
        --remote_download_regex='.*dedicated_render_test/test.outputs.*' \
        --test_output=summary --color=no --curses=no --noannounce_rc \
        //tests/e2e/law_document:dedicated_render_test
    local output="$root/compiler-base/execroot/_main/bazel-out/k8-opt/testlogs/tests/e2e/law_document/dedicated_render_test/test.outputs"
    local file
    for file in render.json requete.pdf; do
        if [[ -f "$output/outputs.zip" ]]; then
            unzip -p "$output/outputs.zip" "$file" > "$GALADRIL_RENDER_DIR/$file"
        else
            cp "$output/$file" "$GALADRIL_RENDER_DIR/$file"
        fi
    done
    touch "$GALADRIL_RENDER_DIR/done"
}

render &
renderer=$!
"$@"
