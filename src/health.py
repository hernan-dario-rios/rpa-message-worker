import base64
import hmac
import json
import logging
import threading
from collections.abc import Callable
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

logger = logging.getLogger(__name__)

MAX_REQUEST_BODY_BYTES = 64 * 1024  # 64 KB

DASHBOARD_HTML = """<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>RPA Message Worker - Monitor Operativo</title>
  <style>
    :root {
      --bg: #0f172a;
      --card: #1e293b;
      --border: #334155;
      --text: #f8fafc;
      --muted: #94a3b8;
      --accent: #f97316;
      --ok: #22c55e;
      --dup: #14b8a6;
      --err: #ef4444;
      --warn: #eab308;
    }
    * { box-sizing: border-box; font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif; }
    body { margin: 0; background: var(--bg); color: var(--text); padding: 24px; }
    .container { max-width: 1180px; margin: 0 auto; }
    header { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 12px; margin-bottom: 20px; }
    h1 { margin: 0; font-size: 1.5rem; }
    .subtitle { color: var(--muted); font-size: 0.9rem; margin-top: 4px; }
    .grid-3 { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 16px; margin-bottom: 16px; }
    .grid-4 { display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 16px; margin-bottom: 24px; }
    .card { background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 16px; }
    .card-title { color: var(--muted); font-size: 0.78rem; text-transform: uppercase; letter-spacing: 0.05em; margin-bottom: 8px; }
    .status-row { display: flex; align-items: center; gap: 10px; font-size: 1.15rem; font-weight: 600; }
    .kpi-value { font-size: 1.8rem; font-weight: 700; }
    .kpi-sub { font-size: 0.78rem; color: var(--muted); margin-top: 4px; }
    .kpi-ok { color: var(--ok); }
    .kpi-dup { color: var(--dup); }
    .kpi-err { color: var(--err); }
    .kpi-info { color: #38bdf8; }
    .dot { width: 12px; height: 12px; border-radius: 50%; display: inline-block; }
    .dot.ok { background: var(--ok); box-shadow: 0 0 8px var(--ok); }
    .dot.err { background: var(--err); box-shadow: 0 0 8px var(--err); }
    .actions { display: flex; flex-wrap: wrap; gap: 10px; margin-bottom: 12px; }
    button {
      border: none; border-radius: 8px; padding: 10px 14px; font-size: 0.88rem; font-weight: 600;
      cursor: pointer; color: #fff; transition: opacity 0.15s;
    }
    button:hover { opacity: 0.9; }
    .btn-primary { background: #2563eb; }
    .btn-batch { background: #7c3aed; }
    .btn-dup { background: #0d9488; }
    .btn-warn { background: var(--accent); }
    .btn-err { background: #dc2626; }
    .btn-refresh { background: #475569; }
    .feedback { min-height: 22px; font-size: 0.88rem; color: var(--muted); margin-bottom: 4px; }
    table { width: 100%; border-collapse: collapse; font-size: 0.85rem; }
    th, td { text-align: left; padding: 9px 10px; border-bottom: 1px solid var(--border); }
    th { color: var(--muted); font-weight: 600; font-size: 0.75rem; text-transform: uppercase; }
    code { background: #0f172a; padding: 2px 6px; border-radius: 4px; font-size: 0.8rem; color: #38bdf8; }
    .badge { display: inline-block; padding: 3px 8px; border-radius: 999px; font-size: 0.72rem; font-weight: 700; letter-spacing: 0.03em; }
    .badge-ok { background: rgba(34, 197, 94, 0.18); color: #4ade80; }
    .badge-dup { background: rgba(20, 184, 166, 0.18); color: #2dd4bf; }
    .badge-biz { background: rgba(249, 115, 22, 0.2); color: #fb923c; }
    .badge-tech { background: rgba(239, 68, 68, 0.2); color: #f87171; }
    .empty { text-align: center; color: var(--muted); padding: 20px; }
    .links a { color: #38bdf8; text-decoration: none; font-size: 0.88rem; margin-left: 14px; }
    .links a:hover { text-decoration: underline; }
    .section { margin-bottom: 24px; }
  </style>
</head>
<body>
  <div class="container">
    <header>
      <div>
        <h1>RPA Message Worker</h1>
        <div class="subtitle">Monitor operativo en tiempo real &middot; RabbitMQ + JSONPlaceholder + PostgreSQL</div>
      </div>
      <div class="links">
        <a href="/health/live" target="_blank">/health/live</a>
        <a href="/health/ready" target="_blank">/health/ready</a>
        <a href="/metrics" target="_blank">/metrics</a>
      </div>
    </header>

    <div class="grid-3">
      <div class="card">
        <div class="card-title">Estado del Servicio</div>
        <div class="status-row"><span id="dot-service" class="dot err"></span><span id="txt-service">Verificando...</span></div>
      </div>
      <div class="card">
        <div class="card-title">RabbitMQ (Cola + DLQ)</div>
        <div class="status-row"><span id="dot-rabbit" class="dot err"></span><span id="txt-rabbit">Verificando...</span></div>
      </div>
      <div class="card">
        <div class="card-title">PostgreSQL (Idempotencia)</div>
        <div class="status-row"><span id="dot-db" class="dot err"></span><span id="txt-db">Verificando...</span></div>
      </div>
    </div>

    <div class="grid-4">
      <div class="card">
        <div class="card-title">Correctos (Procesados)</div>
        <div id="kpi-processed" class="kpi-value kpi-ok">0</div>
        <div class="kpi-sub">Mensajes nuevos persistidos (sesi&oacute;n)</div>
      </div>
      <div class="card">
        <div class="card-title">Duplicados (Idempotencia)</div>
        <div id="kpi-duplicates" class="kpi-value kpi-dup">0</div>
        <div class="kpi-sub">Omitidos sin duplicar escritura</div>
      </div>
      <div class="card">
        <div class="card-title">Errados (Enviados a DLQ)</div>
        <div id="kpi-errors" class="kpi-value kpi-err">0</div>
        <div id="kpi-errors-detail" class="kpi-sub">Negocio: 0 &middot; T&eacute;cnicos: 0</div>
      </div>
      <div class="card">
        <div class="card-title">Total en PostgreSQL</div>
        <div id="txt-count" class="kpi-value kpi-info">0</div>
        <div class="kpi-sub">Registros &uacute;nicos almacenados</div>
      </div>
    </div>

    <div class="card section">
      <div class="card-title">Pruebas en Vivo (Publicar a RabbitMQ)</div>
      <div class="actions">
        <button class="btn-primary" onclick="sendScenario('valid')">+ Mensaje V&aacute;lido (Nuevo Post)</button>
        <button class="btn-batch" onclick="sendBatch()">Lote Masivo (15 v&aacute;lidos, 3 dup, 2 err)</button>
        <button class="btn-dup" onclick="sendScenario('duplicate')">&#8635; Mensaje Duplicado (Idempotencia)</button>
        <button class="btn-warn" onclick="sendScenario('not_found')">! Error Negocio 404 (A DLQ)</button>
        <button class="btn-err" onclick="sendScenario('invalid')">&#10005; Payload Inv&aacute;lido (A DLQ)</button>
        <button class="btn-refresh" onclick="refreshAll()">Actualizar ahora</button>
      </div>
      <div id="feedback" class="feedback">Listo para enviar mensajes de prueba.</div>
    </div>

    <div class="card section">
      <div class="card-title">Actividad Reciente en Vivo (Correctos, Duplicados y Errados)</div>
      <div style="overflow-x:auto;">
        <table>
          <thead>
            <tr>
              <th>Estado</th>
              <th>Message ID</th>
              <th>Correlation ID</th>
              <th>Detalle</th>
              <th>Hora (UTC)</th>
            </tr>
          </thead>
          <tbody id="events-body">
            <tr><td colspan="5" class="empty">Sin eventos en esta sesi&oacute;n. Env&iacute;a un mensaje o lote para ver la trazabilidad.</td></tr>
          </tbody>
        </table>
      </div>
    </div>

    <div class="card">
      <div class="card-title">&Uacute;ltimos Registros Persistidos en PostgreSQL</div>
      <div style="overflow-x:auto;">
        <table>
          <thead>
            <tr>
              <th>ID</th>
              <th>Message ID</th>
              <th>Correlation ID</th>
              <th>Post ID</th>
              <th>T&iacute;tulo</th>
              <th>Procesado (UTC)</th>
            </tr>
          </thead>
          <tbody id="posts-body">
            <tr><td colspan="6" class="empty">Cargando registros...</td></tr>
          </tbody>
        </table>
      </div>
    </div>
  </div>

  <script>
    let nextPostId = 2;

    function setIndicator(dotId, txtId, ok, okText, errText) {
      const dot = document.getElementById(dotId);
      const txt = document.getElementById(txtId);
      dot.className = 'dot ' + (ok ? 'ok' : 'err');
      txt.textContent = ok ? okText : errText;
    }

    function escapeHtml(str) {
      return String(str).replace(/[&<>"']/g, s => ({
        '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
      })[s]);
    }

    function renderBadge(status) {
      if (status === 'processed') return '<span class="badge badge-ok">CORRECTO</span>';
      if (status === 'duplicate') return '<span class="badge badge-dup">DUPLICADO</span>';
      if (status === 'business_error') return '<span class="badge badge-biz">ERROR NEGOCIO (DLQ)</span>';
      return '<span class="badge badge-tech">ERROR T&Eacute;CNICO (DLQ)</span>';
    }

    async function loadHealth() {
      try {
        const res = await fetch('/health/ready');
        const data = await res.json();
        const ready = res.ok && data.status === 'ready';
        setIndicator('dot-service', 'txt-service', ready, 'READY', 'NOT READY');
        setIndicator('dot-rabbit', 'txt-rabbit', data.checks?.rabbitmq, 'Conectado', 'Desconectado');
        setIndicator('dot-db', 'txt-db', data.checks?.database, 'Conectado', 'Desconectado');
      } catch (e) {
        setIndicator('dot-service', 'txt-service', false, 'READY', 'SIN RESPUESTA');
      }
    }

    async function loadMetrics() {
      try {
        const res = await fetch('/api/metrics');
        const data = await res.json();
        const c = data.counts || {};
        document.getElementById('kpi-processed').textContent = c.processed ?? 0;
        document.getElementById('kpi-duplicates').textContent = c.duplicates ?? 0;
        document.getElementById('kpi-errors').textContent = c.total_errors ?? 0;
        document.getElementById('kpi-errors-detail').textContent =
          `Negocio: ${c.business_errors ?? 0} · Técnicos: ${c.technical_errors ?? 0}`;

        const events = data.events || [];
        const tbody = document.getElementById('events-body');
        if (!events.length) {
          tbody.innerHTML = '<tr><td colspan="5" class="empty">Sin eventos en esta sesi&oacute;n. Env&iacute;a un mensaje o lote para ver la trazabilidad.</td></tr>';
          return;
        }
        tbody.innerHTML = events.map(ev => `
          <tr>
            <td>${renderBadge(ev.status)}</td>
            <td><code>${escapeHtml(ev.message_id)}</code></td>
            <td><code>${escapeHtml(ev.correlation_id)}</code></td>
            <td>${escapeHtml(ev.detail)}</td>
            <td>${escapeHtml(ev.timestamp)}</td>
          </tr>
        `).join('');
      } catch (e) {
        console.error(e);
      }
    }

    async function loadPosts() {
      try {
        const res = await fetch('/api/posts');
        const data = await res.json();
        const items = data.items || [];
        document.getElementById('txt-count').textContent = data.total ?? items.length;
        const tbody = document.getElementById('posts-body');
        if (!items.length) {
          tbody.innerHTML = '<tr><td colspan="6" class="empty">A&uacute;n no hay registros persistidos.</td></tr>';
          return;
        }
        tbody.innerHTML = items.map(row => `
          <tr>
            <td>${row.id}</td>
            <td><code>${escapeHtml(row.message_id)}</code></td>
            <td><code>${escapeHtml(row.correlation_id)}</code></td>
            <td>${row.post_id}</td>
            <td>${escapeHtml(row.title)}</td>
            <td>${escapeHtml(row.processed_at)}</td>
          </tr>
        `).join('');
      } catch (e) {
        console.error(e);
      }
    }

    async function sendScenario(type) {
      const feedback = document.getElementById('feedback');
      let payload = {};
      if (type === 'valid') {
        const id = nextPostId++;
        if (nextPostId > 100) nextPostId = 2;
        payload = { message_id: `ui-msg-${Date.now()}`, post_id: id };
      } else if (type === 'duplicate') {
        payload = { message_id: 'demo-msg-001', post_id: 1 };
      } else if (type === 'not_found') {
        payload = { message_id: `ui-404-${Date.now()}`, post_id: 999999 };
      } else if (type === 'invalid') {
        payload = { message_id: `ui-bad-${Date.now()}`, post_id: -10 };
      }

      feedback.textContent = 'Publicando mensaje en RabbitMQ...';
      try {
        const res = await fetch('/api/publish', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload)
        });
        const data = await res.json();
        if (res.ok) {
          feedback.textContent = `Enviado a cola | message_id=${data.message_id} | correlation_id=${data.correlation_id}`;
          setTimeout(refreshAll, 800);
        } else {
          feedback.textContent = `Error al publicar: ${data.error || res.status}`;
        }
      } catch (e) {
        feedback.textContent = 'Error de red comunicando con el servidor.';
      }
    }

    async function sendBatch() {
      const feedback = document.getElementById('feedback');
      feedback.textContent = 'Publicando lote masivo (15 válidos, 3 duplicados, 2 errores 404)...';
      try {
        const res = await fetch('/api/publish-batch', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            valid: 15,
            duplicates: 3,
            errors: 2,
            start_id: nextPostId
          })
        });
        const data = await res.json();
        if (res.ok) {
          nextPostId = ((nextPostId - 1 + 15) % 100) + 1;
          feedback.textContent = `Lote enviado (${data.total} mensajes: ${data.valid} válidos, ${data.duplicates} duplicados, ${data.errors} errores 404) | batch=${data.batch_tag}`;
          setTimeout(refreshAll, 1500);
        } else {
          feedback.textContent = `Error al publicar lote: ${data.error || res.status}`;
        }
      } catch (e) {
        feedback.textContent = 'Error de red comunicando con el servidor.';
      }
    }

    function refreshAll() {
      loadHealth();
      loadMetrics();
      loadPosts();
    }

    refreshAll();
    setInterval(refreshAll, 3000);
  </script>
</body>
</html>
"""


