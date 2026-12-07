#!/bin/bash
set -euo pipefail
umask 022
cd /opt/tdx
exec 9>.daily-refresh.lock
flock -n 9 || exit 0
printf '%s refresh started\n' "$(date -Is)"
stage=$(mktemp -d /opt/tdx/daily.XXXXXXXX)
curl -fsSL --retry 2 --max-time 1800 -z official-daily.zip -o "$stage/package.zip" https://data.tdx.com.cn/vipdoc/hsjday.zip
if [ ! -s "$stage/package.zip" ]; then
    rmdir "$stage"
    echo "Official archive unchanged"
    exit 0
fi
unzip -tq "$stage/package.zip"
# Info-ZIP returns 1 for the official archive's Windows path separators.
unzip -q "$stage/package.zip" -d "$stage/vipdoc" || test "$?" = 1
for market in sh sz bj; do
    count=$(find "$stage/vipdoc/$market/lday" -type f -name '*.day' | wc -l)
    test "$count" -ge 100
    printf '%s: %s daily files\n' "$market" "$count"
done
for market in sh sz bj; do
    rsync -a --checksum --delay-updates "$stage/vipdoc/$market/lday/" "vipdoc/$market/lday/"
done
mv -f "$stage/package.zip" official-daily.zip
# Remove only the disposable staging tree created by mktemp above.
rm -r -- "$stage"
printf '%s refresh complete\n' "$(date -Is)"
