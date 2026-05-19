#!/usr/bin/env python3
"""SearXNG MCP Server — multi-engine search + Jina Reranker + cache + throttle."""

import hashlib
import json
import os
import time

import httpx
from mcp.server.fastmcp import FastMCP

SEARXNG_URL = os.getenv("SEARXNG_URL", "http://localhost:8080")
JINA_API_KEY = os.getenv("JINA_API_KEY", "")
JINA_RERANK_URL = "https://api.jina.ai/v1/rerank"

CACHE_TTL = int(os.getenv("CACHE_TTL", "300"))  # 5 min default
THROTTLE_SEC = float(os.getenv("THROTTLE_SEC", "3.0"))  # min seconds between requests

mcp = FastMCP("searxng-search")

# Simple in-memory cache + throttle
_cache: dict[str, tuple[float, dict]] = {}
_last_request: float = 0.0


def _cache_key(endpoint: str, params: dict) -> str:
    raw = f"{endpoint}|{json.dumps(params, sort_keys=True)}"
    return hashlib.sha256(raw.encode()).hexdigest()


def _cache_get(key: str) -> dict | None:
    entry = _cache.get(key)
    if entry is None:
        return None
    ts, data = entry
    if time.time() - ts > CACHE_TTL:
        del _cache[key]
        return None
    return data


def _cache_set(key: str, data: dict):
    _cache[key] = (time.time(), data)
    # Purge entries older than 2x TTL to bound memory
    cutoff = time.time() - CACHE_TTL * 2
    for k in list(_cache):
        if _cache[k][0] < cutoff:
            del _cache[k]


async def _throttle():
    global _last_request
    now = time.time()
    wait = THROTTLE_SEC - (now - _last_request)
    if wait > 0:
        import asyncio
        await asyncio.sleep(wait)
    _last_request = time.time()


async def _searxng_search(params: dict) -> dict:
    """Core search with cache + throttle."""
    key = _cache_key("/search", params)
    cached = _cache_get(key)
    if cached:
        cached["_from_cache"] = True
        return cached

    await _throttle()

    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.get(f"{SEARXNG_URL}/search", params=params)
        resp.raise_for_status()
        data = resp.json()

    _cache_set(key, data)
    return data


def _format_results(data: dict, count: int, query: str) -> dict:
    results = data.get("results", [])
    unresponsive = data.get("unresponsive_engines", [])
    from_cache = data.get("_from_cache", False)

    if not results:
        return {
            "query": query,
            "result_count": 0,
            "unresponsive_engines": [[e, r] for e, r in unresponsive],
            "from_cache": from_cache,
            "note": "No results. Engines may be rate-limited. Wait 1-2 min and retry."
        }

    output = {
        "query": query,
        "result_count": len(results),
        "unresponsive_engines": [[e, r] for e, r in unresponsive],
        "from_cache": from_cache,
        "results": []
    }

    for i, r in enumerate(results[:count]):
        output["results"].append({
            "rank": i + 1,
            "title": r.get("title", ""),
            "url": r.get("url", ""),
            "snippet": r.get("content", "")[:500],
            "engines": r.get("engines", []),
            "score": round(r.get("score", 0), 3),
            "published": r.get("publishedDate") or r.get("pubdate") or "",
        })

    return output


@mcp.tool()
async def search(
    query: str,
    count: int = 20,
    engines: str = "",
    language: str = "en",
) -> str:
    """Search via SearXNG (Mojeek + Brave + Wikipedia + DuckDuckGo).

    Independent indexes complement Google/Serper results. Has 5-min cache so
    repeated/similar queries don't consume engine quotas.

    Args:
        query: Search query
        count: Results (default 20)
        engines: Comma-separated engine override. Leave empty for all enabled.
        language: Language code (default en)
    """
    params = {"q": query, "format": "json", "language": language, "pageno": 1}
    if engines:
        params["engines"] = engines

    data = await _searxng_search(params)
    output = _format_results(data, count, query)
    return json.dumps(output, ensure_ascii=False, indent=2)


