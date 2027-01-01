#!/usr/bin/env bash
# Exercise the wrapper's two one-shot spools without a real build or any court data.
set -euo pipefail
wrapper="$PWD/tests/e2e/law_document/with_renderer.sh"
work=$(mktemp -d "${TEST_TMPDIR:-/tmp}/renderer.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
cd "$work"
mkdir -p bin dist tests/e2e/law_document
export PATH="$work/bin:$PATH"
export input=tests/e2e/law_document/render-input.json
cat >bin/bazel <<'DRIVER'
#!/usr/bin/env bash
set -euo pipefail
base=${1#--output_base=}
if [[ "$2" != shutdown ]]; then
    [[ " $* " == *" --distdir=$PWD/dist "* ]]
    [[ " $* " != *" --test_env="* ]]
fi
case "$2" in
    build)
        test ! -e "$input"
        mkdir -p "$base"
        echo build >>events
        if [[ -f refuse ]]; then exit 1; fi
        touch ready
        ;;
    test)
        test -f "$input"
        [[ " $* " == *" --strategy=TestRunner=remote "* ]]
        [[ " $* " == *" //tests/e2e/law_document:dedicated_render_test "* ]]
        cat "$input" >>events
        out="$base/execroot/_main/bazel-out/k8-opt/testlogs/tests/e2e/law_document/dedicated_render_test/test.outputs"
        mkdir -p "$out"
        cp "$input" "$out/render.json"
        cp "$input" "$out/requete.pdf"
        ;;
    shutdown) ;;
    *) exit 1 ;;
esac
DRIVER
chmod +x bin/bazel
cat >client <<'CLIENT'
#!/usr/bin/env bash
set -euo pipefail
await_file() {
    for _ in {1..100}; do
        if [[ -f "$1" ]]; then return; fi
        sleep 0.05
    done
    echo "Missing marker ${1##*/}" >&2
    exit 1
}
if [[ -f refuse ]]; then
    await_file "$GALADRIL_RENDER_DIR/failed"
    exit 0
fi
await_file ready
test ! -e "$input"
for name in render render-motion; do
    job="$(dirname "$GALADRIL_RENDER_DIR")/$name"
    test -z "$(ls -A "$job")"
    printf '%s\n' "$name" >"$job/staging"
    mv "$job/staging" "$job/request.json"
    await_file "$job/done"
    cmp "$job/request.json" "$job/requete.pdf"
    test ! -e "$input"
done
CLIENT

bash "$wrapper" true
test ! -e events
bash "$wrapper" bash client --test_env=GALADRIL_RENDER_DIR --distdir="$PWD/dist"
printf 'build\nrender\nrender-motion\n' | cmp - events
touch refuse
if bash "$wrapper" bash client --distdir="$PWD/dist" --test_env=GALADRIL_RENDER_DIR; then exit 1; fi
printf 'build\nrender\nrender-motion\nbuild\n' | cmp - events
test ! -e "$input"
touch "$input"
if bash "$wrapper" true --test_env=GALADRIL_RENDER_DIR; then exit 1; fi
test -e "$input"
