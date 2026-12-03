from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from app.agent.prompts import SYSTEM_PROMPT, preferences_context
from app.agent.tools import TOOL_DEFINITIONS, ToolExecutor
from app.clients.booking_client import BookingServiceClient
from app.clients.llm_client import LLMClient, LLMError
from app.memory.store import MemoryStore
from app.metrics import llm_token_usage_total


@dataclass
class AgentResult:
    answer: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0


class FlightAgent:
    MAX_TOOL_ROUNDS = 8

    def __init__(
        self,
        llm: LLMClient,
        booking: BookingServiceClient,
        memory: MemoryStore,
    ) -> None:
        self.llm = llm
        self.booking = booking
        self.memory = memory

    async def handle(
        self, user_id: str, session_id: str, message: str
    ) -> AgentResult:
        prefs = self.memory.get_preferences(user_id)
        history = self.memory.get_history(user_id, session_id)

        messages: list[dict[str, Any]] = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "system",
                "content": preferences_context(prefs.to_dict()),
            },
            *history,
            {"role": "user", "content": message},
        ]

        tools = ToolExecutor(self.booking, self.memory, user_id)
        total_in = total_out = total_all = 0
        model = self.llm.model
        new_messages: list[dict[str, Any]] = [{"role": "user", "content": message}]

        for _ in range(self.MAX_TOOL_ROUNDS):
            response = await self.llm.chat(messages, tools=TOOL_DEFINITIONS)
            model = response.model or model
            total_in += response.input_tokens
            total_out += response.output_tokens
            total_all += response.total_tokens or (
                response.input_tokens + response.output_tokens
            )

            if response.total_tokens or response.input_tokens or response.output_tokens:
                llm_token_usage_total.labels(model=model, endpoint="/chat").inc(
                    response.total_tokens
                    or (response.input_tokens + response.output_tokens)
                )

            if not response.tool_calls:
                answer = (response.content or "").strip() or (
                    "Не удалось сформировать ответ. Попробуйте переформулировать запрос."
                )
                new_messages.append({"role": "assistant", "content": answer})
                self.memory.append_messages(user_id, session_id, new_messages)
                return AgentResult(
                    answer=answer,
                    model=model,
                    input_tokens=total_in,
                    output_tokens=total_out,
                    total_tokens=total_all,
                )

            assistant_msg = response.raw_message
            messages.append(assistant_msg)
            new_messages.append(assistant_msg)

            for call in response.tool_calls:
                fn = call.get("function") or {}
                name = fn.get("name") or ""
                raw_args = fn.get("arguments") or "{}"
                try:
                    args = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
                except json.JSONDecodeError:
                    args = {}
                result = await tools.execute(name, args if isinstance(args, dict) else {})
                tool_msg = {
                    "role": "tool",
                    "tool_call_id": call.get("id"),
                    "content": result,
                }
                messages.append(tool_msg)
                new_messages.append(tool_msg)

        fallback = (
            "Достигнут лимит шагов обработки. Уточните запрос или попробуйте ещё раз."
        )
        new_messages.append({"role": "assistant", "content": fallback})
        self.memory.append_messages(user_id, session_id, new_messages)
        return AgentResult(
            answer=fallback,
            model=model,
            input_tokens=total_in,
            output_tokens=total_out,
            total_tokens=total_all,
        )