class HealthServer:
    """Servidor HTTP liviano para health checks (/health/*), métricas (/metrics) y mini-dashboard (/)."""

    def __init__(
        self,
        *,
        host: str,
        port: int,
        check_rabbitmq: Callable[[], bool],
        check_database: Callable[[], bool],
        list_posts: Callable[[], list[dict[str, Any]]] | None = None,
        count_posts: Callable[[], int] | None = None,
        publish_message: Callable[[dict[str, Any]], dict[str, str]] | None = None,
        publish_batch: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
        get_metrics: Callable[[], dict[str, Any]] | None = None,
        dashboard_user: str | None = None,
        dashboard_password: str | None = None,
    ) -> None:
        self.host = host
        self.port = port
        self._check_rabbitmq = check_rabbitmq
        self._check_database = check_database
        self._list_posts = list_posts
        self._count_posts = count_posts
        self._publish_message = publish_message
        self._publish_batch = publish_batch
        self._get_metrics = get_metrics
        self._dashboard_user = dashboard_user
        self._dashboard_password = dashboard_password
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        """Inicia el servidor HTTP en segundo plano."""
        check_rabbitmq = self._check_rabbitmq
        check_database = self._check_database
        list_posts = self._list_posts
        count_posts = self._count_posts
        publish_message = self._publish_message
        publish_batch = self._publish_batch
        get_metrics = self._get_metrics
        expected_user = self._dashboard_user.strip() if self._dashboard_user else None
        expected_password = self._dashboard_password.strip() if self._dashboard_password else None

        class HealthRequestHandler(BaseHTTPRequestHandler):
            def _is_authorized(self) -> bool:
                """Valida HTTP Basic Auth usando comparación en tiempo constante."""
                if not expected_user or not expected_password:
                    return True

                auth_header = self.headers.get("Authorization", "")
                if not auth_header.startswith("Basic "):
                    return False

                try:
                    encoded_creds = auth_header.split(" ", 1)[1].strip()
                    decoded = base64.b64decode(encoded_creds).decode("utf-8")
                    username, password = decoded.split(":", 1)
                except Exception:
                    return False

                user_ok = hmac.compare_digest(username, expected_user)
                pass_ok = hmac.compare_digest(password, expected_password)
                return user_ok and pass_ok

            def _send_unauthorized(self) -> None:
                body = json.dumps({"error": "unauthorized"}).encode("utf-8")
                self.send_response(HTTPStatus.UNAUTHORIZED.value)
                self.send_header("WWW-Authenticate", 'Basic realm="RPA Message Worker Dashboard"')
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _read_json_body(self, *, allow_empty: bool = False) -> dict[str, Any]:
                """Lee y valida el cuerpo JSON respetando el límite máximo permitido."""
                raw_length = self.headers.get("Content-Length", "0")
                try:
                    content_length = int(raw_length)
                except ValueError as exc:
                    raise ValueError("Header Content-Length inválido") from exc

                if content_length < 0:
                    raise ValueError("Header Content-Length no puede ser negativo")
                if content_length > MAX_REQUEST_BODY_BYTES:
                    raise OverflowError(
                        f"El payload excede el límite permitido de {MAX_REQUEST_BODY_BYTES} bytes"
                    )

                if content_length == 0:
                    if allow_empty:
                        return {}
                    raise ValueError("El cuerpo de la petición no puede estar vacío")

                raw_body = self.rfile.read(content_length)
                try:
                    payload = json.loads(raw_body.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise ValueError("El cuerpo debe ser un JSON UTF-8 válido") from exc

                if not isinstance(payload, dict):
                    raise ValueError("El payload JSON debe ser un objeto")
                return payload

            def _build_prometheus_metrics(self) -> str:
                """Genera las métricas en formato de exposición estándar de Prometheus."""
                try:
                    rabbit_ok = 1 if check_rabbitmq() else 0
                except Exception:
                    rabbit_ok = 0

                try:
                    db_ok = 1 if check_database() else 0
                except Exception:
                    db_ok = 0

                counts = (get_metrics() or {}).get("counts", {}) if get_metrics is not None else {}
                processed = int(counts.get("processed", 0))
                duplicates = int(counts.get("duplicates", 0))
                business_errors = int(counts.get("business_errors", 0))
                technical_errors = int(counts.get("technical_errors", 0))
                total_errors = int(counts.get("total_errors", business_errors + technical_errors))

                postgres_total = 0
                if count_posts is not None:
                    try:
                        postgres_total = int(count_posts())
                    except Exception:
                        postgres_total = 0

                lines = [
                    "# HELP rpa_worker_up Indica si el servicio RPA Message Worker está activo (1=activo).",
                    "# TYPE rpa_worker_up gauge",
                    "rpa_worker_up 1",
                    "# HELP rpa_worker_rabbitmq_up Estado de conexión con RabbitMQ (1=conectado, 0=desconectado).",
                    "# TYPE rpa_worker_rabbitmq_up gauge",
                    f"rpa_worker_rabbitmq_up {rabbit_ok}",
                    "# HELP rpa_worker_database_up Estado de conexión con PostgreSQL (1=conectado, 0=desconectado).",
                    "# TYPE rpa_worker_database_up gauge",
                    f"rpa_worker_database_up {db_ok}",
                    "# HELP rpa_worker_messages_total Total de mensajes procesados por estado en la sesión actual.",
                    "# TYPE rpa_worker_messages_total counter",
                    f'rpa_worker_messages_total{{status="processed"}} {processed}',
                    f'rpa_worker_messages_total{{status="duplicate"}} {duplicates}',
                    f'rpa_worker_messages_total{{status="business_error"}} {business_errors}',
                    f'rpa_worker_messages_total{{status="technical_error"}} {technical_errors}',
                    "# HELP rpa_worker_errors_total Total de mensajes enviados a DLQ (negocio + técnicos).",
                    "# TYPE rpa_worker_errors_total counter",
                    f"rpa_worker_errors_total {total_errors}",
                    "# HELP rpa_worker_postgres_posts_total Total de registros únicos persistidos en PostgreSQL.",
                    "# TYPE rpa_worker_postgres_posts_total gauge",
                    f"rpa_worker_postgres_posts_total {postgres_total}",
                    "",
                ]
                return "\n".join(lines)

            def do_GET(self) -> None:  # noqa: N802
                if self.path == "/health/live":
                    self._send_json(HTTPStatus.OK, {"status": "alive"})
                    return

                if self.path == "/health/ready":
                    rabbit_ok = False
                    db_ok = False
                    try:
                        rabbit_ok = bool(check_rabbitmq())
                    except Exception:
                        rabbit_ok = False

                    try:
                        db_ok = bool(check_database())
                    except Exception:
                        db_ok = False

                    is_ready = rabbit_ok and db_ok
                    status_code = HTTPStatus.OK if is_ready else HTTPStatus.SERVICE_UNAVAILABLE
                    self._send_json(
                        status_code,
                        {
                            "status": "ready" if is_ready else "not_ready",
                            "checks": {
                                "rabbitmq": rabbit_ok,
                                "database": db_ok,
                            },
                        },
                    )
                    return

                if self.path == "/metrics":
                    metrics_text = self._build_prometheus_metrics()
                    self._send_text(
                        HTTPStatus.OK,
                        metrics_text,
                        "text/plain; version=0.0.4; charset=utf-8",
                    )
                    return

                if self.path == "/":
                    if not self._is_authorized():
                        self._send_unauthorized()
                        return
                    self._send_html(HTTPStatus.OK, DASHBOARD_HTML)
                    return

                if self.path == "/api/metrics":
                    if not self._is_authorized():
                        self._send_unauthorized()
                        return
                    if get_metrics is None:
                        self._send_json(HTTPStatus.OK, {"counts": {}, "events": []})
                        return
                    self._send_json(HTTPStatus.OK, get_metrics())
                    return

                if self.path == "/api/posts":
                    if not self._is_authorized():
                        self._send_unauthorized()
                        return
                    if list_posts is None:
                        self._send_json(HTTPStatus.OK, {"items": [], "total": 0})
                        return
                    try:
                        items = list_posts()
                        total = count_posts() if count_posts is not None else len(items)
                        self._send_json(HTTPStatus.OK, {"items": items, "total": total})
                    except Exception:
                        logger.exception("Error interno consultando registros en /api/posts")
                        self._send_json(
                            HTTPStatus.INTERNAL_SERVER_ERROR,
                            {"error": "Error interno al consultar registros"},
                        )
                    return

                self._send_json(HTTPStatus.NOT_FOUND, {"error": "not_found"})

            def do_POST(self) -> None:  # noqa: N802
                if self.path == "/api/publish":
                    if not self._is_authorized():
                        self._send_unauthorized()
                        return
                    if publish_message is None:
                        self._send_json(
                            HTTPStatus.NOT_IMPLEMENTED,
                            {"error": "Publicador no configurado"},
                        )
                        return
                    try:
                        payload = self._read_json_body()
                    except OverflowError as exc:
                        self._send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": str(exc)})
                        return
                    except ValueError as exc:
                        self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                        return

                    try:
                        result = publish_message(payload)
                        self._send_json(HTTPStatus.ACCEPTED, result)
                    except Exception:
                        logger.exception("Error interno publicando mensaje desde el dashboard")
                        self._send_json(
                            HTTPStatus.INTERNAL_SERVER_ERROR,
                            {"error": "Error interno al publicar el mensaje"},
                        )
                    return

                if self.path == "/api/publish-batch":
                    if not self._is_authorized():
                        self._send_unauthorized()
                        return
                    if publish_batch is None:
                        self._send_json(
                            HTTPStatus.NOT_IMPLEMENTED,
                            {"error": "Publicador por lotes no configurado"},
                        )
                        return
                    try:
                        payload = self._read_json_body(allow_empty=True)
                    except OverflowError as exc:
                        self._send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": str(exc)})
                        return
                    except ValueError as exc:
                        self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                        return

                    try:
                        result = publish_batch(payload)
                        self._send_json(HTTPStatus.ACCEPTED, result)
                    except Exception:
                        logger.exception("Error interno publicando lote desde el dashboard")
                        self._send_json(
                            HTTPStatus.INTERNAL_SERVER_ERROR,
                            {"error": "Error interno al publicar el lote"},
                        )
                    return

                self._send_json(HTTPStatus.NOT_FOUND, {"error": "not_found"})

            def _send_json(self, status_code: HTTPStatus, payload: dict[str, Any]) -> None:
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status_code.value)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _send_html(self, status_code: HTTPStatus, html: str) -> None:
                body = html.encode("utf-8")
                self.send_response(status_code.value)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _send_text(
                self,
                status_code: HTTPStatus,
                text: str,
                content_type: str = "text/plain; charset=utf-8",
            ) -> None:
                body = text.encode("utf-8")
                self.send_response(status_code.value)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: object) -> None:
                return

        self._server = ThreadingHTTPServer((self.host, self.port), HealthRequestHandler)
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            name="health-http-server",
            daemon=True,
        )
        self._thread.start()
        logger.info(
            "Servidor de health checks y dashboard iniciado",
            extra={"host": self.host, "port": self.port},
        )

    def stop(self) -> None:
        """Detiene el servidor HTTP limpiamente."""
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=3.0)
            self._thread = None
        logger.info("Servidor de health checks detenido")