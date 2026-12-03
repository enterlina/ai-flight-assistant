from __future__ import annotations

from dataclasses import dataclass, field
from threading import Lock
from typing import Any


@dataclass
class UserPreferences:
    max_budget: float | None = None
    currency: str | None = None
    direct_only: bool | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "max_budget": self.max_budget,
            "currency": self.currency,
            "direct_only": self.direct_only,
        }

    def update_from_dict(self, data: dict[str, Any]) -> None:
        if "max_budget" in data and data["max_budget"] is not None:
            self.max_budget = float(data["max_budget"])
        if "currency" in data and data["currency"] is not None:
            self.currency = str(data["currency"])
        if "direct_only" in data and data["direct_only"] is not None:
            self.direct_only = bool(data["direct_only"])


@dataclass
class MemoryStore:
    """In-process memory: preferences by user_id, chat history by session_id."""

    preferences: dict[str, UserPreferences] = field(default_factory=dict)
    sessions: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    session_owners: dict[str, str] = field(default_factory=dict)
    _lock: Lock = field(default_factory=Lock)

    def get_preferences(self, user_id: str) -> UserPreferences:
        with self._lock:
            if user_id not in self.preferences:
                self.preferences[user_id] = UserPreferences()
            return self.preferences[user_id]

    def update_preferences(self, user_id: str, data: dict[str, Any]) -> UserPreferences:
        prefs = self.get_preferences(user_id)
        with self._lock:
            prefs.update_from_dict(data)
            return prefs

    def get_history(self, user_id: str, session_id: str) -> list[dict[str, Any]]:
        with self._lock:
            owner = self.session_owners.get(session_id)
            if owner is None:
                self.session_owners[session_id] = user_id
                self.sessions[session_id] = []
            elif owner != user_id:
                raise PermissionError(
                    f"session_id {session_id} belongs to another user"
                )
            return list(self.sessions[session_id])

    def append_messages(
        self, user_id: str, session_id: str, messages: list[dict[str, Any]]
    ) -> None:
        with self._lock:
            owner = self.session_owners.get(session_id)
            if owner is None:
                self.session_owners[session_id] = user_id
                self.sessions[session_id] = []
            elif owner != user_id:
                raise PermissionError(
                    f"session_id {session_id} belongs to another user"
                )
            self.sessions[session_id].extend(messages)

    def clear(self) -> None:
        with self._lock:
            self.preferences.clear()
            self.sessions.clear()
            self.session_owners.clear()
