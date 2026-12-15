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
 * Create or update a registered exam from the course question bank.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

namespace local_aitutor\local;

use core\lock\lock_config;
use core_text;
use InvalidArgumentException;
use mod_quiz\question\display_options;
use mod_quiz\quiz_settings;
use moodle_exception;
use RuntimeException;
use stdClass;
use Throwable;

/**
 * Manage a course's exams by their CLI name.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
final class exam_builder {
    /**
     * Create or update an exam and return its course module ID.
     *
     * @param int $courseid Existing course ID.
     * @param string $name Stable exam name within this course.
     * @param int $perchapter Number of random questions per chapter.
     * @param int $timelimit Time limit in minutes.
     * @param int|null $open Unix opening time, zero to clear or null to preserve.
     * @param int|null $close Unix closing time, zero to clear or null to preserve.
     * @param int $attempts Number of attempts allowed.
     * @param bool $includeessay Allow essays in each chapter's pool.
     * @return int Registered course module ID.
     */
    public static function run(
        int $courseid,
        string $name,
        int $perchapter,
        int $timelimit,
        ?int $open = null,
        ?int $close = null,
        int $attempts = 1,
        bool $includeessay = false,
    ): int {
        global $CFG, $DB;

        require_once($CFG->dirroot . '/course/lib.php');
        require_once($CFG->dirroot . '/mod/quiz/locallib.php');
        $course = $DB->get_record('course', ['id' => $courseid]);
        $name = trim($name);
        if (!$course || $courseid === SITEID || $name === '' || core_text::strlen($name) > 255) {
            throw new InvalidArgumentException('Khoá học hoặc tên đề kiểm tra không hợp lệ.');
        }
        if ($perchapter < 1 || $timelimit < 1 || $timelimit > intdiv(2147483647, 60) || $attempts < 1) {
            throw new InvalidArgumentException('Số câu, thời gian làm bài hoặc số lần làm không hợp lệ.');
        }

        // Share the importer lock so question versions cannot change while building the exam.
        $lock = lock_config::get_lock_factory('local_aitutor_import')->get_lock("course:{$courseid}", 10);
        if (!$lock) {
            throw new RuntimeException("Khoá học {$courseid} đang được cập nhật.");
        }
        try {
            $idnumber = 'aitutor-exam-' . hash('sha256', $name);
            $cm = $DB->get_record('course_modules', ['course' => $courseid, 'idnumber' => $idnumber]);
            if ($cm && ($cm->deletioninprogress || !exam_access::is_exam((int) $cm->id))) {
                throw new moodle_exception('error_exam_id_in_use', 'local_aitutor');
            }
            $quiz = $cm ? $DB->get_record('quiz', ['id' => $cm->instance, 'course' => $courseid], '*', MUST_EXIST) : null;
            $open ??= (int) ($quiz->timeopen ?? 0);
            $close ??= (int) ($quiz->timeclose ?? 0);
            if ($open < 0 || $close < 0 || ($close && $close <= $open)) {
                throw new moodle_exception('error_exam_invalid_dates', 'local_aitutor');
            }

            $pools = exam_question_pool::validate($courseid, $perchapter, $includeessay);
            $ownstransaction = !$DB->is_transaction_started();
            $transaction = $DB->start_delegated_transaction();
            try {
                $filters = exam_question_pool::filters($courseid, $pools);
                $settings = [
                    'name' => $name,
                    'timeopen' => $open,
                    'timeclose' => $close,
                    'timelimit' => $timelimit * 60,
                    'attempts' => $attempts,
                    'preferredbehaviour' => 'deferredfeedback',
                    'overduehandling' => 'autosubmit',
                    'graceperiod' => 0,
                    'navmethod' => 'free',
                    'shuffleanswers' => 1,
                    'questionsperpage' => 1,
                    'canredoquestions' => 0,
                    'attemptonlast' => 0,
                    'allowofflineattempts' => 0,
                ];
                $section = self::section($course);
                if (!$cm) {
                    $cmid = self::create($courseid, $section, $idnumber, $settings);
                    $cm = get_coursemodule_from_id('quiz', $cmid, $courseid, false, MUST_EXIST);
                    $quiz = $DB->get_record('quiz', ['id' => $cm->instance], '*', MUST_EXIST);
                } else if ((int) $cm->section !== (int) $section->id) {
                    moveto_module($cm, $section);
                }
                self::sync_slots((int) $quiz->id, $filters, $perchapter);
                self::update_settings($quiz, $settings);

                $transaction->allow_commit();
            } catch (Throwable $error) {
                try {
                    if (!$transaction->is_disposed() && $DB->is_transaction_started()) {
                        $transaction->rollback($error);
                    }
                } finally {
                    // A Moodle API may have thrown with its own delegated transaction still open.
                    if ($ownstransaction && $DB->is_transaction_started()) {
                        abort_all_db_transactions();
                    }
                    rebuild_course_cache($courseid, true);
                }
                throw $error;
            }
            rebuild_course_cache($courseid, true);
            return (int) $cm->id;
        } catch (Throwable $error) {
            if ($error instanceof moodle_exception && $error->module === 'local_aitutor') {
                throw $error;
            }
            throw new moodle_exception('error_exam_build', 'local_aitutor', '', null, $error->getMessage());
        } finally {
            $lock->release();
        }
    }

    /**
     * Create or move the exam section to the end of the course.
     *
     * @param stdClass $course Target course.
     * @return stdClass Course section.
     */
    private static function section(stdClass $course): stdClass {
        global $DB;

        $sectionname = get_string_manager()->get_string('exam_section', 'local_aitutor', null, 'vi');
        $sections = $DB->get_records(
            'course_sections',
            ['course' => $course->id, 'name' => $sectionname, 'component' => null],
            'id ASC',
            '*',
            0,
            1
        );
        $section = reset($sections);
        if (!$section) {
            $section = course_create_section($course);
            course_update_section($course, $section, ['name' => $sectionname]);
        } else {
            $lastsection = (int) $DB->get_field_sql(
                'SELECT MAX(section) FROM {course_sections} WHERE course = ? AND component IS NULL',
                [$course->id]
            );
            if ((int) $section->section !== $lastsection) {
                move_section_to($course, $section->section, $lastsection, true);
                $section = $DB->get_record('course_sections', ['id' => $section->id], '*', MUST_EXIST);
            }
        }
        rebuild_course_cache($course->id, true);
        return $section;
    }

    /**
     * Create the quiz in the exam section and register it before publishing.
     *
     * @param int $courseid Target course.
     * @param stdClass $section Exam section.
     * @param string $idnumber Stable module identifier.
     * @param array $settings Quiz settings controlled by the CLI.
     * @return int Course module ID.
     */
    private static function create(int $courseid, stdClass $section, string $idnumber, array $settings): int {
        global $DB;

        $module = create_module((object) ($settings + [
            'modulename' => 'quiz',
            'course' => $courseid,
            'section' => $section->section,
            'visible' => 1,
            'cmidnumber' => $idnumber,
            'introeditor' => ['text' => '', 'format' => FORMAT_HTML, 'itemid' => 0],
            'grade' => 10,
            'sumgrades' => 0,
            'decimalpoints' => 2,
            'questiondecimalpoints' => -1,
            'grademethod' => QUIZ_GRADEHIGHEST,
            'quizpassword' => '',
            'subnet' => '',
            'browsersecurity' => '',
            'attemptclosed' => 1,
            'correctnessclosed' => 1,
            'maxmarksclosed' => 1,
            'marksclosed' => 1,
            'specificfeedbackclosed' => 1,
            'generalfeedbackclosed' => 1,
            'rightanswerclosed' => 1,
            'overallfeedbackclosed' => 1,
        ]));
        $DB->insert_record('local_aitutor_exam', [
            'cmid' => $module->coursemodule,
            'courseid' => $courseid,
            'created' => time(),
        ]);
        return (int) $module->coursemodule;
    }

    /**
     * Reconcile random slots before real attempts exist, preserving the unchanged prefix.
     *
     * @param int $quizid Quiz instance ID.
     * @param array $filters Random filters in chapter order.
     * @param int $perchapter Number of slots for each filter.
     */
    private static function sync_slots(int $quizid, array $filters, int $perchapter): void {
        global $DB;

        $sql = "SELECT s.slot, r.filtercondition
                  FROM {quiz_slots} s
             LEFT JOIN {question_set_references} r
                    ON r.itemid = s.id AND r.component = 'mod_quiz' AND r.questionarea = 'slot'
                 WHERE s.quizid = :quizid
              ORDER BY s.slot";
        $slots = $DB->get_records_sql($sql, ['quizid' => $quizid]);
        $desiredcount = count($filters) * $perchapter;
        $prefix = 0;
        foreach ($slots as $slot) {
            if (
                $prefix >= $desiredcount
                || json_decode($slot->filtercondition ?? '', true) !== $filters[intdiv($prefix, $perchapter)]
            ) {
                break;
            }
            $prefix++;
        }
        $changed = $prefix !== count($slots) || $prefix !== $desiredcount;
        $settings = quiz_settings::create($quizid);
        if ($changed) {
            if (quiz_has_attempts($quizid)) {
                throw new moodle_exception('error_exam_has_attempts', 'local_aitutor');
            }
            quiz_delete_previews($settings->get_quiz());
            foreach (array_reverse(array_slice(array_keys($slots), $prefix)) as $slot) {
                quiz_settings::create($quizid)->get_structure()->remove_slot($slot);
            }
            for ($index = intdiv($prefix, $perchapter); $index < count($filters); $index++) {
                $number = min($perchapter, ($index + 1) * $perchapter - $prefix);
                $settings->get_structure()->add_random_questions(0, $number, $filters[$index]);
            }
            $settings = quiz_settings::create($quizid);
            $settings->get_grade_calculator()->recompute_quiz_sumgrades();
        }
        $section = $DB->get_record('quiz_sections', ['quizid' => $quizid, 'firstslot' => 1], '*', MUST_EXIST);
        if (!$section->shufflequestions) {
            $settings->get_structure()->set_section_shuffle($section->id, true);
        }
    }

    /**
     * Update the managed settings and refresh Moodle calendar, grades and attempt deadlines.
     *
     * @param stdClass $quiz Existing quiz settings.
     * @param array $settings Quiz settings controlled by the CLI.
     */
    private static function update_settings(stdClass $quiz, array $settings): void {
        global $DB;

        $closed = display_options::AFTER_CLOSE;
        $settings['reviewattempt'] = display_options::DURING | $closed;
        $reviewfields = [
            'reviewcorrectness', 'reviewmaxmarks', 'reviewmarks', 'reviewspecificfeedback',
            'reviewgeneralfeedback', 'reviewrightanswer', 'reviewoverallfeedback',
        ];
        $settings += array_fill_keys($reviewfields, $closed);
        $changes = array_diff_assoc($settings, (array) $quiz);
        if (!$changes) {
            return;
        }
        $DB->update_record('quiz', ['id' => $quiz->id, 'timemodified' => time()] + $changes);
        $updated = $DB->get_record('quiz', ['id' => $quiz->id], '*', MUST_EXIST);
        quiz_update_events($updated);
        quiz_grade_item_update($updated);
        if (array_intersect_key($changes, array_flip(['timeclose', 'timelimit', 'graceperiod', 'overduehandling']))) {
            quiz_update_open_attempts(['quizid' => $quiz->id]);
        }
    }
}
