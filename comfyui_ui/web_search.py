"""Keyless web search for the Chat page.

When the user enables **Web search**, the latest question is sent to
DuckDuckGo's HTML results page and the top results are added to the model's
system prompt as context. No API key is needed; the results are fetched by
OpenSail itself and then answered by the local model.
"""

from __future__ import annotations

import html
import re
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlparse

import requests

_SEARCH_URL = "https://html.duckduckgo.com/html/"
_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)
_MAX_RESULTS = 5
_MAX_QUERY_CHARS = 500


class _DuckDuckGoParser(HTMLParser):
    """Collect result titles, URLs and snippets from DuckDuckGo's HTML."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.results: list[dict] = []
        self._field: str | None = None
        self._depth = 0
        self._chunks: list[str] = []

    def handle_starttag(self, tag: str, attrs: list) -> None:
        classes = (dict(attrs).get("class") or "").split()
        if self._field is not None:
            self._depth += 1
            return
        if tag == "a" and "result__a" in classes:
            href = dict(attrs).get("href") or ""
            self.results.append(
                {"title": "", "url": _clean_url(href), "snippet": ""}
            )
            self._field = "title"
            self._depth = 1
            self._chunks = []
        elif tag == "a" and "result__snippet" in classes and self.results:
            self._field = "snippet"
            self._depth = 1
            self._chunks = []

    def handle_endtag(self, tag: str) -> None:
        if self._field is None:
            return
        self._depth -= 1
        if self._depth > 0:
            return
        text = re.sub(r"\s+", " ", "".join(self._chunks)).strip()
        if self.results and self._field == "title":
            self.results[-1]["title"] = text
        elif self.results and self._field == "snippet":
            self.results[-1]["snippet"] = text
        self._field = None
        self._chunks = []

    def handle_data(self, data: str) -> None:
        if self._field is not None:
            self._chunks.append(data)


def _clean_url(url: str) -> str:
    """Unwrap DuckDuckGo redirect links and make protocol-relative URLs HTTPS."""
    url = html.unescape((url or "").strip())
    if url.startswith("//"):
        url = f"https:{url}"
    parsed = urlparse(url)
    host = (parsed.netloc or "").lower()
    if "duckduckgo.com" in host and parsed.path.startswith("/l/"):
        target = parse_qs(parsed.query).get("uddg", [""])[0]
        if target:
            return target
    return url


def search(query: str, max_results: int = _MAX_RESULTS) -> list[dict]:
    """Return up to ``max_results`` web results for ``query``.

    Raises ``requests.RequestException`` when DuckDuckGo cannot be reached and
    ``RuntimeError`` when it refuses the request. Callers can surface the
    message and continue without search context.
    """
    query = (query or "").strip()[:_MAX_QUERY_CHARS]
    if not query:
        return []
    response = requests.post(
        _SEARCH_URL,
        data={"q": query},
        headers={"User-Agent": _USER_AGENT},
        timeout=15,
    )
    response.raise_for_status()
    parser = _DuckDuckGoParser()
    parser.feed(response.text)
    results = []
    seen = set()
    for result in parser.results:
        url = result.get("url") or ""
        if not url.startswith(("http://", "https://")):
            continue
        # Sponsored links redirect through DuckDuckGo's ad tracker.
        if "duckduckgo.com/y.js" in url:
            continue
        if url in seen:
            continue
        seen.add(url)
        results.append(result)
        if len(results) >= max_results:
            break
    return results


def latest_user_text(messages: list) -> str:
    """Extract the text of the most recent user message for the search query."""
    for message in reversed(messages):
        if message.get("role") != "user":
            continue
        content = message.get("content")
        if isinstance(content, str):
            return content.strip()
        if isinstance(content, list):
            parts = [
                part.get("text", "")
                for part in content
                if isinstance(part, dict) and part.get("type") == "text"
            ]
            return " ".join(parts).strip()
    return ""


def format_results(query: str, results: list[dict]) -> str:
    """Render results as instructions plus numbered sources for the prompt."""
    lines = [
        "Web search results for the user's latest question:",
        f'Query: "{query}"',
        "",
    ]
    for index, result in enumerate(results, 1):
        title = result.get("title") or result.get("url") or "Untitled"
        snippet = result.get("snippet") or ""
        lines.append(f"{index}. {title}")
        lines.append(f"   URL: {result.get('url', '')}")
        if snippet:
            lines.append(f"   Summary: {snippet}")
    lines += [
        "",
        "Use these results to answer the latest question. Cite the sources by "
        "including their URLs when you rely on them. If the results do not "
        "contain the answer, say so instead of inventing facts.",
    ]
    return "\n".join(lines)


def add_search_context(messages: list, query: str, results: list[dict]) -> list:
    """Return ``messages`` with the search results added to the system prompt.

    The original list is not mutated. If the conversation already starts with
    a system message its content is extended; otherwise a new system message is
    inserted at the front. Keeping the context in the system message avoids
    inserting an extra system turn between user and assistant messages, which
    not every chat template accepts.
    """
    context = format_results(query, results)
    updated = [dict(message) for message in messages]
    if updated and updated[0].get("role") == "system":
        existing = updated[0].get("content", "")
        updated[0]["content"] = (
            f"{existing}\n\n{context}" if existing else context
        )
    else:
        updated.insert(0, {"role": "system", "content": context})
    return updated
