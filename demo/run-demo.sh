#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DEMO_VAULT="${REPO_ROOT}/demo/vault"
PORT="${1:-8770}"

export PYTHONPATH="${REPO_ROOT}/src"
export PYTHONDONTWRITEBYTECODE=1

echo "1/4 Creating synthetic demo vault at ${DEMO_VAULT}..."
python3 -m ddesk.cli init "${DEMO_VAULT}" --demo --force

echo "2/4 Installing 4-persona agent pack & guardrails..."
python3 -m ddesk.cli init-agents --vault "${DEMO_VAULT}" --force

echo "3/4 Running deterministic pipeline offline..."
python3 -m ddesk.cli run --vault "${DEMO_VAULT}" --offline

echo "4/4 Launching d-desk Control Plane UI (Ctrl+C to stop)..."
python3 -m ddesk.cli board --vault "${DEMO_VAULT}" --port "${PORT}" --open
