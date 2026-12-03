import re
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints

IdStr = Annotated[
    str,
    StringConstraints(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$"),
]
MessageStr = Annotated[str, StringConstraints(min_length=1, max_length=4000)]


class ChatRequest(BaseModel):
    user_id: IdStr
    session_id: IdStr
    message: MessageStr


class ChatResponse(BaseModel):
    session_id: str
    answer: str


class HealthResponse(BaseModel):
    status: str = "ok"


class ErrorResponse(BaseModel):
    detail: str
    error_category: str | None = None


ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]+$")
