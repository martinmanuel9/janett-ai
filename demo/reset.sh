#!/usr/bin/env bash
# Rebuilds the demo stack from empty volumes, imports the standard requirements, and waits until search is ready.
# Run it from the repository root before each final take. The live stack is a different project and isn't touched.
set -euo pipefail
export JANETT_IMAGE=janett-ai-demo:latest JANETT_UI_PORT=18050 JANETT_UI_BIND=127.0.0.1
docker compose -p janett-ai-demo down -v
docker compose -p janett-ai-demo up -d --build --wait
scripts/import-standard-requirements.sh -p janett-ai-demo
for _ in $(seq 1 90); do
  state=$(docker compose -p janett-ai-demo exec -T api python -c "
import os, httpx
h = httpx.get('http://localhost:8000/health', headers={'X-API-Key': os.environ['JANETT_API_KEY']}).json()
print(h.get('spec_indexed'), sorted(set((h.get('corpora') or {}).values())))")
  if [[ $state == "True ['ready']" ]]; then echo "demo stack ready"; exit 0; fi
  sleep 10
done
echo "search isn't ready after 15 minutes: $state" >&2
exit 1
