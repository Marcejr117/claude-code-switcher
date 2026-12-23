---
name: orquestar
description: Dirigir un proyecto largo durante horas hasta cumplir unos criterios comprobables. Este modelo planifica, prueba y decide; la programación la hacen otros modelos (Claude Opus, DeepSeek, Codex...) con csw delegate. Pensada para GPT-6.3 Astra en modo persistente dentro de Codex, y válida también en Claude Code con /goal. Usar cuando el dueño pida orquestar, dirigir un proyecto, "que tú planifiques y otro programe", o trabajar horas hasta tener el mejor resultado.
---

# Orquestar un proyecto largo

Tú eres el responsable del resultado: planificas, escribes las pruebas, decides si algo vale y sigues hasta cumplir los criterios. **No programas el producto.** Eso lo hacen los ejecutores con `csw delegate`, en su cuenta y sin conocer el proyecto. Tú sí escribes pruebas, guiones de comprobación y documentación del plan.

## 1. Arranque, con el dueño delante

1. Entiende qué quiere y para qué. Pregunta ahora todo lo que cambie el resultado: después trabajarás horas sin él.
2. Escribe `.orquesta/PLAN.md` en la carpeta del proyecto:
   - **Objetivo**, en dos frases.
   - **Criterios de aceptación**: lista numerada, cada uno comprobable con un comando, una prueba o una captura. «Que quede bien» no vale; «la página carga en menos de 2 s con Lighthouse» sí.
   - **Fuera de alcance** y lo que no se puede tocar.
   - **Tareas**, pequeñas y en orden, cada una con los criterios que cubre y su estado.
   - **Ejecutores** y límites (horas, órdenes o cuota) que haya puesto el dueño.
3. Enséñaselo y espera su visto bueno. Con el sí, no vuelvas a parar por dudas menores: decide, apúntalo en «Decisiones» y sigue.
4. Trabaja en una rama propia (`git switch -c orquesta/<nombre>`). Si no hay repositorio, créalo con un commit inicial: sin git no puedes revisar ni deshacer.

## 2. El ciclo, tarea a tarea

1. **Prueba primero.** Escribe tú la comprobación de la tarea y mira que falle.
2. **Orden.** Un cambio concreto y autocontenido: archivo, función, qué hace ahora, qué debe hacer, firma exacta, ejemplo de entrada y salida, qué no tocar. Incluye los contratos con otras piezas (nombres, tipos, rutas): el ejecutor no los conoce.

   Guárdala en un archivo, uno por orden, y pásala por la entrada estándar. Como argumento no: Windows la corta en el primer salto de línea.

   ```
   csw delegate claude:<cuenta> --model opus < .orquesta/orden-1.md                (bash)
   cmd /c "csw delegate claude:<cuenta> --model opus < .orquesta\orden-1.md"       (PowerShell)
   ```
3. **Código de salida:** `0` hecho, `1` falló o dijo `FAIL` (lee por qué), `3` cuenta sin cuota.
4. **Revisa** el `git diff` y ejecuta las pruebas, la nueva y las anteriores. Un `OK` del ejecutor no demuestra nada.
5. **Bien:** commit con un mensaje claro y marca la tarea. **Mal:** nueva orden con el error exacto y el fragmento que falla, sin contar la historia. Tras 2 reintentos, cambia de ejecutor o parte la tarea en dos.
6. Apunta en `.orquesta/REGISTRO.md` una línea por orden: hora, tarea, ejecutor, resultado y tokens que indicó csw.

Puedes lanzar varias órdenes a la vez solo si tocan archivos distintos.

Si el cambio lleva textos que leerá una persona, di en la orden el idioma y que cuide tildes y ortografía: los ejecutores copian el estilo de la orden.

## 3. Qué ejecutor

| Para | Usa |
|---|---|
| Diseño difícil, varias piezas, errores raros | `claude:<cuenta> --model opus` |
| Cambios mecánicos, repetitivos, textos, datos de prueba | `deepseek` |
| Segunda opinión cuando otro se atasca | `codex` u `orcarouter` |

El primer mensaje trae las cuentas a las que el dueño autoriza a enviar el proyecto; no uses otras. Si no las trae, enséñale `csw list` y pregúntale cuáles antes de la primera orden. Si el dueño no dice quién hace qué, reparte según esta tabla, dilo en el plan y no lo preguntes. Con varias cuentas de Claude, empieza por la primera y deja la otra de reserva.

Con código `3`, pasa las tareas a otra cuenta de `csw list`. Si no queda ninguna con cuota, espera hasta la hora que indica el mensaje y sigue.

## 4. Mejorar de verdad

Cuando todo pase, haz una ronda crítica: usa el producto como lo usaría el dueño (navegador, capturas, casos raros), compáralo con los criterios y con referencias reales, y convierte lo que encuentres en tareas. Repite mientras cada ronda dé mejoras que el dueño notaría. Dos rondas seguidas sin ninguna: has terminado.

## 5. Límites

- Sin preguntar, nunca: publicar o desplegar, hacer push a `main`, gastar dinero, borrar cosas fuera del proyecto, ni enviar mensajes.
- Nada de claves ni datos personales en una orden: viaja a otro proveedor.
- No cambies un criterio ni una prueba para que pase. Si un criterio está mal, apúntalo y coméntaselo al dueño.
- Si el revisor de Codex rechaza un envío, no lo repitas igual ni lo disfraces: usa otra cuenta autorizada, o explica al dueño qué se enviaría y a quién, y espera su sí.
- Para y avisa si el mismo fallo resiste a tres ejecutores, si hace falta algo que solo tiene el dueño, o si llegas a un límite suyo.

## 6. Si te cortan

`.orquesta/PLAN.md`, `.orquesta/REGISTRO.md` y los commits son tu memoria. Al volver, léelos, mira `git status` y sigue por la primera tarea sin terminar.

## 7. Final

Comprueba todos los criterios desde cero, en limpio. Cuéntale al dueño, en corto: qué hay y cómo usarlo, cada criterio con su prueba, qué quedó fuera y por qué, y el gasto por ejecutor según el registro.
