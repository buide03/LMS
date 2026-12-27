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
 * Admin settings for local_aitutor.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

defined('MOODLE_INTERNAL') || die();

if ($hassiteconfig) {
    $settings = new admin_settingpage('local_aitutor', get_string('pluginname', 'local_aitutor'));

    $settings->add(new admin_setting_configcheckbox(
        'local_aitutor/enabled',
        get_string('enabled', 'local_aitutor'),
        get_string('enabled_desc', 'local_aitutor'),
        0
    ));

    $settings->add(new admin_setting_configtext(
        'local_aitutor/agent_url',
        get_string('agent_url', 'local_aitutor'),
        get_string('agent_url_desc', 'local_aitutor'),
        'http://localhost/agent',
        PARAM_URL
    ));

    $settings->add(new admin_setting_configpasswordunmask(
        'local_aitutor/jwt_secret',
        get_string('jwt_secret', 'local_aitutor'),
        get_string('jwt_secret_desc', 'local_aitutor'),
        ''
    ));

    $settings->add(new admin_setting_configtext(
        'local_aitutor/phoenix_url',
        get_string('phoenix_url', 'local_aitutor'),
        get_string('phoenix_url_desc', 'local_aitutor'),
        '',
        PARAM_URL
    ));

    $ADMIN->add('localplugins', $settings);

    if (is_siteadmin()) {
        $ADMIN->add('localplugins', new admin_externalpage(
            'local_aitutor_monitor',
            get_string('monitor_title', 'local_aitutor'),
            new moodle_url('/local/aitutor/monitor.php')
        ));
    }
}
