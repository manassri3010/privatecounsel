#!/usr/bin/env bash
# Checks a server before the first `docker compose --profile gpu up` (#95). It changes nothing.
#
#   scripts/preflight.sh
#
# Prints one line per check: "ok", "warn" (it may work, read the note) or "FAIL" (it won't start, or not
# safely). Exits 1 if anything failed. The install guide (docs/install.md) explains each fix.
set -uo pipefail

cd "$(dirname "$0")/.."
ENV_FILE=${ENV_FILE:-.env}
MIN_DRIVER=580       # vllm/vllm-openai:v0.32.0 is built for CUDA 13.0 (decision 004)
MIN_GPU_MIB=22000    # Qwen3-8B AWQ with room for 32 users' KV cache was measured on a 24 GB L4 (decision 016)
MIN_DISK_GB=50       # the vLLM image (~10 GB), the API image (~3 GB), model weights (~6 GB for AWQ), and room
MIN_RAM_GB=16
PORTS="8080"         # 80 and 443 join this once HTTPS is in compose (#92)

failed=0
ok()   { printf '  ok    %s\n' "$1"; }
warn() { printf '  warn  %s\n' "$1"; [ $# -gt 1 ] && printf '        %s\n' "${@:2}"; return 0; }
fail() { printf '  FAIL  %s\n' "$1"; [ $# -gt 1 ] && printf '        %s\n' "${@:2}"; failed=1; }
has()  { command -v "$1" >/dev/null 2>&1; }
env_value() { [ -f "$ENV_FILE" ] && sed -n "s/^$1=//p" "$ENV_FILE" | tail -n 1; }

echo "Server"
if [ "$(uname -s)" = Linux ]; then ok "Linux"; else warn "$(uname -s): the GPU stack is tested on Linux only"; fi
if [ -r /proc/meminfo ]; then
  ram_gb=$(( $(awk '/^MemTotal:/ {print $2}' /proc/meminfo) / 1024 / 1024 ))
  if [ "$ram_gb" -ge "$MIN_RAM_GB" ]; then ok "${ram_gb} GB RAM"
  else warn "${ram_gb} GB RAM, under ${MIN_RAM_GB} GB" "The API loads the embedding model and parses PDFs in memory."; fi
fi

echo "GPU"
driver=""
if ! has nvidia-smi; then
  fail "nvidia-smi not found" "Install the NVIDIA driver (docs/install.md, step 1)."
else
  gpu=$(nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader,nounits 2>/dev/null | head -n 1)
  if [ -z "$gpu" ]; then
    fail "nvidia-smi found no GPU" "Check that the driver is loaded: run nvidia-smi on its own."
  else
    IFS=',' read -r name mem driver <<<"$gpu"
    name=$(echo "$name" | xargs); mem=$(echo "$mem" | xargs); driver=$(echo "$driver" | xargs)
    if [ "$mem" -ge "$MIN_GPU_MIB" ]; then ok "$name, $mem MiB"
    else fail "$name, $mem MiB: under $MIN_GPU_MIB MiB" "The default model needs a 24 GB GPU (decision 016)."; fi
    tag=$(env_value VLLM_TAG); tag=${tag:-v0.32.0}
    if [ "${driver%%.*}" -ge "$MIN_DRIVER" ]; then
      ok "driver $driver"
    elif [ "${tag%-cu129}" != "$tag" ]; then
      ok "driver $driver, with VLLM_TAG=$tag for drivers under $MIN_DRIVER"
    else
      fail "driver $driver is older than $MIN_DRIVER, and VLLM_TAG is $tag" \
           "Set VLLM_TAG=v0.32.0-cu129 in $ENV_FILE, or upgrade the driver to $MIN_DRIVER or later."
    fi
  fi
fi

echo "Docker"
if ! has docker; then
  fail "docker not found" "Install Docker Engine (docs/install.md, step 2)."
elif ! docker info >/dev/null 2>&1; then
  fail "the Docker daemon isn't reachable" \
       "Start it (sudo systemctl start docker), or add this user to the docker group and log in again."
else
  ok "Docker $(docker version --format '{{.Server.Version}}' 2>/dev/null)"
  compose=$(docker compose version --short 2>/dev/null | sed 's/^v//')
  if [ -z "$compose" ]; then
    fail "docker compose (v2) not found" "Install the docker-compose-plugin package."
  else
    major=${compose%%.*}; minor=${compose#*.}; minor=${minor%%.*}
    if [ "$major" -gt 2 ] || { [ "$major" -eq 2 ] && [ "$minor" -ge 20 ]; }; then ok "Docker Compose $compose"
    else fail "Docker Compose $compose is older than 2.20" "The healthcheck waits need 2.20 or later."; fi
  fi
  if docker info --format '{{json .Runtimes}}' 2>/dev/null | grep -q nvidia \
     || docker info --format '{{json .CDISpecDirs}}' 2>/dev/null | grep -q nvidia; then
    ok "NVIDIA Container Toolkit"
  else
    fail "Docker has no NVIDIA runtime" \
         "Install the NVIDIA Container Toolkit, then: sudo nvidia-ctk runtime configure --runtime=docker && sudo systemctl restart docker"
  fi
  root=$(docker info --format '{{.DockerRootDir}}' 2>/dev/null); root=${root:-/}
  [ -d "$root" ] || root=/
  free_gb=$(( $(df -Pk "$root" | awk 'NR==2 {print $4}') / 1024 / 1024 ))
  if [ "$free_gb" -ge "$MIN_DISK_GB" ]; then ok "${free_gb} GB free for Docker ($root)"
  else fail "${free_gb} GB free for Docker ($root), under $MIN_DISK_GB GB" "The images and the model weights need about 20 GB, plus documents and backups."; fi
fi

echo "Network"
for port in $PORTS; do
  if has ss; then busy=$(ss -ltnH "sport = :$port" 2>/dev/null)
  elif has lsof; then busy=$(lsof -nP -iTCP:"$port" -sTCP:LISTEN 2>/dev/null | tail -n +2)
  else warn "can't check port $port: neither ss nor lsof is installed"; continue; fi
  # A port held by this stack's own api is fine: preflight is also run before an update.
  if [ -z "$busy" ]; then ok "port $port is free"
  elif docker compose ps --status running --services 2>/dev/null | grep -qx api; then ok "port $port is used by this stack's api"
  else fail "port $port is already in use" "Stop what's listening on it, or change the port in docker-compose.yml."; fi
done

echo "Settings ($ENV_FILE)"
if [ ! -f "$ENV_FILE" ]; then
  fail "$ENV_FILE not found" "cp .env.example .env, then generate the secrets (docs/install.md, step 4)."
else
  for name in VLLM_API_KEY POSTGRES_PASSWORD; do
    value=$(env_value "$name")
    # Never print the value: this output may be pasted into a support request.
    case "$value" in
      "" | change-me) fail "$name is empty or still 'change-me'" "Generate one with: openssl rand -hex 32" ;;
      *) if [ "${#value}" -lt 16 ]; then warn "$name is shorter than 16 characters" "Generate a longer one with: openssl rand -hex 32"
         else ok "$name is set"; fi ;;
    esac
  done
  model=$(env_value LLM_MODEL)
  if [ -n "$model" ]; then ok "LLM_MODEL=$model"; else fail "LLM_MODEL is empty" "Set it to Qwen/Qwen3-8B-AWQ (decision 016)."; fi
  base=$(env_value LLM_BASE_URL)
  if [ "$base" = "http://vllm:8000/v1" ]; then ok "LLM_BASE_URL points at the vllm service"
  else warn "LLM_BASE_URL is $base" "On a GPU server it should be http://vllm:8000/v1, the vllm service in compose."; fi
fi

echo
if [ "$failed" -eq 0 ]; then echo "Ready: docker compose --profile gpu up -d"; else echo "Fix each FAIL above, then run this again."; fi
exit "$failed"
