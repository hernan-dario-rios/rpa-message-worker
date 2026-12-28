import json

import httpx
import pytest
from sqlalchemy import func, select

from src.api_client import JsonPlaceholderClient
from src.database import PostRepository, ProcessedPost
from src.exceptions import BusinessError, TechnicalError
from src.processor import MessageProcessor


def _build_repository() -> PostRepository:
    repo = PostRepository("sqlite:///:memory:")
    repo.init_schema()
    return repo


def _build_api_client(handler) -> JsonPlaceholderClient:
    client = JsonPlaceholderClient(base_url="https://jsonplaceholder.typicode.com", timeout_seconds=2.0)
    client._client = httpx.Client(
        base_url="https://jsonplaceholder.typicode.com",
        transport=httpx.MockTransport(handler),
    )
    return client


def _count_rows(repo: PostRepository) -> int:
    with repo._session_factory() as session:
        return session.execute(select(func.count(ProcessedPost.id))).scalar_one()


def test_main_flow_processes_and_persists_post() -> None:
    """Flujo principal: mensaje válido consulta API externa y persiste 1 registro."""
    repo = _build_repository()

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/posts/1"
        assert request.headers.get("X-Correlation-ID") == "corr-main-001"
        return httpx.Response(
            200,
            json={
                "userId": 1,
                "id": 1,
                "title": "sunt aut facere",
                "body": "quia et suscipit",
            },
        )

    api_client = _build_api_client(handler)
    processor = MessageProcessor(
        api_client=api_client,
        repository=repo,
        retry_max_attempts=3,
        sleep_fn=lambda _: None,
    )

    body = json.dumps({"message_id": "msg-001", "post_id": 1}).encode("utf-8")
    result = processor.process_raw_message(body, header_correlation_id="corr-main-001")

    assert result.status == "processed"
    assert result.message_id == "msg-001"
    assert result.correlation_id == "corr-main-001"
    assert result.post_id == 1
    assert _count_rows(repo) == 1

    api_client.close()
    repo.close()


def test_idempotency_duplicate_message_does_not_write_twice() -> None:
    """Idempotencia: el mismo mensaje entregado dos veces no duplica escrituras ni llamadas."""
    repo = _build_repository()
    api_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal api_calls
        api_calls += 1
        return httpx.Response(
            200,
            json={
                "userId": 2,
                "id": 10,
                "title": "Post duplicado",
                "body": "Contenido de prueba",
            },
        )

    api_client = _build_api_client(handler)
    processor = MessageProcessor(
        api_client=api_client,
        repository=repo,
        retry_max_attempts=3,
        sleep_fn=lambda _: None,
    )

    body = json.dumps({"message_id": "msg-dup-010", "post_id": 10}).encode("utf-8")

    first = processor.process_raw_message(body, header_correlation_id="corr-dup-1")
    second = processor.process_raw_message(body, header_correlation_id="corr-dup-2")

    assert first.status == "processed"
    assert second.status == "duplicate"
    assert api_calls == 1
    assert _count_rows(repo) == 1

    api_client.close()
    repo.close()


def test_business_error_404_is_not_retried() -> None:
    """Flujo de error 1 (Negocio): HTTP 404 lanza BusinessError en el primer intento sin reintentar."""
    repo = _build_repository()
    api_calls = 0
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal api_calls
        api_calls += 1
        return httpx.Response(404, json={})

    api_client = _build_api_client(handler)
    processor = MessageProcessor(
        api_client=api_client,
        repository=repo,
        retry_max_attempts=3,
        sleep_fn=sleeps.append,
    )

    body = json.dumps({"message_id": "msg-404", "post_id": 999999}).encode("utf-8")

    with pytest.raises(BusinessError) as exc_info:
        processor.process_raw_message(body, header_correlation_id="corr-404")

    assert exc_info.value.error_code == "API_HTTP_404"
    assert api_calls == 1
    assert sleeps == []
    assert _count_rows(repo) == 0

    api_client.close()
    repo.close()


def test_technical_error_503_retries_with_backoff_and_succeeds() -> None:
    """Flujo de error 2 (Técnico): HTTP 503 reintenta con espera creciente y logra persistir."""
    repo = _build_repository()
    api_calls = 0
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal api_calls
        api_calls += 1
        if api_calls < 3:
            return httpx.Response(503, json={"error": "service unavailable"})
        return httpx.Response(
            200,
            json={
                "userId": 3,
                "id": 25,
                "title": "Recuperado tras reintentos",
                "body": "OK en intento 3",
            },
        )

    api_client = _build_api_client(handler)
    processor = MessageProcessor(
        api_client=api_client,
        repository=repo,
        retry_max_attempts=3,
        retry_base_delay_seconds=1.0,
        retry_max_delay_seconds=10.0,
        sleep_fn=sleeps.append,
    )

    body = json.dumps({"message_id": "msg-503-ok", "post_id": 25}).encode("utf-8")
    result = processor.process_raw_message(body, header_correlation_id="corr-503-ok")

    assert result.status == "processed"
    assert api_calls == 3
    assert len(sleeps) == 2
    assert sleeps[0] >= 0.5
    assert sleeps[1] >= 1.0
    assert _count_rows(repo) == 1

    api_client.close()
    repo.close()


def test_technical_error_exhausts_retries_and_raises() -> None:
    """Flujo de error técnico persistente: agota los 3 intentos y propaga TechnicalError (para DLQ)."""
    repo = _build_repository()
    api_calls = 0
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal api_calls
        api_calls += 1
        return httpx.Response(502, json={"error": "bad gateway"})

    api_client = _build_api_client(handler)
    processor = MessageProcessor(
        api_client=api_client,
        repository=repo,
        retry_max_attempts=3,
        sleep_fn=sleeps.append,
    )

    body = json.dumps({"message_id": "msg-502-fail", "post_id": 50}).encode("utf-8")

    with pytest.raises(TechnicalError) as exc_info:
        processor.process_raw_message(body, header_correlation_id="corr-502-fail")

    assert exc_info.value.error_code == "API_HTTP_502"
    assert api_calls == 3
    assert len(sleeps) == 2
    assert _count_rows(repo) == 0

    api_client.close()
    repo.close()