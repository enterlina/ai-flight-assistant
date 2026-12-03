from __future__ import annotations

import asyncio
import json

import pytest
from httpx import Response

from tests.helpers import text_response, tool_response


AIRPORTS = [
    {"code": "SVO", "name": "Шереметьево", "city": "Москва"},
    {"code": "DME", "name": "Домодедово", "city": "Москва"},
    {"code": "KZN", "name": "Казань", "city": "Казань"},
]

FLIGHTS = [
    {
        "flight_id": "SU-100",
        "origin": "SVO",
        "destination": "KZN",
        "departure_at": "2026-10-10T09:00:00+03:00",
        "arrival_at": "2026-10-10T10:35:00+03:00",
        "direct": True,
        "price": 7500,
        "currency": "RUB",
        "seats_available": 8,
    }
]


@pytest.mark.asyncio
async def test_airports_and_city_to_code(app_client, booking_mock, scripted_llm):
    client, _, llm, _ = app_client
    booking_mock.get("/airports").mock(return_value=Response(200, json=AIRPORTS))

    llm.enqueue(
        tool_response("get_airports", "{}"),
        text_response(
            "Для Москвы доступны SVO (Шереметьево) и DME (Домодедово). Какой выбрать?"
        ),
    )

    response = await client.post(
        "/chat",
        json={
            "user_id": "user-1",
            "session_id": "session-1",
            "message": "Какие аэропорты в Москве?",
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["session_id"] == "session-1"
    assert "SVO" in body["answer"]
    assert booking_mock.calls.call_count >= 1


@pytest.mark.asyncio
async def test_search_and_book_flight(app_client, booking_mock, scripted_llm):
    client, _, llm, _ = app_client
    booking_mock.get("/flights").mock(return_value=Response(200, json=FLIGHTS))
    booking_mock.post("/bookings").mock(
        return_value=Response(
            201,
            json={
                "booking_id": "booking-001",
                "user_id": "user-1",
                "flight_id": "SU-100",
                "status": "confirmed",
                "created_at": "2026-09-15T14:30:00+03:00",
            },
        )
    )

    llm.enqueue(
        tool_response(
            "search_flights",
            json.dumps(
                {
                    "origin": "SVO",
                    "destination": "KZN",
                    "departure_date": "2026-10-10",
                    "direct_only": True,
                }
            ),
        ),
        text_response("Нашёл SU-100 за 7500 рублей. Забронировать?"),
        tool_response("create_booking", json.dumps({"flight_id": "SU-100"}), "call_2"),
        text_response("Бронирование booking-001 подтверждено."),
    )

    r1 = await client.post(
        "/chat",
        json={
            "user_id": "user-1",
            "session_id": "session-book",
            "message": "Найди прямой рейс SVO-KZN на 2026-10-10",
        },
    )
    assert r1.status_code == 200
    assert "7500" in r1.json()["answer"]

    r2 = await client.post(
        "/chat",
        json={
            "user_id": "user-1",
            "session_id": "session-book",
            "message": "Да, бронируй SU-100",
        },
    )
    assert r2.status_code == 200
    assert "booking-001" in r2.json()["answer"]


@pytest.mark.asyncio
async def test_list_and_cancel_booking(app_client, booking_mock, scripted_llm):
    client, _, llm, _ = app_client
    booking_mock.get("/users/user-1/bookings").mock(
        return_value=Response(
            200,
            json=[
                {
                    "booking_id": "booking-001",
                    "user_id": "user-1",
                    "flight_id": "SU-100",
                    "status": "confirmed",
                    "created_at": "2026-09-15T14:30:00+03:00",
                }
            ],
        )
    )
    booking_mock.delete("/bookings/booking-001").mock(return_value=Response(204))

    llm.enqueue(
        tool_response("list_bookings", "{}"),
        text_response("У вас бронирование booking-001 на рейс SU-100."),
        tool_response(
            "cancel_booking", json.dumps({"booking_id": "booking-001"}), "call_2"
        ),
        text_response("Бронирование booking-001 отменено."),
    )

    r1 = await client.post(
        "/chat",
        json={
            "user_id": "user-1",
            "session_id": "session-cancel",
            "message": "Покажи мои бронирования",
        },
    )
    assert r1.status_code == 200
    assert "booking-001" in r1.json()["answer"]

    r2 = await client.post(
        "/chat",
        json={
            "user_id": "user-1",
            "session_id": "session-cancel",
            "message": "Отмени booking-001",
        },
    )
    assert r2.status_code == 200
    assert "отменено" in r2.json()["answer"].lower()


@pytest.mark.asyncio
async def test_preferences_persist_across_sessions(
    app_client, booking_mock, scripted_llm
):
    client, app, llm, memory = app_client
    booking_mock.get("/flights").mock(return_value=Response(200, json=FLIGHTS))

    llm.enqueue(
        tool_response(
            "save_preferences",
            json.dumps({"max_budget": 10000, "currency": "RUB", "direct_only": True}),
        ),
        text_response("Запомнила: только прямые до 10000 рублей."),
        tool_response(
            "search_flights",
            json.dumps(
                {
                    "origin": "SVO",
                    "destination": "KZN",
                    "departure_date": "2026-10-10",
                }
            ),
            "call_2",
        ),
        text_response("По вашим предпочтениям подходит SU-100 за 7500."),
    )

    await client.post(
        "/chat",
        json={
            "user_id": "user-pref",
            "session_id": "session-a",
            "message": "Хочу только прямые до 10000 рублей",
        },
    )
    prefs = memory.get_preferences("user-pref")
    assert prefs.max_budget == 10000
    assert prefs.direct_only is True

    await client.post(
        "/chat",
        json={
            "user_id": "user-pref",
            "session_id": "session-b",
            "message": "Найди рейс SVO-KZN на 2026-10-10",
        },
    )
    # Preference context should still be present for the same user
    assert memory.get_preferences("user-pref").max_budget == 10000


@pytest.mark.asyncio
async def test_user_and_session_isolation(app_client, booking_mock, scripted_llm):
    client, _, llm, memory = app_client

    llm.enqueue(
        text_response("Привет, user-a"),
        text_response("Привет, user-b"),
    )

    await client.post(
        "/chat",
        json={
            "user_id": "user-a",
            "session_id": "session-a",
            "message": "Меня зовут Алекс",
        },
    )
    await client.post(
        "/chat",
        json={
            "user_id": "user-b",
            "session_id": "session-b",
            "message": "Меня зовут Борис",
        },
    )

    hist_a = memory.get_history("user-a", "session-a")
    hist_b = memory.get_history("user-b", "session-b")
    assert any("Алекс" in (m.get("content") or "") for m in hist_a)
    assert any("Борис" in (m.get("content") or "") for m in hist_b)
    assert not any("Борис" in (m.get("content") or "") for m in hist_a)
    assert not any("Алекс" in (m.get("content") or "") for m in hist_b)


@pytest.mark.asyncio
async def test_parallel_dialogs_no_context_mix(app_client, booking_mock, scripted_llm):
    client, _, llm, memory = app_client
    llm.enqueue(
        text_response("Ответ для диалога 1"),
        text_response("Ответ для диалога 2"),
    )

    async def send(user_id: str, session_id: str, message: str):
        return await client.post(
            "/chat",
            json={
                "user_id": user_id,
                "session_id": session_id,
                "message": message,
            },
        )

    r1, r2 = await asyncio.gather(
        send("user-p1", "session-p1", "Сообщение один"),
        send("user-p2", "session-p2", "Сообщение два"),
    )
    assert r1.status_code == 200
    assert r2.status_code == 200
    hist1 = memory.get_history("user-p1", "session-p1")
    hist2 = memory.get_history("user-p2", "session-p2")
    assert any("один" in (m.get("content") or "") for m in hist1)
    assert any("два" in (m.get("content") or "") for m in hist2)
    assert not any("два" in (m.get("content") or "") for m in hist1)
    assert not any("один" in (m.get("content") or "") for m in hist2)


@pytest.mark.asyncio
async def test_booking_service_unavailable(app_client, booking_mock, scripted_llm):
    client, _, llm, _ = app_client
    booking_mock.get("/airports").mock(return_value=Response(503, json={"detail": "down"}))

    llm.enqueue(tool_response("get_airports", "{}"))

    response = await client.post(
        "/chat",
        json={
            "user_id": "user-err",
            "session_id": "session-err",
            "message": "Покажи аэропорты",
        },
    )
    assert response.status_code == 502
    body = response.json()
    detail = body.get("detail")
    if isinstance(detail, dict):
        assert detail.get("error_category") == "booking_service"
        assert "бронирован" in detail.get("detail", "").lower()
    else:
        assert body.get("error_category") == "booking_service"


@pytest.mark.asyncio
async def test_booking_business_error_stays_in_dialog(
    app_client, booking_mock, scripted_llm
):
    """404/409 from booking-service are observations; /chat stays 200."""
    client, _, llm, _ = app_client
    booking_mock.delete("/bookings/booking-999").mock(
        return_value=Response(404, json={"detail": "Booking not found"})
    )
    llm.enqueue(
        tool_response(
            "cancel_booking",
            json.dumps({"booking_id": "booking-999"}),
        ),
        text_response("Бронирование booking-999 не найдено."),
    )

    response = await client.post(
        "/chat",
        json={
            "user_id": "user-biz",
            "session_id": "session-biz",
            "message": "Отмени booking-999",
        },
    )
    assert response.status_code == 200
    assert "не найден" in response.json()["answer"].lower()


@pytest.mark.asyncio
async def test_rate_limit_returns_429(settings, scripted_llm, booking_mock):
    from app.clients.booking_client import BookingServiceClient
    from app.config import get_settings
    from app.main import create_app, limiter
    from app.memory.store import MemoryStore
    from httpx import ASGITransport, AsyncClient
    from tests.helpers import text_response as tr

    get_settings.cache_clear()
    try:
        limiter._storage.reset()  # type: ignore[attr-defined]
    except Exception:
        pass

    limited = settings.model_copy(
        update={"rate_limit": "1/minute", "rate_limit_retry_after_seconds": 42}
    )
    memory = MemoryStore()
    booking = BookingServiceClient("http://booking.test", timeout=2.0)
    await booking.start()
    scripted_llm.enqueue(tr("ok-1"), tr("ok-2"))
    application = create_app(
        limited, memory=memory, llm=scripted_llm, booking=booking
    )

    transport = ASGITransport(app=application)
    async with application.router.lifespan_context(application):
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            first = await client.post(
                "/chat",
                json={
                    "user_id": "user-rl",
                    "session_id": "session-rl",
                    "message": "Раз",
                },
            )
            second = await client.post(
                "/chat",
                json={
                    "user_id": "user-rl",
                    "session_id": "session-rl",
                    "message": "Два",
                },
            )

    await booking.aclose()

    assert first.status_code == 200
    assert second.status_code == 429
    assert second.headers.get("Retry-After") == "42"
    body = second.json()
    assert body["error_category"] == "rate_limit"
    assert len(scripted_llm.calls) == 1
