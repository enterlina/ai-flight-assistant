from prometheus_client import Counter, Histogram

ai_request_latency_seconds = Histogram(
    "ai_request_latency_seconds",
    "Duration of AI service request handling in seconds",
    labelnames=("endpoint",),
    buckets=(0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0),
)

llm_token_usage_total = Counter(
    "llm_token_usage_total",
    "Total LLM tokens consumed",
    labelnames=("model", "endpoint"),
)

agent_tool_calls_total = Counter(
    "agent_tool_calls_total",
    "Number of agent tool invocations",
    labelnames=("tool",),
)

booking_service_errors_total = Counter(
    "booking_service_errors_total",
    "Errors returned by or while calling the booking service",
    labelnames=("error_type",),
)


def prime_metric_labels() -> None:
    """Register known label sets at startup so increase() sees the first event."""
    for tool in (
        "get_airports",
        "search_flights",
        "create_booking",
        "list_bookings",
        "cancel_booking",
        "save_preferences",
    ):
        agent_tool_calls_total.labels(tool=tool)
    for error_type in (
        "timeout",
        "unavailable",
        "server_error",
        "not_found",
        "conflict",
        "validation",
        "http_error",
    ):
        booking_service_errors_total.labels(error_type=error_type)
    for endpoint in ("/chat", "/health", "/metrics"):
        ai_request_latency_seconds.labels(endpoint=endpoint)
