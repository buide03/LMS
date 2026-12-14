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
// along with Moodle.  If not, see <https://www.gnu.org/licenses/>.

/**
 * Receive a course escalation from the restricted AI Tutor web service.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

namespace local_aitutor\external;

use context_course;
use context_system;
use core\clock;
use core\di;
use core_external\external_api;
use core_external\external_function_parameters;
use core_external\external_single_structure;
use core_external\external_value;
use invalid_parameter_exception;
use local_aitutor\local\escalation;
use moodle_exception;

/**
 * Accept and deliver a teacher notification in the verified course.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
final class notify_teachers extends external_api {
    /**
     * Describe the escalation payload and optional retry metadata.
     *
     * @return external_function_parameters The escalation parameters.
     */
    public static function execute_parameters(): external_function_parameters {
        return new external_function_parameters([
            'courseid' => new external_value(PARAM_INT, 'Course ID'),
            'userid' => new external_value(PARAM_INT, 'Student ID'),
            'reason' => new external_value(PARAM_ALPHANUMEXT, 'Reason code'),
            'urgency' => new external_value(PARAM_ALPHA, 'Urgency code'),
            'summary' => new external_value(PARAM_RAW, 'Redacted summary'),
            'excerpt' => new external_value(PARAM_RAW, 'Redacted student excerpt'),
            'cmid' => new external_value(PARAM_INT, 'Course module ID', VALUE_DEFAULT, 0),
            'requestid' => new external_value(PARAM_ALPHANUM, 'Stable agent request ID', VALUE_DEFAULT, ''),
            'occurredat' => new external_value(PARAM_INT, 'Unix time of the student turn', VALUE_DEFAULT, 0),
            'source' => new external_value(PARAM_ALPHA, 'Report source: guard or tool', VALUE_DEFAULT, 'tool'),
        ]);
    }

    /**
     * Store the escalation and notify the active teachers.
     *
     * @param int $courseid Course ID.
     * @param int $userid Student ID.
     * @param string $reason Reason code.
     * @param string $urgency Requested urgency.
     * @param string $summary Redacted summary.
     * @param string $excerpt Redacted student excerpt.
     * @param int $cmid Course module ID if supplied.
     * @param string $requestid Stable ID used across retries.
     * @param int $occurredat Time of the student turn, or zero for the current time.
     * @param string $source Whether the guard or Tutor tool reported the event.
     * @return array Moodle escalation ID and notification status.
     */
    public static function execute(
        int $courseid,
        int $userid,
        string $reason,
        string $urgency,
        string $summary,
        string $excerpt,
        int $cmid = 0,
        string $requestid = '',
        int $occurredat = 0,
        string $source = 'tool',
    ): array {
        global $DB;

        self::validate_parameters(self::execute_parameters(), compact(
            'courseid',
            'userid',
            'reason',
            'urgency',
            'summary',
            'excerpt',
            'cmid',
            'requestid',
            'occurredat',
            'source',
        ));
        $system = context_system::instance();
        self::validate_context($system);
        require_capability('local/aitutor:manage', $system);
        self::require_service_token();

        $now = di::get(clock::class)->time();
        if (
            $courseid <= SITEID || $userid <= 0 || $cmid < 0
            || !in_array($reason, escalation::REASONS, true)
            || !in_array($urgency, ['normal', 'high'], true)
            || !in_array($source, ['guard', 'tool'], true)
            || trim($summary) === '' || \core_text::strlen($summary) > 500 || \core_text::strlen($excerpt) > 500
            || ($requestid !== '' && !preg_match('/^[a-f0-9]{32}$/D', $requestid))
            || $occurredat < 0 || $occurredat > $now + 60
        ) {
            throw new invalid_parameter_exception('Invalid Tutor escalation payload.');
        }

        $courserecord = get_course($courseid);
        $student = \core_user::get_user($userid, '*', MUST_EXIST);
        if (!is_enrolled(context_course::instance($courseid), $student)) {
            throw new moodle_exception('error_tutor_scope', 'local_aitutor');
        }
        $activitycourse = $cmid ? $DB->get_field('course_modules', 'course', ['id' => $cmid]) : false;
        if ($activitycourse && (int) $activitycourse !== $courseid) {
            throw new moodle_exception('error_tutor_scope', 'local_aitutor');
        }

        $scope = ['courseid' => $courseid, 'userid' => $userid, 'reason' => $reason];
        $lock = escalation::lock_scope((object) $scope);
        try {
            $transaction = $DB->start_delegated_transaction();
            try {
                [$row, $eventid] = escalation::record(
                    $scope,
                    $reason === 'wellbeing_concern' ? 'high' : $urgency,
                    $summary,
                    $excerpt,
                    $activitycourse ? $cmid : 0,
                    $requestid ?: bin2hex(random_bytes(16)),
                    min($occurredat ?: $now, $now),
                    $source,
                    $now,
                );
                $transaction->allow_commit();
            } catch (\Throwable $exception) {
                $transaction->rollback($exception);
            }
            escalation::send_due($row, $courserecord, $student);
            $notified = $eventid <= $row->lastnotifiedevent;
            return [
                'escalation_id' => (int) $row->id,
                'notified' => $notified,
                'retryat' => !$notified && !$row->noticeevent ? (int) $row->notificationdue : 0,
            ];
        } finally {
            $lock->release();
        }
    }

    /**
     * Verify that the presented token belongs to the enabled restricted Tutor service.
     */
    private static function require_service_token(): void {
        global $DB, $USER;

        $token = optional_param('wstoken', '', PARAM_ALPHANUM);
        if (
            $token === ''
            || !$DB->record_exists_sql(
                "SELECT 1
                   FROM {external_tokens} t
                   JOIN {external_services} s ON s.id = t.externalserviceid
                   JOIN {external_services_users} su ON su.externalserviceid = s.id AND su.userid = t.userid
                  WHERE s.shortname = :service AND s.enabled = 1 AND s.restrictedusers = 1
                    AND t.userid = :caller AND t.token = :token AND t.tokentype = :tokentype
                    AND (t.validuntil = 0 OR t.validuntil > :tokennow)
                    AND (su.validuntil IS NULL OR su.validuntil = 0 OR su.validuntil > :usernow)",
                [
                    'service' => 'local_aitutor_service',
                    'caller' => $USER->id,
                    'token' => $token,
                    'tokentype' => EXTERNAL_TOKEN_PERMANENT,
                    'tokennow' => time(),
                    'usernow' => time(),
                ],
            )
        ) {
            throw new moodle_exception('error_tutor_scope', 'local_aitutor');
        }
    }

    /**
     * Describe the Moodle receipt and delivery status.
     *
     * @return external_single_structure The receipt fields.
     */
    public static function execute_returns(): external_single_structure {
        return new external_single_structure([
            'escalation_id' => new external_value(PARAM_INT, 'Moodle escalation ID'),
            'notified' => new external_value(PARAM_BOOL, 'Whether teacher notifications were sent'),
            'retryat' => new external_value(PARAM_INT, 'Unix time when a deferred update becomes eligible, or zero'),
        ]);
    }
}
