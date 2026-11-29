#!/bin/sh
# Bind-mount'ы (./database, ./logs, ./backup) на хосте часто принадлежат root,
# а бот работает от uid 10001. Под root чиним владельца каталогов данных
# (не рекурсивно: в ./database лежит код пакета) и сбрасываем привилегии.
set -e

if [ "$(id -u)" = "0" ]; then
    mkdir -p /app/database /app/logs /app/backup
    chown opengate:opengate /app/database /app/logs /app/backup
    for f in /app/database/*.db /app/database/*.db-wal /app/database/*.db-shm \
             /app/logs/* /app/backup/*; do
        [ -e "$f" ] && chown opengate:opengate "$f"
    done
    exec setpriv --reuid=opengate --regid=opengate --init-groups "$@"
fi

exec "$@"
