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
 * External function local_aitutor_get_reference_solution.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

namespace local_aitutor\external;

use context_system;
use core_external\external_api;
use core_external\external_function_parameters;
use core_external\external_single_structure;
use core_external\external_value;
use invalid_parameter_exception;
use local_aitutor\local\attempt_access;
use local_aitutor\local\exam_access;
use moodle_exception;

/**
 * Return the approved reference for the private Tutor output guard.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
final class get_reference_solution extends external_api {
    /**
     * Define the verified quiz scope required for the reference lookup.
     *
     * @return external_function_parameters
     */
    public static function execute_parameters(): external_function_parameters {
        return new external_function_parameters([
            'attemptid' => new external_value(PARAM_INT, 'Quiz attempt ID'),
            'slot' => new external_value(PARAM_INT, 'Question slot in the attempt'),
            'userid' => new external_value(PARAM_INT, 'Expected attempt owner'),
            'cmid' => new external_value(PARAM_INT, 'Expected quiz course module ID'),
        ]);
    }

    /**
     * Retrieve a reference for an attempt owned by the specified learner.
     *
     * @param int $attemptid Quiz attempt ID.
     * @param int $slot Question slot.
     * @param int $userid Expected attempt owner.
     * @param int $cmid Expected quiz course module ID.
     * @return array Approved reference, or null if unavailable.
     */
    public static function execute(int $attemptid, int $slot, int $userid, int $cmid): array {
        global $DB, $USER;

        $params = self::validate_parameters(self::execute_parameters(), [
            'attemptid' => $attemptid,
            'slot' => $slot,
            'userid' => $userid,
            'cmid' => $cmid,
        ]);
        $context = context_system::instance();
        self::validate_context($context);
        require_capability('local/aitutor:manage', $context);

        $sql = "SELECT 1
                  FROM {external_services_users} su
                  JOIN {external_services} s ON s.id = su.externalserviceid
                 WHERE s.shortname = :service AND s.enabled = 1 AND s.restrictedusers = 1
                   AND su.userid = :caller AND (su.validuntil IS NULL OR su.validuntil = 0 OR su.validuntil > :now)";
        if (!$DB->record_exists_sql($sql, ['service' => 'local_aitutor_service', 'caller' => $USER->id, 'now' => time()])) {
            throw new moodle_exception('error_tutor_scope', 'local_aitutor');
        }
        if ($params['cmid'] <= 0) {
            throw new invalid_parameter_exception('A quiz course module is required.');
        }
        $attempt = attempt_access::verify($params['attemptid'], $params['slot'], $params['userid'], $params['cmid']);
        if (
            exam_access::is_exam((int) $attempt->get_cmid())
            && !exam_access::is_closed((int) $attempt->get_quizid(), (int) $params['userid'], time())
        ) {
            return ['solution' => null];
        }
        $solution = attempt_access::solution($attempt->get_question_attempt($params['slot']), allowgraderinfo: true);
        return ['solution' => $solution];
    }

    /**
     * Define the nullable reference returned to the restricted service.
     *
     * @return external_single_structure
     */
    public static function execute_returns(): external_single_structure {
        return new external_single_structure([
            'solution' => new external_value(PARAM_RAW, 'Approved reference solution', VALUE_REQUIRED, null, NULL_ALLOWED),
        ]);
    }
}
