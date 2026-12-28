import logging
import threading
from typing import Any

import pika
from pika.adapters.blocking_connection import BlockingChannel, BlockingConnection
from pika.exceptions import AMQPError

from src.exceptions import BusinessError, TechnicalError
from src.logging_config import clear_log_context, set_log_context
from src.metrics import WorkerMetrics
from src.processor import MessageProcessor

logger = logging.getLogger(__name__)


class RabbitMQConsumer:
    """Consumidor resiliente de RabbitMQ con DLQ nativa y apagado limpio ante SIGTERM."""

    def __init__(
        self,
        *,
        rabbitmq_url: str,
        queue_name: str,
        dlq_exchange: str,
        dlq_queue: str,
        processor: MessageProcessor,
        metrics: WorkerMetrics | None = None,
    ) -> None:
        self.rabbitmq_url = rabbitmq_url
        self.queue_name = queue_name
        self.dlq_exchange = dlq_exchange
        self.dlq_queue = dlq_queue
        self.processor = processor
        self.metrics = metrics

        self._connection: BlockingConnection | None = None
        self._channel: BlockingChannel | None = None
        self._shutdown_event = threading.Event()
        self._in_flight_lock = threading.Lock()

    @property
    def is_connected(self) -> bool:
        """Indica si la conexión y el canal AMQP están abiertos (usado por /health/ready)."""
        return bool(
            self._connection
            and self._connection.is_open
            and self._channel
            and self._channel.is_open
        )

    def connect(self) -> None:
        """Establece conexión con RabbitMQ y declara la topología principal + DLQ."""
        params = pika.URLParameters(self.rabbitmq_url)
        params.heartbeat = 30
        params.blocked_connection_timeout = 30

        self._connection = pika.BlockingConnection(params)
        self._channel = self._connection.channel()

        self._channel.exchange_declare(
            exchange=self.dlq_exchange,
            exchange_type="direct",
            durable=True,
        )
        self._channel.queue_declare(queue=self.dlq_queue, durable=True)
        self._channel.queue_bind(
            queue=self.dlq_queue,
            exchange=self.dlq_exchange,
            routing_key=self.dlq_queue,
        )

        self._channel.queue_declare(
            queue=self.queue_name,
            durable=True,
            arguments={
                "x-dead-letter-exchange": self.dlq_exchange,
                "x-dead-letter-routing-key": self.dlq_queue,
            },
        )

        self._channel.basic_qos(prefetch_count=1)

        logger.info(
            "Conectado a RabbitMQ y topología declarada",
            extra={
                "queue": self.queue_name,
                "dlq_exchange": self.dlq_exchange,
                "dlq_queue": self.dlq_queue,
            },
        )

    def request_shutdown(self) -> None:
        """Activa la bandera de apagado limpio (invocado desde el handler de SIGTERM/SIGINT)."""
        if not self._shutdown_event.is_set():
            logger.info("Señal de apagado recibida; finalizando mensaje en vuelo antes de cerrar")
            self._shutdown_event.set()

    def run(self) -> None:
        """Bucle principal de consumo con chequeo periódico de apagado limpio."""
        if not self.is_connected:
            self.connect()

        assert self._channel is not None
        logger.info("Worker listo y escuchando mensajes", extra={"queue": self.queue_name})

        try:
            for method_frame, properties, body in self._channel.consume(
                queue=self.queue_name,
                auto_ack=False,
                inactivity_timeout=1.0,
            ):
                if method_frame is None:
                    if self._shutdown_event.is_set():
                        logger.info("Sin mensajes en vuelo; iniciando cierre ordenado")
                        break
                    continue

                with self._in_flight_lock:
                    self._handle_delivery(method_frame, properties, body)

                if self._shutdown_event.is_set():
                    logger.info("Mensaje en vuelo completado; deteniendo consumo de nuevos mensajes")
                    break
        except AMQPError as exc:
            logger.error("Error de conexión AMQP en el consumidor", extra={"reason": str(exc)})
            raise
        finally:
            self.close()

    @staticmethod
    def _resolve_error_context(
        exc: Exception,
        header_correlation_id: str | None,
        header_message_id: str | None,
    ) -> tuple[str, str, int | None]:
        """Recupera correlation_id, message_id y post_id resueltos en el procesador o desde AMQP."""
        correlation_id = str(getattr(exc, "correlation_id", None) or header_correlation_id or "-")
        message_id = str(getattr(exc, "message_id", None) or header_message_id or "-")
        post_id = getattr(exc, "post_id", None)
        return correlation_id, message_id, post_id

    def _handle_delivery(
        self,
        method_frame: Any,
        properties: Any,
        body: bytes,
    ) -> None:
        """Ejecuta el procesador, registra métricas y decide ACK o NACK (hacia DLQ)."""
        assert self._channel is not None

        headers = (properties.headers or {}) if properties else {}
        header_correlation_id = (
            (properties.correlation_id if properties else None)
            or headers.get("correlation_id")
            or headers.get("X-Correlation-ID")
        )
        header_message_id = properties.message_id if properties else None

        set_log_context(
            correlation_id=str(header_correlation_id or "-"),
            message_id=str(header_message_id or "-"),
        )

        try:
            result = self.processor.process_raw_message(
                body,
                header_correlation_id=header_correlation_id,
                header_message_id=header_message_id,
            )
            self._channel.basic_ack(delivery_tag=method_frame.delivery_tag)

            if self.metrics is not None:
                detail = (
                    "Persistido en PostgreSQL"
                    if result.status == "processed"
                    else "Omitido por idempotencia (ya existía)"
                )
                self.metrics.record(
                    status=result.status,
                    message_id=result.message_id,
                    correlation_id=result.correlation_id,
                    post_id=result.post_id,
                    detail=detail,
                )
        except BusinessError as exc:
            correlation_id, message_id, post_id = self._resolve_error_context(
                exc, header_correlation_id, header_message_id
            )
            set_log_context(correlation_id=correlation_id, message_id=message_id)
            logger.warning(
                "Error de negocio definitivo; mensaje enviado a DLQ sin reintentar",
                extra={"error_code": exc.error_code, "reason": str(exc)},
            )
            self._channel.basic_nack(delivery_tag=method_frame.delivery_tag, requeue=False)

            if self.metrics is not None:
                self.metrics.record(
                    status="business_error",
                    message_id=message_id,
                    correlation_id=correlation_id,
                    post_id=post_id,
                    detail=f"{exc.error_code}: {exc}",
                )
        except TechnicalError as exc:
            correlation_id, message_id, post_id = self._resolve_error_context(
                exc, header_correlation_id, header_message_id
            )
            set_log_context(correlation_id=correlation_id, message_id=message_id)
            logger.error(
                "Error técnico tras agotar reintentos; mensaje enviado a DLQ",
                extra={"error_code": exc.error_code, "reason": str(exc)},
            )
            self._channel.basic_nack(delivery_tag=method_frame.delivery_tag, requeue=False)

            if self.metrics is not None:
                self.metrics.record(
                    status="technical_error",
                    message_id=message_id,
                    correlation_id=correlation_id,
                    post_id=post_id,
                    detail=f"{exc.error_code}: {exc}",
                )
        except Exception as exc:
            correlation_id, message_id, post_id = self._resolve_error_context(
                exc, header_correlation_id, header_message_id
            )
            set_log_context(correlation_id=correlation_id, message_id=message_id)
            logger.exception(
                "Error inesperado no controlado; mensaje enviado a DLQ para evitar bucle infinito",
                extra={"reason": str(exc)},
            )
            self._channel.basic_nack(delivery_tag=method_frame.delivery_tag, requeue=False)

            if self.metrics is not None:
                self.metrics.record(
                    status="technical_error",
                    message_id=message_id,
                    correlation_id=correlation_id,
                    post_id=post_id,
                    detail=f"UNEXPECTED_ERROR: {exc}",
                )
        finally:
            clear_log_context()

    def close(self) -> None:
        """Cancela el consumidor y cierra canal y conexión de forma ordenada."""
        try:
            if self._channel and self._channel.is_open:
                self._channel.cancel()
                self._channel.close()
        except AMQPError:
            pass

        try:
            if self._connection and self._connection.is_open:
                self._connection.close()
        except AMQPError:
            pass

        logger.info("Conexión con RabbitMQ cerrada limpiamente")