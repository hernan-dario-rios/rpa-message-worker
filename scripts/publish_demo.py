import json
import os
import uuid

import pika


def publish_demo_messages() -> None:
    rabbitmq_url = os.environ.get("RABBITMQ_URL")
    queue_name = os.environ.get("RABBITMQ_QUEUE", "posts.process")

    if not rabbitmq_url:
        raise SystemExit("Error: debes definir la variable de entorno RABBITMQ_URL")

    params = pika.URLParameters(rabbitmq_url)
    connection = pika.BlockingConnection(params)
    channel = connection.channel()

    demo_messages = [
        {
            "description": "1. Mensaje válido (post_id=1)",
            "message_id": "demo-msg-001",
            "correlation_id": f"corr-{uuid.uuid4().hex[:8]}",
            "payload": {"message_id": "demo-msg-001", "post_id": 1},
        },
        {
            "description": "2. Mensaje duplicado (mismo message_id=demo-msg-001 -> idempotencia)",
            "message_id": "demo-msg-001",
            "correlation_id": f"corr-{uuid.uuid4().hex[:8]}",
            "payload": {"message_id": "demo-msg-001", "post_id": 1},
        },
        {
            "description": "3. Error de negocio en API externa (post_id=999999 -> HTTP 404 -> DLQ)",
            "message_id": "demo-msg-404",
            "correlation_id": f"corr-{uuid.uuid4().hex[:8]}",
            "payload": {"message_id": "demo-msg-404", "post_id": 999999},
        },
        {
            "description": "4. Error de negocio por validación (post_id=-5 -> DLQ)",
            "message_id": "demo-msg-invalid",
            "correlation_id": f"corr-{uuid.uuid4().hex[:8]}",
            "payload": {"message_id": "demo-msg-invalid", "post_id": -5},
        },
    ]

    for item in demo_messages:
        body = json.dumps(item["payload"]).encode("utf-8")
        properties = pika.BasicProperties(
            delivery_mode=2,  # Mensaje persistente en disco
            content_type="application/json",
            message_id=item["message_id"],
            correlation_id=item["correlation_id"],
        )
        channel.basic_publish(
            exchange="",
            routing_key=queue_name,
            body=body,
            properties=properties,
        )
        print(f"[ENVIADO] {item['description']} | correlation_id={item['correlation_id']}")

    connection.close()


if __name__ == "__main__":
    publish_demo_messages()