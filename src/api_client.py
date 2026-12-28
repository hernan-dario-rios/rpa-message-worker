import logging
from typing import Any

import httpx

from src.exceptions import BusinessError, TechnicalError
from src.logging_config import correlation_id_ctx

logger = logging.getLogger(__name__)

# Códigos HTTP 4xx que representan fallos técnicos transitorios (SÍ se reintentan)
RETRYABLE_4XX_STATUS_CODES = {408, 429}
REQUIRED_POST_FIELDS = {"id", "userId", "title", "body"}


class JsonPlaceholderClient:
    """Cliente HTTP hacia jsonplaceholder con clasificación explícita de errores."""

    def __init__(self, base_url: str, timeout_seconds: float = 5.0) -> None:
        self.base_url = base_url.rstrip("/")
        self._client = httpx.Client(
            base_url=self.base_url,
            timeout=httpx.Timeout(timeout_seconds),
            headers={"Accept": "application/json"},
        )

    def fetch_post(self, post_id: int) -> dict[str, Any]:
        """
        Consulta GET /posts/{post_id}.

        Frontera de errores:
        - BusinessError (NO reintentable): 400, 404, 422 y otros 4xx definitivos.
        - TechnicalError (SÍ reintentable): timeouts, fallos de red, 408, 429 y 5xx.
        """
        url = f"/posts/{post_id}"
        headers = {"X-Correlation-ID": correlation_id_ctx.get()}

        logger.info("Consultando API externa", extra={"url": f"{self.base_url}{url}", "post_id": post_id})

        try:
            response = self._client.get(url, headers=headers)
        except httpx.TimeoutException as exc:
            raise TechnicalError(
                f"Timeout consultando {url}: {exc}",
                error_code="API_TIMEOUT",
            ) from exc
        except httpx.RequestError as exc:
            raise TechnicalError(
                f"Error de red/conexión consultando {url}: {exc}",
                error_code="API_NETWORK_ERROR",
            ) from exc

        status = response.status_code

        if status == 200:
            return self._parse_and_validate_payload(response, post_id)

        if status in RETRYABLE_4XX_STATUS_CODES or status >= 500:
            raise TechnicalError(
                f"API externa respondió HTTP {status} para post_id={post_id}",
                error_code=f"API_HTTP_{status}",
            )

        if 400 <= status < 500:
            raise BusinessError(
                f"Post {post_id} rechazado o inexistente en API externa (HTTP {status})",
                error_code=f"API_HTTP_{status}",
            )

        raise TechnicalError(
            f"Respuesta HTTP inesperada ({status}) para post_id={post_id}",
            error_code=f"API_HTTP_{status}",
        )

    def _parse_and_validate_payload(
        self, response: httpx.Response, post_id: int
    ) -> dict[str, Any]:
        """Valida que la respuesta 200 tenga JSON válido y el contrato esperado."""
        try:
            data = response.json()
        except ValueError as exc:
            raise TechnicalError(
                f"La API externa devolvió JSON inválido para post_id={post_id}",
                error_code="API_INVALID_JSON",
            ) from exc

        if not isinstance(data, dict) or not REQUIRED_POST_FIELDS.issubset(data.keys()):
            raise TechnicalError(
                f"Respuesta incompleta de la API externa para post_id={post_id}",
                error_code="API_CONTRACT_ERROR",
            )

        return data

    def close(self) -> None:
        """Cierra las conexiones HTTP persistentes."""
        self._client.close()