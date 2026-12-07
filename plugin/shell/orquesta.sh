if [ -z "${ORQUESTA_DIR+x}" ]; then
    if [ -n "${BASH_VERSION:-}" ]; then
        _orquesta_source=${BASH_SOURCE[0]}
    elif [ -n "${ZSH_VERSION:-}" ]; then
        _orquesta_source=${(%):-%x}
    fi
    ORQUESTA_DIR=$(unset CDPATH; cd "$(dirname "$_orquesta_source")/.." && pwd -P)
    unset _orquesta_source
fi
case ":$PATH:" in
    *":$ORQUESTA_DIR/bin:"*)
        _orquesta_remaining=$PATH
        _orquesta_path=$ORQUESTA_DIR/bin
        while :; do
            _orquesta_entry=${_orquesta_remaining%%:*}
            if [ "$_orquesta_entry" != "$ORQUESTA_DIR/bin" ]; then
                _orquesta_path=$_orquesta_path:$_orquesta_entry
            fi
            case $_orquesta_remaining in
                *:*) _orquesta_remaining=${_orquesta_remaining#*:} ;;
                *) break ;;
            esac
        done
        export PATH=$_orquesta_path
        unset _orquesta_remaining _orquesta_path _orquesta_entry
        ;;
    *) export PATH="$ORQUESTA_DIR/bin${PATH:+:$PATH}" ;;
esac
