#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
rm -f openai_oauth_conversation.zip
zip -r openai_oauth_conversation.zip custom_components hacs.json README.md LICENSE \
  -x '*/__pycache__/*' '*.pyc' '*.pyo' '*.env' '*/.storage/*'
echo "Built $ROOT/openai_oauth_conversation.zip"
