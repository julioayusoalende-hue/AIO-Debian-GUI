#!/bin/bash
# Prueba la actualización transaccional de fuentes APT sin tocar /etc/apt.
set -euo pipefail
cd "$(dirname "$0")/.."
source package/usr/lib/aio-debian-gui/aio-debian-gui-helper

tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
list="$tmp/debian.list"
original=$'deb https://deb.debian.org/debian trixie main\n'
printf '%s' "$original" > "$list"

anadir_componentes "$list"
grep -Fxq 'deb https://deb.debian.org/debian trixie main contrib non-free' "$list"
cmp -s "$list.bak" <(printf '%s' "$original")

# Una segunda modificación conserva el respaldo anterior.
sed -i 's/ contrib non-free$//' "$list"
anadir_componentes "$list"
[ -f "$list.bak.previous" ]

# Si falla la sustitución final, el original permanece intacto.
sed -i 's/ contrib non-free$//' "$list"
antes=$(cat "$list")
FAIL_FINAL_MV=1
mv() {
    local destino="${!#}"
    if [ "$FAIL_FINAL_MV" -eq 1 ] && [ "$destino" = "$TEST_TARGET" ]; then
        return 1
    fi
    command mv "$@"
}
TEST_TARGET="$list"
if anadir_componentes "$list"; then
    echo 'ERROR: se aceptó un fallo al sustituir la fuente APT' >&2
    exit 1
else
    [ "$?" -eq 2 ]
fi
[ "$(cat "$list")" = "$antes" ]
[ -f "$list.bak" ]

# Deb822 también se actualiza y deja respaldo.
sources="$tmp/debian.sources"
original_sources=$'Types: deb\nURIs: https://deb.debian.org/debian\nSuites: trixie\nComponents: main\nSigned-By: /usr/share/keyrings/debian-archive-keyring.gpg\n'
printf '%s' "$original_sources" > "$sources"
anadir_componentes "$sources"
grep -Fxq 'Components: main contrib non-free' "$sources"
cmp -s "$sources.bak" <(printf '%s' "$original_sources")

# Nunca se siguen enlaces simbólicos.
ln -s "$list" "$tmp/enlace.list"
if anadir_componentes "$tmp/enlace.list"; then
    echo 'ERROR: se modificó una fuente APT simbólica' >&2
    exit 1
else
    [ "$?" -eq 2 ]
fi


# Entradas múltiples y continuaciones: solo fuentes oficiales activas con main.
multi="$tmp/multi.sources"
cat > "$multi" <<'EOF'
Types: deb
URIs: https://deb.debian.org/debian
 https://ftp.es.debian.org/debian
Suites: trixie trixie-updates
Components: main
 contrib
Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg

Types: deb
URIs: https://deb.debian.org/debian-security
Suites: trixie-security
Components: main
Enabled: no

Types: deb
URIs: https://example.org/debian
Suites: trixie
Components: main

Types: deb
URIs: https://deb.debian.org/debian
 https://third-party.example/debian
Suites: trixie
Components: main

Types: deb
URIs: https://deb.debian.org/debian
Suites: trixie
Components: non-free-firmware
EOF
sed 's/^ contrib$/ contrib non-free/' "$multi" > "$tmp/expected"
anadir_componentes "$multi"
cmp "$multi" "$tmp/expected"
if anadir_componentes "$multi"; then exit 1; else [ "$?" -eq 1 ]; fi

# Una fuente deshabilitada jamás se modifica ni cuenta como activa.
disabled="$tmp/disabled.sources"
printf '%s\n' 'Types: deb' 'URIs: https://deb.debian.org/debian' \
    'Suites: bookworm' 'Components: main' 'Enabled: no' > "$disabled"
if fuente_debian_relevante "$disabled"; then exit 1; else [ "$?" -eq 1 ]; fi
if anadir_componentes "$disabled"; then exit 1; else [ "$?" -eq 1 ]; fi
[ ! -e "$disabled.bak" ]

# Las palabras de un comentario no cuentan como componentes reales.
classic="$tmp/comments.list"
printf '%s\n' 'deb [arch=amd64] https://deb.debian.org/debian bookworm main # contrib non-free' \
    'deb https://debian.org.example/debian bookworm main' \
    '# deb https://deb.debian.org/debian bookworm main' > "$classic"
anadir_componentes "$classic"
grep -Fxq 'deb [arch=amd64] https://deb.debian.org/debian bookworm main contrib non-free # contrib non-free' "$classic"
grep -Fxq 'deb https://debian.org.example/debian bookworm main' "$classic"
grep -Fxq '# deb https://deb.debian.org/debian bookworm main' "$classic"

# Sin salto final: una fuente irrelevante conserva exactamente sus bytes.
printf '%s' 'deb https://third-party.example/debian trixie main' > "$tmp/irrelevant.list"
if anadir_componentes "$tmp/irrelevant.list"; then exit 1; else [ "$?" -eq 1 ]; fi
cmp "$tmp/irrelevant.list" <(printf '%s' 'deb https://third-party.example/debian trixie main')

# El diagnóstico usa el mismo análisis que la modificación.
leer_distribucion() { printf '%s\n' debian; }
mkdir -p "$tmp/apt/sources.list.d"
cp "$disabled" "$tmp/apt/sources.list.d/disabled.sources"
if estado_repos "$tmp/apt"; then exit 1; fi
cp "$multi.bak" "$tmp/apt/sources.list.d/debian.sources"
if estado_repos "$tmp/apt"; then exit 1; fi
cp "$multi" "$tmp/apt/sources.list.d/debian.sources"
estado_repos "$tmp/apt"



# Transacción de varias fuentes: restaurar todas si falla APT o una escritura.
transaction="$tmp/transaction"
mkdir -p "$transaction/sources.list.d"
printf '%s\n' 'deb https://deb.debian.org/debian bookworm main' > "$transaction/sources.list"
printf '%s\n' 'Types: deb' 'URIs: https://deb.debian.org/debian-security' \
    'Suites: bookworm-security' 'Components: main' > "$transaction/sources.list.d/security.sources"
cp "$transaction/sources.list" "$tmp/txn-classic"
cp "$transaction/sources.list.d/security.sources" "$tmp/txn-security"
asegurar_listas() { return 1; }
if aplicar_componentes_debian "$transaction"; then exit 1; fi
cmp "$transaction/sources.list" "$tmp/txn-classic"
cmp "$transaction/sources.list.d/security.sources" "$tmp/txn-security"

# Un fallo de sustitución del segundo fichero revierte también el primero.
TEST_TARGET="$transaction/sources.list.d/security.sources"
asegurar_listas() { echo 'No se debe actualizar APT si falla la escritura'; return 1; }
if aplicar_componentes_debian "$transaction"; then exit 1; fi
cmp "$transaction/sources.list" "$tmp/txn-classic"
cmp "$transaction/sources.list.d/security.sources" "$tmp/txn-security"

FAIL_FINAL_MV=0
asegurar_listas() { return 0; }
aplicar_componentes_debian "$transaction"
grep -Fxq 'deb https://deb.debian.org/debian bookworm main contrib non-free' "$transaction/sources.list"
grep -Fxq 'Components: main contrib non-free' "$transaction/sources.list.d/security.sources"

echo '✔ Fuentes APT: respaldo previo, sustitución atómica y rechazo de symlinks'
