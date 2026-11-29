#!/bin/bash
# Bootstrap Infisical credentials for claude-sub on any VM.
# Usage:
#   curl -fsSL https://raw.githubusercontent.com/sthalatech/claude-sub/main/bootstrap-infisical.sh | sudo bash
#   INFISICAL_TOKEN=xxx curl -fsSL ... | sudo bash

set -euo pipefail

INFISICAL_URL=${INFISICAL_URL:-https://infisical.int.exe.xyz}
INFISICAL_PROJECT_ID=${INFISICAL_PROJECT_ID:-27479f9b-14ec-4fe5-bbe7-98416cf4554a}
INFISICAL_ENVIRONMENT=${INFISICAL_ENVIRONMENT:-prod}

# Determine credentials from env or stdin
if [ -n "${INFISICAL_CLIENT_ID:-}" ] && [ -n "${INFISICAL_CLIENT_SECRET:-}" ]; then
  export INFISICAL_CLIENT_ID INFISICAL_CLIENT_SECRET
elif [ -n "${INFISICAL_TOKEN:-}" ]; then
  export INFISICAL_TOKEN
elif [ -t 0 ]; then
  # Interactive mode - ask user
  echo "Missing Infisical credentials. Provide one of:"
  echo "  INFISICAL_TOKEN=<token>"
  echo "  INFISICAL_CLIENT_ID=<id> INFISICAL_CLIENT_SECRET=<secret>"
  echo "Read from stdin..."
  IFS=: read -r KEY VALUE < /dev/stdin
  case "$KEY" in
    token) export INFISICAL_TOKEN="$VALUE" ;;
    client_id) export INFISICAL_CLIENT_ID="$VALUE" ;;
    client_secret) export INFISICAL_CLIENT_SECRET="$VALUE" ;;
    *) echo "Unknown key: $KEY" >&2; exit 1 ;;
  esac
else
  # Read from stdin
  IFS=: read -r KEY VALUE
  case "$KEY" in
    token) export INFISICAL_TOKEN="$VALUE" ;;
    client_id) export INFISICAL_CLIENT_ID="$VALUE" ;;
    client_secret) export INFISICAL_CLIENT_SECRET="$VALUE" ;;
    *) echo "Unknown key: $KEY" >&2; exit 1 ;;
  esac
fi

# Write credentials
sudo mkdir -p /etc/claude-sub
sudo tee /etc/claude-sub/infisical.env > /dev/null << ENV
INFISICAL_URL=$INFISICAL_URL
INFISICAL_PROJECT_ID=$INFISICAL_PROJECT_ID
INFISICAL_ENVIRONMENT=$INFISICAL_ENVIRONMENT
${INFISICAL_TOKEN:+INFISICAL_TOKEN=$INFISICAL_TOKEN}
${INFISICAL_CLIENT_ID:+INFISICAL_CLIENT_ID=$INFISICAL_CLIENT_ID}
${INFISICAL_CLIENT_SECRET:+INFISICAL_CLIENT_SECRET=$INFISICAL_CLIENT_SECRET}
ENV

# Restart services
sudo systemctl daemon-reload
sudo systemctl restart claude-sub
sudo systemctl start claude-sub-vault.service

# Wait for service to be ready
sleep 3

# Re-register models
echo "Re-registering claude-sub models with Shelley..."
for instance in "" personal; do
  if [ -z "$instance" ]; then
    port=8788
    display="Claude Opus (subscription)"
  else
    port=8789
    display="Claude Opus (personal)"
  fi
  
  if [ -x /usr/local/bin/claude-sub ]; then
    /usr/local/bin/claude-sub register \
      -shelley http://127.0.0.1:9999 \
      -endpoint "http://127.0.0.1:$port/v1/messages" \
      -display "$display" || true
  fi
done

echo "Bootstrap complete. claude-sub should now be available in Shelley."
