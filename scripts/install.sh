#!/usr/bin/env bash
# Installs Janett AI on Linux or macOS: installs Docker and Ollama if they're missing, pulls the models, writes .env,
# and starts the app. It asks before it installs anything, and you can run it again at any time.
#
#   scripts/install.sh [--tier full|small|demo] [--yes] [--no-start]
#
# --tier full   Ornith 35B with a 32K context, Ornith 9B, and bge-m3. Needs 48 GB of memory. About 30 GB to download.
# --tier small  Ornith 9B and bge-m3. Needs 16 GB of memory. About 8 GB to download.
# --tier demo   A scripted demo that replays a fixed analysis. Needs no model and no Ollama.
#               Without --tier, the script suggests a tier from this machine's memory, or keeps the one in .env.
# --yes         Don't ask: accept the suggested tier, the software installs, and the Ollama service change.
# --no-start    Set everything up, but don't start the app.
set -euo pipefail

fail() { echo "error: $*" >&2; exit 1; }
step() { echo "==> $*"; }
have() { command -v "$1" >/dev/null 2>&1; }

tier=''
yes=0
start=1
while [[ $# -gt 0 ]]; do
  case $1 in
    --tier) [[ $# -ge 2 ]] || fail "--tier needs a value: full, small, or demo"; tier=$2; shift 2 ;;
    --yes|-y) yes=1; shift ;;
    --no-start) start=0; shift ;;
    -h|--help) sed -n '2,12p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
done
case $tier in
  ''|full|small|demo) ;;
  *) echo "--tier must be full, small, or demo, not '$tier'" >&2; exit 2 ;;
esac
[[ -f compose.yaml && -f .env.example ]] || fail "run this from the repository root, where compose.yaml is"

manual="See 'Install the tools by hand' in README.md."
os=$(uname -s)
[[ $os == Linux || $os == Darwin ]] || fail "this script supports Linux and macOS. On Windows, run scripts\\install.ps1."
sudo=sudo
[[ $(id -u) == 0 ]] && sudo=''

# Asks a yes or no question. Enter means yes.
confirm() {
  local answer
  [[ $yes == 1 ]] && return 0
  [[ -t 0 ]] || fail "this needs your answer: $1 Run the script in a terminal, or add --yes."
  read -r -p "$1 [Y/n] " answer
  [[ -z $answer || $answer == [Yy]* ]]
}

# Runs a command every 2 seconds until it succeeds, for at most the given number of seconds.
wait_for() {
  local deadline=$((SECONDS + $1))
  shift
  until "$@" >/dev/null 2>&1; do
    ((SECONDS < deadline)) || return 1
    sleep 2
  done
}

# Downloads an installer completely before anything runs it.
download() { curl -fL --retry 3 --progress-bar -o "$2" "$1" || fail "the download failed: $1"; }

env_value() { sed -n "s/^$1=//p" .env | tail -n 1; }

# Sets a variable in .env. It writes through a temporary file, because sed -i differs between GNU and BSD sed.
set_env() {
  (umask 077; awk -v key="$1" -v value="$2" '
    index($0, key "=") == 1 { if (!done) print key "=" value; done = 1; next }
    { print }
    END { if (!done) print key "=" value }' .env > .env.tmp)
  mv .env.tmp .env
}

env_tier() {
  if [[ $(env_value JANETT_SCRIPTED_MODEL) == 1 && $(env_value JANETT_EMBED_MODEL) == hash ]]; then echo demo
  elif [[ $(env_value JANETT_LLM_MODEL) == ornith-1.5:9b ]]; then echo small
  else echo full
  fi
}

choose_tier() {
  local bytes gb answer
  if [[ $os == Darwin ]]; then
    bytes=$(sysctl -n hw.memsize)
  else
    bytes=$(($(awk '/^MemTotal:/ {print $2}' /proc/meminfo) * 1024))
  fi
  gb=$((bytes / 1073741824))
  # The system reports less than the installed memory, so the limits sit a little under 48 and 16.
  if ((gb >= 44)); then tier=full; elif ((gb >= 14)); then tier=small; else tier=demo; fi
  echo "This machine has about $gb GB of memory, so the $tier tier fits it."
  echo "  full   The best results. Needs 48 GB of memory and a 30 GB download."
  echo "  small  A smaller model. Needs 16 GB of memory and an 8 GB download."
  echo "  demo   Replays a fixed analysis, with no AI model to download."
  [[ $yes == 1 ]] && return
  [[ -t 0 ]] || fail "choose a tier with --tier, or add --yes to accept $tier"
  while true; do
    read -r -p "Which tier? Press Enter for $tier: " answer
    case ${answer:-$tier} in
      full|small|demo) tier=${answer:-$tier}; return ;;
      *) echo "Type full, small, or demo." ;;
    esac
  done
}

