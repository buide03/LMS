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
 * External function local_aitutor_get_course_activity.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    https://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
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
use local_aitutor\local\question_kcs;
use moodle_exception;

/**
 * Read course-scoped enrolments and activity without question or response text.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    https://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
final class get_course_activity extends external_api {
    /**
     * Describe parameters for execute().
     *
     * @return external_function_parameters Course and inclusive lower time bound.
     */
    public static function execute_parameters(): external_function_parameters {
        return new external_function_parameters([
            'courseid' => new external_value(PARAM_INT, 'Course ID'),
            'since' => new external_value(PARAM_INT, 'Inclusive lower bound as a Unix timestamp'),
        ]);
    }

    /**
     * Return course enrolments, activities, and a standard log watermark.
     *
     * @param int $courseid Course ID.
     * @param int $since Inclusive lower time bound as a Unix timestamp.
     * @return array Course enrolments, activities, and a standard log watermark.
     */
    public static function execute(int $courseid, int $since): array {
        global $CFG, $DB;
        require_once($CFG->libdir . '/enrollib.php');

        $params = self::validate_parameters(self::execute_parameters(), ['courseid' => $courseid, 'since' => $since]);
        $systemcontext = context_system::instance();
        self::validate_context($systemcontext);
        require_capability('local/aitutor:manage', $systemcontext);
        $now = time();
        if ($params['courseid'] <= SITEID || $params['since'] < 0 || $params['since'] > $now + 120) {
            throw new invalid_parameter_exception('Invalid course or lower time bound.');
        }

        $course = get_course($params['courseid']);
        $context = context_course::instance($course->id);
        $students = self::students($context);
        $modules = self::modules((int) $course->id);
        $stores = explode(',', (string) get_config('tool_log', 'enabled_stores'));
        if (!in_array('logstore_standard', $stores, true)) {
            throw new moodle_exception('error_analytics_log_unavailable', 'local_aitutor');
        }
        $latestlog = $DB->get_field_sql('SELECT MAX(timecreated) FROM {logstore_standard_log}');
        return [
            'courseid' => (int) $course->id,
            'since' => $since,
            'observed_at' => $now,
            'latest_log_at' => (int) $latestlog,
            'enrolled_count' => count($students),
            'enrolments' => array_values($students),
            'modules' => array_values($modules),
            'quiz_attempts' => self::attempts((int) $course->id, $since, $students, $modules),
            'book_views' => self::book_views((int) $course->id, $since, $students, $modules),
            'completions' => self::completions($since, $students, $modules),
        ];
    }

    /**
     * Return active course students indexed by user ID.
     *
     * @param context_course $context Course context.
     * @return array Active course students indexed by user ID.
     */
    private static function students(context_course $context): array {
        global $DB;
        $studentroles = $DB->get_records_select('role', "shortname = 'student' OR archetype = 'student'");
        $users = get_enrolled_users($context, '', 0, 'u.*', 'u.id ASC', 0, 0, true);
        $lastaccess = $DB->get_records('user_lastaccess', ['courseid' => $context->instanceid], '', 'userid, timeaccess');
        $now = time();
        $sql = "SELECT ue.userid, MIN(CASE WHEN ue.timestart = 0 THEN ue.timecreated ELSE ue.timestart END) AS enrolled_at
                  FROM {user_enrolments} ue
                  JOIN {enrol} e ON e.id = ue.enrolid
                 WHERE e.courseid = :courseid AND e.status = 0 AND ue.status = 0
                   AND ue.timestart <= :startnow AND (ue.timeend = 0 OR ue.timeend > :endnow)
              GROUP BY ue.userid";
        $starts = $DB->get_records_sql($sql, ['courseid' => $context->instanceid, 'startnow' => $now, 'endnow' => $now]);
        $students = [];
        foreach ($users as $user) {
            if ($user->suspended || $user->deleted) {
                continue;
            }
            foreach (get_user_roles($context, $user->id, false) as $assignment) {
                if (isset($studentroles[$assignment->roleid])) {
                    $students[$user->id] = [
                        'userid' => (int) $user->id,
                        'fullname' => fullname($user),
                        'enrolled_at' => (int) ($starts[$user->id]->enrolled_at ?? 0),
                        'last_access' => (int) ($lastaccess[$user->id]->timeaccess ?? 0),
                    ];
                    break;
                }
            }
        }
        return $students;
    }

    /**
     * Return visible Book and Quiz metadata indexed by course module ID.
     *
     * @param int $courseid Course ID.
     * @return array Visible Book and Quiz metadata indexed by course module ID.
     */
    private static function modules(int $courseid): array {
        global $DB;
        $sql = "SELECT cm.id, m.name, cm.instance, cm.completion, lm.lessonid
                  FROM {course_modules} cm
                  JOIN {modules} m ON m.id = cm.module
             LEFT JOIN {local_aitutor_lesson_map} lm ON lm.cmid = cm.id AND lm.anchor = :root
                 WHERE cm.course = :courseid AND cm.deletioninprogress = 0 AND cm.visible = 1
                   AND m.name IN ('book', 'quiz')
              ORDER BY cm.id";
        $modules = [];
        foreach ($DB->get_records_sql($sql, ['courseid' => $courseid, 'root' => '']) as $cm) {
            $chapters = $cm->name === 'book'
                ? $DB->get_fieldset_select('book_chapters', 'id', 'bookid = ? AND hidden = 0', [$cm->instance])
                : [];
            $modules[$cm->id] = [
                'cmid' => (int) $cm->id,
                'instance' => (int) $cm->instance,
                'kind' => $cm->name,
                'lesson_id' => $cm->lessonid,
                'chapter_ids' => array_map('intval', $chapters),
                'completion_enabled' => (bool) $cm->completion,
            ];
        }
        return $modules;
    }

    /**
     * Return non-preview quiz attempts for current students.
     *
     * @param int $courseid Course ID.
     * @param int $since Inclusive lower time bound.
     * @param array $students Active students indexed by user ID.
     * @param array $modules Course modules indexed by course module ID.
     * @return array Non-preview quiz attempts for current students.
     */
    private static function attempts(int $courseid, int $since, array $students, array $modules): array {
        global $DB;
        $quizzes = array_column(array_filter($modules, fn($module) => $module['kind'] === 'quiz'), 'cmid', 'instance');
        $sql = "SELECT a.id, a.userid, a.quiz, a.state, a.timefinish, a.timemodified, a.uniqueid
                  FROM {quiz_attempts} a
                  JOIN {quiz} q ON q.id = a.quiz
                 WHERE q.course = :courseid AND a.preview = 0
                   AND ((a.state = :statefinished AND a.timefinish >= :finished)
                    OR (a.state <> :stateunfinished AND a.timemodified >= :modified))
              ORDER BY a.id";
        $rows = $DB->get_records_sql($sql, [
            'courseid' => $courseid,
            'statefinished' => 'finished',
            'stateunfinished' => 'finished',
            'finished' => $since,
            'modified' => $since,
        ]);
        $attempts = [];
        foreach ($rows as $row) {
            if (!isset($students[$row->userid], $quizzes[$row->quiz])) {
                continue;
            }
            $finished = $row->state === 'finished';
            $attempts[] = [
                'id' => (int) $row->id,
                'userid' => (int) $row->userid,
                'cmid' => $quizzes[$row->quiz],
                'finished' => $finished,
                'at' => (int) ($finished ? $row->timefinish : $row->timemodified),
                'questions' => $finished ? self::grades($courseid, (int) $row->uniqueid) : [],
            ];
        }
        return $attempts;
    }

    /**
     * Return latest non-null grades and KC mappings for the attempt slots.
     *
     * @param int $courseid Course ID.
     * @param int $usageid Question usage ID.
     * @return array Latest non-null grades and KC mappings for the attempt slots.
     */
    private static function grades(int $courseid, int $usageid): array {
        global $DB;
        $sql = "SELECT qa.id, qa.questionid, s.fraction
                  FROM {question_attempts} qa
                  JOIN {question_attempt_steps} s ON s.questionattemptid = qa.id
                 WHERE qa.questionusageid = :usageid AND s.fraction IS NOT NULL
                   AND NOT EXISTS (
                       SELECT 1
                         FROM {question_attempt_steps} newer
                        WHERE newer.questionattemptid = qa.id AND newer.fraction IS NOT NULL
                          AND newer.sequencenumber > s.sequencenumber
                   )
              ORDER BY qa.slot";
        $grades = [];
        foreach ($DB->get_records_sql($sql, ['usageid' => $usageid]) as $row) {
            $grades[] = [
                'questionid' => (int) $row->questionid,
                'fraction' => (float) $row->fraction,
                'kc_codes' => question_kcs::for_question($courseid, (int) $row->questionid),
            ];
        }
        return $grades;
    }

    /**
     * Return Book module and chapter views for current students.
     *
     * @param int $courseid Course ID.
     * @param int $since Inclusive lower time bound.
     * @param array $students Active students indexed by user ID.
     * @param array $modules Course modules indexed by course module ID.
     * @return array Book module and chapter views for current students.
     */
    private static function book_views(int $courseid, int $since, array $students, array $modules): array {
        global $DB;
        $rows = $DB->get_records_select(
            'logstore_standard_log',
            'courseid = :courseid AND timecreated >= :since AND eventname IN (:bookview, :chapterview)',
            [
                'courseid' => $courseid,
                'since' => $since,
                'bookview' => '\mod_book\event\course_module_viewed',
                'chapterview' => '\mod_book\event\chapter_viewed',
            ],
            'id ASC',
            'id, userid, contextinstanceid, objectid, objecttable, timecreated'
        );
        $views = [];
        foreach ($rows as $row) {
            $module = $modules[$row->contextinstanceid] ?? null;
            if (isset($students[$row->userid]) && $module && $module['kind'] === 'book') {
                $chapter = $row->objecttable === 'book_chapters' ? (int) $row->objectid : null;
                if ($chapter === null || in_array($chapter, $module['chapter_ids'], true)) {
                    $views[] = [
                        'userid' => (int) $row->userid,
                        'cmid' => $module['cmid'],
                        'chapter_id' => $chapter,
                        'at' => (int) $row->timecreated,
                    ];
                }
            }
        }
        return $views;
    }

    /**
     * Return latest completion state per student and tracked course module.
     *
     * @param int $since Inclusive lower time bound.
     * @param array $students Active students indexed by user ID.
     * @param array $modules Course modules indexed by course module ID.
     * @return array Latest completion state per student and tracked course module.
     */
    private static function completions(int $since, array $students, array $modules): array {
        global $DB;
        $ids = array_keys(array_filter($modules, fn($module) => $module['completion_enabled']));
        if (!$ids || !$students) {
            return [];
        }
        [$insql, $parameters] = $DB->get_in_or_equal($ids, SQL_PARAMS_NAMED, 'cmid');
        // Include completions before since, plus recent resets, for the cumulative completion percentage.
        $rows = $DB->get_records_select(
            'course_modules_completion',
            "coursemoduleid $insql AND (completionstate <> 0 OR timemodified >= :since)",
            $parameters + ['since' => $since]
        );
        $completions = [];
        foreach ($rows as $row) {
            if (isset($students[$row->userid])) {
                $completions[] = [
                    'userid' => (int) $row->userid,
                    'cmid' => (int) $row->coursemoduleid,
                    'state' => (int) $row->completionstate,
                    'at' => (int) $row->timemodified,
                ];
            }
        }
        return $completions;
    }

    /**
     * Describe return structure for execute().
     *
     * @return external_single_structure The analytics snapshot contract.
     */
    public static function execute_returns(): external_single_structure {
        $event = [
            'userid' => new external_value(PARAM_INT, 'Student ID'),
            'cmid' => new external_value(PARAM_INT, 'Course module ID'),
            'at' => new external_value(PARAM_INT, 'Activity time as a Unix timestamp'),
        ];
        return new external_single_structure([
            'courseid' => new external_value(PARAM_INT, 'Course ID'),
            'since' => new external_value(PARAM_INT, 'Requested lower time bound'),
            'observed_at' => new external_value(PARAM_INT, 'Server snapshot time'),
            'latest_log_at' => new external_value(PARAM_INT, 'Most recent standard log timestamp, or zero'),
            'enrolled_count' => new external_value(PARAM_INT, 'Number of active students'),
            'enrolments' => self::records([
                'userid' => new external_value(PARAM_INT, 'Student ID'),
                'fullname' => new external_value(PARAM_TEXT, 'Student display name'),
                'enrolled_at' => new external_value(PARAM_INT, 'Earliest active course enrolment'),
                'last_access' => new external_value(PARAM_INT, 'Latest access to the course, or zero'),
            ]),
            'modules' => self::records([
                'cmid' => new external_value(PARAM_INT, 'Course module ID'),
                'instance' => new external_value(PARAM_INT, 'Activity instance ID'),
                'kind' => new external_value(PARAM_ALPHA, 'Book or quiz'),
                'lesson_id' => new external_value(PARAM_TEXT, 'Mapped lesson ID', VALUE_REQUIRED, null, NULL_ALLOWED),
                'chapter_ids' => new external_multiple_structure(new external_value(PARAM_INT, 'Visible chapter ID')),
                'completion_enabled' => new external_value(PARAM_BOOL, 'Completion tracking enabled'),
            ]),
            'quiz_attempts' => self::records($event + [
                'id' => new external_value(PARAM_INT, 'Quiz attempt ID'),
                'finished' => new external_value(PARAM_BOOL, 'Attempt submitted'),
                'questions' => self::records([
                    'questionid' => new external_value(PARAM_INT, 'Question ID'),
                    'fraction' => new external_value(PARAM_FLOAT, 'Graded fraction'),
                    'kc_codes' => new external_multiple_structure(new external_value(PARAM_TEXT, 'KC code')),
                ]),
            ]),
            'book_views' => self::records($event + [
                'chapter_id' => new external_value(PARAM_INT, 'Book chapter ID', VALUE_REQUIRED, null, NULL_ALLOWED),
            ]),
            'completions' => self::records($event + ['state' => new external_value(PARAM_INT, 'Completion state')]),
        ]);
    }

    /**
     * Wrap field definitions in a multiple structure.
     *
     * @param array $fields Structure field definitions.
     * @return external_multiple_structure An array of rows with the given fields.
     */
    private static function records(array $fields): external_multiple_structure {
        return new external_multiple_structure(new external_single_structure($fields));
    }
}
