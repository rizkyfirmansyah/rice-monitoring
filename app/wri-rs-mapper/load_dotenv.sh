#!/bin/bash

envFile='.env'
if [[ $# -gt 0 ]];then
    envFile=$1
fi

[ ! -f "$envFile" ] || while IFS= read -r line; do
    # Skip comments and empty lines
    [ -z "$line" ] && continue
    case "$line" in
        \#*) continue ;;
    esac

    # Export the variable with spaces preserved
    export "$line"
done < "$envFile"

# Convenience: if GEOSTACK_SRC is set, prepend it to PYTHONPATH so scripts can import geostack
# from a source build without hardcoded sys.path hacks.
if [[ -n "${GEOSTACK_SRC:-}" ]]; then
    export PYTHONPATH="${GEOSTACK_SRC}:${PYTHONPATH:-}"
fi