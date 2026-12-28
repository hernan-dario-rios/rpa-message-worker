import argparse
import json
import os
import time
import uuid

import pika


def publish_batch(
    *,
    valid_count: int,
    start_post_id: int,
    duplicates: int,
    not_found_errors: int,
    delay_seconds: float,
) -> None:
    rabbitmq_url = os.environ.get("RABBITMQ_URL")
    queue_name = os.environ.get("RABBITMQ_QUEUE", "posts.process")

    if not rabbitmq_url:
        raise SystemExit("Error: debes definir la variable de entorno RABBITMQ_URL")

    params = pika.URLParameters(rabbitmq_url)
    connection = pika.BlockingConnection(params)
    channel = connection.channel()

    batch_tag = uuid.uuid4().hex[:6]
    sent_valid_ids: list[tuple[str, int]] = []

    def _send(message_id: str, post_id: int, label: str) -> None:
        correlation_id = f"corr-{batch_tag}-{uuid.uuid4().hex[:6]}"
        payload = {"message_id": message_id, "post_id": post_id}
        properties = pika.BasicProperties(
            delivery_mode=2,
            content_type="application/json",
            message_id=message_id,
            correlation_id=correlation_id,
        )
        channel.basic_publish(
            exchange="",
            routing_key=queue_name,
            body=json.dumps(payload).encode("utf-8"),
            properties=properties,
        )
        print(f"[{label}] post_id={post_id} | message_id={message_id} | correlation_id={correlation_id}")
        if delay_seconds > 0:
            time.sleep(delay_seconds)

    # 1. Mensajes válidos (IDs entre 1 y 100)
    for offset in range(valid_count):
        post_id = ((start_post_id - 1 + offset) % 100) + 1
        message_id = f"batch-{batch_tag}-post-{post_id}"
        _send(message_id, post_id, "VALIDO")
        sent_valid_ids.append((message_id, post_id))

    # 2. Duplicados intencionales para demostrar idempotencia
    for idx in range(min(duplicates, len(sent_valid_ids))):
        dup_message_id, dup_post_id = sent_valid_ids[idx]
        _send(dup_message_id, dup_post_id, "DUPLICADO")

    # 3. Errores de negocio 404 para demostrar enrutamiento a DLQ
    for idx in range(not_found_errors):
        post_id = 999000 + idx
        message_id = f"batch-{batch_tag}-404-{idx + 1}"
        _send(message_id, post_id, "ERROR_404")

    connection.close()
    total = valid_count + min(duplicates, len(sent_valid_ids)) + not_found_errors
    print(f"\nLote finalizado: {total} mensajes enviados a '{queue_name}'.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Publica un lote de mensajes de prueba en RabbitMQ.")
    parser.add_argument("--valid", type=int, default=15, help="Cantidad de posts válidos a enviar (default: 15)")
    parser.add_argument("--start-id", type=int, default=2, help="post_id inicial entre 1 y 100 (default: 2)")
    parser.add_argument("--duplicates", type=int, default=3, help="Cantidad de duplicados a reenviar (default: 3)")
    parser.add_argument("--errors", type=int, default=2, help="Cantidad de 404 a enviar a DLQ (default: 2)")
    parser.add_argument("--delay", type=float, default=0.2, help="Pausa en segundos entre mensajes (default: 0.2)")
    args = parser.parse_args()

    publish_batch(
        valid_count=args.valid,
        start_post_id=args.start_id,
        duplicates=args.duplicates,
        not_found_errors=args.errors,
        delay_seconds=args.delay,
    )


if __name__ == "__main__":
    main()