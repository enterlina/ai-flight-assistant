from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

import httpx


class LLMError(Exception):
    def __init__(self, message: str, *, user_message: str | None = None) -> None:
        super().__init__(message)
        self.user_message = user_message or "Внешний LLM API недоступен или вернул ошибку"


@dataclass
class LLMResponse:
    content: str | None
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    model: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    raw_message: dict[str, Any] = field(default_factory=dict)


class LLMClient:
    """Async OpenAI-compatible chat client with concurrency limit."""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        model: str,
        timeout: float = 60.0,
        max_concurrent: int = 5,
    ) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout
        self._semaphore = asyncio.Semaphore(max_concurrent)
        self._client: httpx.AsyncClient | None = None

    async def start(self) -> None:
        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            timeout=self.timeout,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
        )

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    @property
    def client(self) -> httpx.AsyncClient:
        if self._client is None:
            raise RuntimeError("LLMClient is not started")
        return self._client

    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str | dict[str, Any] | None = "auto",
    ) -> LLMResponse:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
        }
        if tools:
            payload["tools"] = tools
            if tool_choice is not None:
                payload["tool_choice"] = tool_choice

        async with self._semaphore:
            try:
                response = await self.client.post("/chat/completions", json=payload)
            except httpx.TimeoutException as exc:
                raise LLMError(
                    "LLM API timeout",
                    user_message="Внешний LLM API не ответил вовремя",
                ) from exc
            except httpx.HTTPError as exc:
                raise LLMError(
                    "LLM API unavailable",
                    user_message="Внешний LLM API недоступен",
                ) from exc

        if response.status_code >= 400:
            raise LLMError(
                f"LLM API returned {response.status_code}",
                user_message="Внешний LLM API вернул ошибку",
            )

        try:
            data = response.json()
        except ValueError as exc:
            raise LLMError(
                "LLM API returned non-JSON body",
                user_message="Внешний LLM API вернул некорректный ответ",
            ) from exc

        if isinstance(data, dict) and data.get("error") and not data.get("choices"):
            raise LLMError(
                "LLM API returned error payload",
                user_message="Внешний LLM API вернул ошибку",
            )

        choices = data.get("choices") if isinstance(data, dict) else None
        if not choices:
            raise LLMError(
                "LLM API response has no choices",
                user_message="Внешний LLM API вернул пустой ответ",
            )

        choice = choices[0].get("message") if isinstance(choices[0], dict) else None
        if not isinstance(choice, dict):
            raise LLMError(
                "LLM API response missing message",
                user_message="Внешний LLM API вернул некорректный ответ",
            )

        usage = data.get("usage") or {}
        tool_calls = choice.get("tool_calls") or []

        return LLMResponse(
            content=choice.get("content"),
            tool_calls=tool_calls,
            model=data.get("model") or self.model,
            input_tokens=int(usage.get("prompt_tokens") or 0),
            output_tokens=int(usage.get("completion_tokens") or 0),
            total_tokens=int(usage.get("total_tokens") or 0),
            raw_message=choice,
        )
