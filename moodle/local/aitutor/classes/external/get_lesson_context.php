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
 * External function local_aitutor_get_lesson_context.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

namespace local_aitutor\external;

use context_system;
use core_external\external_api;
use core_external\external_function_parameters;
use core_external\external_multiple_structure;
use core_external\external_single_structure;
use core_external\external_value;
use invalid_parameter_exception;
use moodle_exception;

/**
 * Read-only web service returning lesson mapping context and sections for a course module.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
class get_lesson_context extends external_api {
    /**
     * Define input parameters for get_lesson_context.
     *
     * @return external_function_parameters Parameter specification.
     */
    public static function execute_parameters(): external_function_parameters {
        return new external_function_parameters([
            'cmid' => new external_value(PARAM_INT, 'Course module ID'),
        ]);
    }

    /**
     * Retrieve lesson context and ordered sections mapped to a course module.
     *
     * @param int $cmid Course module ID.
     * @return array Lesson context payload.
     */
    public static function execute(int $cmid): array {
        global $DB;

        $params = self::validate_parameters(self::execute_parameters(), [
            'cmid' => $cmid,
        ]);

        $systemcontext = context_system::instance();
        self::validate_context($systemcontext);
        require_capability('local/aitutor:manage', $systemcontext);

        if ($params['cmid'] <= 0) {
            throw new invalid_parameter_exception('Invalid course module ID.');
        }

        $records = $DB->get_records(
            'local_aitutor_lesson_map',
            ['cmid' => $params['cmid']],
            'id ASC'
        );
        if (empty($records)) {
            throw new moodle_exception('error_lesson_not_found', 'local_aitutor');
        }

        $first = reset($records);
        $courseid = (int) $first->courseid;
        $lessonid = (string) $first->lessonid;
        $lessontitle = null;
        $sections = [];

        foreach ($records as $record) {
            $anchor = (string) $record->anchor;
            $title = (string) $record->title;
            if ($anchor === '') {
                $lessontitle = $title;
            } else {
                $sections[] = [
                    'anchor' => $anchor,
                    'title' => $title,
                ];
            }
        }

        if ($lessontitle === null) {
            $cm = get_coursemodule_from_id('', $params['cmid'], 0, false, IGNORE_MISSING);
            if ($cm && (string) $cm->name !== '') {
                $lessontitle = (string) $cm->name;
            } else {
                $lessontitle = (string) $first->title;
            }
        }

        return [
            'courseid' => $courseid,
            'cmid' => (int) $params['cmid'],
            'lesson_id' => $lessonid,
            'title' => $lessontitle,
            'sections' => $sections,
        ];
    }

    /**
     * Define return structure for get_lesson_context.
     *
     * @return external_single_structure Return specification.
     */
    public static function execute_returns(): external_single_structure {
        return new external_single_structure([
            'courseid' => new external_value(
                PARAM_INT,
                'Course ID',
                VALUE_REQUIRED,
                null,
                NULL_NOT_ALLOWED
            ),
            'cmid' => new external_value(
                PARAM_INT,
                'Course module ID',
                VALUE_REQUIRED,
                null,
                NULL_NOT_ALLOWED
            ),
            'lesson_id' => new external_value(
                PARAM_TEXT,
                'Lesson identifier',
                VALUE_REQUIRED,
                null,
                NULL_NOT_ALLOWED
            ),
            'title' => new external_value(
                PARAM_TEXT,
                'Lesson title',
                VALUE_REQUIRED,
                null,
                NULL_NOT_ALLOWED
            ),
            'sections' => new external_multiple_structure(
                new external_single_structure([
                    'anchor' => new external_value(
                        PARAM_TEXT,
                        'Section anchor',
                        VALUE_REQUIRED,
                        null,
                        NULL_NOT_ALLOWED
                    ),
                    'title' => new external_value(
                        PARAM_TEXT,
                        'Section title',
                        VALUE_REQUIRED,
                        null,
                        NULL_NOT_ALLOWED
                    ),
                ]),
                'Ordered sections belonging to the lesson'
            ),
        ]);
    }
}