@mcp.tool()
async def search_compare(query: str, count: int = 10) -> str:
    """Cross-validate query against SearXNG. Use alongside Serper (Google).

    Returns results grouped by source engine for easy comparison.

    Args:
        query: Search query
        count: Results per engine group (default 10)
    """
    params = {"q": query, "format": "json", "language": "en", "pageno": 1}
    data = await _searxng_search(params)

    results = data.get("results", [])
    unresponsive = data.get("unresponsive_engines", [])
    from_cache = data.get("_from_cache", False)

    by_engine: dict[str, list] = {}
    for r in results[: count * 5]:
        for eng in r.get("engines", ["unknown"]):
            by_engine.setdefault(eng, []).append({
                "title": r.get("title", ""),
                "url": r.get("url", ""),
                "snippet": r.get("content", "")[:300],
                "score": round(r.get("score", 0), 3),
            })

    output = {
        "query": query,
        "total_results": len(results),
        "unresponsive_engines": [[e, r] for e, r in unresponsive],
        "from_cache": from_cache,
        "by_engine": {eng: items[:count] for eng, items in by_engine.items()},
    }
    return json.dumps(output, ensure_ascii=False, indent=2)


@mcp.tool()
async def search_and_rerank(
    query: str,
    count: int = 10,
    search_count: int = 30,
) -> str:
    """Search via SearXNG + semantic rerank via Jina Reranker.

    Best for deep research. Uses existing Jina tokens.
    Requires JINA_API_KEY set on MCP server config.

    Args:
        query: Search query
        count: Top results after reranking (default 10)
        search_count: Raw results before reranking (default 30)
    """
    if not JINA_API_KEY:
        return json.dumps({
            "error": "JINA_API_KEY not set on MCP server.",
            "hint": "Remove and re-add with: claude mcp add -e JINA_API_KEY=your_key ..."
        }, ensure_ascii=False, indent=2)

    params = {"q": query, "format": "json", "language": "en", "pageno": 1}
    data = await _searxng_search(params)

    results = data.get("results", [])[:search_count]
    from_cache = data.get("_from_cache", False)
    unresponsive = data.get("unresponsive_engines", [])

    if not results:
        return json.dumps({"query": query, "result_count": 0, "results": []}, ensure_ascii=False, indent=2)

    documents = [f"{r.get('title','')} — {r.get('content','')[:500]}" for r in results]

    async with httpx.AsyncClient(timeout=30.0) as client:
        rerank_resp = await client.post(
            JINA_RERANK_URL,
            headers={
                "Authorization": f"Bearer {JINA_API_KEY}",
                "Content-Type": "application/json",
            },
            json={
                "model": "jina-reranker-v2-base-multilingual",
                "query": query,
                "documents": documents,
                "top_n": count,
                "return_documents": False,
            },
        )
        rerank_resp.raise_for_status()
        rerank_data = rerank_resp.json()

    output = {
        "query": query,
        "method": "searxng + jina_reranker_v2",
        "unresponsive_engines": [[e, r] for e, r in unresponsive],
        "from_cache": from_cache,
        "results": []
    }

    for item in rerank_data.get("results", []):
        idx = item["index"]
        orig = results[idx]
        output["results"].append({
            "rank": item.get("rank", "?"),
            "relevance": round(item.get("relevance_score", 0), 4),
            "title": orig.get("title", ""),
            "url": orig.get("url", ""),
            "snippet": orig.get("content", "")[:500],
            "engines": orig.get("engines", []),
            "searxng_score": round(orig.get("score", 0), 3),
            "published": orig.get("publishedDate") or orig.get("pubdate") or "",
        })

    return json.dumps(output, ensure_ascii=False, indent=2)


@mcp.tool()
async def check_engines() -> str:
    """List available search engines and their rate-limit status."""
    params = {"q": "healthcheck", "format": "json"}
    key = _cache_key("/search", params)
    cached = _cache_get(key)
    if cached:
        data = cached
    else:
        await _throttle()
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(f"{SEARXNG_URL}/search", params=params)
            resp.raise_for_status()
            data = resp.json()
        _cache_set(key, data)

    unresponsive = data.get("unresponsive_engines", [])
    results = data.get("results", [])
    active: set[str] = set()
    for r in results:
        active.update(r.get("engines", []))

    return json.dumps({
        "active_engines": sorted(active),
        "unresponsive_engines": [[e, r] for e, r in unresponsive],
        "total_results": len(results),
    }, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    mcp.run()
