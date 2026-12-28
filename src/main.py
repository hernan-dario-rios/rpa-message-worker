import json
import logging
import signal
import sys
import time
import uuid
from collections.abc import Callable
from types import FrameType
from typing import Any

import pika

from src.api_client import JsonPlaceholderClient
from src.config import get_settings
from src.consumer import RabbitMQConsumer
from src.database import PostRepository
from src.health import HealthServer
from src.logging_config import configure_logging
from src.metrics import WorkerMetrics
from src.processor import MessageProcessor

logger = logging.getLogger(__name__)


def _connect_with_startup_retry(
    action_name: str,
    action: Callable[[], None],
    max_attempts: int = 10,
    delay_seconds: float = 3.0,
) -> None:
    """Espera a que dependencias externas (PostgreSQL/RabbitMQ) terminen de iniciar."""
    for attempt in range(1, max_attempts + 1):
        try:
            action()
            return
        except Exception as exc:
            if attempt >= max_attempts:
                logger.error(
                    "Falló la inicialización de dependencia tras agotar intentos",
                    extra={"dependency": action_name, "attempt": attempt, "reason": str(exc)},
                )
                raise
            logger.warning(
                "Dependencia aún no disponible; reintentando arranque",
                extra={
                    "dependency": action_name,
                    "attempt": attempt,
                    "max_attempts": max_attempts,
                    "delay_seconds": delay_seconds,
                    "reason": str(exc),
                },
            )
            time.sleep(delay_seconds)


def main() -> int:
    settings = get_settings()
    configure_logging(
        app_name=settings.app_name,
        environment=settings.environment,
        log_level=settings.log_level,
    )

    logger.info("Iniciando servicio worker", extra={"environment": settings.environment})

    repository = PostRepository(settings.database_url)
    api_client = JsonPlaceholderClient(
        base_url=settings.api_base_url,
        timeout_seconds=settings.api_timeout_seconds,
    )
    processor = MessageProcessor(
        api_client=api_client,
        repository=repository,
        retry_max_attempts=settings.retry_max_attempts,
        retry_base_delay_seconds=settings.retry_base_delay_seconds,
        retry_max_delay_seconds=settings.retry_max_delay_seconds,
    )
    metrics = WorkerMetrics()
    consumer = RabbitMQConsumer(
        rabbitmq_url=settings.rabbitmq_url,
        queue_name=settings.rabbitmq_queue,
        dlq_exchange=settings.rabbitmq_dlq_exchange,
        dlq_queue=settings.rabbitmq_dlq_queue,
        processor=processor,
        metrics=metrics,
    )

    def _publish_demo_message(payload: dict[str, Any]) -> dict[str, str]:
        """Publica un mensaje desde el dashboard usando una conexión AMQP corta y aislada."""
        message_id = str(payload.get("message_id") or f"ui-msg-{uuid.uuid4().hex[:8]}")
        correlation_id = str(payload.get("correlation_id") or f"corr-{uuid.uuid4().hex[:8]}")
        payload["message_id"] = message_id

        params = pika.URLParameters(settings.rabbitmq_url)
        conn = pika.BlockingConnection(params)
        try:
            ch = conn.channel()
            ch.basic_publish(
                exchange="",
                routing_key=settings.rabbitmq_queue,
                body=json.dumps(payload).encode("utf-8"),
                properties=pika.BasicProperties(
                    delivery_mode=2,
                    content_type="application/json",
                    message_id=message_id,
                    correlation_id=correlation_id,
                ),
            )
        finally:
            conn.close()

        return {"status": "published", "message_id": message_id, "correlation_id": correlation_id}

    def _publish_batch_messages(payload: dict[str, Any]) -> dict[str, Any]:
        """Publica un lote (15 válidos, 3 duplicados, 2 errores 404 por defecto) en RabbitMQ."""
        valid_count = max(0, min(int(payload.get("valid", 15)), 50))
        duplicates_count = max(0, min(int(payload.get("duplicates", 3)), 20))
        errors_count = max(0, min(int(payload.get("errors", 2)), 20))
        start_post_id = max(1, int(payload.get("start_id", 2)))

        batch_tag = uuid.uuid4().hex[:6]
        sent_valid: list[tuple[str, int]] = []

        params = pika.URLParameters(settings.rabbitmq_url)
        conn = pika.BlockingConnection(params)
        try:
            ch = conn.channel()

            def _send(msg_id: str, post_id: int) -> None:
                corr_id = f"corr-{batch_tag}-{uuid.uuid4().hex[:6]}"
                body = json.dumps({"message_id": msg_id, "post_id": post_id}).encode("utf-8")
                ch.basic_publish(
                    exchange="",
                    routing_key=settings.rabbitmq_queue,
                    body=body,
                    properties=pika.BasicProperties(
                        delivery_mode=2,
                        content_type="application/json",
                        message_id=msg_id,
                        correlation_id=corr_id,
                    ),
                )

            for offset in range(valid_count):
                post_id = ((start_post_id - 1 + offset) % 100) + 1
                msg_id = f"batch-{batch_tag}-post-{post_id}"
                _send(msg_id, post_id)
                sent_valid.append((msg_id, post_id))

            actual_duplicates = min(duplicates_count, len(sent_valid))
            for idx in range(actual_duplicates):
                dup_msg_id, dup_post_id = sent_valid[idx]
                _send(dup_msg_id, dup_post_id)

            for idx in range(errors_count):
                err_post_id = 999000 + idx
                err_msg_id = f"batch-{batch_tag}-404-{idx + 1}"
                _send(err_msg_id, err_post_id)
        finally:
            conn.close()

        return {
            "status": "published",
            "batch_tag": batch_tag,
            "valid": valid_count,
            "duplicates": actual_duplicates,
            "errors": errors_count,
            "total": valid_count + actual_duplicates + errors_count,
        }

    health_server = HealthServer(
        host=settings.health_host,
        port=settings.health_port,
        check_rabbitmq=lambda: consumer.is_connected,
        check_database=repository.check_connection,
        list_posts=repository.list_recent_posts,
        count_posts=repository.count_posts,
        publish_message=_publish_demo_message,
        publish_batch=_publish_batch_messages,
        get_metrics=metrics.snapshot,
        dashboard_user=settings.dashboard_user,
        dashboard_password=settings.dashboard_password,
    )

    def _handle_shutdown_signal(signum: int, _frame: FrameType | None) -> None:
        signal_name = signal.Signals(signum).name
        logger.info("Señal del sistema recibida", extra={"signal": signal_name})
        consumer.request_shutdown()

    signal.signal(signal.SIGTERM, _handle_shutdown_signal)
    signal.signal(signal.SIGINT, _handle_shutdown_signal)

    health_server.start()

    try:
        _connect_with_startup_retry("database", repository.init_schema)
        _connect_with_startup_retry("rabbitmq", consumer.connect)
        consumer.run()
        return 0
    except Exception:
        logger.exception("Error fatal en la ejecución del worker")
        return 1
    finally:
        health_server.stop()
        api_client.close()
        repository.close()
        logger.info("Servicio worker finalizado limpiamente")


if __name__ == "__main__":
    sys.exit(main())