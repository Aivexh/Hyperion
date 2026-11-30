"""Web search with honest, typed outcomes.

HTTP 202 means "accepted", not "here are results". The DuckDuckGo Instant Answer
endpoint in particular returns 202 with an empty body when it throttles a
client. We retry a bounded number of times and then report UNAVAILABLE; we never
substitute canned knowledge or pretend a search succeeded.

NOTE: the DuckDuckGo Instant Answer API is an encyclopedic-abstract lookup, not
a web/news search. Queries like "latest developments in AI agents" will usually
come back EMPTY. Real research needs a keyed provider (Tavily, Brave Search,
SerpAPI...). ``SEARCH_PROVIDER`` / ``SEARCH_API_KEY`` are reserved for that.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, List, Optional, Tuple

DDG_URL = "https://api.duckduckgo.com/"
Fetch = Callable[[str, dict, float], Tuple[int, str]]


class SearchStatus(str, Enum):
    OK = "ok"
    EMPTY = "empty"
    RATE_LIMITED = "rate_limited"
    AUTH_ERROR = "auth_error"
    TIMEOUT = "timeout"
    UNAVAILABLE = "unavailable"   # 202 never resolved, 5xx, network down
    BAD_RESPONSE = "bad_response"  # invalid JSON / unexpected schema


@dataclass
class SearchResult:
    status: SearchStatus
    provider: str = "duckduckgo-instant-answer"
    results: List[dict] = field(default_factory=list)  # {"title","snippet","url"}
    error: Optional[str] = None

    @property
    def ok(self) -> bool:
        return self.status == SearchStatus.OK

    def render(self, query: str) -> str:
        if not self.ok:
            return self.error or f"Search failed ({self.status.value})."
        lines = [f"Search results for '{query}' (via {self.provider}):"]
        for i, r in enumerate(self.results, 1):
            src = f" — {r['url']}" if r.get("url") else ""
            lines.append(f"{i}. {r['snippet']}{src}")
        return "\n".join(lines)


def _default_fetch(url: str, params: dict, timeout: float) -> Tuple[int, str]:
    import httpx  # lazy: keeps the module importable without httpx installed

    with httpx.Client(timeout=timeout, follow_redirects=True,
                      headers={"User-Agent": "HyperionAgent/2.0"}) as client:
        r = client.get(url, params=params)
        return r.status_code, r.text


def _flatten_topics(topics) -> List[dict]:
    out: List[dict] = []
    if not isinstance(topics, list):
        return out
    for item in topics:
        if not isinstance(item, dict):
            continue
        text = item.get("Text")
        if isinstance(text, str) and text.strip():
            out.append({"title": text.strip()[:80], "snippet": text.strip(),
                        "url": item.get("FirstURL") if isinstance(item.get("FirstURL"), str) else ""})
        if item.get("Topics"):
            out.extend(_flatten_topics(item["Topics"]))
    return out


def search_web(
    query: str,
    *,
    fetch: Fetch = _default_fetch,
    sleep: Callable[[float], None] = time.sleep,
    timeout: float = 6.0,
    max_attempts: int = 3,
    max_results: int = 5,
) -> SearchResult:
    q = (query or "").strip()
    if not q:
        return SearchResult(SearchStatus.BAD_RESPONSE, error="Search error: empty query.")

    params = {"q": q, "format": "json", "no_html": "1", "skip_disambig": "1"}
    last_status = None
    for attempt in range(max_attempts):
        try:
            status, body = fetch(DDG_URL, params, timeout)
        except Exception as exc:  # noqa: BLE001 - classify, don't crash the agent
            name = type(exc).__name__
            if "Timeout" in name:
                return SearchResult(SearchStatus.TIMEOUT, error="Search timed out.")
            return SearchResult(SearchStatus.UNAVAILABLE, error=f"Search provider unreachable ({name}).")

        last_status = status
        if status == 202:           # accepted, not answered: retry with backoff
            if attempt < max_attempts - 1:
                sleep(0.5 * (attempt + 1))
                continue
            return SearchResult(
                SearchStatus.UNAVAILABLE,
                error=("Search provider accepted the request (HTTP 202) but never returned results "
                       f"after {max_attempts} attempts. This is typically throttling; no results were retrieved."),
            )
        if status == 429:
            return SearchResult(SearchStatus.RATE_LIMITED, error="Search provider rate limit hit (HTTP 429). Try again later.")
        if status in (401, 403):
            return SearchResult(SearchStatus.AUTH_ERROR, error=f"Search provider rejected the request (HTTP {status}); check credentials/access.")
        if status >= 500:
            return SearchResult(SearchStatus.UNAVAILABLE, error=f"Search provider outage (HTTP {status}).")
        if status != 200:
            return SearchResult(SearchStatus.UNAVAILABLE, error=f"Unexpected search response (HTTP {status}).")
        break

    try:
        data = json.loads(body)
    except (ValueError, TypeError):
        return SearchResult(SearchStatus.BAD_RESPONSE, error="Search provider returned invalid JSON.")
    if not isinstance(data, dict):
        return SearchResult(SearchStatus.BAD_RESPONSE, error="Search provider returned an unexpected JSON shape.")

    results: List[dict] = []
    abstract = data.get("AbstractText")
    if isinstance(abstract, str) and abstract.strip():
        url = data.get("AbstractURL")
        results.append({"title": str(data.get("Heading") or q), "snippet": abstract.strip(),
                        "url": url if isinstance(url, str) else ""})
    results.extend(_flatten_topics(data.get("RelatedTopics")))
    results = results[:max_results]
    if not results:
        return SearchResult(SearchStatus.EMPTY,
                            error=f"No results found for '{q}'. This provider only covers encyclopedic topics; "
                                  "it is not a full web/news search.")
    return SearchResult(SearchStatus.OK, results=results)
