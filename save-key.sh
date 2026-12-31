#!/bin/bash
# Save one free-AI API key into ~/.free-ai.env without echoing it.
# Usage: ./save-key.sh GROQ_API_KEY
set -euo pipefail
name="${1:?usage: save-key.sh ENV_NAME}"
env_file="${FREE_AI_ENV:-$HOME/.free-ai.env}"
printf 'Paste %s (input hidden): ' "$name"
IFS= read -r -s value
printf '\n'
[ -n "$value" ] || { echo "empty, aborted"; exit 1; }
touch "$env_file"
chmod 600 "$env_file"
tmp="$(mktemp)"
grep -v "^${name}=" "$env_file" > "$tmp" || true
printf '%s=%s\n' "$name" "$value" >> "$tmp"
mv "$tmp" "$env_file"
chmod 600 "$env_file"
echo "saved $name to $env_file"
