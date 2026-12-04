"""Shared IPv4 + HTTP/1.1 + retry-hardened HTTP client for live public data ingestion.

Host transport constraint: IPv6 TLS handshakes intermittently time out or drop on this
macOS environment, and HTTP/2 triggers framing errors on Sigstore Rekor. Every ingester
uses IPv4 (`local_address="0.0.0.0"`), HTTP/1.1 (`http2=False`), `follow_redirects=True`,
and bounded exponential backoff retries.
"""

from __future__ import annotations

import time
from typing import Any

import httpx

DEFAULT_USER_AGENT = (
    "Unbreak-AnyMolecule/0.1.0 (+https://github.com/pjrpjr/unbreak-anymolecule; "
    "public-chemical-safety-research)"
)


def make_http_client(
    *,
    timeout: float = 45.0,
    retries: int = 3,
    headers: dict[str, str] | None = None,
) -> httpx.Client:
    """Create an IPv4 + HTTP/1.1 httpx.Client with connection retries."""
    transport = httpx.HTTPTransport(
        local_address="0.0.0.0",
        retries=retries,
        http2=False,
    )
    merged_headers = {"User-Agent": DEFAULT_USER_AGENT}
    if headers:
        merged_headers.update(headers)
    return httpx.Client(
        transport=transport,
        timeout=timeout,
        follow_redirects=True,
        http2=False,
        headers=merged_headers,
    )


def get_with_retries(
    client: httpx.Client,
    url: str,
    *,
    max_attempts: int = 4,
    base_backoff_sec: float = 1.0,
    headers: dict[str, str] | None = None,
    params: dict[str, Any] | None = None,
) -> httpx.Response:
    """Execute GET with exponential backoff on 429/5xx or transient network errors."""
    last_exc: Exception | None = None
    for attempt in range(max_attempts):
        try:
            resp = client.get(url, headers=headers, params=params)
            if resp.status_code in {429, 500, 502, 503, 504} and attempt < max_attempts - 1:
                time.sleep(base_backoff_sec * (2**attempt))
                continue
            return resp
        except httpx.HTTPError as exc:
            last_exc = exc
            if attempt < max_attempts - 1:
                time.sleep(base_backoff_sec * (2**attempt))
                continue
            raise
    if last_exc is not None:
        raise last_exc
    raise RuntimeError(f"Exhausted retries fetching {url}")


def download_file_streaming(
    url: str,
    dest_path: Any,
    *,
    timeout: float = 180.0,
    max_attempts: int = 4,
    chunk_size: int = 131072,
) -> int:
    """Stream a large file to disk over IPv4 + HTTP/1.1 with atomic temp replace."""
    from pathlib import Path

    dest = Path(dest_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    last_exc: Exception | None = None

    for attempt in range(max_attempts):
        try:
            with make_http_client(timeout=timeout) as client, client.stream("GET", url) as resp:
                resp.raise_for_status()
                total = 0
                with tmp.open("wb") as fh:
                    for chunk in resp.iter_bytes(chunk_size=chunk_size):
                        if chunk:
                            fh.write(chunk)
                            total += len(chunk)
            tmp.replace(dest)
            return total
        except (httpx.HTTPError, OSError) as exc:
            last_exc = exc
            if attempt < max_attempts - 1:
                time.sleep(2.0 * (2**attempt))
                continue
            raise
    if last_exc is not None:
        raise last_exc
    raise RuntimeError(f"Failed to stream {url}")
