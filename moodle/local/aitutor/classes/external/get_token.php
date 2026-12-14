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
 * External function local_aitutor_get_token.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

namespace local_aitutor\external;

use context_module;
use core\clock;
use core\di;
use core_external\external_api;
use core_external\external_function_parameters;
use core_external\external_single_structure;
use core_external\external_value;
use invalid_parameter_exception;
use local_aitutor\jwt;
use local_aitutor\local\exam_access;
use moodle_exception;
use require_login_exception;

/**
 * Issues a five-minute Tutor JWT for the current Moodle session.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
class get_token extends external_api {
    /**
     * Define the course module parameter.
     *
     * @return external_function_parameters Parameter specification.
     */
    public static function execute_parameters(): external_function_parameters {
        return new external_function_parameters([
            'cmid' => new external_value(PARAM_INT, 'Course module ID'),
        ]);
    }

    /**
     * Issue a token after checking activity access and the Tutor capability.
     *
     * @param int $cmid Course module ID.
     * @return array Signed token, expiration and base agent URL.
     */
    public static function execute(int $cmid): array {
        global $USER;

        $params = self::validate_parameters(self::execute_parameters(), ['cmid' => $cmid]);
        if ($params['cmid'] <= 0) {
            throw new invalid_parameter_exception('Invalid course module ID.');
        }

        [$course, $cm] = get_course_and_cm_from_cmid($params['cmid']);
        $context = context_module::instance($cm->id);
        // The external API calls require_login for this activity without redirecting.
        self::validate_context($context);
        if (isguestuser()) {
            throw new require_login_exception('A user account is required.');
        }
        require_capability('local/aitutor:use', $context);
        if (exam_access::is_exam((int) $cm->id) || exam_access::is_active((int) $course->id, (int) $USER->id)) {
            throw new moodle_exception('error_exam_active', 'local_aitutor');
        }

        $agenturl = trim((string) get_config('local_aitutor', 'agent_url'));
        if (!get_config('local_aitutor', 'enabled') || $agenturl === '') {
            throw new moodle_exception('chat_error', 'local_aitutor');
        }

        $roles = get_user_roles($context);
        $role = reset($roles);
        $roleshortname = $role ? $role->shortname : 'user';
        $now = di::get(clock::class)->time();

        return [
            'token' => jwt::create_token($USER->id, $course->id, $cm->id, $roleshortname, now: $now),
            'expires_at' => $now + jwt::TTL_SECONDS,
            'agent_url' => $agenturl,
        ];
    }

    /**
     * Define the token response.
     *
     * @return external_single_structure Return specification.
     */
    public static function execute_returns(): external_single_structure {
        return new external_single_structure([
            'token' => new external_value(PARAM_RAW, 'Signed Tutor JWT'),
            'expires_at' => new external_value(PARAM_INT, 'Expiration as Unix seconds'),
            'agent_url' => new external_value(PARAM_URL, 'Base agent URL'),
        ]);
    }
}
