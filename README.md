# SearXNG Research Stack

Zero-cost multi-engine search for AI market research. Drop-in complement to Google/Serper.

## Quick Start

```bash
# 1. Start SearXNG
docker compose up -d

# 2. Verify
curl "http://localhost:8080/search?q=test&format=json"
```

## Add to Claude Code

```bash
claude mcp add searxng-search -e SEARXNG_URL=http://localhost:8080 -- python3 mcp-server/server.py
```

(Add `-e JINA_API_KEY=your_key` for semantic reranking)

## Engines

| Engine | Type | Status |
|--------|------|--------|
| Brave | 30B+ independent index | Working |
| Mojeek | UK independent index | Working |
| Presearch | Decentralized | Working |
| Marginalia | Non-commercial sites | Working |
| Wikipedia | Knowledge base | Working |
| Wikidata | Structured data | Working |
| Google News | Real-time news | Working |
| Bing News | Real-time news | Working |

## MCP Tools

| Tool | What |
|------|------|
| `search` | Multi-engine search |
| `search_compare` | Group results by engine for cross-validation |
| `search_and_rerank` | Search + Jina semantic rerank (needs API key) |
| `check_engines` | View engine health |

## Cost

$0. Serper is fixed-cost MCP, SearXNG is self-hosted, Jina is ~$0.02/project.
