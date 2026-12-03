from __future__ import annotations

import os
from typing import Any, AsyncIterator

import pytest
import respx
from httpx import ASGITransport, AsyncClient

os.environ.setdefault("LLM_API_KEY", "test-llm-key")
os.environ.setdefault("LLM_BASE_URL", "https://llm.test/v1")
os.environ.setdefault("LLM_MODEL", "test-model")
os.environ.setdefault("BOOKING_SERVICE_URL", "http://booking.test")
os.environ.setdefault("RATE_LIMIT", "1000/minute")
os.environ.setdefault("RATE_LIMIT_RETRY_AFTER_SECONDS", "30")

from app.clients.booking_client import BookingServiceClient  # noqa: E402
from app.clients.llm_client import LLMResponse  # noqa: E402
from app.config import Settings, get_settings  # noqa: E402
from app.main import create_app, limiter  # noqa: E402
from app.memory.store import MemoryStore  # noqa: E402


class ScriptedLLM:
    def __init__(self) -> None:
        self.queue: list[LLMResponse] = []
        self.model = "test-model"
        self.calls: list[list[dict[str, Any]]] = []

    def enqueue(self, *responses: LLMResponse) -> None:
        self.queue.extend(responses)

    async def start(self) -> None:
        return None

    async def aclose(self) -> None:
        return None

    async def chat(self, messages, tools=None, tool_choice="auto"):  # noqa: ANN001
        self.calls.append(messages)
        if not self.queue:
            return LLMResponse(
                content="Нет заготовленного ответа LLM",
                model=self.model,
                input_tokens=1,
                output_tokens=1,
                total_tokens=2,
                raw_message={
                    "role": "assistant",
                    "content": "Нет заготовленного ответа LLM",
                },
            )
        return self.queue.pop(0)


@pytest.fixture
def settings() -> Settings:
    get_settings.cache_clear()
    return Settings(
        llm_api_key="test-llm-key",
        llm_base_url="https://llm.test/v1",
        llm_model="test-model",
        booking_service_url="http://booking.test",
        rate_limit="1000/minute",
        rate_limit_retry_after_seconds=30,
    )


@pytest.fixture
def scripted_llm() -> ScriptedLLM:
    return ScriptedLLM()


@pytest.fixture
def booking_mock() -> respx.MockRouter:
    with respx.mock(base_url="http://booking.test", assert_all_called=False) as router:
        yield router


@pytest.fixture
async def app_client(
    settings: Settings, scripted_llm: ScriptedLLM
) -> AsyncIterator[tuple[AsyncClient, Any, ScriptedLLM, MemoryStore]]:
    get_settings.cache_clear()
    try:
        limiter._storage.reset()  # type: ignore[attr-defined]
    except Exception:
        pass

    memory = MemoryStore()
    booking = BookingServiceClient("http://booking.test", timeout=2.0)
    await booking.start()
    application = create_app(
        settings, memory=memory, llm=scripted_llm, booking=booking
    )

    transport = ASGITransport(app=application)
    async with application.router.lifespan_context(application):
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            yield client, application, scripted_llm, memory

    await booking.aclose()
