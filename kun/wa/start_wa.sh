#!/usr/bin/env bash
# kun WhatsApp bridge launcher: deps install once, then run bridge.mjs.
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$DIR"
if [ ! -x "$(command -v node)" ] && [ -x /usr/local/bin/node ]; then
  export PATH="/usr/local/bin:$PATH"
fi
if [ ! -d node_modules ]; then
  npm install --omit=dev --no-audit --no-fund
fi
exec node bridge.mjs
