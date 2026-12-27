#!/bin/bash
# Read-only preflight. Check the entire batch before any copy or signing.
set -euo pipefail
site=${1:?site}
shift
[[ $# -gt 0 ]] || exit 2
for deb in "$@"; do
    [[ -f $deb && ! -L $deb ]] || exit 1
    name=$(dpkg-deb -f "$deb" Package)
    version=$(dpkg-deb -f "$deb" Version)
    case "$name" in
        aio-debian-gui|ayusos-control-center) group=$name ;;
        aio-debian-gui-host) group=aio-debian-gui ;;
        *) exit 1 ;;
    esac
    pool="$site/pool/main/a/$group"
    for old in "$pool"/*.deb; do
        [[ -e $old || -L $old ]] || continue
        [[ -f $old && ! -L $old ]] || exit 1
        oldname=$(dpkg-deb -f "$old" Package)
        [[ $oldname == "$name" ]] || exit 1
        previous=$(dpkg-deb -f "$old" Version)
        if dpkg --compare-versions "$version" lt "$previous"; then
            echo "Versión decreciente de $name: $version < $previous" >&2
            exit 1
        fi
        if dpkg --compare-versions "$version" eq "$previous" || [[ ${deb##*/} == "${old##*/}" ]]; then
            if [[ ${deb##*/} != "${old##*/}" ]] || ! cmp -s "$deb" "$old"; then
                echo "Versión o ruta inmutable de $name: $version" >&2
                exit 1
            fi
        fi
    done
done
