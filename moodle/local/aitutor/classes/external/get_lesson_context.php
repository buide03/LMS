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
use context_module;
use core_external\external_api;
use core_external\external_function_parameters;
use core_external\external_multiple_structure;
use core_external\external_single_structure;
use core_external\external_value;
use invalid_parameter_exception;
use mod_quiz\quiz_attempt;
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
            'userid' => new external_value(PARAM_INT, 'Learner for Tutor context', VALUE_DEFAULT, 0),
        ]);
    }

    /**
     * Retrieve lesson context and ordered sections mapped to a course module.
     *
     * @param int $cmid Course module ID.
     * @param int $userid Learner for Tutor context, or zero for the basic mapping.
     * @return array Lesson context payload.
     */
    public static function execute(int $cmid, int $userid = 0): array {
        global $DB;

        $params = self::validate_parameters(self::execute_parameters(), [
            'cmid' => $cmid,
            'userid' => $userid,
        ]);

        $systemcontext = context_system::instance();
        self::validate_context($systemcontext);
        require_capability('local/aitutor:manage', $systemcontext);

        if ($params['cmid'] <= 0 || $params['userid'] < 0) {
            throw new invalid_parameter_exception('Invalid course module or user ID.');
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

        $result = [
            'courseid' => $courseid,
            'cmid' => (int) $params['cmid'],
            'lesson_id' => $lessonid,
            'title' => $lessontitle,
            'sections' => $sections,
        ];
        if ($params['userid'] > 0) {
            $result = self::add_tutor_context($result, (int) $params['userid']);
        }
        return $result;
    }

    /**
     * Add learner-visible books in course order and the private RAG exclusion scope.
     *
     * @param array $result Basic mapped lesson.
     * @param int $userid Learner from the verified Tutor token.
     * @return array
     */
    private static function add_tutor_context(array $result, int $userid): array {
        global $DB;

        $course = get_course($result['courseid']);
        $modinfo = get_fast_modinfo($course, $userid);
        $cm = $modinfo->get_cm($result['cmid']);
        if (
            !$cm->uservisible || !in_array($cm->modname, ['book', 'quiz'], true)
            || !has_capability('local/aitutor:use', context_module::instance($cm->id), $userid)
        ) {
            throw new moodle_exception('error_tutor_scope', 'local_aitutor');
        }
        $mappings = $DB->get_records('local_aitutor_lesson_map', ['courseid' => $course->id], 'id ASC');
        $bookmappings = [];
        foreach ($mappings as $record) {
            $bookmappings[$record->cmid][] = $record;
        }
        $books = [];
        $lessonbook = null;
        $cms = $modinfo->get_cms();
        foreach ($modinfo->get_sections() as $section) {
            foreach ($section as $cmid) {
                $book = $cms[$cmid];
                if ($book->modname !== 'book' || !$book->uservisible || empty($bookmappings[$cmid])) {
                    continue;
                }
                $lessonid = $bookmappings[$cmid][0]->lessonid;
                $books[] = ['cmid' => $cmid, 'lesson_id' => $lessonid];
                if ($lessonid === $result['lesson_id'] && $lessonbook === null) {
                    $lessonbook = $cmid;
                }
            }
        }
        if ($cm->modname === 'quiz' && $lessonbook !== null) {
            $result['sections'] = [];
            foreach ($bookmappings[$lessonbook] as $record) {
                if ($record->anchor !== '' && $record->lessonid === $result['lesson_id']) {
                    $result['sections'][] = ['anchor' => $record->anchor, 'title' => $record->title];
                }
            }
        }

        $sql = "SELECT DISTINCT qat.questionid, qbe.idnumber
                  FROM {quiz_attempts} quiza
                  JOIN {quiz} q ON q.id = quiza.quiz
             LEFT JOIN {question_attempts} qat ON qat.questionusageid = quiza.uniqueid
             LEFT JOIN {question_versions} qv ON qv.questionid = qat.questionid
             LEFT JOIN {question_bank_entries} qbe ON qbe.id = qv.questionbankentryid
                 WHERE quiza.userid = :userid AND q.course = :courseid
                   AND quiza.state IN (:inprogress, :overdue)";
        $active = $DB->get_recordset_sql($sql, [
            'userid' => $userid,
            'courseid' => $course->id,
            'inprogress' => quiz_attempt::IN_PROGRESS,
            'overdue' => quiz_attempt::OVERDUE,
        ]);
        $ids = [];
        $unmapped = false;
        foreach ($active as $record) {
            if ($record->questionid !== null) {
                $ids[] = (string) $record->questionid;
            }
            if (trim((string) $record->idnumber) !== '') {
                $ids[] = (string) $record->idnumber;
            } else {
                $unmapped = true;
            }
        }
        $active->close();
        return $result + [
            'course_name' => (string) $course->fullname,
            'module' => $cm->modname,
            'books' => $books,
            'inprogress_question_ids' => array_values(array_unique($ids)),
            'unmapped_active_questions' => $unmapped,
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
            'course_name' => new external_value(PARAM_TEXT, 'Course name', VALUE_OPTIONAL),
            'module' => new external_value(PARAM_ALPHA, 'Activity type', VALUE_OPTIONAL),
            'books' => new external_multiple_structure(
                new external_single_structure([
                    'cmid' => new external_value(PARAM_INT, 'Book course module ID'),
                    'lesson_id' => new external_value(PARAM_TEXT, 'Mapped lesson ID'),
                ]),
                'Visible mapped books in course order',
                VALUE_OPTIONAL
            ),
            'inprogress_question_ids' => new external_multiple_structure(
                new external_value(PARAM_TEXT, 'Moodle question ID or imported idnumber'),
                'Questions in active attempts in this course',
                VALUE_OPTIONAL
            ),
            'unmapped_active_questions' => new external_value(PARAM_BOOL, 'Missing question idnumbers', VALUE_OPTIONAL),
        ]);
    }
}
