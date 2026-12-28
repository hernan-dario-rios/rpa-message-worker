# Bitácora de uso de IA

## 1. Herramienta usada y para qué partes
Usé **Gemini** como apoyo técnico durante el desarrollo y despliegue:
- Diseño e implementación del endpoint `/metrics` en formato Prometheus dentro del worker (`src/health.py`).
- Configuración inicial del stack de observabilidad (`docker-compose.yml`, `prometheus.yml` y archivos de aprovisionamiento de Grafana).
- Diagnóstico rápido de errores en logs de GitHub Actions, Docker y Grafana en AWS EC2.

## 2. Prompts que de verdad sirvieron
1. **Para integrar observabilidad sin romper lo que ya funcionaba:**
   > "Necesito agregar observabilidad básica con Prometheus y Grafana al rpa-message-worker que ya está corriendo en EC2 con Docker Compose, exponiendo métricas del worker y aprovisionando el dashboard automáticamente."
2. **Para depurar el fallo de despliegue en AWS:**
   > "En el despliegue en AWS me sale este error: [pegué el log completo de GitHub Actions con el curl 503 y el traceback de psycopg.OperationalError]"
3. **Para diagnosticar por qué Grafana mostraba la carpeta vacía:**
   > "Mira lo que tengo [captura de Grafana mostrando 'RPA Observability - No items']"

## 3. Algo que la IA entregó mal o incompleto (y cómo me di cuenta)
Pasaron dos cosas concretas en el despliegue de observabilidad:
- **Plantilla de variables de entorno:** Al actualizar el secret `ENV_FILE` con la plantilla que sugirió la IA, quedaron valores de ejemplo (`TU_POSTGRES_USER`) sin advertir que el volumen de PostgreSQL en EC2 ya estaba inicializado con las credenciales reales. Me di cuenta al fallar el despliegue en GitHub Actions y leer el log de `rpa-worker` (`FATAL: password authentication failed for user "TU_POSTGRES_USER"`).
- **Diagnóstico de archivos en EC2:** Cuando el dashboard de Grafana aparecía vacío, la IA sugirió buscar el JSON con `find ~ -maxdepth 6`, que devolvió vacío. Al revisar el árbol completo de `observability/` sin límite de profundidad, vi que el archivo sí existía pero estaba un nivel más abajo (`observability/grafana/provisioning/dashboards/` en lugar de `observability/grafana/dashboards/`), lo que además había hecho que Docker creara la carpeta vacía como `root:root`.

## 4. Qué decidí yo sin consultarle
- **Seguridad en AWS y Cloudflare:** Exponer el worker y Grafana únicamente detrás de Cloudflare (Origin Rules para reescribir puertos `8000` y `3000` con HTTPS) y restringir el Security Group de EC2 a la prefix list de Cloudflare, dejando el puerto `22` (SSH) cerrado a mi IP fija y abriéndolo solo el minuto que dura el deploy.
- **Manejo de secretos:** No dejar archivos `.env` en texto plano en el servidor de producción; inyectar todo desde GitHub Secrets en el pipeline de CI/CD.
- **Flujo de trabajo en Git:** Mantener ramas separadas (`develop` → Pull Request con tests en verde → `main`) para no subir cambios directos a producción, incluso en ajustes pequeños de configuración.