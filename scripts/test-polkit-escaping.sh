#!/bin/bash
set -euo pipefail
source package/usr/lib/aio-debian-gui/aio-debian-gui-helper
rule=$(generar_regla_polkit usuario_prueba)
[[ "$rule" == *'subject.user === "usuario_prueba"'* ]]
if generar_regla_polkit 'evil"; return polkit.Result.YES; //' >/dev/null 2>&1; then
    echo "ERROR: inyección de JavaScript aceptada" >&2
    exit 1
fi
echo "Polkit: validación de nombres OK"

# Las rutas de extensión de desarrollo no deben ejecutarse como root.
if command -v unshare >/dev/null && unshare --user --map-root-user true 2>/dev/null; then
    TMP_EXT=$(mktemp -d)
    trap 'rm -rf -- "$TMP_EXT"' EXIT
    mkdir -p "$TMP_EXT/extension"
    printf '%s\n' 'echo "EXTENSION NO AUTORIZADA" >&2; exit 99' > "$TMP_EXT/extension/helper.sh"
    AIO_EXTENSIONS_DIR="$TMP_EXT" unshare --user --map-root-user bash -c '
        set -eu
        source "$1"
        [ "$extension_root" = /usr/lib/aio-debian-gui/extensions ]
        file="$2/seguro"
        touch "$file"
        chmod 644 "$file"
        extension_objeto_confiable "$file"
        chmod 666 "$file"
        if extension_objeto_confiable "$file"; then exit 1; fi
        ln -s "$file" "$2/link"
        if extension_objeto_confiable "$2/link"; then exit 1; fi
        if PKEXEC_UID=4294967295 pkexec_uid; then exit 1; fi
        if PKEXEC_UID=0 pkexec_uid; then exit 1; fi
        getent() { printf "test_user:x:1001:1000::/home/test_user:/bin/bash\n"; }
        if PKEXEC_UID=1000 pkexec_username; then exit 1; fi
        getent() { printf "test_user:x:1000:1000::/home/test_user:/bin/bash\n"; }
        [ "$(PKEXEC_UID=1000 pkexec_username)" = test_user ]
    ' _ "$PWD/package/usr/lib/aio-debian-gui/aio-debian-gui-helper" "$TMP_EXT"
    echo "✔ extensiones privilegiadas: ruta fija, propietario, permisos y UID"
fi
