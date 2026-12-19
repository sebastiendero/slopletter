#!/usr/bin/env bash
set -euo pipefail

# Bootstrap Slop Letter on a Linux VPS for a 4-agent Paperclip editorial team.
# Safe & idempotent: never overwrites existing secrets in ~/.slopletter.env.

REPO_URL="${SLOPLETTER_REPO:-https://github.com/sebastiendero/slopletter.git}"
TARGET_DIR="${SLOPLETTER_DIR:-$HOME/slopletter}"
ENV_FILE="$HOME/.slopletter.env"

echo "[1/5] Syncing repository into $TARGET_DIR..."
if [ -d "$TARGET_DIR/.git" ]; then
  git -C "$TARGET_DIR" pull --ff-only origin main
else
  git clone "$REPO_URL" "$TARGET_DIR"
fi

echo "[2/5] Setting up Python virtual environment..."
cd "$TARGET_DIR"
if [ ! -d ".venv" ]; then
  python3 -m venv .venv
fi
.venv/bin/pip install --quiet --upgrade pip
.venv/bin/pip install --quiet -r requirements.txt

echo "[3/5] Checking Node & Monid CLI (optional for VPS-side X/Reddit/TinyFish)..."
if command -v npm >/dev/null 2>&1; then
  if ! command -v monid >/dev/null 2>&1; then
    npm install -g @monid-ai/cli@latest
  fi
  monid --version || true
else
  echo "  npm not found — skipping Monid CLI install (GitHub Actions still runs Monid in the cloud)."
fi

echo "[4/5] Preparing $ENV_FILE (mode 600)..."
if [ ! -f "$ENV_FILE" ]; then
  cat <<'EOF' > "$ENV_FILE"
# Fill in your keys, then run: source ~/.slopletter.env
export SITE_URL="https://slopletter.com"
export OPENROUTER_API_KEY=""
export MONID_API_KEY=""
export GITHUB_TOKEN=""
EOF
  chmod 600 "$ENV_FILE"
  echo "  Created $ENV_FILE — fill in OPENROUTER_API_KEY (and optional MONID_API_KEY / GITHUB_TOKEN)."
else
  chmod 600 "$ENV_FILE"
  echo "  Keeping existing $ENV_FILE."
fi

echo "[5/5] Running offline test suite & checking live MCP endpoint..."
.venv/bin/python -m unittest test_newsroom.py test_editorial_writer.py test_monid_osint.py -q
curl -fsS https://slopletter.com/.well-known/mcp.json >/dev/null && echo "  Live MCP discovery OK: https://slopletter.com/.well-known/mcp.json"

echo ""
echo "Ready! Next steps inside Paperclip:"
echo "  1. Create company 'Slop Letter' with workspace: $TARGET_DIR"
echo "  2. Connect MCP server: https://slopletter.com/mcp (Streamable HTTP 2025-03-26)"
echo "  3. Import the 4 agents from $TARGET_DIR/paperclip/org.json & paperclip/agents/"
