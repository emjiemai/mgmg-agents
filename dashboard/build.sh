#!/usr/bin/env bash
# Builds the Hub's pages (web/out) so the Rust server can embed them.
# Run it before a local `cargo build --release` (the Docker image does the same
# in its first stage).
set -euo pipefail
cd "$(dirname "$0")/web"
npm ci --no-audit --no-fund
npm run build
