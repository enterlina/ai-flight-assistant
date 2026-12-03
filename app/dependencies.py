from typing import Annotated

from fastapi import Request

from app.agent.agent import FlightAgent
from app.clients.booking_client import BookingServiceClient
from app.clients.llm_client import LLMClient
from app.config import Settings, get_settings
from app.memory.store import MemoryStore


def get_app_settings() -> Settings:
    return get_settings()


def get_memory(request: Request) -> MemoryStore:
    return request.app.state.memory


def get_llm(request: Request) -> LLMClient:
    return request.app.state.llm


def get_booking(request: Request) -> BookingServiceClient:
    return request.app.state.booking


def get_agent(request: Request) -> FlightAgent:
    return request.app.state.agent


SettingsDep = Annotated[Settings, ...]
MemoryDep = Annotated[MemoryStore, ...]
AgentDep = Annotated[FlightAgent, ...]
