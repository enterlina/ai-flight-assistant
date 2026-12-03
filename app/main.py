from __future__ import annotations

import time
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from prometheus_fastapi_instrumentator import Instrumentator
from slowapi import Limiter
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware
from slowapi.util import get_remote_address
from starlette.middleware.base import BaseHTTPMiddleware

from app.agent.agent import FlightAgent
from app.clients.booking_client import BookingServiceClient, BookingServiceError
from app.clients.llm_client import LLMClient, LLMError
from app.config import Settings, get_settings
from app.logging_setup import configure_logging, get_logger
from app.memory.store import MemoryStore
from app.metrics import ai_request_latency_seconds, prime_metric_labels
from app.schemas import ChatRequest, ChatResponse, ErrorResponse, HealthResponse

logger = get_logger()


def _client_key(request: Request) -> str:
    """Rate-limit key: prefer user_id from JSON body when available."""
    user_id = getattr(request.state, "rate_limit_user_id", None)
    if user_id:
        return f"user:{user_id}"
    return get_remote_address(request)


limiter = Limiter(key_func=_client_key, headers_enabled=True)


class RequestLoggingMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):  # type: ignore[no-untyped-def]
        start = time.perf_counter()
        error_category: str | None = None
        error_message: str | None = None
        status_code = 500
        model: str | None = None
        tokens = {"input": 0, "output": 0, "total": 0}
        response = None

        try:
            response = await call_next(request)
            status_code = response.status_code
            model = getattr(request.state, "llm_model", None)
            tokens = getattr(
                request.state,
                "llm_tokens",
                {"input": 0, "output": 0, "total": 0},
            )
            error_category = getattr(request.state, "error_category", None)
            error_message = getattr(request.state, "error_message", None)

            if status_code == 429 and error_category is None:
                error_category = "rate_limit"
                error_message = "Превышен лимит частоты запросов"
            elif status_code == 422 and error_category is None:
                error_category = "validation"
                error_message = "Запрос не прошёл валидацию"

            return response
        except Exception as exc:
            error_category = "internal"
            error_message = "Необработанная ошибка внутри ИИ-сервиса"
            logger.error(
                "http_request_failed",
                method=request.method,
                route=request.url.path,
                status_code=500,
                duration_ms=round((time.perf_counter() - start) * 1000, 1),
                model=model,
                tokens=tokens,
                error_category=error_category,
                error_message=error_message,
            )
            raise exc
        finally:
            duration = time.perf_counter() - start
            duration_ms = round(duration * 1000, 1)
            route = request.url.path
            if route in {"/chat", "/health", "/metrics"}:
                ai_request_latency_seconds.labels(endpoint=route).observe(duration)

            event = (
                "http_request_completed"
                if status_code < 400
                else "http_request_failed"
            )
            level = "info" if status_code < 400 else "error"
            getattr(logger, level)(
                event,
                method=request.method,
                route=route,
                status_code=status_code,
                duration_ms=duration_ms,
                model=model,
                tokens=tokens,
                error_category=error_category,
                error_message=error_message,
            )


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings: Settings = app.state.settings
    configure_logging(settings.log_level)

    overrides = getattr(app.state, "dependency_overrides_bundle", None)
    if overrides is not None:
        app.state.memory = overrides["memory"]
        app.state.llm = overrides["llm"]
        app.state.booking = overrides["booking"]
        app.state.agent = overrides["agent"]
        prime_metric_labels()
        yield
        return

    memory = MemoryStore()
    llm = LLMClient(
        api_key=settings.llm_api_key,
        base_url=settings.llm_base_url,
        model=settings.llm_model,
        timeout=settings.llm_timeout_seconds,
        max_concurrent=settings.llm_max_concurrent,
    )
    booking = BookingServiceClient(
        base_url=settings.booking_service_url,
        timeout=settings.booking_service_timeout_seconds,
    )
    await llm.start()
    await booking.start()
    agent = FlightAgent(llm=llm, booking=booking, memory=memory)

    app.state.memory = memory
    app.state.llm = llm
    app.state.booking = booking
    app.state.agent = agent
    prime_metric_labels()

    logger.info("service_started", model=settings.llm_model)
    try:
        yield
    finally:
        await llm.aclose()
        await booking.aclose()
        logger.info("service_stopped")


