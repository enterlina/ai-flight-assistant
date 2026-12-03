from __future__ import annotations

from app.clients.llm_client import LLMResponse


def text_response(content: str, tokens: int = 10) -> LLMResponse:
    return LLMResponse(
        content=content,
        model="test-model",
        input_tokens=tokens,
        output_tokens=tokens,
        total_tokens=tokens * 2,
        raw_message={"role": "assistant", "content": content},
    )


def tool_response(
    tool_name: str,
    arguments: str,
    call_id: str = "call_1",
) -> LLMResponse:
    message = {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {
                "id": call_id,
                "type": "function",
                "function": {"name": tool_name, "arguments": arguments},
            }
        ],
    }
    return LLMResponse(
        content=None,
        tool_calls=message["tool_calls"],
        model="test-model",
        input_tokens=5,
        output_tokens=5,
        total_tokens=10,
        raw_message=message,
    )
