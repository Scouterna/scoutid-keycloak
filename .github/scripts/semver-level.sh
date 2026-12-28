#!/usr/bin/env bash
# Print the kind of change from version $1 to version $2: major, minor, patch, none or downgrade.
# Only plain MAJOR.MINOR.PATCH (with an optional leading v) is understood; anything else is an error.
set -euo pipefail

parse() {
  local v=${1#v}
  [[ $v =~ ^([0-9]+)\.([0-9]+)\.([0-9]+)$ ]] || { echo "not a MAJOR.MINOR.PATCH version: $1" >&2; exit 2; }
  echo "${BASH_REMATCH[1]} ${BASH_REMATCH[2]} ${BASH_REMATCH[3]}"
}

[ $# -eq 2 ] || { echo "usage: $0 OLD NEW" >&2; exit 2; }
old=$(parse "$1") || exit 2
new=$(parse "$2") || exit 2
read -r o1 o2 o3 <<<"$old"
read -r n1 n2 n3 <<<"$new"

if [ "$n1" -ne "$o1" ]; then [ "$n1" -gt "$o1" ] && echo major || echo downgrade
elif [ "$n2" -ne "$o2" ]; then [ "$n2" -gt "$o2" ] && echo minor || echo downgrade
elif [ "$n3" -ne "$o3" ]; then [ "$n3" -gt "$o3" ] && echo patch || echo downgrade
else echo none
fi
