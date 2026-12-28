# Acuerdo de Trabajo del Equipo: Cómo usamos IA aquí

En este equipo usamos IA todos los días para ir más rápido, explorar soluciones y evitar trabajo repetitivo. **Usar IA no es trampa; entregar código que no entiendes sí es un riesgo para ti y para el equipo.**

Si el sistema falla a las 3 a.m., el agente no se despierta a arreglarlo: nos toca a nosotros. Por eso trabajamos bajo estas cuatro reglas.

---

## 1. Antes de abrir un Pull Request con código de IA

Tu nombre está en el Pull Request, así que el código es tuyo. Antes de pedir revisión, debes haber hecho esto:

- **Léelo línea por línea:** Si hay una función, librería o parámetro que no sabes qué hace, pregúntale primero al agente o a un compañero hasta entenderlo. Si no lo entiendes, no entra al Pull Request.
- **Rómpelo en local:** No te quedes con el caso feliz. Prueba qué pasa con un dato vacío, un error de red o un mensaje duplicado.
- **Revisa seguridad básica:** Cero contraseñas, tokens, URLs internas o datos reales de clientes en el código ni en los logs.
- **Escribe el "por qué" en el Pull Request:** Dos o tres líneas explicando qué problema resuelve, qué caso de error probaste y si la IA tomó alguna decisión que te genera duda.

---

## 2. Qué NO se delega nunca a la IA

La IA propone; **nosotros decidimos y respondemos**. Nunca delegamos:

- **Credenciales, datos sensibles y código propietario en herramientas no aprobadas:** Jamás se pegan llaves, contraseñas, datos de clientes ni logs de producción en un prompt externo.
- **Decisiones de negocio, idempotencia y manejo de errores:** La IA no sabe si un error se reintenta, se ignora o va a una DLQ, ni garantiza por sí sola que una automatización crítica (pagos, radicaciones, actualizaciones) no se ejecute dos veces. Esas reglas las definimos y verificamos nosotros.
- **Aprobación de Pull Requests y despliegues a producción:** Ningún código entra a `main` solo porque "la IA dijo que estaba bien" o porque pasaron los tests que ella misma escribió sin que nadie los leyera.
- **La responsabilidad del incidente:** "Lo escribió el agente" no es una explicación válida en este equipo.

---

## 3. Cómo evitamos un sistema que funciona hoy y nadie entiende en 6 meses

- **Pull Requests pequeños y revisables:** Si un agente te generó 800 líneas de golpe, divídelo. Nadie puede revisar (ni entender) una caja negra gigante.
- **Explicación en voz alta:** En las revisiones de Pull Request haremos preguntas simples (*"¿qué pasa si esta API tarda 30 segundos?"*, *"¿por qué usaste esta librería?"*). No es un examen; es el filtro para asegurar que el conocimiento queda en el equipo.
- **Rotación real:** Quien escribe un módulo no es el único que lo toca. Rotamos tareas de soporte, *bugs* y mejoras para que todo el equipo conozca el sistema completo.
- **Decisiones breves por escrito:** Cuando cambiamos una pieza importante, dejamos 5 líneas en el README o en un comentario explicando *por qué* se hizo así.

---

## 4. Si entregas rápido y bien, pero no sabes explicar lo que entregaste

Si pasa una vez, **no hay regaño, pero el Pull Request no se aprueba todavía**. Nos sentamos 15 minutos juntos a recorrer el código hasta que puedas explicarlo con tus palabras; ahí hacemos merge.

Si se vuelve un patrón, bajamos el ritmo a propósito: hacemos *pair programming* sin autocompletado durante un par de tareas para reforzar las bases. En este equipo **preferimos un Pull Request un poco más lento que entiendes y puedes defender, que cinco Pull Requests rápidos que nadie sabe arreglar mañana**.

---

*Este acuerdo es vivo: si alguna regla nos frena sin aportarnos valor, la ajustamos entre todos en retrospectiva.*