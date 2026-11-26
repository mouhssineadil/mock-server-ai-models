#!/usr/bin/env bash
#
# Deploy / upgrade the mock provider server to Azure Container Apps.
#
# Container Apps external ingress terminates TLS automatically, so the server
# is reachable over HTTPS on a *.azurecontainerapps.io FQDN with a managed
# certificate (no cert handling required).
#
# After a deploy/upgrade, the public FQDN is written into
# config/providers.cloud.json so the Azure Function can talk to the mock over
# HTTPS by setting PROVIDER_CONFIG_PATH=config/providers.cloud.json.
#
# Usage:
#   scripts/deploy_mock.sh deploy     # create infra + image + app (idempotent)
#   scripts/deploy_mock.sh upgrade    # rebuild image + roll a new revision
#   scripts/deploy_mock.sh url        # print the current HTTPS FQDN
#   scripts/deploy_mock.sh logs       # tail container logs
#   scripts/deploy_mock.sh delete     # tear everything down (deletes the RG)
#
# Any setting can be overridden via the environment, e.g.:
#   RG=my-rg LOC=northeurope ACR=myuniqueacr scripts/deploy_mock.sh deploy
#
set -euo pipefail

# ---------------------------------------------------------------------------
# Configuration (override via environment)
# ---------------------------------------------------------------------------
RG="${RG:-rg-mock-providers}"
LOC="${LOC:-francecentral}"
ACR="${ACR:-aifrancecentral}"                  # must be globally unique
ACR_RG="${ACR_RG:-$RG}"                        # RG used only if the registry must be created
APP="${APP:-mock-provider-server}"
ENVIRON="${ENVIRON:-env-mock}"
IMAGE_NAME="${IMAGE_NAME:-mock-server}"
TARGET_PORT="${TARGET_PORT:-8000}"
MIN_REPLICAS="${MIN_REPLICAS:-1}"
MAX_REPLICAS="${MAX_REPLICAS:-3}"
# Unique tag per build so every upgrade rolls a fresh revision.
TAG="${TAG:-$(date +%Y%m%d%H%M%S)}"

# Mock server runtime settings (blob access is identical to local/docker).
# SAS tokens are resolved dynamically from data/credentials.json (baked into the
# image), so no BLOB_SAS_TOKEN is passed here.
BLOB_ACCOUNT_NAME="${BLOB_ACCOUNT_NAME:-stmkiouk}"
BLOB_CONTAINER="${BLOB_CONTAINER:-mkbrain-upload-folder}"
SAMPLE_VIDEO_FILENAME="${SAMPLE_VIDEO_FILENAME:-pesi_duration_1_minute.mp4}"
SAMPLE_VTT_FILENAME="${SAMPLE_VTT_FILENAME:-Portal-2025-06-23-Sport-DarioAcc_320x180_400k.vtt}"

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
# Docker build context is the repo root: the Dockerfile's `COPY . .` needs
# src/, data/ (incl. credentials.json), requirements.txt and logging.yaml.
BUILD_CONTEXT="$REPO_ROOT"
DOCKERFILE="$REPO_ROOT/build/Dockerfile"
CLOUD_CONFIG="$REPO_ROOT/config/providers.cloud.json"

IMAGE_REF="$ACR.azurecr.io/$IMAGE_NAME:$TAG"

