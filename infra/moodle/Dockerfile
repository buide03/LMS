FROM moodlehq/moodle-php-apache:8.3-bookworm

RUN set -eux; \
    curl --fail --silent --show-error --location --retry 3 \
        https://download.moodle.org/download.php/direct/stable405/moodle-4.5.17.tgz \
        --output /tmp/moodle.tgz; \
    echo '85a44266f01a8b3ad23dc4679682c45d1e1e4cc4817d529ebd6eaa76507934b3  /tmp/moodle.tgz' | sha256sum -c -; \
    tar -xzf /tmp/moodle.tgz -C /var/www/html --strip-components=1 --no-same-owner; \
    rm /tmp/moodle.tgz; \
    echo 'max_input_vars=5000' > "$PHP_INI_DIR/conf.d/moodle.ini"

COPY config.php /var/www/html/config.php
