#!/bin/sh
# Bind-mount'ы (./data, ./logs, ./backup) на хосте часто принадлежат root,
# а бот работает от uid 10001. Под root чиним владельца и права каталогов данных
# (код в /app остаётся read-only под root:root) и сбрасываем привилегии.
set -e

if [ "$(id -u)" = "0" ]; then
    mkdir -p /app/data /app/logs /app/backup
    # Безопасный перенос из старого bind-mount /app/database/vpn_bot.db при обновлении старых установок
    if [ ! -f /app/data/vpn_bot.db ] && [ -f /app/database/vpn_bot.db ]; then
        cp -a /app/database/vpn_bot.db* /app/data/ 2>/dev/null || cp /app/database/vpn_bot.db /app/data/vpn_bot.db
    fi
    chmod 700 /app/data /app/backup
    chown -R opengate:opengate /app/data /app/logs /app/backup
    for f in /app/data/*.db /app/data/*.db-wal /app/data/*.db-shm; do
        [ -e "$f" ] && chmod 600 "$f"
    done
    exec setpriv --reuid=opengate --regid=opengate --init-groups "$@"
fi

exec "$@"
