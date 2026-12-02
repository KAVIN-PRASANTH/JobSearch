"""HTTP request execution with Tenacity retries and Retry-After handling."""

from __future__ import annotations

import asyncio
import logging
from typing import Any
from urllib.parse import urlparse

import httpx
from tenacity import (
    AsyncRetrying,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from core.rate_limiter import DomainRateLimiter


logger = logging.getLogger("job_hunter.http")


class RetryableHTTPError(Exception):
    """Raised when an HTTP response is transient (429 or 5xx) and should retry."""

    def __init__(
        self, status_code: int, message: str, retry_after: float | None = None
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.retry_after = retry_after


def _parse_retry_after(header_value: str | None) -> float | None:
    if not header_value:
        return None
    try:
        return max(0.0, float(header_value.strip()))
    except ValueError:
        return None


async def _request_with_retry(
    client: httpx.AsyncClient,
    url: str,
    *,
    method: str = "GET",
    rate_limiter: DomainRateLimiter | None = None,
    params: dict[str, Any] | None = None,
    json_body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    max_attempts: int = 3,
    follow_redirects: bool = True,
) -> httpx.Response:
    """Execute GET/POST with rate limiting, Retry-After backoff, and Tenacity retries."""
    domain_key = urlparse(url).netloc or "default"

    async def _send() -> httpx.Response:
        if method.upper() == "POST":
            return await client.post(
                url,
                params=params,
                json=json_body,
                headers=headers,
                follow_redirects=follow_redirects,
            )
        return await client.get(
            url,
            params=params,
            headers=headers,
            follow_redirects=follow_redirects,
        )

    async for attempt in AsyncRetrying(
        reraise=True,
        stop=stop_after_attempt(max_attempts),
        wait=wait_exponential(multiplier=1, min=1, max=8),
        retry=retry_if_exception_type(
            (
                httpx.TimeoutException,
                httpx.TransportError,
                RetryableHTTPError,
            )
        ),
    ):
        with attempt:
            if rate_limiter is not None:
                await rate_limiter.acquire(domain_key)
                async with rate_limiter.semaphore:
                    response = await _send()
            else:
                response = await _send()

            if response.status_code == 429:
                retry_after = _parse_retry_after(response.headers.get("Retry-After"))
                wait_seconds = max(2.0, retry_after if retry_after is not None else 3.0)
                if rate_limiter is not None:
                    await rate_limiter.penalize(domain_key, wait_seconds)
                logger.warning(
                    "HTTP 429 rate-limited on %s; backing off %.1fs", url, wait_seconds
                )
                await asyncio.sleep(min(wait_seconds, 10.0))
                raise RetryableHTTPError(
                    429, f"Rate limited by {domain_key}", retry_after=wait_seconds
                )

            if response.status_code == 304:
                return response

            if response.status_code >= 500:
                raise RetryableHTTPError(
                    response.status_code,
                    f"Server error {response.status_code} for {url}",
                )

            response.raise_for_status()
            return response

    raise RuntimeError(f"Exhausted retries for {url}")


async def fetch_json_with_retry(
    client: httpx.AsyncClient,
    url: str,
    *,
    rate_limiter: DomainRateLimiter | None = None,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    max_attempts: int = 3,
) -> Any:
    """Fetch JSON from an endpoint with rate limiting and exponential backoff."""
    response = await _request_with_retry(
        client,
        url,
        rate_limiter=rate_limiter,
        params=params,
        headers=headers,
        max_attempts=max_attempts,
    )
    return response.json()


async def fetch_json_conditional(
    client: httpx.AsyncClient,
    url: str,
    *,
    rate_limiter: DomainRateLimiter | None = None,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    etag: str | None = None,
    last_modified: str | None = None,
    max_attempts: int = 3,
) -> tuple[Any, bool, str | None, str | None]:
    """Fetch JSON with ETag / If-Modified-Since short-circuiting.

    Returns (payload, not_modified, response_etag, response_last_modified).
    """
    req_headers = dict(headers or {})
    if etag:
        req_headers["If-None-Match"] = etag
    if last_modified:
        req_headers["If-Modified-Since"] = last_modified

    response = await _request_with_retry(
        client,
        url,
        rate_limiter=rate_limiter,
        params=params,
        headers=req_headers or None,
        max_attempts=max_attempts,
    )
    resp_etag = response.headers.get("ETag") or etag
    resp_lm = response.headers.get("Last-Modified") or last_modified
    if response.status_code == 304:
        return None, True, resp_etag, resp_lm
    return response.json(), False, resp_etag, resp_lm


async def post_json_with_retry(
    client: httpx.AsyncClient,
    url: str,
    *,
    json_body: dict[str, Any] | None = None,
    rate_limiter: DomainRateLimiter | None = None,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    max_attempts: int = 3,
) -> Any:
    """POST JSON payload with rate limiting and exponential backoff."""
    response = await _request_with_retry(
        client,
        url,
        method="POST",
        rate_limiter=rate_limiter,
        params=params,
        json_body=json_body,
        headers=headers,
        max_attempts=max_attempts,
    )
    return response.json()


async def fetch_text_with_retry(
    client: httpx.AsyncClient,
    url: str,
    *,
    rate_limiter: DomainRateLimiter | None = None,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    max_attempts: int = 3,
) -> tuple[str, str]:
    """Fetch text and final resolved URL from an HTTP endpoint with retries."""
    response = await _request_with_retry(
        client,
        url,
        rate_limiter=rate_limiter,
        params=params,
        headers=headers,
        max_attempts=max_attempts,
    )
    return response.text, str(response.url)

