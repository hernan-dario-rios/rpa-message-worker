import logging
import random
import time
from collections.abc import Callable
from typing import TypeVar

from src.exceptions import BusinessError, TechnicalError

logger = logging.getLogger(__name__)

T = TypeVar("T")


def compute_backoff_delay(
    attempt: int,
    base_delay_seconds: float,
    max_delay_seconds: float,
) -> float:
    """
    Calcula espera exponencial con jitter (50% a 100% del delay exponencial).
    Ejemplo con base=1.0:
      intento 1 -> ~0.5s - 1.0s
      intento 2 -> ~1.0s - 2.0s
      intento 3 -> ~2.0s - 4.0s
    """
    exponential = min(base_delay_seconds * (2 ** (attempt - 1)), max_delay_seconds)
    return round(random.uniform(exponential * 0.5, exponential), 3)


def execute_with_retry(
    operation: Callable[[], T],
    *,
    operation_name: str,
    max_attempts: int = 3,
    base_delay_seconds: float = 1.0,
    max_delay_seconds: float = 15.0,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> T:
    """
    Ejecuta una operación aplicando reintentos SOLO ante TechnicalError.
    BusinessError se propaga inmediatamente sin reintentar.
    """
    for attempt in range(1, max_attempts + 1):
        try:
            return operation()
        except BusinessError:
            # Frontera explícita: errores de negocio jamás se reintentan
            raise
        except TechnicalError as exc:
            if attempt >= max_attempts:
                logger.error(
                    "Reintentos agotados para operación técnica",
                    extra={
                        "operation": operation_name,
                        "attempt": attempt,
                        "max_attempts": max_attempts,
                        "error_code": exc.error_code,
                    },
                )
                raise

            delay = compute_backoff_delay(attempt, base_delay_seconds, max_delay_seconds)
            logger.warning(
                "Error técnico transitorio; programando reintento",
                extra={
                    "operation": operation_name,
                    "attempt": attempt,
                    "max_attempts": max_attempts,
                    "delay_seconds": delay,
                    "error_code": exc.error_code,
                    "reason": str(exc),
                },
            )
            sleep_fn(delay)

    raise RuntimeError("Estado inalcanzable en execute_with_retry")