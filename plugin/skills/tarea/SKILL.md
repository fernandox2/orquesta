---
name: tarea
description: Procedimiento para cualquier cambio de archivos en un repo con remoto (fix, feature, refactor, docs, configuración), trabajado en un worktree aislado. Clasificar, entrar al worktree, entender, planear, implementar, verificar, integrar y cerrar. Úsala antes de la primera edición.
argument-hint: <pedido>
---

Pedido: $ARGUMENTS

Sigue los pasos en orden. La clasificación, la tabla de delegación y la cuota están en las reglas de Orquesta.

## 1. Clasificar
Consulta, chico, normal o complejo, dicho en una línea: «Normal: …». Una consulta se responde (con `Explore` si hace falta) y termina aquí.

## 2. Worktree
- Si ya estás en el worktree enlazado de esta tarea (`git rev-parse --git-dir` distinto de `--git-common-dir`), sigue ahí.
- Si no, `EnterWorktree` con un nombre corto en kebab-case.
- Si estás en el worktree de otra tarea: si lo creaste en esta sesión, `ExitWorktree` con `keep` (o ciérralo como en «Cerrar», si terminó) y crea el nuevo. Si la sesión nació en ese worktree, pide abrir la tarea nueva en otra terminal con `tarea <nombre> "<pedido>"`.
- Prepara dentro del worktree lo que haga falta para probar (dependencias, entorno), o encárgaselo al implementador.

## 3. Entender y planear
Lo que no sepas del área, pregúntaselo a `Explore`. Después, el plan que pide la tabla de las reglas; si es complejo o riesgoso, en modo plan y con aprobación antes de seguir.

## 4. Rama
Renómbrala con la convención del proyecto antes del primer commit: `git branch -m <tipo>/<descripcion>`. Si el proyecto no tiene convención: `feat/`, `fix/`, `refactor/`, `chore/` o `docs/`.

## 5. Implementar
Lo chico lo editas tú. Lo normal o complejo se delega:
- El encargo es todo lo que sabrá el implementador: objetivo, plan aprobado, archivos y patrones a seguir con `ruta:línea`, comandos de verificación del proyecto (pruebas, typecheck, envoltorios de comandos pesados, puertos libres) y qué no tocar.
- Si `git config orquesta.modo` es `mixto`, quién implementa lo decide `orquesta-cuota --recomendar`, como dicen las reglas de Codex (si no las tienes en el contexto, están en `reglas-codex.md`, dos carpetas arriba de esta skill). Si no, `orquesta:implementador`, con `model` y `effort` según la tabla.
- Si se detiene o algo falla, ajusta el plan y sigue con el mismo implementador: a Sonnet, por `SendMessage`; a Codex, como dicen las reglas de Codex.

## 6. Verificar
- Corre las pruebas del área y los chequeos previos al PR que pida el proyecto con `orquesta-metricas verificar -- <comando>`: devuelve el código del comando y mide si pasó al primer intento.
- Revisa el diff con estos criterios, siempre, y marca cada hallazgo como bloqueante o menor:
  - **Objetivo:** cumple cada punto del encargo y nada más.
  - **Correcto:** casos borde, errores, datos existentes y concurrencia, si aplica.
  - **Pruebas:** prueban el comportamiento pedido; en un fix, fallan sin el cambio.
  - **Simple:** sin código de más ni abstracciones que sobren; reusa lo que ya existe.
  - **Reglas:** comentarios, secretos y convenciones del proyecto.
- Segunda opinión, si la tarea no es chica: la da el modelo que no implementó, sin tu opinión.
  - Si implementó Sonnet: `orquesta-codex --revisar --encargo -`, con el mismo encargo que recibió Sonnet por stdin. En las normales, solo si hay Codex con cuota; en las complejas o riesgosas, siempre.
  - Si implementó Codex, o si `--revisar` sale distinto de 0 (sin cuota, sin Codex o por tiempo): `Explore` con `model: sonnet` y `effort: high`, con el encargo y la consigna de revisar el diff con los mismos criterios. En las complejas o riesgosas no se integra sin ella.
  - Verifica cada hallazgo contra el código antes de aceptarlo.
- Los bloqueantes vuelven al mismo implementador, con `ruta:línea` y qué se espera; después, otra verificación. Repite hasta que no quede ninguno, con un máximo de 3 rondas; si no alcanza, corrige tú o replantea el plan. Los menores se corrigen o se anotan en el PR.
- Cuenta los hallazgos reales, los tuyos y los que trajo la segunda opinión y no habías visto: van al cierre.

## 7. Integrar
- Commit con la convención del proyecto. Si la guía del proyecto pide preguntar antes de commitear, pregunta una sola vez, con el mensaje propuesto y el diff resumido.
- Push y PR, con título y cuerpo según la guía del proyecto.
- Espera el CI en segundo plano (`run_in_background`), con una sola llamada: el script del proyecto, si existe, o `orquesta-espera-ci <número>` (sale 0 con el CI verde, 1 con fallas y 2 por tiempo).
- Fallas reales: corrígelas (con el mismo implementador si el código fue suyo), push y otra espera. Fallas intermitentes conocidas: relanza solo lo fallido.

## 8. Cerrar
- Si delegaste la implementación, registra la tarea antes de borrar el worktree, aunque el PR siga abierto: `orquesta-metricas cerrar --clase <clase> --implementador codex|sonnet --rondas <correcciones pedidas> --hallazgos <n> --hallazgos-revisor <n>`, este último si hubo segunda opinión.
- PR fusionado y worktree creado con `EnterWorktree` en esta sesión: `ExitWorktree` con `remove`. Si se niega por commits que no ve en la rama original (pasa con squash o con el principal atrasado), no uses `discard_changes`: sal con `keep` y corre `orquesta-limpiar`, que borra el worktree y la rama solo después de confirmar el merge en GitHub.
- Sesión nacida en el worktree (`claude -w`): se borra al salir, si eliges quitarlo, o cuando corra la limpieza (`orquesta-limpiar` a mano, o la automática si está activada).
- PR todavía abierto (review o merge humano): deja el worktree; la limpieza lo borra cuando se fusione y corra.
- Reporte final breve: qué cambió, el PR, cómo quedó la verificación y lo pendiente.