log()  { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
fail() { printf '\033[1;31mERROR:\033[0m %s\n' "$*" >&2; exit 1; }

require_az() {
  command -v az >/dev/null 2>&1 || fail "Azure CLI (az) is not installed. See https://aka.ms/azure-cli"
  az account show >/dev/null 2>&1 || fail "Not logged in. Run: az login"
  az extension show -n containerapp >/dev/null 2>&1 || {
    log "Installing containerapp CLI extension..."
    az extension add -n containerapp --only-show-errors
  }
  az provider register -n Microsoft.App --wait >/dev/null 2>&1 || true
  az provider register -n Microsoft.OperationalInsights --wait >/dev/null 2>&1 || true
}

ensure_infra() {
  log "Ensuring resource group '$RG' in $LOC..."
  az group create -n "$RG" -l "$LOC" --only-show-errors -o none

  # Reuse the registry wherever it lives in the subscription (e.g. a shared one).
  if az acr show -n "$ACR" >/dev/null 2>&1; then
    log "Using existing container registry '$ACR'."
    [ "$(az acr show -n "$ACR" --query adminUserEnabled -o tsv)" = "true" ] \
      || fail "Registry '$ACR' has admin user disabled. Run: az acr update -n $ACR --admin-enabled true"
  else
    log "Creating container registry '$ACR' in '$ACR_RG'..."
    az acr create -n "$ACR" -g "$ACR_RG" --sku Basic --admin-enabled true --only-show-errors -o none
  fi

  if ! az containerapp env show -n "$ENVIRON" -g "$RG" >/dev/null 2>&1; then
    log "Creating Container Apps environment '$ENVIRON'..."
    az containerapp env create -n "$ENVIRON" -g "$RG" -l "$LOC" --only-show-errors -o none
  fi
}

build_image() {
  log "Building image $IMAGE_REF (cloud build, no local Docker needed)..."
  az acr build -r "$ACR" \
    -t "$IMAGE_NAME:$TAG" \
    -t "$IMAGE_NAME:latest" \
    -f "$DOCKERFILE" \
    "$BUILD_CONTEXT" --only-show-errors
}

app_exists() { az containerapp show -n "$APP" -g "$RG" >/dev/null 2>&1; }

create_app() {
  local acr_user acr_pass
  acr_user="$(az acr credential show -n "$ACR" --query username -o tsv)"
  acr_pass="$(az acr credential show -n "$ACR" --query 'passwords[0].value' -o tsv)"

  log "Creating container app '$APP'..."
  az containerapp create \
    -n "$APP" -g "$RG" \
    --environment "$ENVIRON" \
    --image "$IMAGE_REF" \
    --registry-server "$ACR.azurecr.io" \
    --registry-username "$acr_user" \
    --registry-password "$acr_pass" \
    --target-port "$TARGET_PORT" \
    --ingress external \
    --transport auto \
    --min-replicas "$MIN_REPLICAS" \
    --max-replicas "$MAX_REPLICAS" \
    --env-vars \
      "BLOB_ACCOUNT_NAME=$BLOB_ACCOUNT_NAME" \
      "BLOB_CONTAINER=$BLOB_CONTAINER" \
      "SAMPLE_VIDEO_FILENAME=$SAMPLE_VIDEO_FILENAME" \
      "SAMPLE_VTT_FILENAME=$SAMPLE_VTT_FILENAME" \
    --only-show-errors -o none
}

update_app() {
  log "Rolling new revision of '$APP' with image $IMAGE_REF..."
  az containerapp update \
    -n "$APP" -g "$RG" \
    --image "$IMAGE_REF" \
    --set-env-vars \
      "BLOB_ACCOUNT_NAME=$BLOB_ACCOUNT_NAME" \
      "BLOB_CONTAINER=$BLOB_CONTAINER" \
      "SAMPLE_VIDEO_FILENAME=$SAMPLE_VIDEO_FILENAME" \
      "SAMPLE_VTT_FILENAME=$SAMPLE_VTT_FILENAME" \
    --only-show-errors -o none
}

get_fqdn() {
  az containerapp show -n "$APP" -g "$RG" \
    --query properties.configuration.ingress.fqdn -o tsv 2>/dev/null
}

update_cloud_config() {
  local fqdn="$1"
  [ -n "$fqdn" ] || fail "Could not resolve the app FQDN."
  [ -f "$CLOUD_CONFIG" ] || fail "Missing $CLOUD_CONFIG"

  log "Writing https://$fqdn into $CLOUD_CONFIG..."
  FQDN="$fqdn" CONFIG="$CLOUD_CONFIG" python3 - <<'PY'
import json, os
cfg_path = os.environ["CONFIG"]
fqdn = os.environ["FQDN"]
with open(cfg_path) as f:
    cfg = json.load(f)
# Provider -> path suffix the mock server serves under.
suffixes = {"lingopal": "/v1", "cambai": "/apis"}
for name, suffix in suffixes.items():
    if name in cfg["providers"]:
        cfg["providers"][name]["base_url"] = f"https://{fqdn}{suffix}"
with open(cfg_path, "w") as f:
    json.dump(cfg, f, indent=2)
    f.write("\n")
PY
}

print_summary() {
  local fqdn="$1"
  cat <<EOF

------------------------------------------------------------------
Mock provider server is live (HTTPS):

  Base URL : https://$fqdn
  Health   : https://$fqdn/health
  Docs     : https://$fqdn/docs

config/providers.cloud.json now points at this host.

Point your Azure Function at it:
  az functionapp config appsettings set \\
    -n <your-func-app> -g <func-rg> \\
    --settings PROVIDER_CONFIG_PATH=config/providers.cloud.json
------------------------------------------------------------------
EOF
}

cmd_deploy() {
  require_az
  ensure_infra
  build_image
  if app_exists; then
    update_app
  else
    create_app
  fi
  local fqdn; fqdn="$(get_fqdn)"
  update_cloud_config "$fqdn"
  print_summary "$fqdn"
}

cmd_upgrade() {
  require_az
  app_exists || fail "App '$APP' does not exist yet. Run: $0 deploy"
  build_image
  update_app
  local fqdn; fqdn="$(get_fqdn)"
  update_cloud_config "$fqdn"   # FQDN is stable across upgrades; keeps config in sync
  print_summary "$fqdn"
}

cmd_url() {
  require_az
  local fqdn; fqdn="$(get_fqdn)"
  [ -n "$fqdn" ] && echo "https://$fqdn" || fail "App not found."
}

cmd_logs() {
  require_az
  az containerapp logs show -n "$APP" -g "$RG" --follow --tail 100
}

cmd_delete() {
  require_az
  read -r -p "Delete resource group '$RG' and everything in it? [y/N] " ans
  [[ "$ans" =~ ^[Yy]$ ]] || { echo "Aborted."; exit 0; }
  az group delete -n "$RG" --yes --no-wait
  log "Deletion of '$RG' started."
}

ACTION="${1:-deploy}"
case "$ACTION" in
  deploy)  cmd_deploy ;;
  upgrade) cmd_upgrade ;;
  url)     cmd_url ;;
  logs)    cmd_logs ;;
  delete)  cmd_delete ;;
  *) fail "Unknown action '$ACTION'. Use: deploy | upgrade | url | logs | delete" ;;
esac
