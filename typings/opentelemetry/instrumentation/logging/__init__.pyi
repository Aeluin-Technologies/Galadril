"""Logging instrumentor surface consumed by Vision from the pinned OTel wheel."""

class LoggingInstrumentor:
    @property
    def is_instrumented_by_opentelemetry(self) -> bool: ...
    def instrument(
        self,
        *,
        inject_trace_context: bool = ...,
        log_handler_level: int = ...,
    ) -> None: ...
    def uninstrument(self) -> None: ...
