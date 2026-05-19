#!/usr/bin/env bash
set -e

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m'

echo -e "${GREEN}=== SearXNG Research Stack Setup ===${NC}"
echo ""

# --- Check Docker ---
if ! command -v docker &>/dev/null; then
    echo -e "${RED}Docker not found. Install Docker Desktop: https://www.docker.com/products/docker-desktop${NC}"
    exit 1
fi

if ! docker info &>/dev/null 2>&1; then
    echo -e "${RED}Docker is installed but not running. Start Docker Desktop first.${NC}"
    exit 1
fi
echo -e "${GREEN}✓${NC} Docker"

# --- Check Python ---
PYTHON=""
for cmd in python3 python; do
    if command -v $cmd &>/dev/null && $cmd -c "import sys; exit(0 if sys.version_info >= (3,9) else 1)" 2>/dev/null; then
        PYTHON=$cmd
        break
    fi
done
if [ -z "$PYTHON" ]; then
    echo -e "${RED}Python 3.9+ not found. Install from https://www.python.org/downloads/${NC}"
    exit 1
fi
echo -e "${GREEN}✓${NC} Python ($($PYTHON --version))"

# --- Install Python deps ---
echo ""
echo "Installing Python dependencies..."
$PYTHON -m pip install httpx mcp --quiet 2>&1 | tail -1
echo -e "${GREEN}✓${NC} httpx + mcp"

# --- Start SearXNG ---
echo ""
echo "Starting SearXNG..."
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR"

# Stop existing container if any
docker rm -f searxng 2>/dev/null && echo "  (stopped old container)" || true

docker compose up -d 2>&1

# Wait for it to be ready
echo "  waiting for SearXNG to start..."
for i in {1..30}; do
    if curl -sf "http://localhost:8080/healthz" &>/dev/null; then
        break
    fi
    sleep 1
done

# Verify
RESULT=$(curl -sf "http://localhost:8080/search?q=test&format=json" | $PYTHON -c "import sys,json; d=json.load(sys.stdin); print(len(d.get('results',[])))" 2>/dev/null || echo "0")
if [ "$RESULT" -gt 0 ]; then
    echo -e "${GREEN}✓${NC} SearXNG running (${RESULT} results on test query)"
else
    echo -e "${YELLOW}⚠${NC}  SearXNG started but search returned 0 results. Engines may need time to warm up."
fi

# --- Register MCP Server ---
echo ""
echo "Registering MCP server with Claude Code..."
MCP_SERVER_PATH="$SCRIPT_DIR/mcp-server/server.py"

# Remove old config if exists
claude mcp remove searxng-search -s local 2>/dev/null && echo "  (removed old MCP config)" || true

# Add new config
if claude mcp add searxng-search -e "SEARXNG_URL=http://localhost:8080" -- "$PYTHON" "$MCP_SERVER_PATH" 2>&1; then
    echo -e "${GREEN}✓${NC} MCP server registered"
else
    echo -e "${YELLOW}⚠${NC}  Could not auto-register MCP. Run manually:"
    echo ""
    echo "  claude mcp add searxng-search -e SEARXNG_URL=http://localhost:8080 -- $PYTHON $MCP_SERVER_PATH"
fi

# --- Done ---
echo ""
echo -e "${GREEN}=== Setup Complete ===${NC}"
echo ""
echo "MCP tools available in your next Claude Code session:"
echo "  search          — multi-engine web search"
echo "  search_compare  — cross-validate vs Google/Serper"
echo "  check_engines   — engine health check"
echo ""
echo "To add Jina Reranker (optional):"
echo "  claude mcp remove searxng-search -s local"
echo "  claude mcp add searxng-search -e SEARXNG_URL=http://localhost:8080 -e JINA_API_KEY=your_key -- $PYTHON $MCP_SERVER_PATH"
