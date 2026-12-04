"""Base source connector with SHA-256 disk JSON caching and retry/stats tracking."""

from __future__ import annotations

import hashlib
import html
import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import requests

from pipeline.models import ConnectorStats

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CACHE_DIR = PROJECT_ROOT / "data" / "cache"

_HTML_TAG_RE = re.compile(r"<[^>]+>")
_MULTI_SPACE_RE = re.compile(r"[ \t\r\f\v]+")
_MULTI_NEWLINE_RE = re.compile(r"\n{3,}")


def clean_html_text(raw: str) -> str:
    """Convert HTML/escaped text into clean readable plain text."""
    if not raw:
        return ""
    text = html.unescape(raw)
    # Replace block tags with newlines before stripping tags
    text = re.sub(r"</?(?:p|div|li|br|h[1-6]|tr)[^>]*>", "\n", text, flags=re.IGNORECASE)
    text = _HTML_TAG_RE.sub(" ", text)
    text = html.unescape(text)
    lines = [_MULTI_SPACE_RE.sub(" ", line).strip() for line in text.splitlines()]
    cleaned = "\n".join(line for line in lines if line)
    return _MULTI_NEWLINE_RE.sub("\n\n", cleaned).strip()


class BaseConnector:
    """Base HTTP connector with deterministic SHA-256 disk caching."""

    source_name: str = "base"

    def __init__(
        self,
        cache_dir: Optional[Path] = None,
        use_cache: bool = True,
        timeout: int = 20,
        max_retries: int = 2,
    ) -> None:
        self.cache_dir = Path(cache_dir) if cache_dir else DEFAULT_CACHE_DIR
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.use_cache = use_cache
        self.timeout = timeout
        self.max_retries = max_retries
        self.session = requests.Session()
        self.stats = ConnectorStats(source=self.source_name)

    def reset_stats(self) -> None:
        """Reset per-run stats."""
        self.stats = ConnectorStats(source=self.source_name)

    @staticmethod
    def _cache_key(source: str, query: Any) -> str:
        """Generate deterministic SHA-256 key from source + query."""
        canonical_query = (
            query if isinstance(query, str) else json.dumps(query, sort_keys=True, separators=(",", ":"))
        )
        raw_key = f"{source}::{canonical_query}"
        return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()

    def _cache_path(self, source: str, query: Any) -> Path:
        return self.cache_dir / f"{self._cache_key(source, query)}.json"

    def read_cache(self, source: str, query: Any) -> Optional[Any]:
        """Return cached payload if present and caching is enabled."""
        if not self.use_cache:
            return None
        path = self._cache_path(source, query)
        if not path.exists():
            return None
        try:
            with path.open("r", encoding="utf-8") as f:
                envelope = json.load(f)
            self.stats.cache_hits += 1
            return envelope.get("payload")
        except Exception as exc:
            self.stats.errors += 1
            self.stats.error_messages.append(f"Cache read error ({path.name}): {exc}")
            return None

    def write_cache(self, source: str, query: Any, payload: Any) -> None:
        """Persist response payload to disk cache."""
        path = self._cache_path(source, query)
        envelope = {
            "source": source,
            "query": query,
            "cached_at": datetime.now(timezone.utc).isoformat(),
            "payload": payload,
        }
        try:
            with path.open("w", encoding="utf-8") as f:
                json.dump(envelope, f, ensure_ascii=False, indent=2)
        except Exception as exc:
            self.stats.errors += 1
            self.stats.error_messages.append(f"Cache write error ({path.name}): {exc}")

    def request_json(
        self,
        method: str,
        url: str,
        *,
        cache_source: Optional[str] = None,
        cache_query: Any = None,
        params: Optional[dict[str, Any]] = None,
        headers: Optional[dict[str, str]] = None,
        json_body: Optional[dict[str, Any]] = None,
    ) -> Optional[Any]:
        """Execute an HTTP request with SHA-256 disk caching and retry handling."""
        c_source = cache_source or self.source_name
        c_query = cache_query if cache_query is not None else {
            "method": method.upper(),
            "url": url,
            "params": params or {},
            "json": json_body,
        }

        cached = self.read_cache(c_source, c_query)
        if cached is not None:
            return cached

        attempt = 0
        while True:
            self.stats.requests_made += 1
            try:
                resp = self.session.request(
                    method=method.upper(),
                    url=url,
                    params=params,
                    headers=headers,
                    json=json_body,
                    timeout=self.timeout,
                )
                if resp.status_code in (429, 500, 502, 503, 504) and attempt < self.max_retries:
                    attempt += 1
                    self.stats.retries += 1
                    time.sleep(0.6 * (2 ** (attempt - 1)))
                    continue
                resp.raise_for_status()
                data = resp.json()
                self.write_cache(c_source, c_query, data)
                return data
            except requests.HTTPError as exc:
                status = exc.response.status_code if exc.response is not None else 0
                if status in (429, 500, 502, 503, 504) and attempt < self.max_retries:
                    attempt += 1
                    self.stats.retries += 1
                    time.sleep(0.6 * (2 ** (attempt - 1)))
                    continue
                self.stats.errors += 1
                self.stats.error_messages.append(f"{url}: {exc}")
                return None
            except requests.RequestException as exc:
                if attempt < self.max_retries:
                    attempt += 1
                    self.stats.retries += 1
                    time.sleep(0.6 * (2 ** (attempt - 1)))
                    continue
                self.stats.errors += 1
                self.stats.error_messages.append(f"{url}: {exc}")
                return None
            except ValueError as exc:
                self.stats.errors += 1
                self.stats.error_messages.append(f"{url} invalid JSON: {exc}")
                return None
