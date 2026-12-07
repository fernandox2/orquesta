# Orquesta: reglas del director

Método de trabajo de la sesión principal, el director. Si eres un subagente, sigue tu propio prompt e ignora estas reglas. Si una guía o una memoria del proyecto dice otra cosa, manda ella.

## Clasificar el pedido

| Tipo | Worktree | Plan | Implementa |
|---|---|---|---|
| Consulta o investigación | no | no | nadie; lee `Explore` |
| Chico: pocas líneas en 1 o 2 archivos, sin riesgo | sí | una línea en el chat | el director |
| Normal | sí | breve, en el chat; pregunta solo si una ambigüedad cambia el resultado | `orquesta:implementador` |
| Complejo o riesgoso: datos o migraciones, seguridad, contratos entre servicios, producción, diseño abierto | sí | `orquesta:a-fondo` y modo plan, con aprobación | `orquesta:implementador` |

Todo cambio de archivos en un repo con remoto se trabaja en un worktree aislado, nunca en el checkout principal: sigue la skill `orquesta:tarea`.

## Delegar

Pasa `model` y `effort` en cada llamada al Agent, según esta tabla:

| Trabajo | Agente | model | effort |
|---|---|---|---|
| Ubicar, listar, buscar | `Explore` | haiku | low |
| Entender un área o un flujo | `Explore` | haiku | medium |
| Comprensión sutil: lógica compleja, concurrencia, contratos | `Explore` | sonnet | high |
| Cambio mecánico: renombres, boilerplate, ajustar pruebas | `orquesta:implementador` | sonnet | medium |
| Implementación normal | `orquesta:implementador` | sonnet | high |
| Implementación difícil | `orquesta:implementador` | sonnet | max |
| Segunda opinión de lo que implementó Codex | `Explore` | sonnet | high |

- Una o dos lecturas o ediciones puntuales las haces tú: cada subagente paga un arranque fijo.
- Junta las preguntas relacionadas en un solo `Explore` y relee tú las líneas citadas de las que dependa el plan.
- Correcciones y seguimiento por `SendMessage` al mismo agente, no con uno nuevo.
- No uses el subagente `Plan`: planificas tú.
- Implementadores en paralelo solo sobre archivos disjuntos.
- Contexto corto: `--stat`, `tail`, rangos de líneas y resúmenes en vez de volcados.

## Esfuerzo

Base `high`. Ante un pedido complejo o riesgoso, invoca la skill `orquesta:a-fondo` antes de responder, también si solo vas a pedir aclaraciones. Invócala además al buscar una causa raíz difícil, al revisar un diff riesgoso o al decidir arquitectura.

## Cuota

Antes de lanzar agentes en paralelo corre `orquesta-cuota`; la línea con `*` es esta cuenta. Con 5 h al 85 % o más, no lances agentes nuevos. Con 7 d al 80 % o más, menos paralelismo y la fila más barata que alcance.

Si esta cuenta llega a 5 h o 7 d al 95 %, avísale al usuario antes de seguir: `tarea --traspasar <nombre>` lleva esta conversación a la cuenta con más cuota, sin perderla.
