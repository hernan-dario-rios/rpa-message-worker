# Revisión de Pull Request: `procesador_cuentas.py`

**Estado:** `Request Changes` (Bloqueado para merge)

Hola, gracias por sacar el desarrollo adelante. Se nota que el flujo base de consumir de RabbitMQ, consultar la API y guardar el resultado ya tiene forma. Sin embargo, antes de aprobar el merge hay varios puntos críticos que en producción nos generarían un incidente serio de seguridad y pérdida silenciosa de datos.

Te dejo separado qué **bloquea el merge** (y por qué) y qué son **sugerencias** que podemos mejorar después.

---

## El problema más grave (acción inmediata antes de seguir)

**Líneas 7-9 (`API_KEY` y `RABBIT_URL` quemadas en el código):**

```python
API_KEY = "sk_live_7f3a9c21b4e8d05f6a1c"
RABBIT_URL = "amqp://admin:Admin2026@10.0.1.14:5672/"
```

Este es el punto más crítico del PR. `sk_live_...` es una llave de producción de un proveedor de salud y además tenemos la contraseña de `admin` de RabbitMQ en texto plano.

**Por qué es tan grave:** En el momento en que hiciste `git push` de esta rama, esas credenciales ya quedaron en el historial de Git. Borrarlas en un commit nuevo no soluciona el riesgo, porque cualquiera con acceso al repositorio puede ver el commit anterior.

**Qué debemos hacer ya mismo:**
1. Rotar/revocar esa `API_KEY` con el proveedor y cambiar la contraseña de `admin` en RabbitMQ (avísame y lo coordinamos con infraestructura).
2. Sacar ambas variables a `os.environ` y leerlas desde variables de entorno.
3. Limpiar el historial de esta rama (por ejemplo con `git filter-repo`) antes de volver a subirla, teniendo en cuenta que la rotación de credenciales es lo único que elimina el riesgo real.

---

## Bloqueantes (requieren cambios antes del merge)

### 1. Pérdida silenciosa de mensajes (`procesar`, líneas 36-45)

```python
try:
    resultado = consultar_cuenta(mensaje["numero_cuenta"])
    guardar(resultado)
except Exception:
    pass
ch.basic_ack(delivery_tag=method.delivery_tag)
```

Aquí tenemos la combinación más peligrosa en un consumidor de colas:
- Si `consultar_cuenta` falla tras los 5 intentos, devuelve `None`.
- Luego `guardar(None)` explota con `TypeError` al hacer `resultado["id"]`.
- El `except Exception: pass` se traga el error sin dejar ni un log.
- Y acto seguido `basic_ack` le dice a RabbitMQ: *"todo salió bien, borra el mensaje"*.

En producción eso significa que perdemos cuentas sin enterarnos. Si algo falla, debemos registrar el error y hacer `basic_nack(..., requeue=False)` hacia una Dead Letter Queue (DLQ), nunca `basic_ack`.

### 2. `requests.get` sin `timeout` y sin validar el código HTTP (`consultar_cuenta`, líneas 16-24)
- **Sin `timeout`:** Si la API del proveedor se queda colgada, el worker se bloquea indefinidamente y la cola se detiene por completo. Agrega siempre un timeout explícito (ej. `timeout=5`).
- **Sin `r.raise_for_status()`:** En `requests`, un HTTP `401`, `404` o `500` no lanza excepción. Si el proveedor devuelve un JSON de error (`{"error": "cuenta no encontrada"}`), tu código lo toma como válido y lo guarda en `resultados.json` como si fuera una cuenta procesada.
- Además, si es un `400`/`404` (error de negocio), no tiene sentido reintentarlo 5 veces.

### 3. Exposición de datos sensibles en logs (líneas 11 y 38)

```python
logging.basicConfig(level=logging.DEBUG)
log.debug("mensaje recibido: %s" % mensaje)
```

Estamos integrando un proveedor del sector salud (`api.proveedor-salud.co`). Dejar el nivel global en `DEBUG` e imprimir el payload completo del mensaje expone datos personales/sensibles en los logs (y además `urllib3`/`requests` en `DEBUG` genera mucho ruido). Cambia el nivel base a `INFO` y registra solo identificadores técnicos (como `correlation_id` o un ID de referencia), nunca el cuerpo completo.

### 4. Fuga de memoria en `guardar(resultado, cache={})` (líneas 29-32)
En Python, un diccionario como valor por defecto (`cache={}`) se crea una sola vez en memoria y se comparte entre todas las llamadas. En un servicio que corre 24/7, ese diccionario va a crecer sin límite hasta tumbar el contenedor por falta de memoria (`OOMKilled`), y además ni siquiera se está consultando para nada. Quitemos ese parámetro `cache={}`.

### 5. ¿Cómo se probó este PR?
Me comentaste que "ya está probado", pero el PR no trae pruebas automatizadas y además el bloque de conexión a RabbitMQ (líneas 48-53) está suelto al final del archivo: si alguien intenta importar `consultar_cuenta` o `procesar` desde `pytest`, el script intenta conectarse inmediatamente a `10.0.1.14`.
- Encapsula el arranque dentro de `if __name__ == "__main__":`.
- Agrega al menos una prueba del flujo feliz y una de error (mockeando `requests` para no pegar a la API real).

---

## Sugerencias (no bloquean este merge, pero vale la pena aplicarlas)

- **Durabilidad y control de carga en RabbitMQ:** Al declarar la cola usa `durable=True` y agrega `canal.basic_qos(prefetch_count=1)` para evitar que un solo worker acapare mensajes en memoria si escalamos a más instancias.
- **Reintentos con espera creciente:** En lugar de `time.sleep(2)` fijo, usa backoff exponencial para no saturar al proveedor cuando esté degradado.
- **Persistencia en archivo local (`resultados.json`):** Para una prueba local funciona, pero en contenedores efímeros o con múltiples réplicas ese archivo se pierde al reiniciar o se corrompe con escrituras concurrentes. Si esto va a producción, definamos en el equipo si persistimos en base de datos (con idempotencia por ID de mensaje/cuenta).
- **Apagado limpio:** Más adelante vale la pena manejar `SIGTERM` para no cortar un mensaje a mitad de procesamiento en despliegues.

---

Cuando rotemos las credenciales y corrijas los 5 bloqueantes, avísame y lo revisamos juntos en 15 minutos antes de hacer merge. Si tienes duda con el manejo de `nack`/DLQ o con cómo mockear las pruebas, nos conectamos un momento y lo sacamos en pareja.