docker_installed() { have docker || [[ $os == Darwin && -d /Applications/Docker.app ]]; }
ollama_installed() { have ollama || [[ $os == Darwin && -d /Applications/Ollama.app ]]; }

# Sets `missing` to the tools to install, as words.
find_missing() {
  missing=''
  have curl || missing="$missing curl"
  docker_installed || missing="$missing Docker"
  if [[ $tier != demo ]] && ! ollama_installed; then missing="$missing Ollama"; fi
}

check_platform() {
  if [[ $os == Darwin ]]; then
    local version
    version=$(sw_vers -productVersion)
    ((${version%%.*} >= 14)) || fail "Docker Desktop and Ollama need macOS 14 or later. This Mac has $version."
    return
  fi
  if grep -qi microsoft /proc/version && [[ $missing == *Docker* ]]; then
    fail "this is WSL. Run scripts\\install.ps1 from PowerShell on Windows instead."
  fi
  local id
  id=$(. /etc/os-release && echo "${ID:-unknown}")
  [[ $id == ubuntu || $id == debian ]] || fail "this script installs software only on Ubuntu and Debian, not '$id'.
Install these yourself, then run the script again:$missing. $manual"
}

install_docker_linux() {
  step "Installing Docker Engine with Docker's own script, get.docker.com"
  download https://get.docker.com "$work/get-docker.sh"
  $sudo sh "$work/get-docker.sh"
}

install_docker_mac() {
  local arch=amd64
  [[ $(uname -m) == arm64 ]] && arch=arm64
  step "Downloading Docker Desktop"
  download "https://desktop.docker.com/mac/main/$arch/Docker.dmg" "$work/Docker.dmg"
  step "Installing Docker Desktop. This takes a few minutes, and it asks for your Mac password."
  # A private mount point, because another disk image could already hold /Volumes/Docker.
  mkdir "$work/mnt"
  sudo hdiutil attach "$work/Docker.dmg" -nobrowse -quiet -mountpoint "$work/mnt"
  # The installer runs as root, so first check that Docker signed it. 9BNSXJN65R is Docker's Apple team ID.
  codesign --verify --deep --strict \
    -R='anchor apple generic and certificate leaf[subject.OU] = "9BNSXJN65R"' "$work/mnt/Docker.app" \
    || { sudo hdiutil detach "$work/mnt" -quiet; fail "the download isn't signed by Docker, so it wasn't installed. $manual"; }
  # No --accept-license: the person accepts Docker's terms when Docker Desktop first opens.
  sudo "$work/mnt/Docker.app/Contents/MacOS/install" --user="$(id -un)" \
    || { sudo hdiutil detach "$work/mnt" -quiet; fail "Docker Desktop didn't install. $manual"; }
  sudo hdiutil detach "$work/mnt" -quiet || true
}

install_ollama() {
  step "Installing Ollama with its own script, ollama.com/install.sh"
  download https://ollama.com/install.sh "$work/ollama.sh"
  sh "$work/ollama.sh"
}

# Runs this script again as a member of the docker group, because a new group applies only to new sessions.
rerun_in_docker_group() {
  local command
  [[ -z ${JANETT_INSTALL_REGROUPED:-} ]] || fail "you still can't use Docker. Sign out, sign in, and run this again."
  have sg || fail "sign out, sign in, and run this again, so your membership in the docker group applies."
  command=$(printf '%q ' env JANETT_INSTALL_REGROUPED=1 bash "$0" --tier "$tier")
  [[ $yes == 1 ]] && command="$command --yes"
  [[ $start == 0 ]] && command="$command --no-start"
  rm -rf "$work"
  exec sg docker -c "$command"
}

