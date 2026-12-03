from __future__ import annotations

import json
from unittest.mock import AsyncMock

import pytest

from app.agent.tools import ToolExecutor
from app.memory.store import MemoryStore


@pytest.mark.asyncio
async def test_search_falls_back_and_annotates_mismatches():
    memory = MemoryStore()
    memory.update_preferences(
        "user-1", {"max_budget": 10000, "currency": "RUB", "direct_only": True}
    )

    booking = AsyncMock()
    booking.search_flights = AsyncMock(
        side_effect=[
            # preferred search (direct_only=True): expensive direct only
            [
                {
                    "flight_id": "SU-120",
                    "direct": True,
                    "price": 12000,
                    "currency": "RUB",
                }
            ],
            # unrestricted fallback
            [
                {
                    "flight_id": "SU-120",
                    "direct": True,
                    "price": 12000,
                    "currency": "RUB",
                },
                {
                    "flight_id": "SU-80",
                    "direct": False,
                    "price": 8000,
                    "currency": "RUB",
                },
            ],
        ]
    )

    tools = ToolExecutor(booking, memory, "user-1")
    raw = await tools.execute(
        "search_flights",
        {
            "origin": "SVO",
            "destination": "KZN",
            "departure_date": "2026-10-10",
        },
    )
    payload = json.loads(raw)
    assert payload["matched_preferences"] is False
    assert len(payload["flights"]) == 2
    mismatches = {
        f["flight_id"]: f["preference_mismatches"] for f in payload["flights"]
    }
    assert any("бюджет" in m for m in mismatches["SU-120"])
    assert any("пересадк" in m for m in mismatches["SU-80"])


@pytest.mark.asyncio
async def test_explicit_request_overrides_saved_direct_only():
    memory = MemoryStore()
    memory.update_preferences("user-1", {"direct_only": True})

    booking = AsyncMock()
    booking.search_flights = AsyncMock(
        return_value=[
            {"flight_id": "SU-80", "direct": False, "price": 8000, "currency": "RUB"}
        ]
    )

    tools = ToolExecutor(booking, memory, "user-1")
    raw = await tools.execute(
        "search_flights",
        {
            "origin": "SVO",
            "destination": "KZN",
            "departure_date": "2026-10-10",
            "direct_only": False,
        },
    )
    payload = json.loads(raw)
    assert payload["matched_preferences"] is True
    # First call should use direct_only=False due to explicit override
    assert booking.search_flights.await_args.kwargs["direct_only"] is False
