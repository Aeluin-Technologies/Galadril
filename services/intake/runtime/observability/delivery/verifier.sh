#!/usr/bin/env bash
# A filtered Rust test runner exits successfully even if its fixture is missing.
set -euo pipefail
name=adapters::kafka::ingress::tests::signed_broker_snapshot
"$1" --ignored --exact --list "$name" | grep -Fx "$name: test"
