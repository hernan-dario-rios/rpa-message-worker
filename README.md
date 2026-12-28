# RPA Message Worker

Servicio en Python diseñado para entornos productivos que consume mensajes desde **RabbitMQ**, consulta la API externa (`https://jsonplaceholder.typicode.com/posts/{id}`) y persiste el resultado de forma **idempotente** en **PostgreSQL**.

```mermaid
flowchart LR
    P["Productor / Dashboard / Scripts"] --> Q["RabbitMQ: posts.process"]
    Q --> W["Worker Python"]
    W -->|"1. Verificar message_id"| DB[("PostgreSQL: processed_posts")]
    W -->|"2. GET /posts/{id} + X-Correlation-ID"| API["JSONPlaceholder API"]
    W -->|"3. INSERT ON CONFLICT DO NOTHING"| DB
    W -->|"ACK (éxito / duplicado)"| Q
    W -->|"NACK requeue=False (BusinessError o TechnicalError agotado)"| DLX["Exchange: posts.dlx"]
    DLX --> DLQ["RabbitMQ DLQ: posts.dlq"]
```

## Decisiones de Arquitectura

- **Cola (RabbitMQ):** Elegida sobre una cola en memoria por ofrecer persistencia en disco (`durable=True`, `delivery_mode=2`), confirmación manual (`auto_ack=False`), control de concurrencia (`prefetch_count=1`) y enrutamiento nativo a **Dead Letter Queue (`posts.dlq`)**.
- **Frontera explícita de errores:**
  - `BusinessError` (**NO se reintenta**): JSON inválido, `message_id` ausente, `post_id <= 0`, HTTP `400/404/422` y otros `4xx` definitivos. Se rechaza de inmediato con `NACK (requeue=False)` hacia `posts.dlq`.
  - `TechnicalError` (**SÍ se reintenta**): timeouts, fallos de red/DNS, HTTP `408/429/5xx` o indisponibilidad transitoria de PostgreSQL. Aplica **backoff exponencial con jitter (50%–100%)** durante `RETRY_MAX_ATTEMPTS` intentos antes de enviar a `posts.dlq`.
- **Idempotencia en doble capa:** Verificación previa por `message_id` (ahorra llamadas externas en duplicados) + restricción `UNIQUE(message_id)` con `ON CONFLICT DO NOTHING` en PostgreSQL (evita condiciones de carrera).
- **Trazabilidad punta a punta:** Logs estructurados en JSON hacia `stdout` con `correlation_id` y `message_id` inyectados automáticamente vía `contextvars`, propagados en la cabecera HTTP `X-Correlation-ID` y preservados incluso ante errores enviados a DLQ.
- **Recuperación ante caídas de broker (*fail-fast*):** En el arranque, el worker reintenta la conexión inicial a PostgreSQL y RabbitMQ. Si durante la ejecución se pierde la conexión AMQP, el consumidor propaga `AMQPError`, cierra recursos limpiamente y termina con código de salida `1`, delegando el reinicio controlado al orquestador (`restart: unless-stopped` en Docker Compose).
- **Apagado limpio (`SIGTERM` / `SIGINT`):** Al recibir la señal, el worker deja de tomar nuevos mensajes, completa el mensaje en vuelo (API + commit en BD + `ACK`) y cierra conexiones ordenadamente (`stop_grace_period: 30s`).
- **Cero credenciales en código:** Todas las credenciales se inyectan exclusivamente por variables de entorno (`.env` fuera de Git). El contenedor corre con usuario no-root (`appuser`).

---

## Estructura del Proyecto

```text
rpa-message-worker/
├── src/
│   ├── config.py          # Configuración validada con pydantic-settings
│   ├── exceptions.py      # Frontera BusinessError vs TechnicalError
│   ├── logging_config.py  # Logs JSON estructurados + contextvars
│   ├── retry.py           # Backoff exponencial con jitter
│   ├── api_client.py      # Cliente HTTP (httpx) con timeouts y clasificación HTTP
│   ├── database.py        # Repositorio SQLAlchemy con idempotencia en BD
│   ├── processor.py       # Orquestación de validación, idempotencia y persistencia
│   ├── consumer.py        # Consumidor RabbitMQ con DLQ y apagado limpio
│   ├── metrics.py         # Métricas y eventos recientes en memoria (thread-safe)
│   ├── health.py          # /health/live, /health/ready y mini-dashboard con Basic Auth
│   └── main.py            # Punto de entrada, señales y wiring de dependencias
├── scripts/
│   ├── publish_demo.py    # Publica 4 escenarios clave (válido, duplicado, 404, inválido)
│   └── publish_batch.py   # Publica un lote configurable de mensajes
├── tests/
│   └── test_processor.py  # Pruebas unitarias con MockTransport y SQLite en memoria
├── Dockerfile
├── docker-compose.yml
├── requirements.txt
├── .env.example
├── REVISION.md            # Revisión de Pull Request (reto de code review)
└── ACUERDO.md             # Acuerdo de equipo sobre uso responsable de IA
```

---

## 1. Cómo se despliega

### Requisitos previos
- Docker y Docker Compose v2.

### Despliegue local o en servidor (AWS EC2 / Linux)

1. Clonar el repositorio y crear el archivo `.env` a partir de la plantilla:
   ```bash
   cp .env.example .env
   ```

2. Editar `.env` y reemplazar todas las contraseñas de ejemplo (`CAMBIAR_PASSWORD_*`) con valores propios.

3. Construir y levantar todos los servicios (`rabbitmq`, `postgres` y `worker`):
   ```bash
   docker compose up -d --build
   ```

