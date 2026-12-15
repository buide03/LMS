#!/usr/bin/env bash

umask 077

fail() {
    printf '%s\n' "$1" >&2
    exit 1
}

compose() {
    # Use the local Docker Engine and resolve all deployment values from the private file.
    env -i PATH="$PATH" HOME="${HOME:-/root}" docker --host unix:///var/run/docker.sock compose \
        --project-name lms-prod --env-file .env -f infra/prod/docker-compose.prod.yml "$@"
}

lock_prod() {
    mkdir -p data
    exec 9>data/.prod.lock
    flock -n 9 || fail 'Đang có tác vụ production khác. Thử lại sau khi tác vụ đó kết thúc.'
}