ready_docker() {
  if [[ $os == Darwin ]]; then
    export PATH="$PATH:/usr/local/bin:/Applications/Docker.app/Contents/Resources/bin"
    if ! docker info >/dev/null 2>&1 && [[ -d /Applications/Docker.app ]]; then
      step "Starting Docker Desktop. If it opens a window, accept its terms. You can skip signing in."
      open -a Docker
      wait_for 600 docker info || fail "Docker Desktop didn't start within 10 minutes. Open it, then run this again."
    fi
  elif ! docker info >/dev/null 2>&1; then
    if ! $sudo docker info >/dev/null 2>&1; then
      step "Starting Docker"
      $sudo systemctl start docker || true
      wait_for 60 $sudo docker info || fail "Docker isn't running. Start it, then run this again."
    fi
    if ! docker info >/dev/null 2>&1; then
      if ! id -nG "$(id -un)" | tr ' ' '\n' | grep -x docker >/dev/null; then
        echo "To use Docker without sudo, your account must join the docker group."
        echo "Members of that group can control this whole machine, as an administrator can."
        confirm "Add $(id -un) to the docker group?" || fail "the script can't go on without access to Docker."
        $sudo usermod -aG docker "$(id -un)"
      fi
      rerun_in_docker_group
    fi
  fi
  docker info >/dev/null 2>&1 || fail "Docker isn't running. Start it, then run this again."
  docker compose version >/dev/null 2>&1 || fail "Docker Compose v2 isn't installed. $manual"
}

# Containers reach the host through the Docker bridge, so Ollama must listen there, not only on 127.0.0.1.
ready_ollama_linux() {
  local bridge dropin=/etc/systemd/system/ollama.service.d/janett-ai.conf
  bridge=$(docker network inspect bridge -f '{{(index .IPAM.Config 0).Gateway}}')
  answers() { curl -fsS --max-time 5 "http://$1:11434/api/tags"; }
  if have systemctl && systemctl cat ollama >/dev/null 2>&1 && ! systemctl is-active --quiet ollama; then
    step "Starting Ollama"
    $sudo systemctl start ollama
  fi
  if ! wait_for 10 answers "$bridge"; then
    if ! have systemctl || ! systemctl cat ollama >/dev/null 2>&1; then
      fail "Ollama doesn't answer on the Docker bridge, $bridge:11434, so the containers can't reach it.
Start it with OLLAMA_HOST=$bridge:11434. $manual"
    fi
    echo "The app's containers can't reach Ollama yet. To fix that, Ollama must listen on $bridge,"
    echo "the address that containers use for this machine, instead of on localhost."
    echo "Ollama has no password. Without a firewall, another computer on your local network"
    echo "could route to that address and use Ollama, so block port 11434 on networks you don't trust."
    echo "Other programs on this machine that use Ollama must then use http://$bridge:11434."
    echo "The change goes in $dropin. Delete that file to undo it."
    confirm "Change the Ollama service?" || fail "the app can't use Ollama without this change. $manual"
    $sudo mkdir -p "$(dirname "$dropin")"
    printf '[Unit]\nAfter=docker.service\nWants=docker.service\n\n[Service]\nEnvironment="OLLAMA_HOST=%s:11434"\n' "$bridge" \
      | $sudo tee "$dropin" >/dev/null
    $sudo systemctl daemon-reload
    $sudo systemctl restart ollama
    wait_for 60 answers "$bridge" || fail "Ollama still doesn't answer on $bridge:11434.
Another file in $(dirname "$dropin") might set OLLAMA_HOST. Check with: systemctl cat ollama"
  fi
  # The ollama command uses loopback when Ollama answers there, as it does behind a GPU gate, and the bridge otherwise.
  if [[ -z ${OLLAMA_HOST:-} ]] && ! answers 127.0.0.1 >/dev/null 2>&1; then
    export OLLAMA_HOST=$bridge:11434
    ollama_tip="To use the ollama command yourself, first run: export OLLAMA_HOST=$OLLAMA_HOST"
  fi
}

ready_ollama() {
  if [[ $os == Linux ]]; then
    ready_ollama_linux
  else
    export PATH="$PATH:/Applications/Ollama.app/Contents/Resources"
    if ! ollama list >/dev/null 2>&1; then
      step "Starting Ollama"
      open -a Ollama || true
    fi
  fi
  wait_for 60 ollama list || fail "Ollama doesn't answer. Start Ollama, then run this again."
}

