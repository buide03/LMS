#!/bin/sh
set -eu

cd "$(dirname "$0")/../.."
umask 077
# Keep container paths in Docker command arguments intact under Git Bash.
export MSYS2_ARG_CONV_EXCL='*'
unset MOODLE_ADMIN_USER MOODLE_ADMIN_PASSWORD MOODLE_ADMIN_EMAIL
unset AITUTOR_JWT_SECRET DEMO_STUDENT_PASSWORD MOODLE_WS_TOKEN

python_bin=${PYTHON:-python}
work_dir=.demo-setup
env_file=.env
moodle_stage=
agent_stage=

compose() {
    docker compose --env-file "$env_file" -f infra/docker-compose.yml "$@"
}

cleanup() {
    if [ -n "$moodle_stage" ]; then
        compose exec -T --user root moodle rm -rf -- "$moodle_stage" >/dev/null 2>&1 || :
    fi
    if [ -n "$agent_stage" ]; then
        compose exec -T agent rm -rf -- "$agent_stage" >/dev/null 2>&1 || :
    fi
    rm -rf -- "$work_dir"
}

if ! mkdir "$work_dir"; then
    printf '%s\n' 'Đang có lượt dựng demo, hoặc lượt trước còn thư mục .demo-setup.' >&2
    exit 1
fi
trap cleanup 0
trap 'exit 1' HUP INT TERM

if [ ! -f "$env_file" ]; then
    env_file=.env.example
fi
# Pass the resolved settings privately so Compose interprets .env and shell overrides consistently.
demo_book=$(compose config --format json 2>/dev/null |
    "$python_bin" infra/dev/demo_files.py prepare data/export "$work_dir/export")
env_file=.env
export_dir="data/export/$demo_book"
export DEMO_BOOK="$demo_book"
# An empty value lets Compose build the demo path from DEMO_BOOK, even with an override in .env.
export TUTOR_LESSON_PACK_DIR=

compose up --build --wait moodle
compose exec -T --user root moodle sh -ec '
    chown -R www-data:www-data /var/www/moodledata
    chmod 0700 /var/www/moodledata
'

installed=$(compose exec -T postgres sh -ec \
    'exec psql -XAtq -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"' <<'SQL'
SELECT to_regclass('public.mdl_config') IS NOT NULL;
SQL
)
case "$installed" in
    f)
        compose exec -T --user www-data moodle sh -ec '
            cd /var/www/html
            exec php admin/cli/install_database.php --agree-license \
                --fullname="LMS Toán THCS" --shortname=LMS \
                --adminuser="${MOODLE_ADMIN_USER:?Thiếu MOODLE_ADMIN_USER trong .env}" \
                --adminpass="${MOODLE_ADMIN_PASSWORD:?Thiếu MOODLE_ADMIN_PASSWORD trong .env}" \
                --adminemail="${MOODLE_ADMIN_EMAIL:?Thiếu MOODLE_ADMIN_EMAIL trong .env}"
        '
        ;;
    t) ;;
    *) printf '%s\n' 'Không xác định được trạng thái cài đặt Moodle.' >&2; exit 1 ;;
esac
compose exec -T --user www-data moodle php /var/www/html/admin/cli/upgrade.php --non-interactive
# A reused moodledata volume may still cache the list from before vi was installed.
compose exec -T --user www-data moodle php /var/www/html/admin/cli/purge_caches.php
compose exec -T --user www-data moodle php -r '
    define("CLI_SCRIPT", true);
    require "/var/www/html/config.php";
    if (clean_param("vi", PARAM_LANG) !== "vi" || !get_string_manager()->translation_exists("vi")) {
        fwrite(STDERR, "Moodle chưa nhận diện gói tiếng Việt (vi) sau khi xoá cache.\n");
        exit(1);
    }
'
compose exec -T --user www-data moodle php < infra/dev/provision_moodle.php > "$work_dir/provision"
course_id=$("$python_bin" infra/dev/demo_files.py save-token "$work_dir/provision")
rm -- "$work_dir/provision"

# The importer atomically writes its map alongside the input files.
moodle_stage=$(compose exec -T --user www-data moodle mktemp -d /tmp/lms-demo.XXXXXX)
compose cp "$work_dir/export/." "moodle:$moodle_stage"
compose exec -T --user root moodle chown -R www-data:www-data "$moodle_stage"
compose exec -T --user www-data moodle php /var/www/html/local/aitutor/cli/import_course.php \
    --courseid="$course_id" --export="$moodle_stage"
compose cp "moodle:$moodle_stage/moodle_map.json" "$work_dir/moodle_map.json"
"$python_bin" infra/dev/demo_files.py publish-map "$work_dir/moodle_map.json" "$export_dir/moodle_map.json"

# Reload Compose after saving the token so the agent starts with fresh credentials.
compose up --build --wait agent nginx
compose exec -T agent sh -c '
    pack_dir=${TUTOR_LESSON_PACK_DIR:-}
    case "$pack_dir" in
        /*) ;;
        *)
            printf "TUTOR_LESSON_PACK_DIR phải là đường dẫn POSIX tuyệt đối trong container agent (giá trị hiện tại: %s).\n" "$pack_dir" >&2
            exit 1
            ;;
    esac
    if [ ! -d "$pack_dir" ]; then
        printf "Không tìm thấy thư mục lesson pack trong container agent: %s\n" "$pack_dir" >&2
        exit 1
    fi
    for pack in "$pack_dir"/*.json; do
        if [ -f "$pack" ]; then
            exit 0
        fi
    done
    printf "Không tìm thấy tệp lesson pack .json trong thư mục: %s\n" "$pack_dir" >&2
    exit 1
'
compose exec -T agent alembic upgrade head
agent_stage=$(compose exec -T agent mktemp -d /tmp/lms-demo.XXXXXX)
compose cp "$work_dir/export/lesson_packs" "agent:$agent_stage"
compose cp "$work_dir/export/solutions.json" "agent:$agent_stage/solutions.json"
compose exec -T agent lms-rag ingest --pack "$agent_stage/lesson_packs" \
    --solutions "$agent_stage/solutions.json" --course "$course_id"

printf 'Đã dựng khoá demo (ID %s). Đăng nhập bằng demo_student và mật khẩu trong .env.\n' "$course_id"
