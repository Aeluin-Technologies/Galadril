#!/usr/bin/env bash
# Run in a disposable Linux checkout. Only a public synthetic GOL projection
# crosses into the dedicated native executor. Supply one trial per process.
set -euo pipefail
umask 077
root=$(mktemp -d)
export GALADRIL_RENDER_DIR="$root/render"
mkdir "$GALADRIL_RENDER_DIR" "$root/render-motion"
input=tests/e2e/law_document/render-input.json
cleanup() {
    touch "$root/end"
    if [[ -n ${renderer:-} ]]; then wait "$renderer" || true; fi
    for job in "$GALADRIL_RENDER_DIR" "$root/render-motion"; do
        if [[ -f "$job/owned" ]] && cmp -s "$input" "$job/request.json"; then rm -- "$input"; fi
    done
    if [[ -d "$root/compiler-base" ]]; then
        bazel --output_base="$root/compiler-base" shutdown >/dev/null 2>&1 || true
        find "$root/compiler-base" -type d -exec chmod u+w {} +
    fi
    rm -rf -- "$root"
}
trap cleanup EXIT

# Only an explicitly forwarded compiler spool enables preparation. Build
# tools while the client works, before copying any projection into the tree.
target=//tests/e2e/law_document:dedicated_render_test
compiler=(bazel --output_base="$root/compiler-base")
options=(--symlink_prefix=/ --config=ci --config=release --config=ci-test
    --color=no --curses=no --noannounce_rc --noshow_progress)
prepare() {
    local argument requested=false
    for argument in "$@"; do
        case "$argument" in
            --test_env=GALADRIL_RENDER_DIR) requested=true ;;
            --distdir=/*) options+=("$argument") ;;
        esac
    done
    if [[ "$requested" == true ]]; then
        if ! "${compiler[@]}" build "${options[@]}" "$target"; then
            touch "$GALADRIL_RENDER_DIR/failed"
            return 1
        fi
        touch "$root/prepared"
    fi
}

render() {
    local job="$1"
    trap 'touch "$job/failed"' ERR
    while [[ ! -s "$job/request.json" ]]; do
        if [[ -f "$root/end" ]]; then return 0; fi
        sleep 0.5
    done

    (set -C; cat "$job/request.json" > "$input")
    touch "$job/owned"
    "${compiler[@]}" test "${options[@]}" --strategy=TestRunner=remote \
        --remote_download_regex='.*dedicated_render_test/test.outputs.*' \
        --test_output=summary "$target"
    local output="$root/compiler-base/execroot/_main/bazel-out/k8-opt/testlogs/tests/e2e/law_document/dedicated_render_test/test.outputs"
    local file
    for file in render.json requete.pdf; do
        if [[ -f "$output/outputs.zip" ]]; then
            unzip -p "$output/outputs.zip" "$file" > "$job/$file"
        else
            cp "$output/$file" "$job/$file"
        fi
    done
    cmp -s "$input" "$job/request.json"
    rm -- "$input" "$job/owned"
    touch "$job/done"
}

if [[ -e "$input" || -L "$input" ]]; then
    echo "Expected a clean compiler checkout" >&2
    exit 1
fi

(
    prepare "$@"
    render "$GALADRIL_RENDER_DIR"
    render "$root/render-motion"
) &
renderer=$!
"$@"
touch "$root/end"
wait "$renderer"
renderer=
