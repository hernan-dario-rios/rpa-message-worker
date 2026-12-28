import json
import logging
import sys
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any

correlation_id_ctx: ContextVar[str] = ContextVar("correlation_id", default="-")
message_id_ctx: ContextVar[str] = ContextVar("message_id", default="-")


def set_log_context(correlation_id: str, message_id: str = "-") -> None:
    """Asocia correlation_id y message_id al contexto actual de ejecución."""
    correlation_id_ctx.set(correlation_id)
    message_id_ctx.set(message_id)


def clear_log_context() -> None:
    """Limpia el contexto al finalizar el procesamiento de un mensaje."""
    correlation_id_ctx.set("-")
    message_id_ctx.set("-")


class JsonLogFormatter(logging.Formatter):
    """Formateador de logs estructurados en JSON para trazabilidad punta a punta."""

    RESERVED_ATTRS = {
        "name",
        "msg",
        "args",
        "levelname",
        "levelno",
        "pathname",
        "filename",
        "module",
        "exc_info",
        "exc_text",
        "stack_info",
        "lineno",
        "funcName",
        "created",
        "msecs",
        "relativeCreated",
        "thread",
        "threadName",
        "processName",
        "process",
        "message",
        "asctime",
        "taskName",
    }

    def __init__(self, app_name: str, environment: str) -> None:
        super().__init__()
        self.app_name = app_name
        self.environment = environment

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "service": self.app_name,
            "environment": self.environment,
            "logger": record.name,
            "correlation_id": correlation_id_ctx.get(),
            "message_id": message_id_ctx.get(),
            "message": record.getMessage(),
        }

        # Incluye campos extra pasados vía logger.info("...", extra={...})
        for key, value in record.__dict__.items():
            if key not in self.RESERVED_ATTRS and not key.startswith("_"):
                payload[key] = value

        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)

        return json.dumps(payload, ensure_ascii=False, default=str)


def configure_logging(
    app_name: str = "rpa-message-worker",
    environment: str = "development",
    log_level: str = "INFO",
) -> None:
    """Configura el logger raíz en formato JSON hacia stdout."""
    root_logger = logging.getLogger()
    root_logger.setLevel(log_level.upper())

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonLogFormatter(app_name=app_name, environment=environment))

    root_logger.handlers.clear()
    root_logger.addHandler(handler)

    # Reduce ruido de librerías de terceros en INFO
    logging.getLogger("pika").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)