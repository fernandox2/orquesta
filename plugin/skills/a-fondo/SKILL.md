---
name: a-fondo
description: Sube el razonamiento al máximo por el resto del turno. Invócala antes de planear un cambio complejo o riesgoso (datos o migraciones, seguridad, contratos entre servicios, producción, diseño abierto), al buscar la causa raíz de una falla difícil, al revisar un diff riesgoso o al decidir arquitectura. No la uses para trabajo mecánico.
effort: max
---

ultrathink

Antes de decidir, recorre esta lista. En el plan o en la respuesta deja solo lo que cambie la decisión.

1. **Problema real.** Reformúlalo en una frase y di qué cuenta como resuelto. Separa el síntoma de la causa.
2. **Evidencia.** Qué sabes por haberlo leído o ejecutado (`ruta:línea`, la salida de un comando) y qué es suposición. Verifica las suposiciones que sostienen la decisión antes de seguir.
3. **Alternativas.** Al menos dos enfoques reales, con su costo, su riesgo y lo que cada uno complica después. Elige uno y di por qué.
4. **Modos de falla.** Datos existentes, concurrencia y orden, reintentos e idempotencia, permisos y aislamiento entre clientes, migraciones a medio aplicar, despliegues parciales, compatibilidad hacia atrás, vuelta atrás.
5. **Invariantes.** Qué debe seguir siendo cierto antes, durante y después, y dónde se garantiza cada cosa.
6. **Alcance.** Lo mínimo que resuelve el problema; lo que queda fuera, dicho.
7. **Verificación.** Cómo vas a saber que funciona (qué prueba, qué comando, qué observación en el sistema real) y cómo te enterarías si se rompe.
