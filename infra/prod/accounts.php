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
 * Create and enrol accounts prepared by the production roster importer.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

define('CLI_SCRIPT', true);
define('NO_DEBUG_DISPLAY', true);

require('/var/www/html/config.php');
require_once($CFG->libdir . '/clilib.php');
require_once($CFG->dirroot . '/user/lib.php');

try {
    $role = $_SERVER['argv'][1] ?? '';
    $shortname = $_SERVER['argv'][2] ?? '';
    if (!in_array($role, ['student', 'teacher'], true) || $shortname === '') {
        throw new InvalidArgumentException('Invalid course or role.');
    }

    \core\session\manager::set_user(get_admin());
    $course = $DB->get_record('course', ['shortname' => $shortname], '*', MUST_EXIST);
    if ((int) $course->id === SITEID || !enrol_is_enabled('manual')) {
        throw new RuntimeException('Course does not support manual enrolment.');
    }
    $manual = enrol_get_plugin('manual');
    $roleid = $DB->get_field('role', 'id', ['shortname' => $role], MUST_EXIST);
    $rows = json_decode(stream_get_contents(STDIN), true, 512, JSON_THROW_ON_ERROR);
    $transaction = $DB->start_delegated_transaction();
    $instance = $DB->get_record(
        'enrol',
        ['courseid' => $course->id, 'enrol' => 'manual', 'status' => ENROL_INSTANCE_ENABLED],
        '*',
        MUST_EXIST,
    );
    $usable = [];
    foreach ($rows as $row) {
        $lookup = ['username' => $row['username'], 'mnethostid' => $CFG->mnet_localhost_id];
        $user = $DB->get_record('user', $lookup);
        if (!$user) {
            if ($DB->record_exists('user', ['idnumber' => $row['idnumber']])) {
                throw new RuntimeException('Managed account was renamed.');
            }
            if (!check_password_policy($row['password'], $message) || !validate_email($row['email'])) {
                throw new InvalidArgumentException('Invalid new account fields.');
            }
            $userid = user_create_user((object) ($lookup + [
                'idnumber' => $row['idnumber'],
                'firstname' => $row['firstname'],
                'lastname' => $row['lastname'],
                'department' => $row['class'],
                'email' => $row['email'],
                'emailstop' => (int) str_ends_with($row['email'], '@example.invalid'),
                'password' => $row['password'],
                'auth' => 'manual',
                'confirmed' => 1,
                'lang' => 'vi',
            ]));
            set_user_preference('auth_forcepasswordchange', 1, $userid);
            $usable[] = true;
        } else {
            if (
                $user->idnumber !== $row['idnumber'] || $user->deleted || $user->suspended || $user->auth !== 'manual'
            ) {
                throw new RuntimeException('Account cannot be reused.');
            }
            $userid = $user->id;
            $usable[] = (bool) get_user_preferences('auth_forcepasswordchange', 0, $user)
                && validate_internal_user_password($user, $row['password']);
        }
        $manual->enrol_user($instance, $userid, $roleid, status: ENROL_USER_ACTIVE);
    }
    $transaction->allow_commit();
    // The caller receives only a list of booleans for its private CSV.
    echo json_encode($usable, JSON_THROW_ON_ERROR) . PHP_EOL;
} catch (Throwable $error) {
    // Never emit exception messages or traces that may contain account data.
    cli_error('Không ghi danh được tài khoản. Kiểm tra khoá, ghi danh thủ công và danh sách.');
}
