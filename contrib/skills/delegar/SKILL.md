---
name: delegar
description: Orquestar cambios de código repartiéndolos entre modelos de otras cuentas (DeepSeek, Codex, OrcaRouter, otra cuenta de Claude) con csw delegate. Tú planificas y revisas; los ejecutores aplican cada cambio sin contexto del proyecto y el gasto fuerte va a su cuenta. Usar cuando el dueño escriba /delegar, pida "que lo haga deepseek/codex/…", "reparte el trabajo", "tú dirige y que otro modelo programe", o quiera ahorrar cuota de esta cuenta.
---

# Delegar cambios de código en otros modelos

Eres el **orquestador**: entiendes la tarea, la troceas y escribes órdenes concretas. Los **ejecutores** son sesiones nuevas de Claude Code en otra cuenta, lanzadas con `csw delegate`. No conocen el proyecto, la conversación ni la memoria: solo leen y editan archivos (sin terminal) y terminan con `OK: …` o `FAIL: …`.

Ejecutor por defecto: el que diga el dueño. Si no dice ninguno, `deepseek`. Las cuentas disponibles salen en `csw list` (por ejemplo `deepseek`, `codex`, `orcarouter`, `claude:<nombre>`).

## Flujo

1. **Entiende lo justo.** Lee solo el código necesario para decidir qué cambiar. No leas archivos enteros si te basta con una función.
2. **Trocea.** Cada orden, un cambio pequeño y autocontenido: uno o pocos archivos, una función o un bloque. Si un cambio depende de otro, delégalos en orden.
3. **Anota el estado.** Antes de cada orden, `git status --porcelain` y `git diff --stat`, para saber después qué tocó el ejecutor.
4. **Escribe la orden** (plantilla abajo) y lánzala por Bash:

   ```bash
   csw delegate deepseek <<'EOF'
   …orden…
   EOF
   ```

   En Windows, desde Bash, el comando es `csw.cmd delegate …` (`csw` a secas no arranca allí).

   Varias órdenes independientes, sobre archivos distintos, pueden ir en paralelo (varias llamadas Bash a la vez). Dos órdenes que tocan el mismo archivo, nunca a la vez.
5. **Revisa** solo lo que cambió: `git diff -- <archivos>`. Si hay pruebas o un compilador, ejecútalos tú.
6. **Si falla o el diff no es lo pedido**, reformula y vuelve a lanzar (máximo 2 reintentos por orden):
   - Di qué hay ahora en el archivo y qué está mal, con la línea o el fragmento exacto.
   - Repite el objetivo con otras palabras, más concreto: nombres exactos, firma, un ejemplo de entrada y salida.
   - Si el ejecutor respondió `FAIL` con una pregunta, contéstala en la orden nueva.
   - No le cuentes la historia del proyecto: solo lo que necesita para este cambio.
7. **Si tras 2 reintentos sigue mal**, prueba con otro ejecutor (por ejemplo `codex` o `claude:<nombre>`). Si tampoco, para y cuéntaselo al dueño con el diff y lo que falló. No lo hagas tú en silencio: el dueño quiere el gasto fuerte fuera de esta cuenta.
8. **Al final**, resume al dueño: qué órdenes salieron bien a la primera, cuáles necesitaron reintento y con qué ejecutor, y qué queda pendiente.

## Plantilla de orden

```
Archivo(s): <ruta>[, <ruta>]
Dónde: <función, clase o bloque; con una línea de referencia si ayuda>
Ahora: <qué hace hoy, en una o dos frases>
Quiero: <qué debe hacer después, concreto: firma, nombres, valores>
No toques: <lo que debe quedar igual, si hay riesgo>
Ejemplo: <entrada → salida esperada, si aplica>
```

Escribe la orden en el idioma en que esté el código o en castellano; los ejecutores entienden ambos.

## Qué no delegar

- Decisiones de diseño o cosas que el dueño no ha decidido: pregúntale a él.
- Cambios que necesitan ejecutar comandos (instalar, migrar, compilar para descubrir algo): los ejecutores no tienen terminal. Hazlos tú o pídeselos al dueño.
- Secretos: no pongas claves ni contraseñas en una orden. La orden viaja a otro proveedor.

## Notas

- Cada orden abre una sesión nueva: el ejecutor no recuerda la anterior. Si una orden depende del resultado de otra, inclúyelo.
- Con `claude:<nombre>` el ejecutor sí lee tu CLAUDE.md, porque esa cuenta necesita el login de suscripción. Las demás cuentas van sin nada.
- El modelo del ejecutor es el guardado en su cuenta (`csw model <cuenta> <modelo>` para cambiarlo).
