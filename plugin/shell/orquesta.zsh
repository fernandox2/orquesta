. "${${(%):-%x}:A:h}/orquesta.sh"

_orquesta_legacy() {
    printf "'%s' is now 'orquesta %s'\\n" "$1" "$2" >&2
    return 2
}

tarea() {
    _orquesta_legacy tarea task || :
    printf '%s\\n' "Use --account instead of -c and 'orquesta handoff' instead of --traspasar" >&2
    return 2
}

tareas() { _orquesta_legacy tareas tasks; }
cuota() { _orquesta_legacy cuota quota; }
formatos() { _orquesta_legacy formatos formats; }
limpiar() { _orquesta_legacy limpiar clean; }
gasto() { _orquesta_legacy gasto tokens; }
memoria() { _orquesta_legacy memoria memory; }
metricas() { _orquesta_legacy metricas metrics; }
espera_ci() { _orquesta_legacy espera_ci wait-ci; }
