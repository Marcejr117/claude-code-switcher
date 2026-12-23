---
name: daybreak
description: Encargar trabajo de ciberseguridad defensiva autorizada (revisar código en busca de fallos, clasificar vulnerabilidades, investigar alertas, validar parches) al Codex oficial con Daybreak, sin salir de Claude Code. Usar cuando el dueño escriba /daybreak, pida "hazlo con Daybreak" o "que lo mire Codex con Daybreak".
---

# Daybreak desde Claude Code

Daybreak está aprobado para el dueño solo dentro de Codex con su cuenta de ChatGPT. Por eso no se activa en `/model`: esta sesión le pasa el encargo al Codex oficial (`codex exec`) y trabaja con su respuesta.

## Antes

- Solo trabajo defensivo sobre sistemas y código del dueño, o que tenga autorización expresa para probar. Si no está claro, pregúntale el alcance.
- Codex no ve esta conversación: el encargo debe bastarse solo. Incluye el objetivo, las rutas, el alcance autorizado, lo que ya se sabe y qué formato de respuesta quieres. No incluyas claves ni datos de clientes.

## Lanzarlo

Desde la carpeta del proyecto, en segundo plano (puede tardar varios minutos):

```bash
codex exec -m gpt-6-astra -c daybreak=true -c model_reasoning_effort=high --sandbox read-only -o respuesta.md - <<'FIN'
…encargo…
FIN
```

- Pon `respuesta.md` en una carpeta temporal, no en el proyecto. Si la carpeta no es un repositorio git, añade `--skip-git-repo-check`.
- `--sandbox read-only` para analizar. Usa `--sandbox workspace-write` solo si el dueño ha pedido que haga los cambios.
- `-m gpt-6.1-sol` para revisar mucho código gastando menos cuota. GPT-6.2 y 6.3 no tienen Daybreak.
- La cabecera muestra `session id`. Para seguir la misma conversación: `codex exec resume <session id> -m gpt-6-astra -c daybreak=true -o respuesta.md "…"`.

## Después

Lee la respuesta y comprueba tú los hallazgos en el código antes de darlos por buenos. Di al dueño qué viene de Codex y qué has verificado. Si Codex rechaza algo, cuéntaselo tal cual: no lo reformules para esquivar el rechazo.
