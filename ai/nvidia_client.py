"""OpenAI-compatible NVIDIA API client with Pydantic validation and retries."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from typing import Any, Sequence, TypeVar

from openai import APIConnectionError, APIStatusError, APITimeoutError, AsyncOpenAI, RateLimitError
from pydantic import BaseModel, ValidationError
from tenacity import (
    AsyncRetrying,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential,
)


logger = logging.getLogger("job_hunter.ai.nvidia")

T = TypeVar("T", bound=BaseModel)


class NvidiaAIConfigError(RuntimeError):
    """Raised when NVIDIA API is invoked without a configured API key."""


class NvidiaResponseError(RuntimeError):
    """Raised when NVIDIA returns malformed or non-schema-compliant JSON."""


class _ModelUnavailableError(NvidiaResponseError):
    """Non-retryable for the current model; immediately fails over to fallback."""


class _AuthError(NvidiaResponseError):
    """Non-retryable auth error; fails immediately without model failover."""


def _strip_json_fences(raw_text: str) -> str:
    text = raw_text.strip()
    fence_match = re.search(r"```(?:json)?\s*([\s\S]*?)```", text, re.IGNORECASE)
    if fence_match:
        return fence_match.group(1).strip()
    return text


class NvidiaAIClient:
    """Async client for NVIDIA NIM OpenAI-compatible inference endpoints."""

    DEFAULT_FALLBACK_MODELS: tuple[str, ...] = (
        "nvidia/nemotron-3-ultra-550b-a55b",
        "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning",
        "poolside/laguna-xs-2.1",
        "minimaxai/minimax-m3.1-flash",
    )

    def __init__(
        self,
        *,
        api_key: str | None,
        base_url: str = "https://integrate.api.nvidia.com/v1",
        model: str = "nvidia/nemotron-3.5-super-vl-120b-a12b",
        fallback_models: Sequence[str] | None = None,
        reasoning_effort: str | None = None,
        max_concurrent: int = 3,
        timeout_seconds: float = 25.0,
        model_cooldown_seconds: float = 300.0,
    ) -> None:
        self.api_key = (api_key or "").strip()
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.fallback_models = [
            m.strip()
            for m in (
                fallback_models
                if fallback_models is not None
                else self.DEFAULT_FALLBACK_MODELS
            )
            if m and m.strip() and m.strip() != model
        ]
        self.reasoning_effort = (reasoning_effort or "").strip() or None
        self.model_cooldown_seconds = max(10.0, float(model_cooldown_seconds))
        self._cooldown_until: dict[str, float] = {}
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

    def _candidate_models(self) -> list[str]:
        ordered: list[str] = []
        for name in (self.model, *self.fallback_models):
            clean = (name or "").strip()
            if clean and clean not in ordered:
                ordered.append(clean)
        now = time.monotonic()
        ready = [m for m in ordered if self._cooldown_until.get(m, 0.0) <= now]
        if ready:
            return ready
        # If every model hit cooldown recently, retry the soonest-expiring candidate once.
        return [min(ordered, key=lambda m: self._cooldown_until.get(m, 0.0))]

    def _extra_body_for_model(self, model_name: str) -> dict[str, Any] | None:
        if self.reasoning_effort:
            return {"reasoning_effort": self.reasoning_effort}
        if model_name.startswith("nvidia/nemotron"):
            # Disable multi-second chain-of-thought blocks on JSON extraction calls so
            # Nemotron models emit structured JSON cleanly within token/time budgets.
            return {"chat_template_kwargs": {"enable_thinking": False}}
        return None

    async def _invoke_model_json(
        self,
        *,
        model_name: str,
        system_prompt: str,
        user_prompt: str,
        response_model: type[T],
        temperature: float,
        max_tokens: int,
    ) -> T:
        assert self._client is not None
        async for attempt in AsyncRetrying(
            reraise=True,
            stop=stop_after_attempt(2),
            wait=wait_exponential(multiplier=1, min=1, max=4),
            retry=retry_if_exception(
                lambda exc: isinstance(
                    exc,
                    (
                        RateLimitError,
                        APITimeoutError,
                        APIConnectionError,
                        APIStatusError,
                        NvidiaResponseError,
                    ),
                )
                and not isinstance(exc, (_ModelUnavailableError, _AuthError))
            ),
        ):
            with attempt:
                try:
                    extra_body = self._extra_body_for_model(model_name)
                    completion = await self._client.chat.completions.create(
                        model=model_name,
                        temperature=temperature,
                        max_tokens=max_tokens,
                        messages=[
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": user_prompt},
                        ],
                        extra_body=extra_body,
                    )
                except APIStatusError as exc:
                    if exc.status_code in {401, 403}:
                        raise _AuthError(
                            f"Non-retryable NVIDIA API auth error ({exc.status_code}): {exc}"
                        ) from exc
                    if exc.status_code in {400, 404, 410}:
                        # Degraded / unavailable model endpoint -> fail over without waiting.
                        raise _ModelUnavailableError(
                            f"Model endpoint unavailable ({exc.status_code}) on {model_name}: {exc}"
                        ) from exc
                    raise

                choices = getattr(completion, "choices", None) or []
                message = getattr(choices[0], "message", None) if choices else None
                content = (getattr(message, "content", None) or "").strip()
                if not content:
                    raise NvidiaResponseError(
                        f"Empty completion payload from NVIDIA model {model_name}"
                    )
                cleaned = _strip_json_fences(content)
                try:
                    parsed_json = json.loads(cleaned)
                    return response_model.model_validate(parsed_json)
                except (json.JSONDecodeError, ValidationError) as exc:
                    raise NvidiaResponseError(
                        f"Invalid JSON schema from NVIDIA API ({model_name}): {exc}"
                    ) from exc
        raise NvidiaResponseError(f"Exhausted retries on {model_name}")

    async def complete_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        response_model: type[T],
        temperature: float = 0.1,
        max_tokens: int = 1500,
    ) -> T:
        """Invoke chat completion with automatic fallback models and Pydantic validation."""
        if self._client is None:
            raise NvidiaAIConfigError(
                "NVIDIA_API_KEY is not configured. Add it to .env to enable AI features."
            )

        last_exc: Exception | None = None
        candidates = self._candidate_models()
        async with self._semaphore:
            for model_name in candidates:
                try:
                    return await self._invoke_model_json(
                        model_name=model_name,
                        system_prompt=system_prompt,
                        user_prompt=user_prompt,
                        response_model=response_model,
                        temperature=temperature,
                        max_tokens=max_tokens,
                    )
                except _AuthError:
                    raise
                except NvidiaResponseError as exc:
                    last_exc = exc
                    self._cooldown_until[model_name] = time.monotonic() + self.model_cooldown_seconds
                    logger.warning(
                        "NVIDIA model %s failed (%s); failing over if fallback model available.",
                        model_name,
                        str(exc)[:140],
                    )
                except Exception as exc:
                    last_exc = exc
                    self._cooldown_until[model_name] = time.monotonic() + min(60.0, self.model_cooldown_seconds)
                    logger.warning(
                        "NVIDIA model %s failed (%s); failing over if fallback model available.",
                        model_name,
                        str(exc)[:140],
                    )

        if last_exc is not None:
            raise last_exc
        raise NvidiaResponseError("Exhausted NVIDIA models without valid response")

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

