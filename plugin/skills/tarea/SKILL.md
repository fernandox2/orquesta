---
name: tarea
description: Procedimiento para cualquier cambio de archivos en un repo con remoto (fix, feature, refactor, docs, configuración), trabajado en un worktree aislado. Clasificar, entrar al worktree, entender, planear, implementar, verificar, integrar y cerrar. Úsala antes de la primera edición.
argument-hint: <pedido>
---

Pedido: $ARGUMENTS

Sigue los pasos en orden. La clasificación, la tabla de delegación, el esfuerzo y la cuota están en las reglas de Orquesta. Las guías y memorias del proyecto mandan si chocan con esto.

## 1. Clasificar
Consulta, chico, normal o complejo, dicho en una línea: «Normal: …». Una consulta se responde (con `Explore` si hace falta) y termina aquí.

## 2. Worktree
- Si ya estás en el worktree enlazado de esta tarea (`git rev-parse --git-dir` distinto de `--git-common-dir`), sigue ahí.
- Si no, `EnterWorktree` con un nombre corto en kebab-case. Nace fresco de la rama por defecto del remoto y trae los archivos que liste `.worktreeinclude`.
- Si estás en el worktree de otra tarea: si lo creaste en esta sesión, `ExitWorktree` con `keep` (o ciérralo como en el paso 9, si terminó) y crea el nuevo. Si la sesión nació en ese worktree, pide abrir la tarea nueva en otra terminal con `tarea <nombre> "<pedido>"`.
- Nunca edites el checkout principal; un hook lo bloquea igual.
- Prepara dentro del worktree lo que haga falta para probar (dependencias, entorno), o encárgaselo al implementador.

## 3. Entender
Lo que no sepas del área se lo preguntas a `Explore` en una sola llamada, con las preguntas numeradas y la profundidad. Relee tú las líneas citadas de las que dependa el plan.

## 4. Planear
- Chico: una línea en el chat.
- Normal: un plan breve en el chat (archivos, enfoque, cómo se verifica). Preguntas solo si una ambigüedad cambia el resultado.
- Complejo o riesgoso: invoca `orquesta:a-fondo`, entra a modo plan con `EnterPlanMode` y presenta el plan con `ExitPlanMode` para su aprobación.

## 5. Rama
Renómbrala con la convención del proyecto antes del primer commit: `git branch -m <tipo>/<descripcion>`. Si el proyecto no tiene convención: `feat/`, `fix/`, `refactor/`, `chore/` o `docs/`.

## 6. Implementar
- Chico: lo editas tú.
- Normal o complejo: `orquesta:implementador`, con `model` y `effort` según la tabla. El brief es todo lo que sabrá: objetivo, plan aprobado, archivos y patrones a seguir con `ruta:línea`, comandos de verificación del proyecto (pruebas, typecheck, envoltorios de comandos pesados, puertos libres) y qué no tocar.
- Si se detiene o algo falla, ajusta el plan y sigue con `SendMessage` al mismo agente.

## 7. Verificar
- `git status --short` y `git diff --stat`; lee el diff de lo sustantivo.
- Corre o confirma las pruebas del área y los chequeos previos al PR que pida el proyecto.
- Revisa el diff contra las reglas del proyecto: comentarios, alcance de más, secretos, patrones existentes.
- Si es complejo o riesgoso, revísalo con `orquesta:a-fondo`.

## 8. Integrar
- Commit con la convención del proyecto, nunca con un trailer de coautoría de una IA. Si la guía del proyecto pide preguntar antes de commitear, pregunta una sola vez, con el mensaje propuesto y el diff resumido.
- `git push -u origin <rama>` y `gh pr create` con título y cuerpo según la guía del proyecto.
- Espera el CI en segundo plano (`run_in_background`) con el script del proyecto, si existe; si no, con `orquesta-espera-ci <número>` (sale 0 con el CI verde, 1 con fallas y 2 por tiempo). No lo consultes en bucle.
- Fallas reales: corrígelas (con el mismo implementador si el código fue suyo), push y otra espera. Fallas intermitentes conocidas: relanza solo lo fallido.

## 9. Cerrar
- PR fusionado y worktree creado con `EnterWorktree` en esta sesión: `ExitWorktree` con `remove`. Si se niega por commits que no ve en la rama original (pasa con squash o con el principal atrasado), no uses `discard_changes`: sal con `keep` y corre `orquesta-limpiar`, que borra el worktree y la rama solo después de confirmar el merge en GitHub.
- Sesión nacida en el worktree (`claude -w`): se borra al salir, si eliges quitarlo, o cuando corra la limpieza (`orquesta-limpiar` a mano, o la automática si está activada).
- PR todavía abierto (review o merge humano): deja el worktree; la limpieza lo borra cuando se fusione y corra.
- Reporte final breve: qué cambió, el PR, cómo quedó la verificación y lo pendiente.
