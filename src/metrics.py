import threading
from collections import deque
from datetime import datetime, timezone
from typing import Any


class WorkerMetrics:
    """Contadores e historial reciente en memoria (thread-safe) para el dashboard operativo."""

    def __init__(self, max_events: int = 30) -> None:
        self._lock = threading.Lock()
        self._counts = {
            "processed": 0,
            "duplicates": 0,
            "business_errors": 0,
            "technical_errors": 0,
        }
        self._events: deque[dict[str, Any]] = deque(maxlen=max_events)

    def record(
        self,
        *,
        status: str,
        message_id: str,
        correlation_id: str,
        post_id: int | None = None,
        detail: str = "",
    ) -> None:
        """Registra el resultado de un mensaje: processed | duplicate | business_error | technical_error."""
        with self._lock:
            if status == "processed":
                self._counts["processed"] += 1
            elif status == "duplicate":
                self._counts["duplicates"] += 1
            elif status == "business_error":
                self._counts["business_errors"] += 1
            elif status == "technical_error":
                self._counts["technical_errors"] += 1

            self._events.appendleft(
                {
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "status": status,
                    "message_id": message_id or "-",
                    "correlation_id": correlation_id or "-",
                    "post_id": post_id,
                    "detail": detail,
                }
            )

    def snapshot(self) -> dict[str, Any]:
        """Retorna una copia segura de los contadores y eventos recientes."""
        with self._lock:
            total_errors = self._counts["business_errors"] + self._counts["technical_errors"]
            return {
                "counts": {
                    **self._counts,
                    "total_errors": total_errors,
                },
                "events": list(self._events),
            }