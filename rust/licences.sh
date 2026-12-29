#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Prints the licences of the libraries that are part of the program. Needs a build first, which downloads them.
set -eu
echo "CtrlPad contains the libraries below. Slint is used under the GNU General Public License, version 3."
list=$(cargo tree --locked --edges normal --prefix none --format '{p}|{l}|{r}')
seen=$(mktemp)
trap 'rm -f "$seen"' EXIT
echo "$list" | sed 's/ (\*)$//' | sort -u | while IFS='|' read -r crate licence home; do
    set -- $crate
    [ "$1" != ctrlpad ] || continue
    printf '\n==== %s %s: %s\n%s\n' "$1" "$2" "$licence" "$home"
    for file in "${CARGO_HOME:-$HOME/.cargo}"/registry/src/*/"$1-${2#v}"/*; do
        case $(basename "$file" | tr '[:lower:]' '[:upper:]') in LICEN[CS]E* | COPYING* | COPYRIGHT* | NOTICE*) ;; *) continue ;; esac
        [ -f "$file" ] || continue
        sum=$(sha256sum < "$file")
        earlier=$(grep "^$sum" "$seen" | cut -d: -f2) || true
        if [ "$earlier" ]; then
            echo "The same text as $earlier."
        else
            echo "$sum:$(basename "$file") of $1" >> "$seen"
            cat "$file"
        fi
    done
done
