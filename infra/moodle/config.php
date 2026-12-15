<?php
/**
 * Moodle configuration for the Compose stack.
 *
 * @package    core
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

unset($CFG);
$CFG = new stdClass();

$CFG->dbtype = 'pgsql';
$CFG->dblibrary = 'native';
$CFG->dbhost = 'postgres';
$CFG->dbname = getenv('POSTGRES_DB');
$CFG->dbuser = getenv('POSTGRES_USER');
$CFG->dbpass = getenv('POSTGRES_PASSWORD');
$CFG->prefix = 'mdl_';
$CFG->dboptions = [];

$CFG->wwwroot = getenv('MOODLE_URL');
$CFG->dataroot = '/var/www/moodledata';
$CFG->directorypermissions = 0700;
$CFG->langotherroot = '/opt/moodle-lang';
$CFG->lang = 'vi';
$CFG->autolang = false;

if (getenv('MOODLE_SSLPROXY') === 'true') {
    $CFG->sslproxy = true;
    $CFG->cookiesecure = true;
    $CFG->debug = 0;
    $CFG->debugdisplay = false;

    $CFG->session_handler_class = '\core\session\redis';
    $CFG->session_redis_host = getenv('MOODLE_REDIS_HOST');
    $CFG->session_redis_database = 1;
    $CFG->session_redis_prefix = 'lms-session:';

    $CFG->smtphosts = (string) getenv('SMTP_HOSTS');
    $CFG->noemailever = $CFG->smtphosts === '';
    if (!$CFG->noemailever) {
        $CFG->smtpsecure = getenv('SMTP_SECURITY');
        $CFG->smtpuser = (string) getenv('SMTP_USER');
        $CFG->smtppass = (string) getenv('SMTP_PASSWORD');
        $CFG->noreplyaddress = getenv('SMTP_FROM');
    }
}

require_once __DIR__ . '/lib/setup.php';
