#!/usr/bin/env bash
# Installs Janett AI on Linux or macOS: checks the tools, pulls the models, writes .env, and starts the stack.
# Run it from the repository root. The README's Install section describes each step.
#
#   scripts/install.sh [--tier full|small] [--no-start]
#
# --tier full   Ornith 35B with a 32K context, Ornith 9B, and bge-m3. Needs 48 GB of memory. The default.
# --tier small  Ornith 9B and bge-m3. Needs 16 GB of memory.
# --no-start    Pull the models and write .env, but don't start the stack.
set -euo pipefail

tier=full
start=1
while [[ $# -gt 0 ]]; do
  case $1 in
    --tier) tier=${2:-}; shift 2 ;;
    --no-start) start=0; shift ;;
    -h|--help) sed -n '2,9p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
done
if [[ $tier != full && $tier != small ]]; then
  echo "--tier must be full or small, not '$tier'" >&2
  exit 2
fi
if [[ ! -f compose.yaml ]]; then
  echo "run this from the repository root, where compose.yaml is" >&2
  exit 1
fi

fail() { echo "error: $*" >&2; exit 1; }
step() { echo "==> $*"; }

step "Checking the tools"
command -v docker >/dev/null || fail "Docker isn't installed. See Install > 1. Install the tools in README.md."
docker compose version >/dev/null 2>&1 || fail "Docker Compose v2 isn't installed. Install the Compose plugin or Docker Desktop."
docker info >/dev/null 2>&1 || fail "Docker isn't running, or you can't use it. Start Docker, or add yourself to the docker group."
command -v ollama >/dev/null || fail "Ollama isn't installed. See Install > 1. Install the tools in README.md."
command -v openssl >/dev/null || fail "openssl isn't installed. It makes the random secrets in .env."

if [[ $(uname -s) == Linux ]]; then
  # Containers reach the host through the Docker bridge, so Ollama must listen there, not only on 127.0.0.1.
  bridge=$(docker network inspect bridge -f '{{(index .IPAM.Config 0).Gateway}}')
  if ! curl -fsS --max-time 5 "http://$bridge:11434/api/tags" >/dev/null; then
    fail "Ollama doesn't answer on the Docker bridge, $bridge:11434, so the containers can't reach it.
Set OLLAMA_HOST=$bridge:11434 for the ollama service, as Install > 1. Install the tools > Linux in README.md says."
  fi
  # The ollama command uses loopback when Ollama answers there, as it does behind a GPU gate, and the bridge otherwise.
  if [[ -z ${OLLAMA_HOST:-} ]] && ! curl -fsS --max-time 5 http://127.0.0.1:11434/api/tags >/dev/null 2>&1; then
    export OLLAMA_HOST=$bridge:11434
  fi
fi
ollama list >/dev/null 2>&1 || fail "Ollama doesn't answer. Start Ollama, then run this again."

step "Pulling the $tier tier's models"
models=(ornith-1.5:9b bge-m3)
[[ $tier == full ]] && models=(ornith-1.5:35b "${models[@]}")
for model in "${models[@]}"; do
  ollama pull "$model"
done
if [[ $tier == full ]] && ! ollama list | awk '{print $1}' | grep -qx 'ornith-1.5:35b-32k'; then
  step "Building ornith-1.5:35b-32k, Ornith 35B with a 32K context"
  modelfile=$(mktemp)
  printf 'FROM ornith-1.5:35b\nPARAMETER num_ctx 32768\n' > "$modelfile"
  ollama create ornith-1.5:35b-32k -f "$modelfile"
  rm -f "$modelfile"
fi

if [[ -f .env ]]; then
  step "Keeping the existing .env"
else
  step "Writing .env with new secrets"
  api_key=$(openssl rand -hex 32)
  db_password=$(openssl rand -hex 32)
  model=ornith-1.5:35b-32k
  [[ $tier == small ]] && model=ornith-1.5:9b
  # Write through a temporary file: sed -i differs between GNU and BSD sed.
  sed -e "s/^JANETT_API_KEY=.*/JANETT_API_KEY=$api_key/" \
      -e "s/^JANETT_DB_PASSWORD=.*/JANETT_DB_PASSWORD=$db_password/" \
      -e "s/^JANETT_LLM_MODEL=.*/JANETT_LLM_MODEL=$model/" \
      .env.example > .env.tmp
  mv .env.tmp .env
  chmod 600 .env
fi

if [[ $start == 0 ]]; then
  echo "Done. Start Janett AI with: docker compose up -d --build --wait"
  exit 0
fi
step "Building and starting Janett AI. The first build takes a few minutes."
docker compose up -d --build --wait
port=$(sed -n 's/^JANETT_UI_PORT=//p' .env)
echo "Janett AI is running at http://localhost:${port:-8050}"
[[ $tier == small ]] && echo "On the AI Enabler tab, choose Ornith 1.5 9B (local)."
exit 0
