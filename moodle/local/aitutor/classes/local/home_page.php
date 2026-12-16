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
 * Template data for the site home introduction and the learner's "My courses" progress cards.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

namespace local_aitutor\local;

use context_course;
use moodle_url;
use stdClass;

/**
 * Builds the platform introduction and per-course progress shown to learners.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
final class home_page {
    /**
     * Data for the site home introduction.
     *
     * @param stdClass|null $user Logged-in user, or null for visitors.
     * @return array Mustache context.
     */
    public static function intro_context(?stdClass $user): array {
        global $DB;

        $sql = "SELECT m.name, COUNT(cm.id) AS total
                  FROM {course_modules} cm
                  JOIN {modules} m ON m.id = cm.module
                  JOIN {course} c ON c.id = cm.course
             LEFT JOIN {local_aitutor_exam} e ON e.cmid = cm.id
                 WHERE c.id <> :siteid AND c.visible = 1 AND cm.visible = 1 AND cm.deletioninprogress = 0
                   AND m.name IN ('book', 'quiz') AND e.id IS NULL
              GROUP BY m.name";
        $counts = $DB->get_records_sql_menu($sql, ['siteid' => SITEID]);
        $courses = $DB->count_records_select('course', 'id <> :siteid AND visible = 1', ['siteid' => SITEID]);

        $stats = [];
        $values = ['courses' => $courses, 'lessons' => $counts['book'] ?? 0, 'practice' => $counts['quiz'] ?? 0];
        foreach ($values as $key => $value) {
            if ((int) $value > 0) {
                $stats[] = ['value' => (int) $value, 'label' => get_string('home_stat_' . $key, 'local_aitutor')];
            }
        }

        $loggedin = $user !== null && !isguestuser($user);
        return [
            'loggedin' => $loggedin,
            'greeting' => $loggedin ? get_string('home_greeting', 'local_aitutor', $user->firstname) : '',
            'mycoursesurl' => (new moodle_url('/my/courses.php'))->out(false),
            'dashboardurl' => (new moodle_url('/my/'))->out(false),
            'loginurl' => (new moodle_url('/login/index.php'))->out(false),
            'hasstats' => (bool) $stats,
            'stats' => $stats,
        ];
    }

    /**
     * Data for the learner's progress cards, one per course where the user is a student.
     *
     * @param int $userid Learner user ID.
     * @return array|null Mustache context, or null when the user studies no course.
     */
    public static function my_courses_context(int $userid): ?array {
        global $DB;

        $studentroles = $DB->get_records_select_menu(
            'role',
            "shortname = 'student' OR archetype = 'student'",
            null,
            '',
            'id, shortname'
        );
        $cards = [];
        foreach (enrol_get_users_courses($userid, true, 'id, fullname, shortname, visible, summary') as $course) {
            $context = context_course::instance($course->id);
            $isstudent = false;
            foreach (get_user_roles($context, $userid, false) as $assignment) {
                if (isset($studentroles[$assignment->roleid])) {
                    $isstudent = true;
                    break;
                }
            }
            if (!$isstudent || (!$course->visible && !has_capability('moodle/course:viewhiddencourses', $context, $userid))) {
                continue;
            }
            $cards[] = self::course_card($course, course_report::learner_progress((int) $course->id, $userid));
        }
        return $cards ? ['courses' => $cards] : null;
    }

    /**
     * Turn one course and its progress into card data.
     *
     * @param stdClass $course Course record.
     * @param array $progress Output of course_report::learner_progress().
     * @return array Card context.
     */
    private static function course_card(stdClass $course, array $progress): array {
        $courseurl = (new moodle_url('/course/view.php', ['id' => $course->id]))->out(false);
        $image = \core_course\external\course_summary_exporter::get_course_image($course);

        $exam = $progress['exam'];
        $examtext = '';
        if ($exam !== null) {
            $examtext = $exam['status'] === 'finished' && $exam['score_10'] !== null
                ? get_string('mycourses_score', 'local_aitutor', format_float($exam['score_10'], 1, true, true))
                : get_string('report_exam_' . $exam['status'], 'local_aitutor');
        }

        $next = $progress['next'];
        $started = $progress['lessons_done'] > 0 || $progress['chapters_read'] > 0 || $progress['practice_done'] > 0;
        return [
            'id' => (int) $course->id,
            'name' => format_string($course->fullname, true, ['context' => context_course::instance($course->id)]),
            'url' => $courseurl,
            'image' => $image ?: '',
            'hasimage' => (bool) $image,
            'percent' => $progress['percent'],
            'lessons' => get_string('mycourses_lessons', 'local_aitutor', (object) [
                'done' => $progress['lessons_done'],
                'total' => $progress['lessons_total'],
            ]),
            'theory' => $progress['chapters_read'] . '/' . $progress['chapters_total'] . ' '
                . get_string('report_unit_chapters', 'local_aitutor'),
            'practice' => $progress['practice_done'] . '/' . $progress['practice_total'] . ' '
                . get_string('report_unit_quizzes', 'local_aitutor'),
            'hasexam' => $exam !== null,
            'exam' => $examtext,
            'examdone' => $exam !== null && $exam['status'] === 'finished',
            'hasnext' => $next !== null,
            'nexttitle' => $next['title'] ?? '',
            'nexturl' => $next['url'] ?? $courseurl,
            'nextlabel' => get_string($started ? 'mycourses_continue' : 'mycourses_start', 'local_aitutor'),
            'complete' => $next === null,
        ];
    }
}
