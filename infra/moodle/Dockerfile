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
# Moodle publishes a rolling pack and an MD5 manifest at its canonical location.
RUN set -eu; \
    pack_url=https://download.moodle.org/langpack/4.5; \
    digest="${MOODLE_VI_SHA256:-}"; \
    if [ -z "$digest" ]; then \
        curl -fsSL --retry 3 "$pack_url/languages.md5" -o /tmp/languages.md5; \
        md5="$(awk -F, '$1 == "vi" { print $2; exit }' /tmp/languages.md5 | tr -d '\r')"; \
        curl -fsSL --retry 3 "$pack_url/vi.zip" -o /tmp/reference-vi.zip; \
        printf '%s  %s\n' "$md5" /tmp/reference-vi.zip | md5sum -c -; \
        digest="$(sha256sum /tmp/reference-vi.zip)"; \
        digest="${digest%% *}"; \
        rm /tmp/reference-vi.zip /tmp/languages.md5; \
    fi; \
    curl -fsSL --retry 3 https://download.moodle.org/download.php/direct/langpack/4.5/vi.zip -o /tmp/vi.zip; \
    printf '%s  %s\n' "$digest" /tmp/vi.zip | sha256sum -c -; \
    mkdir -p /opt/moodle-lang; \
    php -r '$zip = new ZipArchive(); exit($zip->open("/tmp/vi.zip") === true && $zip->extractTo("/opt/moodle-lang") ? 0 : 1);'; \
    test -r /opt/moodle-lang/vi/langconfig.php; \
    chmod -R a+rX /opt/moodle-lang; \
    rm /tmp/vi.zip

COPY config.php /var/www/html/config.php
