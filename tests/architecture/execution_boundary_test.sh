#!/usr/bin/env bash
# Production hosts cannot bypass the private execution service.
set -euo pipefail

status=0
for source in "$@"; do
  case "$source" in
    */services/execution/src/domain/*|*/services/execution/src/application/*|services/execution/src/domain/*|services/execution/src/application/*)
      forbidden='crate::adapters|tonic::|serde_json::from_slice.*stream|tokio::process|std::fs::|std::process::'
      ;;
    *)
      forbidden='upload-inspector|isolated-plugin|ISOLATED_PLUGIN_LAUNCHER|--parent-pid|ProcessSandbox|crate::supervisor::Supervisor|DOCUMENT_COMPILER_WORKER_ROOTFS'
      ;;
  esac
  if grep -En -- "$forbidden" "$source"; then
    printf 'Execution boundary violation in %s\n' "$source" >&2
    status=1
  else
    result=$?
    if [[ $result != 1 ]]; then exit "$result"; fi
  fi
done
exit "$status"
