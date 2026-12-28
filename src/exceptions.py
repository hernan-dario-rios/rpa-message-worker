class WorkerError(Exception):
    """Excepción base del worker con bandera explícita de reintento."""

    retryable: bool = False

    def __init__(
        self,
        message: str,
        *,
        error_code: str = "WORKER_ERROR",
        message_id: str | None = None,
        correlation_id: str | None = None,
        post_id: int | None = None,
    ) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.message_id = message_id
        self.correlation_id = correlation_id
        self.post_id = post_id


class BusinessError(WorkerError):
    """
    Error de negocio (NO se reintenta).
    Ejemplos: JSON inválido, campos obligatorios ausentes, post_id <= 0,
    HTTP 400/404/422 de la API externa. Reintentar no cambiará el resultado.
    """

    retryable: bool = False

    def __init__(
        self,
        message: str,
        *,
        error_code: str = "BUSINESS_ERROR",
        message_id: str | None = None,
        correlation_id: str | None = None,
        post_id: int | None = None,
    ) -> None:
        super().__init__(
            message,
            error_code=error_code,
            message_id=message_id,
            correlation_id=correlation_id,
            post_id=post_id,
        )


class TechnicalError(WorkerError):
    """
    Error técnico transitorio (SÍ se reintenta con backoff exponencial).
    Ejemplos: timeouts, fallos de red/DNS, HTTP 408/429/5xx,
    o indisponibilidad temporal de la base de datos.
    """

    retryable: bool = True

    def __init__(
        self,
        message: str,
        *,
        error_code: str = "TECHNICAL_ERROR",
        message_id: str | None = None,
        correlation_id: str | None = None,
        post_id: int | None = None,
    ) -> None:
        super().__init__(
            message,
            error_code=error_code,
            message_id=message_id,
            correlation_id=correlation_id,
            post_id=post_id,
        )