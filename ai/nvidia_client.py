"""OpenAI-compatible NVIDIA API client with Pydantic validation and retries."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any, TypeVar

from openai import APIConnectionError, APIStatusError, APITimeoutError, AsyncOpenAI, RateLimitError
from pydantic import BaseModel, ValidationError
from tenacity import (
    AsyncRetrying,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)


logger = logging.getLogger("job_hunter.ai.nvidia")

T = TypeVar("T", bound=BaseModel)


class NvidiaAIConfigError(RuntimeError):
    """Raised when NVIDIA API is invoked without a configured API key."""


class NvidiaResponseError(RuntimeError):
    """Raised when NVIDIA returns malformed or non-schema-compliant JSON."""


def _strip_json_fences(raw_text: str) -> str:
    text = raw_text.strip()
    fence_match = re.search(r"```(?:json)?\s*([\s\S]*?)```", text, re.IGNORECASE)
    if fence_match:
        return fence_match.group(1).strip()
    return text


class NvidiaAIClient:
    """Async client for NVIDIA NIM OpenAI-compatible inference endpoints."""

    def __init__(
        self,
        *,
        api_key: str | None,
        base_url: str = "https://integrate.api.nvidia.com/v1",
        model: str = "nvidia/nemotron-3.5-bolt-e4b",
        reasoning_effort: str | None = None,
        max_concurrent: int = 3,
        timeout_seconds: float = 35.0,
    ) -> None:
        self.api_key = (api_key or "").strip()
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.reasoning_effort = (reasoning_effort or "").strip() or None
        self._semaphore = asyncio.Semaphore(max(1, max_concurrent))
        self._client = (
            AsyncOpenAI(
                api_key=self.api_key,
                base_url=self.base_url,
                timeout=timeout_seconds,
                max_retries=0,
            )
            if self.api_key
            else None
        )

    @property
    def is_configured(self) -> bool:
        return self._client is not None

    async def complete_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        response_model: type[T],
        temperature: float = 0.1,
        max_tokens: int = 1500,
    ) -> T:
        """Invoke chat completion and validate JSON response with Pydantic."""
        if self._client is None:
            raise NvidiaAIConfigError(
                "NVIDIA_API_KEY is not configured. Add it to .env to enable AI features."
            )

        async with self._semaphore:
            async for attempt in AsyncRetrying(
                reraise=True,
                stop=stop_after_attempt(3),
                wait=wait_exponential(multiplier=1, min=1, max=8),
                retry=retry_if_exception_type(
                    (
                        RateLimitError,
                        APITimeoutError,
                        APIConnectionError,
                        APIStatusError,
                        NvidiaResponseError,
                    )
                ),
            ):
                with attempt:
                    try:
                        extra_body = (
                            {"reasoning_effort": self.reasoning_effort}
                            if self.reasoning_effort
                            else None
                        )
                        completion = await self._client.chat.completions.create(
                            model=self.model,
                            temperature=temperature,
                            max_tokens=max_tokens,
                            messages=[
                                {"role": "system", "content": system_prompt},
                                {"role": "user", "content": user_prompt},
                            ],
                            extra_body=extra_body,
                        )
                    except APIStatusError as exc:
                        if exc.status_code in {400, 401, 403, 404}:
                            raise NvidiaResponseError(
                                f"Non-retryable NVIDIA API error ({exc.status_code}): {exc}"
                            ) from exc
                        raise

                    content = (
                        completion.choices[0].message.content
                        if completion.choices
                        else ""
                    ) or ""
                    cleaned = _strip_json_fences(content)
                    try:
                        parsed_json = json.loads(cleaned)
                        return response_model.model_validate(parsed_json)
                    except (json.JSONDecodeError, ValidationError) as exc:
                        raise NvidiaResponseError(
                            f"Invalid JSON schema from NVIDIA API: {exc}"
                        ) from exc

        raise NvidiaResponseError("Exhausted retries without valid response")

    async def health_check(self) -> dict[str, Any]:
        """Verify NVIDIA API connectivity and model availability without burning tokens."""
        if self._client is None:
            return {"status": "unconfigured", "model": self.model}
        try:
            models = await self._client.models.list()
            count = len(models.data) if getattr(models, "data", None) else 0
            return {"status": "active", "model": self.model, "models_visible": count}
        except Exception as exc:
            return {"status": "error", "model": self.model, "error": str(exc)}

