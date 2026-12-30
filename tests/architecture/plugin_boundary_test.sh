#!/usr/bin/env bash
# Protects converted host extension points from first-party dispatch branches.
set -euo pipefail

for source_file in "$@"; do
  if grep -nE '/internal/utils/|x-utils-|email-(source|sender)-account|email_operation|galadril_plugins[.](law|utils|(recours_)?contentieux_administratif|contentieux_judiciaire)|"(law|utils|(recours_)?contentieux_administratif|contentieux_judiciaire)[.][A-Za-z0-9_.-]+' "$source_file"; then
    printf 'Plugin-specific reference in %s\n' "$source_file" >&2
    exit 1
  else
    status=$?
    if [[ $status != 1 ]]; then
      exit "$status"
    fi
  fi
done
