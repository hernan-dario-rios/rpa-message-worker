import json
import logging
import uuid
from dataclasses import dataclass
from typing import Any, Callable

from src.api_client import JsonPlaceholderClient
from src.database import PostRepository
from src.exceptions import BusinessError, WorkerError
from src.logging_config import clear_log_context, set_log_context
from src.retry import execute_with_retry

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ProcessResult:
    """Resultado estructurado del procesamiento de un mensaje."""

    status: str  # "processed" | "duplicate"
    message_id: str
    correlation_id: str
    post_id: int


class MessageProcessor:
    """Orquesta validación, idempotencia, llamada externa y persistencia."""

    def __init__(
        self,
        *,
        api_client: JsonPlaceholderClient,
        repository: PostRepository,
        retry_max_attempts: int = 3,
        retry_base_delay_seconds: float = 1.0,
        retry_max_delay_seconds: float = 15.0,
        sleep_fn: Callable[[float], None] | None = None,
    ) -> None:
        self.api_client = api_client
        self.repository = repository
        self.retry_max_attempts = retry_max_attempts
        self.retry_base_delay_seconds = retry_base_delay_seconds
        self.retry_max_delay_seconds = retry_max_delay_seconds
        self._sleep_fn = sleep_fn

    def process_raw_message(
        self,
        body: bytes,
        *,
        header_correlation_id: str | None = None,
        header_message_id: str | None = None,
    ) -> ProcessResult:
        """Procesa un mensaje de punta a punta garantizando trazabilidad e idempotencia."""
        correlation_id = header_correlation_id or str(uuid.uuid4())
        message_id = header_message_id or "-"
        post_id: int | None = None
        set_log_context(correlation_id=correlation_id, message_id=message_id)

        try:
            payload = self._parse_json(body)

            # Si el payload trae correlation_id o message_id, se respetan como respaldo
            correlation_id = str(payload.get("correlation_id") or correlation_id)
            raw_message_id = payload.get("message_id") or header_message_id
            if not raw_message_id or not str(raw_message_id).strip():
                raise BusinessError(
                    "El mensaje debe incluir 'message_id' (en el payload o en propiedades AMQP) para garantizar idempotencia",
                    error_code="MISSING_MESSAGE_ID",
                )
            message_id = str(raw_message_id).strip()
            set_log_context(correlation_id=correlation_id, message_id=message_id)

            post_id = self._extract_valid_post_id(payload)

            logger.info("Inicio de procesamiento de mensaje", extra={"post_id": post_id})

            # Primera capa de idempotencia: evita llamada externa innecesaria si ya fue procesado
            already_exists = self._run_with_retry(
                lambda: self.repository.exists_message(message_id),
                operation_name="db_exists_message",
            )
            if already_exists:
                logger.info(
                    "Mensaje duplicado detectado; se omite llamada externa y escritura",
                    extra={"post_id": post_id},
                )
                return ProcessResult(
                    status="duplicate",
                    message_id=message_id,
                    correlation_id=correlation_id,
                    post_id=post_id,
                )

            # Llamada a API externa con backoff exponencial solo ante TechnicalError
            post_data = self._run_with_retry(
                lambda: self.api_client.fetch_post(post_id),
                operation_name="fetch_external_post",
            )

            # Segunda capa de idempotencia: constraint UNIQUE + ON CONFLICT DO NOTHING en BD
            inserted = self._run_with_retry(
                lambda: self.repository.save_post_idempotent(
                    message_id=message_id,
                    correlation_id=correlation_id,
                    post_data=post_data,
                ),
                operation_name="db_save_post",
            )

            if not inserted:
                logger.info(
                    "Conflicto de idempotencia resuelto en base de datos; sin escritura duplicada",
                    extra={"post_id": post_id},
                )
                return ProcessResult(
                    status="duplicate",
                    message_id=message_id,
                    correlation_id=correlation_id,
                    post_id=post_id,
                )

            logger.info("Mensaje procesado y persistido exitosamente", extra={"post_id": post_id})
            return ProcessResult(
                status="processed",
                message_id=message_id,
                correlation_id=correlation_id,
                post_id=post_id,
            )
        except WorkerError as exc:
            exc.correlation_id = exc.correlation_id or correlation_id
            exc.message_id = exc.message_id or message_id
            if exc.post_id is None:
                exc.post_id = post_id
            raise
        except Exception as exc:
            try:
                setattr(exc, "correlation_id", correlation_id)
                setattr(exc, "message_id", message_id)
                setattr(exc, "post_id", post_id)
            except Exception:
                pass
            raise
        finally:
            clear_log_context()

    def _run_with_retry(self, operation: Callable[[], Any], operation_name: str) -> Any:
        kwargs: dict[str, Any] = {
            "operation_name": operation_name,
            "max_attempts": self.retry_max_attempts,
            "base_delay_seconds": self.retry_base_delay_seconds,
            "max_delay_seconds": self.retry_max_delay_seconds,
        }
        if self._sleep_fn is not None:
            kwargs["sleep_fn"] = self._sleep_fn
        return execute_with_retry(operation, **kwargs)

    @staticmethod
    def _parse_json(body: bytes) -> dict[str, Any]:
        try:
            decoded = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise BusinessError(
                f"Payload no es un JSON UTF-8 válido: {exc}",
                error_code="INVALID_JSON_PAYLOAD",
            ) from exc

        if not isinstance(decoded, dict):
            raise BusinessError(
                "El payload del mensaje debe ser un objeto JSON",
                error_code="INVALID_PAYLOAD_TYPE",
            )
        return decoded

    @staticmethod
    def _extract_valid_post_id(payload: dict[str, Any]) -> int:
        if "post_id" not in payload:
            raise BusinessError(
                "Campo obligatorio 'post_id' ausente en el mensaje",
                error_code="MISSING_POST_ID",
            )

        raw_post_id = payload["post_id"]
        if isinstance(raw_post_id, bool) or not isinstance(raw_post_id, int):
            raise BusinessError(
                f"'post_id' debe ser un entero positivo, recibido: {raw_post_id!r}",
                error_code="INVALID_POST_ID_TYPE",
            )

        if raw_post_id <= 0:
            raise BusinessError(
                f"'post_id' debe ser mayor a cero, recibido: {raw_post_id}",
                error_code="INVALID_POST_ID_VALUE",
            )

        return raw_post_id