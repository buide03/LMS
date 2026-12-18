#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
# shellcheck source=infra/prod/common.sh
source infra/prod/common.sh
lock_prod

if [[ ${1:-} == --init-env && $# == 1 ]]; then
    python3 -m infra.prod.deploy_files init-env
    exit
fi
[[ $# == 0 ]] || fail 'Cách dùng: sudo bash infra/prod/bootstrap.sh [--init-env]'
[[ $(id -u) == 0 ]] || fail 'Dùng sudo để cài Docker, UFW, swap và systemd timer.'
python3 -m infra.prod.deploy_files init-env

packages=()
if ! command -v docker >/dev/null; then
    packages+=(docker.io docker-compose-v2)
elif ! compose version >/dev/null 2>&1; then
    packages+=(docker-compose-v2)
fi
if ! command -v ufw >/dev/null; then
    packages+=(ufw)
fi
if ((${#packages[@]} > 0)); then
    apt-get update
    apt-get install -y "${packages[@]}"
fi
systemctl enable --now docker

work_dir=$(mktemp -d data/.prod-bootstrap.XXXXXX)
moodle_stage=
swap_stage=
cleanup() {
    if [[ -n $moodle_stage ]]; then
        compose exec -T --user www-data moodle rm -rf -- "$moodle_stage" >/dev/null 2>&1 || true
    fi
    if [[ -n $swap_stage ]]; then
        rm -f -- "$swap_stage"
    fi
    rm -rf -- "$work_dir"
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM

export_book=$(compose config --format json |
    python3 -m infra.prod.deploy_files prepare "$work_dir/export")

ufw default deny incoming
ufw default allow outgoing
ufw allow 22/tcp
ufw allow 80/tcp
ufw allow 443/tcp
ufw --force enable

if [[ -z $(swapon --noheadings --show=NAME) ]]; then
    if [[ ! -e /swapfile ]]; then
        swap_stage=$(mktemp /swapfile.lms.XXXXXX)
        fallocate -l 4G "$swap_stage"
        mkswap "$swap_stage" >/dev/null
        mv -T -- "$swap_stage" /swapfile
        swap_stage=
    fi
    swapon /swapfile
fi
if swapon --noheadings --show=NAME | grep -Fx /swapfile >/dev/null &&
        ! grep -Eq '^/swapfile[[:space:]]' /etc/fstab; then
    printf '/swapfile none swap sw 0 0\n' >> /etc/fstab
fi

compose build moodle agent
# Keep the public site and background writes offline while upgrading or importing.
compose stop caddy moodle-cron agent
compose up -d --wait moodle
compose exec -T --user root moodle sh -ec '
    chown www-data:www-data /var/www/moodledata
    chmod 0700 /var/www/moodledata
'

installed=$(compose exec -T postgres sh -ec \
    'exec psql -XAtq -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"' <<'SQL'
SELECT to_regclass('public.mdl_config') IS NOT NULL;
SQL
)
case "$installed" in
    f)
        if ! compose exec -T --user www-data moodle sh -ec '
            exec php /var/www/html/admin/cli/install_database.php --agree-license \
                --fullname="LMS Toán THCS" --shortname=LMS \
                --adminuser="$MOODLE_ADMIN_USER" --adminpass="$MOODLE_ADMIN_PASSWORD" \
                --adminemail="$MOODLE_ADMIN_EMAIL"
        ' >/dev/null 2>&1; then
            fail 'Cài đặt Moodle thất bại. Kiểm tra cấu hình quản trị và trạng thái PostgreSQL.'
        fi
        ;;
    t) ;;
    *) fail 'Không xác định được trạng thái cài đặt Moodle.' ;;
esac
compose exec -T --user www-data moodle php /var/www/html/admin/cli/upgrade.php --non-interactive
compose exec -T --user www-data moodle php /var/www/html/admin/cli/purge_caches.php
compose exec -T --user www-data moodle php /opt/lms-prod/hardening.php
if ! compose exec -T --user www-data moodle php /opt/lms-prod/provision_moodle.php --production \
    >"$work_dir/provision" 2>/dev/null; then
    fail 'Không cấu hình được dịch vụ Moodle. Kiểm tra khoá học và token REST trong .env.'
fi
course_id=$(python3 -m infra.prod.deploy_files save-token "$work_dir/provision")
rm -- "$work_dir/provision"

moodle_stage=$(compose exec -T --user www-data moodle mktemp -d /tmp/lms-prod.XXXXXX)
compose cp "$work_dir/export/." "moodle:$moodle_stage"
compose exec -T --user root moodle chown -R www-data:www-data "$moodle_stage"
compose exec -T --user www-data moodle php /var/www/html/local/aitutor/cli/import_course.php \
    --courseid="$course_id" --export="$moodle_stage"
compose exec -T --user www-data moodle php /opt/lms-prod/theme.php
compose cp "moodle:$moodle_stage/moodle_map.json" "$work_dir/moodle_map.json"
python3 -m infra.prod.deploy_files publish-map "$work_dir/moodle_map.json" \
    "data/export/$export_book/moodle_map.json"

compose run --rm --no-deps -T agent alembic upgrade head
compose run --rm --no-deps -T agent lms-rag ingest \
    --pack "/var/lib/lms/export/$export_book/lesson_packs" \
    --solutions "/var/lib/lms/export/$export_book/solutions.json" --course "$course_id"

# Use the shared Moodle image for Apache and cron. Open HTTPS after the agent is ready.
compose exec -T --user www-data moodle rm -rf -- "$moodle_stage"
moodle_stage=
compose up -d --wait --wait-timeout 900 moodle agent moodle-cron
compose up -d --wait caddy

install -m 0644 infra/prod/systemd/lms-backup@.service infra/prod/systemd/lms-backup@.timer /etc/systemd/system/
install -m 0644 infra/prod/systemd/lms-guard-alerts@.service infra/prod/systemd/lms-guard-alerts@.timer /etc/systemd/system/
systemctl daemon-reload
instance=$(systemd-escape --path "$PWD")
systemctl enable --now "lms-backup@$instance.timer"
systemctl enable --now "lms-guard-alerts@$instance.timer"
if ! timeout 180s bash infra/prod/compose.sh up -d --wait --wait-timeout 90 phoenix; then
    printf '%s\n' 'Phoenix chưa khởi động được. LMS vẫn hoạt động. Kiểm tra log phoenix và phoenix-db-init.' >&2
fi
printf 'Đã triển khai khoá Moodle ID %s. Kiểm tra HTTPS trước khi cấp tài khoản.\n' "$course_id"