4. Verificar que los contenedores estén saludables (`healthy`):
   ```bash
   docker compose ps
   ```

5. Seguir los logs estructurados en JSON del worker:
   ```bash
   docker compose logs -f worker
   ```

---

## 2. Verificación y pruebas en vivo

### Health checks
- **Liveness:** `GET http://localhost:8000/health/live` -> `200 OK` (`{"status": "alive"}`)
- **Readiness:** `GET http://localhost:8000/health/ready` -> `200 OK` cuando RabbitMQ y PostgreSQL están conectados (`503 Service Unavailable` en caso contrario).

### Mini-Dashboard Operativo
- URL: `http://localhost:8000/`
- Autenticación: **HTTP Basic Auth** usando `DASHBOARD_USER` y `DASHBOARD_PASSWORD` definidos en `.env`.
- Permite monitorear el estado de dependencias, contadores en vivo (procesados, duplicados, errores a DLQ y total real en PostgreSQL) y disparar escenarios individuales o por lotes.

### Consola de RabbitMQ
- URL: `http://localhost:15672/`
- Credenciales: `RABBITMQ_USER` y `RABBITMQ_PASS` definidos en `.env`.
- Colas visibles: `posts.process` (principal) y `posts.dlq` (Dead Letter Queue).

### Publicación de mensajes desde CLI (dentro del contenedor)

Escenario guiado (1 válido, 1 duplicado, 1 error 404 y 1 payload inválido):
```bash
docker compose exec worker python scripts/publish_demo.py
```

Lote masivo configurable:
```bash
docker compose exec worker python scripts/publish_batch.py --valid 15 --duplicates 3 --errors 2 --delay 0.2
```

### Consultar registros persistidos en PostgreSQL
```bash
docker compose exec postgres psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "SELECT id, message_id, correlation_id, post_id, processed_at FROM processed_posts ORDER BY id DESC LIMIT 10;"
```

---

## 3. Contrato de mensajes

El worker consume mensajes JSON en la cola `posts.process`:

```json
{
  "message_id": "msg-001",
  "post_id": 1,
  "correlation_id": "corr-opcional-001"
}
```

- `message_id` (**obligatorio**, en el JSON o en la propiedad AMQP `message_id`): clave de idempotencia.
- `post_id` (**obligatorio**, entero positivo): identificador del post a consultar en la API externa.
- `correlation_id` (opcional, en propiedades AMQP `correlation_id`, header `X-Correlation-ID` o en el JSON): si no se envía, el worker genera un UUID automáticamente.

---

## 4. Pruebas automatizadas

Las pruebas unitarias corren de forma aislada sin depender de RabbitMQ, PostgreSQL ni internet (usan `httpx.MockTransport` y SQLite en memoria):

```bash
python -m venv .venv
# En Linux/macOS: source .venv/bin/activate
# En Windows (PowerShell): .\.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
pytest -v
```

---

## 5. Apagado limpio

Para detener el servicio permitiendo que termine el mensaje en curso antes de cerrar conexiones:

```bash
docker compose stop worker
```

Para bajar todo el stack (conservando los volúmenes de datos):

```bash
docker compose down
```

---

## 6. Variables de entorno

| Variable | Obligatoria | Valor por defecto | Descripción |
| :--- | :---: | :--- | :--- |
| `APP_NAME` | No | `rpa-message-worker` | Nombre del servicio en logs JSON |
| `ENVIRONMENT` | No | `development` | Entorno de ejecución (`development`, `production`) |
| `LOG_LEVEL` | No | `INFO` | Nivel de logging (`DEBUG`, `INFO`, `WARNING`, `ERROR`) |
| `RABBITMQ_USER` / `RABBITMQ_PASS` | Sí (Compose) | — | Credenciales del contenedor RabbitMQ |
| `POSTGRES_USER` / `POSTGRES_PASSWORD` / `POSTGRES_DB` | Sí (Compose) | — | Credenciales y BD del contenedor PostgreSQL |
| `RABBITMQ_URL` | Sí | — | URI AMQP de conexión a RabbitMQ |
| `RABBITMQ_QUEUE` | No | `posts.process` | Nombre de la cola principal |
| `RABBITMQ_DLQ_EXCHANGE` | No | `posts.dlx` | Exchange de Dead Letter |
| `RABBITMQ_DLQ_QUEUE` | No | `posts.dlq` | Cola de Dead Letter |
| `DATABASE_URL` | Sí | — | URI SQLAlchemy para PostgreSQL (`postgresql+psycopg://...`) |
| `API_BASE_URL` | No | `https://jsonplaceholder.typicode.com` | URL base de la API externa |
| `API_TIMEOUT_SECONDS` | No | `5.0` | Timeout HTTP por solicitud (segundos) |
| `RETRY_MAX_ATTEMPTS` | No | `3` | Intentos máximos ante `TechnicalError` (1–10) |
| `RETRY_BASE_DELAY_SECONDS` | No | `1.0` | Espera base del backoff exponencial (segundos) |
| `RETRY_MAX_DELAY_SECONDS` | No | `15.0` | Tope máximo de espera entre reintentos (segundos) |
| `HEALTH_HOST` | No | `0.0.0.0` | Host del servidor HTTP de health/dashboard |
| `HEALTH_PORT` | No | `8000` | Puerto del servidor HTTP |
| `DASHBOARD_USER` | Sí | — | Usuario Basic Auth del mini-dashboard |
| `DASHBOARD_PASSWORD` | Sí | — | Contraseña Basic Auth del mini-dashboard |