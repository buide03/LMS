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
 * Provision a Moodle course and return its ID and service token to the setup script.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

define('CLI_SCRIPT', true);
define('NO_DEBUG_DISPLAY', true);

require('/var/www/html/config.php');
require_once($CFG->dirroot . '/course/lib.php');
require_once($CFG->dirroot . '/lib/clilib.php');
require_once($CFG->dirroot . '/user/lib.php');
require_once($CFG->dirroot . '/webservice/lib.php');

/**
 * Find or create a local demo user.
 *
 * @param string $username Moodle username.
 * @param string $firstname First name in Moodle.
 * @param string $lastname Last name in Moodle.
 * @param string $password Initial password.
 * @return stdClass Moodle user.
 */
function demo_user(string $username, string $firstname, string $lastname, #[\SensitiveParameter] string $password): stdClass {
    global $CFG, $DB;

    $lookup = ['username' => $username, 'mnethostid' => $CFG->mnet_localhost_id];
    $user = $DB->get_record('user', $lookup);
    if (!$user) {
        user_create_user((object) ($lookup + [
            'firstname' => $firstname,
            'lastname' => $lastname,
            'email' => $username . '@example.invalid',
            'password' => $password,
            'auth' => 'manual',
            'confirmed' => 1,
            'lang' => 'vi',
        ]));
        $user = $DB->get_record('user', $lookup, '*', MUST_EXIST);
    }
    return $user;
}

$jwtsecret = getenv('AITUTOR_JWT_SECRET');
$production = in_array('--production', $_SERVER['argv'] ?? [], true);
$studentpassword = getenv('DEMO_STUDENT_PASSWORD');
if (!$jwtsecret || (!$production && !$studentpassword)) {
    cli_error('Thiếu khoá JWT hoặc cấu hình tài khoản demo trong .env.');
}
$courseshortname = getenv($production ? 'LMS_COURSE_SHORTNAME' : 'DEMO_COURSE_SHORTNAME');
if ($courseshortname === false || trim($courseshortname) === '') {
    cli_error('Thiếu mã khoá học.');
}

try {
    \core\session\manager::set_user(get_admin());
    $transaction = $DB->start_delegated_transaction();
    $system = context_system::instance();
    set_config('enablewebservices', 1);
    $protocols = array_filter(explode(',', (string) get_config('core', 'webserviceprotocols')));
    if (!in_array('rest', $protocols, true)) {
        $protocols[] = 'rest';
        set_config('webserviceprotocols', implode(',', $protocols));
    }

    $serviceuser = demo_user('aitutor_service', 'Trợ giảng', 'AI', 'Aa7!' . bin2hex(random_bytes(32)));
    $roleid = $DB->get_field('role', 'id', ['shortname' => 'aitutorservice']);
    if (!$roleid) {
        $roleid = create_role('Dịch vụ Trợ giảng AI', 'aitutorservice', 'Quyền gọi dịch vụ web của trợ giảng.');
    }
    set_role_contextlevels($roleid, [CONTEXT_SYSTEM]);
    $capabilities = ['local/aitutor:manage', 'webservice/rest:use'];
    foreach ($DB->get_records('role_capabilities', ['roleid' => $roleid]) as $assignment) {
        if ((int) $assignment->contextid !== (int) $system->id || !in_array($assignment->capability, $capabilities, true)) {
            unassign_capability($assignment->capability, $roleid, $assignment->contextid);
        }
    }
    foreach ($capabilities as $capability) {
        assign_capability($capability, CAP_ALLOW, $roleid, $system->id, true);
    }
    role_assign($roleid, $serviceuser->id, $system->id);

    $service = $DB->get_record('external_services', ['shortname' => 'local_aitutor_service'], '*', MUST_EXIST);
    $membership = ['externalserviceid' => $service->id, 'userid' => $serviceuser->id];
    if (!$DB->record_exists('external_services_users', $membership)) {
        (new webservice())->add_ws_authorised_user((object) $membership);
    }
    $tokenparams = $membership + ['tokentype' => EXTERNAL_TOKEN_PERMANENT, 'contextid' => $system->id];
    $configuredtoken = $production ? (string) getenv('MOODLE_WS_TOKEN') : '';
    $tokenfilter = '';
    if ($configuredtoken !== '') {
        $tokenparams['token'] = $configuredtoken;
        $tokenfilter = ' AND token = :token';
    }
    $tokens = $DB->get_records_select(
        'external_tokens',
        "externalserviceid = :externalserviceid AND userid = :userid AND tokentype = :tokentype
            AND contextid = :contextid AND validuntil = 0 AND (iprestriction IS NULL OR iprestriction = '')" . $tokenfilter,
        $tokenparams,
        'id ASC',
        'id, token',
        0,
        1,
    );
    $existingtoken = reset($tokens);
    if ($configuredtoken !== '' && !$existingtoken) {
        throw new RuntimeException('Invalid service token');
    }
    $token = $existingtoken
        ? $existingtoken->token
        : \core_external\util::generate_token(EXTERNAL_TOKEN_PERMANENT, $service, $serviceuser->id, $system);

    set_config('enabled', 1, 'local_aitutor');
    set_config('agent_url', rtrim($CFG->wwwroot, '/') . '/agent', 'local_aitutor');
    set_config('jwt_secret', $jwtsecret, 'local_aitutor');
    $studentrole = $DB->get_field('role', 'id', ['shortname' => 'student'], MUST_EXIST);
    assign_capability('local/aitutor:use', CAP_ALLOW, $studentrole, $system->id, true);

    $course = $DB->get_record('course', ['shortname' => $courseshortname]);
    if (!$course) {
        $course = create_course((object) [
            'shortname' => $courseshortname,
            'fullname' => 'Toán THCS – Ôn tập tổng hợp',
            'category' => core_course_category::get_default()->id,
            'format' => 'topics',
            'visible' => 1,
        ]);
    }
    if (!$production) {
        $student = demo_user('demo_student', 'Học sinh', 'Demo', $studentpassword);
        if (!validate_internal_user_password($student, $studentpassword)) {
            user_update_user((object) ['id' => $student->id, 'password' => $studentpassword]);
        }
        $manual = enrol_get_plugin('manual');
        if (!$manual || !enrol_is_enabled('manual')) {
            throw new moodle_exception('enrolnotpermitted', 'enrol_manual');
        }
        $instance = $DB->get_record('enrol', ['courseid' => $course->id, 'enrol' => 'manual']);
        if (!$instance) {
            $instanceid = $manual->add_default_instance($course);
            $instance = $DB->get_record('enrol', ['id' => $instanceid], '*', MUST_EXIST);
        }
        $manual->enrol_user($instance, $student->id, $studentrole, status: ENROL_USER_ACTIVE);
    }
    $transaction->allow_commit();
} catch (Throwable $error) {
    // Exception details can include credential values from Moodle DB operations.
    cli_error('Không cấu hình được dịch vụ hoặc khoá học Moodle (' . get_class($error) . ').');
}

// The shell redirects this output into a private temporary file.
echo $course->id . "\n" . $token . "\n";