pull_models() {
  local model modelfile
  step "Downloading the $tier tier's models. If this stops, run the script again, and it picks up where it left off."
  [[ $tier == full ]] && ollama pull ornith-1.5:35b
  for model in ornith-1.5:9b bge-m3; do
    ollama pull "$model"
  done
  if [[ $tier == full ]] && ! ollama list | awk '$1 == "ornith-1.5:35b-32k" {found = 1} END {exit !found}'; then
    step "Building ornith-1.5:35b-32k, Ornith 35B with a 32K context"
    modelfile=$work/Modelfile
    printf 'FROM ornith-1.5:35b\nPARAMETER num_ctx 32768\n' > "$modelfile"
    ollama create ornith-1.5:35b-32k -f "$modelfile"
  fi
}

random_secret() { od -An -N32 -tx1 /dev/urandom | tr -d ' \n'; }

write_env() {
  if [[ -f .env ]]; then
    if [[ $(env_tier) == "$tier" ]]; then
      step "Keeping the existing .env"
      return
    fi
    step "Changing .env to the $tier tier, and keeping its secrets"
  else
    step "Writing .env with new secrets"
    (umask 077; cat .env.example > .env)
    set_env JANETT_API_KEY "$(random_secret)"
    set_env JANETT_DB_PASSWORD "$(random_secret)"
  fi
  case $tier in
    full) set_env JANETT_LLM_MODEL ornith-1.5:35b-32k ;;
    small) set_env JANETT_LLM_MODEL ornith-1.5:9b ;;
  esac
  if [[ $tier == demo ]]; then
    set_env JANETT_SCRIPTED_MODEL 1
    set_env JANETT_EMBED_MODEL hash
  else
    set_env JANETT_SCRIPTED_MODEL ''
    set_env JANETT_EMBED_MODEL bge-m3
  fi
}

start_app() {
  local port bind
  step "Building and starting Janett AI. The first build takes a few minutes."
  docker compose up -d --build --wait
  port=$(env_value JANETT_UI_PORT)
  bind=$(env_value JANETT_UI_BIND)
  [[ -z $bind || $bind == 127.0.0.1 || $bind == 0.0.0.0 ]] && bind=localhost
  if [[ $tier != demo ]] && ! docker compose exec -T api python -c \
    "import os, urllib.request as u; u.urlopen(os.environ['JANETT_OLLAMA_HOST'] + '/api/tags', timeout=10)" >/dev/null 2>&1; then
    fail "Janett AI started at http://$bind:${port:-8050}, but it can't reach Ollama, so the AI features won't work.
A firewall might block containers from reaching this machine on port 11434."
  fi
  echo
  echo "Janett AI is running. Open http://$bind:${port:-8050} in your browser."
  case $tier in
    small) echo "On the AI Enabler tab, choose Ornith 1.5 9B (local)." ;;
    demo) echo "On the AI Enabler tab, choose Scripted demo (no model)." ;;
  esac
  echo "To stop it, run: docker compose down"
}

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
ollama_tip=''

if [[ -z $tier && -f .env ]]; then
  tier=$(env_tier)
  step "Using the $tier tier, as .env does. To change it, add --tier."
elif [[ -z $tier ]]; then
  choose_tier
fi

step "Checking the tools"
find_missing
if [[ -n $missing ]]; then
  check_platform
  echo "This machine needs:$missing"
  if [[ $missing == *Docker* && $os == Darwin ]]; then
    echo "Docker Desktop is free for personal use, education, and small businesses. Larger companies and"
    echo "government agencies need a paid plan: https://docs.docker.com/subscription/desktop-license/"
  fi
  # A rerun in the docker group already has the answer.
  if [[ -z ${JANETT_INSTALL_REGROUPED:-} ]]; then
    confirm "Install it now? You might need to type your password." || fail "nothing was installed. $manual"
  fi
  if [[ $os == Linux ]]; then
    step "Installing the packages that the installers need"
    $sudo apt-get update -qq
    $sudo apt-get install -y -qq ca-certificates curl zstd
  fi
  if [[ $missing == *Docker* ]]; then
    if [[ $os == Darwin ]]; then install_docker_mac; else install_docker_linux; fi
  fi
fi
ready_docker
if [[ $tier != demo ]]; then
  ollama_installed || install_ollama
  ready_ollama
  pull_models
fi
write_env
if [[ $start == 1 ]]; then
  start_app
else
  echo "Done. Start Janett AI with: docker compose up -d --build --wait"
fi
if [[ -n $ollama_tip ]]; then echo "$ollama_tip"; fi
