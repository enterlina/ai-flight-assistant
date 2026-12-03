from __future__ import annotations

import json
from typing import Any, Callable, Awaitable

from app.clients.booking_client import BookingServiceClient, BookingServiceError
from app.memory.store import MemoryStore
from app.metrics import agent_tool_calls_total

TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "get_airports",
            "description": "Получить список всех доступных аэропортов (код, название, город).",
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_flights",
            "description": (
                "Найти рейсы. Учитывает сохранённые предпочтения пользователя: "
                "сначала ищет с учётом предпочтений, при необходимости — без них, "
                "и помечает несоответствия."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "origin": {
                        "type": "string",
                        "description": "Трёхбуквенный код аэропорта вылета",
                    },
                    "destination": {
                        "type": "string",
                        "description": "Трёхбуквенный код аэропорта прилёта",
                    },
                    "departure_date": {
                        "type": "string",
                        "description": "Дата вылета YYYY-MM-DD",
                    },
                    "direct_only": {
                        "type": "boolean",
                        "description": (
                            "Явное условие текущего запроса: только прямые. "
                            "Имеет приоритет над сохранённым предпочтением."
                        ),
                    },
                    "max_budget": {
                        "type": "number",
                        "description": (
                            "Явный бюджет текущего запроса. "
                            "Имеет приоритет над сохранённым предпочтением."
                        ),
                    },
                },
                "required": ["origin", "destination", "departure_date"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_booking",
            "description": "Создать бронирование выбранного рейса для текущего пользователя.",
            "parameters": {
                "type": "object",
                "properties": {
                    "flight_id": {
                        "type": "string",
                        "description": "Идентификатор рейса из результата поиска",
                    }
                },
                "required": ["flight_id"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_bookings",
            "description": "Показать все бронирования текущего пользователя.",
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "cancel_booking",
            "description": "Отменить бронирование текущего пользователя.",
            "parameters": {
                "type": "object",
                "properties": {
                    "booking_id": {
                        "type": "string",
                        "description": "Идентификатор бронирования",
                    }
                },
                "required": ["booking_id"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "save_preferences",
            "description": (
                "Сохранить или обновить явно сформулированные предпочтения пользователя "
                "(бюджет, только прямые рейсы)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "max_budget": {"type": "number"},
                    "currency": {"type": "string"},
                    "direct_only": {"type": "boolean"},
                },
                "additionalProperties": False,
            },
        },
    },
]


class ToolExecutor:
    def __init__(
        self,
        booking: BookingServiceClient,
        memory: MemoryStore,
        user_id: str,
    ) -> None:
        self.booking = booking
        self.memory = memory
        self.user_id = user_id
        self._handlers: dict[str, Callable[..., Awaitable[Any]]] = {
            "get_airports": self._get_airports,
            "search_flights": self._search_flights,
            "create_booking": self._create_booking,
            "list_bookings": self._list_bookings,
            "cancel_booking": self._cancel_booking,
            "save_preferences": self._save_preferences,
        }

    async def execute(self, name: str, arguments: dict[str, Any]) -> str:
        agent_tool_calls_total.labels(tool=name).inc()
        handler = self._handlers.get(name)
        if handler is None:
            return json.dumps({"error": f"Unknown tool: {name}"}, ensure_ascii=False)
        try:
            result = await handler(**arguments)
            return json.dumps(result, ensure_ascii=False, default=str)
        except BookingServiceError as exc:
            # 404/409/422 → observation for the model; timeout/5xx → bubble to /chat as 502
            if exc.is_infrastructure:
                raise
            return json.dumps(
                {"error": exc.user_message, "error_type": exc.error_type},
                ensure_ascii=False,
            )
        except TypeError as exc:
            return json.dumps(
                {"error": f"Некорректные аргументы инструмента: {exc}"},
                ensure_ascii=False,
            )

    async def _get_airports(self) -> Any:
        return await self.booking.get_airports()

    async def _search_flights(
        self,
        origin: str,
        destination: str,
        departure_date: str,
        direct_only: bool | None = None,
        max_budget: float | None = None,
    ) -> Any:
        prefs = self.memory.get_preferences(self.user_id)
        effective_direct = (
            direct_only if direct_only is not None else prefs.direct_only
        )
        effective_budget = (
            max_budget if max_budget is not None else prefs.max_budget
        )

        # First attempt: with preference-driven filters where possible
        prefer_direct = bool(effective_direct)
        preferred = await self.booking.search_flights(
            origin=origin,
            destination=destination,
            departure_date=departure_date,
            direct_only=prefer_direct,
        )
        if effective_budget is not None:
            matching = [f for f in preferred if f.get("price", 0) <= effective_budget]
        else:
            matching = list(preferred)

        if matching:
            return {
                "flights": matching,
                "matched_preferences": True,
                "applied": {
                    "direct_only": prefer_direct if prefer_direct else None,
                    "max_budget": effective_budget,
                },
                "notes": [],
            }

        # Fallback: unrestricted search (except explicit current-request filters)
        all_flights = await self.booking.search_flights(
            origin=origin,
            destination=destination,
            departure_date=departure_date,
            direct_only=bool(direct_only) if direct_only is not None else False,
        )

        annotated = []
        notes = []
        for flight in all_flights:
            mismatches = []
            if effective_direct and not flight.get("direct", False):
                mismatches.append("не прямой (есть пересадка)")
            if effective_budget is not None and flight.get("price", 0) > effective_budget:
                mismatches.append(
                    f"превышает бюджет {effective_budget} {prefs.currency or 'RUB'}"
                )
            annotated.append({**flight, "preference_mismatches": mismatches})
            if mismatches:
                notes.append(
                    f"{flight.get('flight_id')}: " + "; ".join(mismatches)
                )

        return {
            "flights": annotated,
            "matched_preferences": False,
            "applied": {
                "direct_only": effective_direct,
                "max_budget": effective_budget,
            },
            "notes": notes
            or (
                ["По маршруту и дате рейсов не найдено"]
                if not all_flights
                else []
            ),
        }

    async def _create_booking(self, flight_id: str) -> Any:
        return await self.booking.create_booking(self.user_id, flight_id)

    async def _list_bookings(self) -> Any:
        return await self.booking.list_bookings(self.user_id)

    async def _cancel_booking(self, booking_id: str) -> Any:
        await self.booking.cancel_booking(booking_id, self.user_id)
        return {"status": "cancelled", "booking_id": booking_id}

    async def _save_preferences(
        self,
        max_budget: float | None = None,
        currency: str | None = None,
        direct_only: bool | None = None,
    ) -> Any:
        data: dict[str, Any] = {}
        if max_budget is not None:
            data["max_budget"] = max_budget
        if currency is not None:
            data["currency"] = currency
        if direct_only is not None:
            data["direct_only"] = direct_only
        prefs = self.memory.update_preferences(self.user_id, data)
        return {"saved": prefs.to_dict()}
