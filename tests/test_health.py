from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import httpx

from src.health import HealthServer, MAX_REQUEST_BODY_BYTES


@contextmanager
def _running_health_server(**kwargs: Any) -> Iterator[str]:
    defaults: dict[str, Any] = {
        "host": "127.0.0.1",
        "port": 0,
        "check_rabbitmq": lambda: True,
        "check_database": lambda: True,
        "dashboard_user": "admin_rpa",
        "dashboard_password": "secret_password",
    }
    defaults.update(kwargs)
    server = HealthServer(**defaults)
    server.start()
    assert server._server is not None
    port = server._server.server_port
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.stop()


def test_health_live_returns_200_without_auth() -> None:
    """/health/live responde 200 sin requerir Basic Auth."""
    with _running_health_server() as base_url:
        res = httpx.get(f"{base_url}/health/live")
        assert res.status_code == 200
        assert res.json() == {"status": "alive"}


def test_health_ready_returns_200_when_dependencies_are_up() -> None:
    """/health/ready responde 200 cuando RabbitMQ y PostgreSQL están disponibles."""
    with _running_health_server(
        check_rabbitmq=lambda: True,
        check_database=lambda: True,
    ) as base_url:
        res = httpx.get(f"{base_url}/health/ready")
        assert res.status_code == 200
        assert res.json() == {
            "status": "ready",
            "checks": {"rabbitmq": True, "database": True},
        }


def test_health_ready_returns_503_when_dependency_is_down() -> None:
    """/health/ready responde 503 si falla RabbitMQ o PostgreSQL."""
    with _running_health_server(
        check_rabbitmq=lambda: False,
        check_database=lambda: True,
    ) as base_url:
        res = httpx.get(f"{base_url}/health/ready")
        assert res.status_code == 503
        assert res.json() == {
            "status": "not_ready",
            "checks": {"rabbitmq": False, "database": True},
        }


def test_dashboard_requires_basic_auth() -> None:
    """El dashboard exige HTTP Basic Auth y rechaza credenciales ausentes o inválidas."""
    with _running_health_server() as base_url:
        no_auth = httpx.get(f"{base_url}/")
        assert no_auth.status_code == 401
        assert "Basic" in no_auth.headers.get("WWW-Authenticate", "")

        wrong_auth = httpx.get(f"{base_url}/", auth=("admin_rpa", "wrong"))
        assert wrong_auth.status_code == 401

        ok_auth = httpx.get(f"{base_url}/", auth=("admin_rpa", "secret_password"))
        assert ok_auth.status_code == 200
        assert "RPA Message Worker" in ok_auth.text


def test_api_posts_returns_items_and_real_total() -> None:
    """/api/posts retorna los últimos registros y el total real proveniente de count_posts."""
    sample_items = [
        {"id": 1, "message_id": "m-1", "correlation_id": "c-1", "post_id": 1, "title": "t1", "processed_at": "2026-01-01T00:00:00Z"},
        {"id": 2, "message_id": "m-2", "correlation_id": "c-2", "post_id": 2, "title": "t2", "processed_at": "2026-01-01T00:01:00Z"},
    ]
    with _running_health_server(
        list_posts=lambda: sample_items,
        count_posts=lambda: 30,
    ) as base_url:
        res = httpx.get(f"{base_url}/api/posts", auth=("admin_rpa", "secret_password"))
        assert res.status_code == 200
        data = res.json()
        assert len(data["items"]) == 2
        assert data["total"] == 30


def test_api_publish_rejects_oversized_payload_with_413() -> None:
    """/api/publish rechaza payloads que excedan MAX_REQUEST_BODY_BYTES con HTTP 413."""
    with _running_health_server(
        publish_message=lambda payload: {"status": "published"},
    ) as base_url:
        oversized = "x" * (MAX_REQUEST_BODY_BYTES + 100)
        res = httpx.post(
            f"{base_url}/api/publish",
            auth=("admin_rpa", "secret_password"),
            content=oversized.encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        assert res.status_code == 413


def test_api_publish_hides_internal_exception_details() -> None:
    """Ante un error interno en /api/publish responde 500 sin exponer detalles sensibles."""
    def failing_publisher(_payload: dict[str, Any]) -> dict[str, str]:
        raise RuntimeError("amqp://rpa_user:SUPER_SECRET_PASS@rabbitmq:5672/")

    with _running_health_server(publish_message=failing_publisher) as base_url:
        res = httpx.post(
            f"{base_url}/api/publish",
            auth=("admin_rpa", "secret_password"),
            json={"message_id": "m-1", "post_id": 1},
        )
        assert res.status_code == 500
        assert "SUPER_SECRET_PASS" not in res.text