def create_app(
    settings: Settings | None = None,
    *,
    memory: MemoryStore | None = None,
    llm: Any = None,
    booking: BookingServiceClient | None = None,
) -> FastAPI:
    if settings is None:
        settings = get_settings()

    app = FastAPI(
        title="AI Flight Assistant",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.state.settings = settings
    if memory is not None and llm is not None and booking is not None:
        app.state.dependency_overrides_bundle = {
            "memory": memory,
            "llm": llm,
            "booking": booking,
            "agent": FlightAgent(llm=llm, booking=booking, memory=memory),
        }
    app.state.limiter = limiter
    app.add_exception_handler(RateLimitExceeded, _rate_limit_handler)
    app.add_exception_handler(RequestValidationError, _validation_handler)
    app.add_middleware(RequestLoggingMiddleware)
    app.add_middleware(SlowAPIMiddleware)

    Instrumentator(
        should_group_status_codes=False,
        excluded_handlers=["/metrics", "/health"],
    ).instrument(app).expose(app, endpoint="/metrics", include_in_schema=False)

    @app.get("/health", response_model=HealthResponse)
    async def health() -> HealthResponse:
        return HealthResponse(status="ok")

    @app.post(
        "/chat",
        response_model=ChatResponse,
        responses={
            429: {"model": ErrorResponse},
            502: {"model": ErrorResponse},
            503: {"model": ErrorResponse},
        },
    )
    @limiter.limit(settings.rate_limit)
    async def chat(
        request: Request,
        response: Response,
        body: ChatRequest,
        agent: FlightAgent = Depends(_get_agent),
    ) -> ChatResponse:
        # `response` is required by slowapi to inject rate-limit headers.
        _ = response
        request.state.rate_limit_user_id = body.user_id
        try:
            result = await agent.handle(body.user_id, body.session_id, body.message)
            request.state.llm_model = result.model
            request.state.llm_tokens = {
                "input": result.input_tokens,
                "output": result.output_tokens,
                "total": result.total_tokens,
            }
            return ChatResponse(session_id=body.session_id, answer=result.answer)
        except PermissionError as exc:
            request.state.error_category = "validation"
            request.state.error_message = str(exc)
            raise HTTPException(
                status_code=400,
                detail={"detail": str(exc), "error_category": "validation"},
            ) from exc
        except LLMError as exc:
            request.state.error_category = "llm_api"
            request.state.error_message = exc.user_message
            raise HTTPException(
                status_code=502,
                detail={
                    "detail": exc.user_message,
                    "error_category": "llm_api",
                },
            ) from exc
        except BookingServiceError as exc:
            request.state.error_category = "booking_service"
            request.state.error_message = exc.user_message
            raise HTTPException(
                status_code=502,
                detail={
                    "detail": exc.user_message,
                    "error_category": "booking_service",
                },
            ) from exc

    return app


def _get_agent(request: Request) -> FlightAgent:
    return request.app.state.agent


async def _rate_limit_handler(request: Request, exc: RateLimitExceeded) -> JSONResponse:
    settings: Settings = request.app.state.settings
    retry_after = settings.rate_limit_retry_after_seconds
    request.state.error_category = "rate_limit"
    request.state.error_message = "Превышен лимит частоты запросов"
    response = JSONResponse(
        status_code=429,
        content={
            "detail": "Слишком много запросов. Попробуйте позже.",
            "error_category": "rate_limit",
        },
        headers={"Retry-After": str(retry_after)},
    )
    return response


async def _validation_handler(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    request.state.error_category = "validation"
    request.state.error_message = "Запрос не прошёл валидацию"
    return JSONResponse(
        status_code=422,
        content={
            "detail": "Запрос не прошёл валидацию",
            "error_category": "validation",
            "errors": exc.errors(),
        },
    )


def _build_default_app() -> FastAPI:
    """Build ASGI app; requires Settings env (e.g. LLM_API_KEY)."""
    return create_app()


app = _build_default_app()
