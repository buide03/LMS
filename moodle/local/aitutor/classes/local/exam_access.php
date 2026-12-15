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
 * Server-side exam access checks for Tutor.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

namespace local_aitutor\local;

use mod_quiz\quiz_attempt;
use mod_quiz\quiz_settings;

/**
 * Resolve registered exams and non-preview attempts.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
final class exam_access {
    /**
     * Check whether a course module is registered as an exam.
     *
     * @param int $cmid Course module ID.
     * @return bool
     */
    public static function is_exam(int $cmid): bool {
        global $DB;

        return $DB->record_exists('local_aitutor_exam', ['cmid' => $cmid]);
    }

    /**
     * Check whether a learner has an in-progress exam in the course.
     *
     * @param int $courseid Course ID.
     * @param int $userid Learner ID.
     * @return bool
     */
    public static function is_active(int $courseid, int $userid): bool {
        global $DB;

        $sql = "SELECT 1
                  FROM {local_aitutor_exam} exam
                  JOIN {course_modules} cm ON cm.id = exam.cmid AND cm.course = exam.courseid
                  JOIN {quiz_attempts} qa ON qa.quiz = cm.instance
                 WHERE exam.courseid = :courseid AND cm.deletioninprogress = 0
                   AND qa.userid = :userid AND qa.preview = 0 AND qa.state = :state";
        return $DB->record_exists_sql($sql, [
            'courseid' => $courseid,
            'userid' => $userid,
            'state' => quiz_attempt::IN_PROGRESS,
        ]);
    }

    /**
     * Check the exam close time for a learner, including Moodle user and group overrides.
     *
     * @param int $quizid Quiz instance ID.
     * @param int $userid Learner ID.
     * @param int $now Current Unix timestamp.
     * @return bool Whether the exam has a close time that has passed.
     */
    public static function is_closed(int $quizid, int $userid, int $now): bool {
        global $CFG;

        require_once($CFG->dirroot . '/mod/quiz/locallib.php');
        $close = (int) quiz_settings::create($quizid, $userid)->get_quiz()->timeclose;
        return $close > 0 && $close <= $now;
    }
}
