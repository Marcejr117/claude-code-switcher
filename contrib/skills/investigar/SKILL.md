---
name: investigar
description: Investigar un tema a fondo en la web con varios agentes en paralelo y entregar un informe con fuentes comprobadas. Funciona con cualquier proveedor (Claude, Codex, DeepSeek, OrcaRouter). Usar cuando se pida investigar, comparar alternativas, estudiar un mercado o proyectos existentes, o hacer un "deep research", y siempre que anthropic-skills:deep-research no esté disponible en la sesión.
---

# Investigar a fondo

1. **Acota.** Si una ambigüedad cambiaría el resultado (país, presupuesto, versión, para qué es), pregúntala antes. Si no, decide y dilo en el informe.
2. **Reparte.** Divide el tema en 2 a 5 partes que no se pisen. Lanza un agente por parte, todos en el mismo mensaje. Una pregunta con una sola respuesta no necesita agentes: búscala tú.
3. **Orden para cada agente:** qué parte cubre y cuáles no, qué decisión va a apoyar, cuántas fuentes mirar como mínimo (5 o más; en proyectos de GitHub, 10 o más) y que abra las páginas, no solo los resúmenes del buscador. Debe devolver, para cada dato, la URL, la fecha y una frase con lo que dice la fuente; y aparte, lo que no encontró o lo que se contradice.
4. **Contrasta.** Comprueba tú, abriendo la fuente, los datos que sostienen la conclusión. Prefiere fuentes primarias y recientes. Si dos fuentes chocan, cuenta las dos y di cuál pesa más y por qué. Si falta cobertura, una segunda ronda como mucho.
5. **Informe.** Empieza por la conclusión y la recomendación. Después, lo que la sostiene, con un enlace junto a cada dato, y una tabla solo si se comparan opciones. Termina con lo que no se pudo confirmar. Nunca pongas una fuente que no se haya abierto.

Si una web no carga con WebFetch, usa el navegador (`mcp__chrome__*` o `mcp__claude-in-chrome__*`) si está disponible.

Guarda el informe en un archivo Markdown en la carpeta actual si ocupa más de una pantalla, y resume en el chat lo esencial.
