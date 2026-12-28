from types import SimpleNamespace
from unittest.mock import MagicMock

from src.consumer import RabbitMQConsumer
from src.exceptions import BusinessError, TechnicalError
from src.metrics import WorkerMetrics
from src.processor import ProcessResult


def _build_consumer(processor_mock: MagicMock) -> tuple[RabbitMQConsumer, MagicMock, WorkerMetrics]:
    metrics = WorkerMetrics()
    consumer = RabbitMQConsumer(
        rabbitmq_url="amqp://guest:guest@localhost:5672/%2F",
        queue_name="posts.process",
        dlq_exchange="posts.dlx",
        dlq_queue="posts.dlq",
        processor=processor_mock,
        metrics=metrics,
    )
    channel_mock = MagicMock()
    consumer._channel = channel_mock
    return consumer, channel_mock, metrics


def test_consumer_acks_on_success() -> None:
    """Flujo exitoso: hace basic_ack y registra métrica 'processed'."""
    processor = MagicMock()
    processor.process_raw_message.return_value = ProcessResult(
        status="processed",
        message_id="msg-ok-1",
        correlation_id="corr-ok-1",
        post_id=1,
    )
    consumer, channel, metrics = _build_consumer(processor)

    method_frame = SimpleNamespace(delivery_tag=10)
    properties = SimpleNamespace(message_id="msg-ok-1", correlation_id="corr-ok-1", headers={})

    consumer._handle_delivery(method_frame, properties, b'{"message_id":"msg-ok-1","post_id":1}')

    channel.basic_ack.assert_called_once_with(delivery_tag=10)
    channel.basic_nack.assert_not_called()
    snapshot = metrics.snapshot()
    assert snapshot["counts"]["processed"] == 1
    assert snapshot["events"][0]["message_id"] == "msg-ok-1"


def test_consumer_nacks_on_business_error_and_preserves_json_ids() -> None:
    """Error de negocio sin headers AMQP: hace basic_nack(requeue=False) preservando IDs del JSON."""
    processor = MagicMock()
    processor.process_raw_message.side_effect = BusinessError(
        "Post 999999 inexistente (HTTP 404)",
        error_code="API_HTTP_404",
        message_id="json-msg-404",
        correlation_id="json-corr-404",
        post_id=999999,
    )
    consumer, channel, metrics = _build_consumer(processor)

    method_frame = SimpleNamespace(delivery_tag=20)
    properties = SimpleNamespace(message_id=None, correlation_id=None, headers={})

    consumer._handle_delivery(
        method_frame,
        properties,
        b'{"message_id":"json-msg-404","correlation_id":"json-corr-404","post_id":999999}',
    )

    channel.basic_ack.assert_not_called()
    channel.basic_nack.assert_called_once_with(delivery_tag=20, requeue=False)
    snapshot = metrics.snapshot()
    assert snapshot["counts"]["business_errors"] == 1
    event = snapshot["events"][0]
    assert event["status"] == "business_error"
    assert event["message_id"] == "json-msg-404"
    assert event["correlation_id"] == "json-corr-404"
    assert event["post_id"] == 999999


def test_consumer_nacks_on_technical_error() -> None:
    """Error técnico tras agotar reintentos: envía a DLQ con basic_nack(requeue=False)."""
    processor = MagicMock()
    processor.process_raw_message.side_effect = TechnicalError(
        "HTTP 502",
        error_code="API_HTTP_502",
        message_id="msg-502",
        correlation_id="corr-502",
        post_id=50,
    )
    consumer, channel, metrics = _build_consumer(processor)

    method_frame = SimpleNamespace(delivery_tag=30)
    properties = SimpleNamespace(message_id="msg-502", correlation_id="corr-502", headers={})

    consumer._handle_delivery(method_frame, properties, b'{"message_id":"msg-502","post_id":50}')

    channel.basic_ack.assert_not_called()
    channel.basic_nack.assert_called_once_with(delivery_tag=30, requeue=False)
    assert metrics.snapshot()["counts"]["technical_errors"] == 1


def test_consumer_nacks_on_unexpected_exception() -> None:
    """Error inesperado no controlado: envía a DLQ para evitar bucle infinito."""
    processor = MagicMock()
    processor.process_raw_message.side_effect = RuntimeError("fallo inesperado")
    consumer, channel, metrics = _build_consumer(processor)

    method_frame = SimpleNamespace(delivery_tag=40)
    properties = SimpleNamespace(message_id="msg-err", correlation_id="corr-err", headers={})

    consumer._handle_delivery(method_frame, properties, b"{}")

    channel.basic_ack.assert_not_called()
    channel.basic_nack.assert_called_once_with(delivery_tag=40, requeue=False)
    assert metrics.snapshot()["counts"]["technical_errors"] == 1