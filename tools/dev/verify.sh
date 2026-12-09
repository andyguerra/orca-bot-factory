#!/usr/bin/env bash
# The sandbox gate: one real test file of the factory, so a gate run takes seconds.
set -euo pipefail
cd "$(dirname "$0")/../.."
./factory/bin/factory test test_config.py
