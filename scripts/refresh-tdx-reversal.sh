#!/usr/bin/env bash
set -euo pipefail
export TZ=Asia/Shanghai
period=${1:?Expected a reversal period}
shift
case "$period" in 30m|60m|120m|1d|1w) ;; *) exit 2;; esac
root=$(cd "$(dirname "$0")/.." && pwd)
source_container=${FUTURES_DATA_CONTAINER:-lanzhi-tdx-aidata}
api_container=${FUTURES_API_CONTAINER:-lanzhi-backend-1}
snapshot=/tmp/lanzhi-futures-reversal-"$period".json
exec 9>"/tmp/lanzhi-futures-reversal-$period.lock"
flock -n 9 || exit 0
docker exec "$source_container" rm -f "$snapshot"
docker exec -e TZ=Asia/Shanghai -i "$source_container" python - "$period" "$snapshot" "$@" \
    < "$root/selection_engine/futures_reversal.py"
if docker exec "$source_container" test -s "$snapshot"; then
    local_snapshot=$(mktemp)
    trap 'rm -f "$local_snapshot"' EXIT
    docker cp "$source_container:$snapshot" "$local_snapshot"
    docker cp "$local_snapshot" "$api_container:/data/futures-reversal-$period.next.json"
    docker exec "$api_container" mv "/data/futures-reversal-$period.next.json" "/data/futures-reversal-$period.json"
fi
