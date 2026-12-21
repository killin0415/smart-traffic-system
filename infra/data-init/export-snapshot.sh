#!/usr/bin/env bash
# From the repo root: bash infra/data-init/export-snapshot.sh
set -euo pipefail
exec bash scripts/export_car_snapshot.sh
