#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "Starting AI Codebase Understanding Agent..."
echo "  -> Backend API:  http://localhost:8000 (Swagger: http://localhost:8000/docs)"
echo "  -> Frontend UI:  http://localhost:3000"

cleanup() {
  echo "Stopping servers..."
  kill 0 2>/dev/null || true
}
trap cleanup EXIT INT TERM

(
  cd "$ROOT_DIR/backend"
  .venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000
) &

(
  cd "$ROOT_DIR/frontend"
  npm run dev
) &

wait
