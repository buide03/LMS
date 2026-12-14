FROM moodlehq/moodle-php-apache:8.3-bookworm

RUN set -eux; \
    curl --fail --silent --show-error --location --retry 3 \
        https://download.moodle.org/download.php/direct/stable405/moodle-4.5.17.tgz \
        --output /tmp/moodle.tgz; \
    echo '85a44266f01a8b3ad23dc4679682c45d1e1e4cc4817d529ebd6eaa76507934b3  /tmp/moodle.tgz' | sha256sum -c -; \
    tar -xzf /tmp/moodle.tgz -C /var/www/html --strip-components=1 --no-same-owner; \
    rm /tmp/moodle.tgz; \
    echo 'max_input_vars=5000' > "$PHP_INI_DIR/conf.d/moodle.ini"

ARG MOODLE_VI_SHA256
# Check the rolling language pack against Moodle's manifest before extraction.
RUN set -eu; \
    curl -fsSL --retry 3 https://download.moodle.org/langpack/4.5/languages.md5 -o /tmp/languages.md5; \
    md5="$(awk -F, '$1 == "vi" { sub(/\r$/, "", $2); print $2; exit }' /tmp/languages.md5)"; \
    curl -fsSL --retry 3 https://download.moodle.org/download.php/direct/langpack/4.5/vi.zip -o /tmp/vi.zip; \
    printf '%s  %s\n' "$md5" /tmp/vi.zip | md5sum -c -; \
    if [ -n "${MOODLE_VI_SHA256:-}" ]; then \
        printf '%s  %s\n' "$MOODLE_VI_SHA256" /tmp/vi.zip | sha256sum -c -; \
    fi; \
    mkdir -p /opt/moodle-lang; \
    php -r '$zip = new ZipArchive(); exit($zip->open("/tmp/vi.zip") === true && $zip->extractTo("/opt/moodle-lang") ? 0 : 1);'; \
    test -r /opt/moodle-lang/vi/langconfig.php; \
    chmod -R a+rX /opt/moodle-lang; \
    rm /tmp/vi.zip /tmp/languages.md5

COPY config.php /var/www/html/config.php
