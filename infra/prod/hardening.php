<?php
// This file is part of Moodle - http://moodle.org/
//
// Moodle is free software: you can redistribute it and/or modify
// it under the terms of the GNU General Public License as published by
// the Free Software Foundation, either version 3 of the License, or
// (at your option) any later version.
//
// Moodle is distributed in the hope that it will be useful,
// but WITHOUT ANY WARRANTY; without even the implied warranty of
// MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
// GNU General Public License for more details.
//
// You should have received a copy of the GNU General Public License
// along with Moodle.  If not, see <http://www.gnu.org/licenses/>.

/**
 * Apply production settings and map the Moodle application cache to Redis.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

use core_cache\config_writer;
use core_cache\store;

define('CLI_SCRIPT', true);
define('NO_DEBUG_DISPLAY', true);

require('/var/www/html/config.php');
require_once($CFG->libdir . '/clilib.php');

try {
    if (empty($CFG->sslproxy) || !str_starts_with($CFG->wwwroot, 'https://') || !extension_loaded('redis')) {
        throw new RuntimeException('HTTPS proxy and PHP Redis are required.');
    }
    if ($CFG->smtphosts !== '' && (!in_array($CFG->smtpsecure, ['tls', 'ssl'], true)
            || !validate_email($CFG->noreplyaddress)
            || (($CFG->smtpuser === '') !== ($CFG->smtppass === '')))) {
        cli_error('Kiểm tra SMTP_SECURITY, SMTP_FROM và cặp SMTP_USER / SMTP_PASSWORD trong .env.');
    }

    $settings = [
        'timezone' => 'Asia/Ho_Chi_Minh',
        'forcetimezone' => 'Asia/Ho_Chi_Minh',
        'lang' => 'vi',
        'guestloginbutton' => 0,
        'autologinguests' => 0,
        'registerauth' => '',
        'forcelogin' => 1,
        'lockoutthreshold' => 10,
        'lockoutwindow' => 1800,
        'lockoutduration' => 1800,
        'passwordpolicy' => 1,
        'minpasswordlength' => 8,
        'minpassworddigits' => 1,
        'minpasswordlower' => 1,
        'minpasswordupper' => 0,
        'minpasswordnonalphanum' => 0,
        'debug' => 0,
        'debugdisplay' => 0,
        'cookiesecure' => 1,
        'cronclionly' => 1,
        'showuseridentity' => 'idnumber',
    ];
    foreach ($settings as $name => $value) {
        set_config($name, $value);
    }
    // Show a whole class on one Participants page so the name search covers every student.
    set_config('participantsperpage', 100, 'moodlecourse');
    // Only teachers may list classmates or open their profiles.
    $syscontext = context_system::instance();
    $studentroleid = (int) $DB->get_field('role', 'id', ['shortname' => 'student'], MUST_EXIST);
    foreach (['moodle/course:viewparticipants', 'moodle/user:viewdetails'] as $capability) {
        assign_capability($capability, CAP_PREVENT, $studentroleid, $syscontext->id, true);
    }
    // Disable guest enrolment as well as the login button.
    $enrolplugins = explode(',', (string) $CFG->enrol_plugins_enabled);
    set_config('enrol_plugins_enabled', implode(',', array_diff($enrolplugins, ['guest'])));

    $cache = config_writer::instance();
    $name = 'lmsredis';
    $configuration = [
        'server' => $CFG->session_redis_host,
        'prefix' => 'lms-muc:',
        'connectiontimeout' => 3,
    ];
    $existing = $cache->get_all_stores()[$name] ?? null;
    if ($existing === null) {
        $cache->add_store_instance($name, 'redis', $configuration);
    } else if ($existing['plugin'] !== 'redis') {
        throw new RuntimeException('The production cache store name is already in use.');
    } else if ($existing['configuration'] !== $configuration) {
        $cache->edit_store_instance($name, 'redis', $configuration);
    }
    $mappings = [];
    foreach ($cache->get_mode_mappings() as $mapping) {
        $mappings[$mapping['mode']][] = $mapping['store'];
    }
    if (($mappings[store::MODE_APPLICATION] ?? []) !== [$name]) {
        $mappings[store::MODE_APPLICATION] = [$name];
        $cache->set_mode_mappings($mappings);
    }
} catch (Throwable $error) {
    cli_error('Không áp dụng được cấu hình bảo mật Moodle (' . get_class($error) . ').');
}
