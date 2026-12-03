from __future__ import annotations

from typing import Any

import httpx

from app.metrics import booking_service_errors_total


# Business outcomes the agent can explain to the user.
_OBSERVATION_ERROR_TYPES = frozenset({"not_found", "conflict", "validation"})
# Infrastructure failures that must surface as HTTP 502 from /chat.
_INFRASTRUCTURE_ERROR_TYPES = frozenset(
    {"timeout", "unavailable", "server_error", "http_error"}
)


class BookingServiceError(Exception):
    def __init__(
        self,
        message: str,
        *,
        error_type: str,
        status_code: int | None = None,
        user_message: str | None = None,
    ) -> None:
        super().__init__(message)
        self.error_type = error_type
        self.status_code = status_code
        self.user_message = user_message or message

    @property
    def is_infrastructure(self) -> bool:
        """True for timeouts, connection loss and 5xx — not for 404/409/422."""
        if self.error_type in _INFRASTRUCTURE_ERROR_TYPES:
            return True
        if self.error_type in _OBSERVATION_ERROR_TYPES:
            return False
        if self.status_code is not None and self.status_code >= 500:
            return True
        return self.error_type not in _OBSERVATION_ERROR_TYPES


class BookingServiceClient:
    def __init__(self, base_url: str, timeout: float = 10.0) -> None:
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._client: httpx.AsyncClient | None = None

    async def start(self) -> None:
        self._client = httpx.AsyncClient(
            base_url=self._base_url,
            timeout=self._timeout,
        )

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    @property
    def client(self) -> httpx.AsyncClient:
        if self._client is None:
            raise RuntimeError("BookingServiceClient is not started")
        return self._client

    async def get_airports(self) -> list[dict[str, Any]]:
        return await self._request("GET", "/airports")

    async def search_flights(
        self,
        *,
        origin: str,
        destination: str,
        departure_date: str,
        direct_only: bool = False,
    ) -> list[dict[str, Any]]:
        params = {
            "origin": origin,
            "destination": destination,
            "departure_date": departure_date,
            "direct_only": str(direct_only).lower(),
        }
        return await self._request("GET", "/flights", params=params)

    async def create_booking(self, user_id: str, flight_id: str) -> dict[str, Any]:
        return await self._request(
            "POST",
            "/bookings",
            json={"user_id": user_id, "flight_id": flight_id},
            expected_status={201},
        )

    async def list_bookings(self, user_id: str) -> list[dict[str, Any]]:
        return await self._request("GET", f"/users/{user_id}/bookings")

    async def cancel_booking(self, booking_id: str, user_id: str) -> None:
        await self._request(
            "DELETE",
            f"/bookings/{booking_id}",
            params={"user_id": user_id},
            expected_status={204},
            allow_empty=True,
        )

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: dict[str, Any] | None = None,
        expected_status: set[int] | None = None,
        allow_empty: bool = False,
    ) -> Any:
        expected = expected_status or {200}
        try:
            response = await self.client.request(
                method, path, params=params, json=json
            )
        except httpx.TimeoutException as exc:
            booking_service_errors_total.labels(error_type="timeout").inc()
            raise BookingServiceError(
                "Booking service timeout",
                error_type="timeout",
                user_message="Внутренний сервис бронирований не ответил вовремя",
            ) from exc
        except httpx.HTTPError as exc:
            booking_service_errors_total.labels(error_type="unavailable").inc()
            raise BookingServiceError(
                "Booking service unavailable",
                error_type="unavailable",
                user_message="Внутренний сервис бронирований недоступен",
            ) from exc

        if response.status_code in expected:
            if allow_empty or response.status_code == 204:
                return None
            return response.json()

        error_type = self._map_error_type(response.status_code)
        booking_service_errors_total.labels(error_type=error_type).inc()
        user_message = self._user_message(response.status_code, response)
        raise BookingServiceError(
            f"Booking service returned {response.status_code}",
            error_type=error_type,
            status_code=response.status_code,
            user_message=user_message,
        )

    @staticmethod
    def _map_error_type(status_code: int) -> str:
        mapping = {
            404: "not_found",
            409: "conflict",
            422: "validation",
            500: "server_error",
            502: "server_error",
            503: "unavailable",
        }
        return mapping.get(status_code, "http_error")

    @staticmethod
    def _user_message(status_code: int, response: httpx.Response) -> str:
        if status_code == 404:
            return "Запрошенный ресурс не найден в сервисе бронирований"
        if status_code == 409:
            return "Операция конфликтует с текущим состоянием бронирования или рейса"
        if status_code == 422:
            return "Сервис бронирований отклонил запрос из‑за некорректных параметров"
        return "Внутренний сервис бронирований вернул ошибку"
