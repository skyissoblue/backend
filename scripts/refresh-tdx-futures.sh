#!/usr/bin/env bash
set -euo pipefail
export TZ=Asia/Shanghai

catalog=${1:--}
day=${2:-$(date +%F)}
root=$(cd "$(dirname "$0")/.." && pwd)
source_container=${FUTURES_DATA_CONTAINER:-lanzhi-tdx-aidata}
api_container=${FUTURES_API_CONTAINER:-lanzhi-backend-1}
exec 9>/tmp/lanzhi-futures-refresh.lock
flock -n 9 || exit 0

snapshot=/tmp/lanzhi-futures-trend-"$day".json
if [ "$catalog" != - ]; then
    docker cp "$catalog" "$source_container:/tmp/lanzhi-futures-catalog.json"
    catalog=/tmp/lanzhi-futures-catalog.json
fi
docker exec "$source_container" rm -f "$snapshot"
docker exec -i "$source_container" python - "$catalog" "$snapshot" --day "$day" \
    < "$root/selection_engine/futures_trend.py"
if docker exec "$source_container" test -s "$snapshot"; then
    local_snapshot=$(mktemp)
    trap 'rm -f "$local_snapshot"' EXIT
    docker cp "$source_container:$snapshot" "$local_snapshot"
    docker cp "$local_snapshot" "$api_container:/data/futures-trend.next.json"
    docker exec "$api_container" mv /data/futures-trend.next.json /data/futures-trend.json
fi
