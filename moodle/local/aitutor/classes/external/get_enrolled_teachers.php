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
 * External function local_aitutor_get_enrolled_teachers.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

namespace local_aitutor\external;

use context_course;
use context_system;
use core_external\external_api;
use core_external\external_function_parameters;
use core_external\external_multiple_structure;
use core_external\external_single_structure;
use core_external\external_value;
use invalid_parameter_exception;
use stdClass;

/**
 * Read-only web service returning active enrolled teachers for a course.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
class get_enrolled_teachers extends external_api {
    /**
     * Define input parameters for get_enrolled_teachers.
     *
     * @return external_function_parameters Parameter specification.
     */
    public static function execute_parameters(): external_function_parameters {
        return new external_function_parameters([
            'courseid' => new external_value(PARAM_INT, 'Course ID'),
        ]);
    }

    /**
     * List active enrolled users holding teacher or editingteacher roles in the course.
     *
     * @param int $courseid Course ID.
     * @return array List of teacher records.
     */
    public static function execute(int $courseid): array {
        $params = self::validate_parameters(self::execute_parameters(), [
            'courseid' => $courseid,
        ]);

        $systemcontext = context_system::instance();
        self::validate_context($systemcontext);
        require_capability('local/aitutor:manage', $systemcontext);

        if ($params['courseid'] <= 0) {
            throw new invalid_parameter_exception('Invalid course ID.');
        }

        return self::for_course(get_course($params['courseid']));
    }

    /**
     * Find active course teachers for internal notification delivery.
     *
     * @param stdClass $course Moodle course.
     * @return array List of teacher records.
     */
    public static function for_course(stdClass $course): array {
        global $CFG, $DB;
        require_once($CFG->libdir . '/enrollib.php');

        $coursecontext = context_course::instance($course->id);

        $teacherroles = $DB->get_records_select(
            'role',
            "shortname IN ('editingteacher', 'teacher') OR archetype IN ('editingteacher', 'teacher')"
        );
        if (empty($teacherroles)) {
            return [];
        }

        $enrolledusers = get_enrolled_users(
            $coursecontext,
            '',
            0,
            'u.*',
            'u.id ASC',
            0,
            0,
            true
        );

        $teachers = [];
        foreach ($enrolledusers as $user) {
            if ($user->suspended) {
                continue;
            }
            $assignments = get_user_roles($coursecontext, (int) $user->id, true);
            $matchedroles = [];
            foreach ($assignments as $assignment) {
                $roleid = (int) $assignment->roleid;
                if (isset($teacherroles[$roleid])) {
                    $shortname = (string) $teacherroles[$roleid]->shortname;
                    $matchedroles[$shortname] = $shortname;
                }
            }
            if (!empty($matchedroles)) {
                $roleshortnames = array_values($matchedroles);
                sort($roleshortnames);
                $teachers[] = [
                    'userid' => (int) $user->id,
                    'fullname' => fullname($user),
                    'email' => (string) $user->email,
                    'roles' => $roleshortnames,
                ];
            }
        }

        return $teachers;
    }

    /**
     * Define return structure for get_enrolled_teachers.
     *
     * @return external_multiple_structure Return specification.
     */
    public static function execute_returns(): external_multiple_structure {
        return new external_multiple_structure(
            new external_single_structure([
                'userid' => new external_value(
                    PARAM_INT,
                    'Teacher user ID',
                    VALUE_REQUIRED,
                    null,
                    NULL_NOT_ALLOWED
                ),
                'fullname' => new external_value(
                    PARAM_TEXT,
                    'Teacher full name',
                    VALUE_REQUIRED,
                    null,
                    NULL_NOT_ALLOWED
                ),
                'email' => new external_value(
                    PARAM_RAW,
                    'Teacher email address',
                    VALUE_REQUIRED,
                    null,
                    NULL_NOT_ALLOWED
                ),
                'roles' => new external_multiple_structure(
                    new external_value(
                        PARAM_ALPHANUMEXT,
                        'Teacher role shortname',
                        VALUE_REQUIRED,
                        null,
                        NULL_NOT_ALLOWED
                    ),
                    'Assigned teacher role shortnames in the course'
                ),
            ]),
            'Active enrolled teachers for the course'
        );
    }
}
