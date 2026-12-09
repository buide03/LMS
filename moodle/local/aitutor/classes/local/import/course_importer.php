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
 * Publish an approved export into an existing Moodle course.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

namespace local_aitutor\local\import;

use core\lock\lock_config;
use InvalidArgumentException;
use RuntimeException;
use stdClass;
use Throwable;

/**
 * Import lessons, practice activities and mappings from a book export.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
class course_importer {
    /**
     * Validate or publish a book export and atomically write moodle_map.json.
     *
     * @param int $courseid Existing course ID.
     * @param string $directory Export directory.
     * @param bool $dryrun Only validate the input and return counts.
     * @return array Moodle ID map, or counts of lessons, chapters and questions for a dry run.
     */
    public static function run(int $courseid, string $directory, bool $dryrun = false): array {
        global $CFG, $DB;

        require_once($CFG->dirroot . '/course/lib.php');
        $course = $DB->get_record('course', ['id' => $courseid]);
        if (!$course || $courseid === SITEID) {
            throw new InvalidArgumentException("Khoá học {$courseid} không hợp lệ.");
        }
        $directory = realpath($directory);
        if ($directory === false || !is_dir($directory)) {
            throw new InvalidArgumentException('Thư mục export không hợp lệ.');
        }
        $factory = $dryrun ? null : lock_config::get_lock_factory('local_aitutor_import');
        $courselock = $factory?->get_lock("course:{$courseid}", 10);
        if (!$dryrun && !$courselock) {
            throw new RuntimeException("Khoá học {$courseid} đang được nhập.");
        }
        $exportlock = null;
        try {
            if (!$dryrun) {
                $exportlock = $factory->get_lock('export:' . hash('sha256', $directory), 10) ?: null;
                if (!$exportlock) {
                    throw new RuntimeException("Thư mục {$directory} đang được nhập.");
                }
            }
            $lessons = export_bundle::read($directory);
            $existing = $DB->get_records('local_aitutor_kc', ['courseid' => $courseid]);
            self::validate_kcs($lessons, array_column($existing, null, 'code'));
            if ($dryrun) {
                return [
                    'lessons' => count($lessons),
                    'chapters' => array_sum(array_map('count', array_column($lessons, 'chapters'))),
                    'questions' => array_sum(array_map('count', array_column($lessons, 'questions'))),
                ];
            }

            // Stage the map in the destination directory so it can be renamed after the DB commit.
            $temporary = tempnam($directory, 'moodle-map-');
            if ($temporary === false) {
                throw new RuntimeException("Không tạo được tệp ánh xạ trong {$directory}.");
            }
            try {
                if (dirname($temporary) !== $directory) {
                    throw new RuntimeException("Không ghi được vào thư mục {$directory}.");
                }
                $map = self::publish($course, $lessons, $existing, $temporary);
                if (!rename($temporary, $directory . '/moodle_map.json')) {
                    throw new RuntimeException(
                        "Không thay được moodle_map.json trong {$directory}. Hãy chạy lại lệnh nhập."
                    );
                }
                return $map;
            } finally {
                if (is_file($temporary)) {
                    unlink($temporary);
                }
            }
        } finally {
            $exportlock?->release();
            $courselock?->release();
        }
    }

    /**
     * Validate references against KC codes in the bundle and the existing course.
     *
     * @param array $lessons Export lessons.
     * @param stdClass[] $existing Course KC records indexed by code.
     */
    private static function validate_kcs(array $lessons, array $existing): void {
        $codes = [];
        foreach ($lessons as $lesson) {
            foreach (array_keys($lesson['kcs']) as $code) {
                if (isset($codes[$code])) {
                    throw new InvalidArgumentException("Mã KC bị trùng: {$code}.");
                }
                $codes[$code] = true;
            }
        }
        $known = $codes + $existing;
        foreach ($lessons as $lesson) {
            $references = array_merge(
                array_column($lesson['kcs'], 'prerequisites'),
                array_column($lesson['questions'], 'kcs')
            );
            foreach ($references as $refs) {
                foreach ($refs as $code) {
                    if (!isset($known[$code])) {
                        throw new InvalidArgumentException("Chưa có KC {$code}. Hãy nhập kèm bài chứa KC này.");
                    }
                }
            }
        }
    }

    /**
     * Import the records and stage the corresponding mapping within one transaction.
     *
     * @param stdClass $course Target course.
     * @param array $lessons Export lessons indexed by lesson ID.
     * @param stdClass[] $existing Existing course KC records.
     * @param string $temporary Path for the staged map.
     * @return array Moodle ID map.
     */
    private static function publish(stdClass $course, array $lessons, array $existing, string $temporary): array {
        global $DB;
        $transaction = $DB->start_delegated_transaction();
        try {
            $kcids = self::publish_kcs((int) $course->id, $lessons, $existing);
            $map = [];
            foreach ($lessons as $lessonid => $lesson) {
                [$book, $quiz] = self::publish_activities($course, $lessonid, $lesson);
                $questions = question_importer::import($course, $lesson['bookid'], $lessonid, $lesson['questions']);
                question_importer::sync_quiz((int) $quiz->instance, $questions);
                $map[$lessonid] = ['book_cmid' => (int) $book->id, 'quiz_cmid' => (int) $quiz->id];
                foreach ($questions as $qid => $question) {
                    $questionid = (int) $question->questionid;
                    $map[$qid] = $questionid;
                    $tags = $lesson['questions'][$qid]['kcs'];
                    self::sync_links('local_aitutor_kc_question', ['questionid' => $questionid], 'kcid', array_map(
                        static fn(string $code): int => $kcids[$code],
                        $tags
                    ));
                }
            }
            $json = json_encode((object) $map, JSON_PRETTY_PRINT | JSON_UNESCAPED_UNICODE | JSON_THROW_ON_ERROR) . "\n";
            if (file_put_contents($temporary, $json) !== strlen($json)) {
                throw new RuntimeException('Không ghi được moodle_map.json.');
            }
            $transaction->allow_commit();
            return $map;
        } catch (Throwable $error) {
            // Some question import failures already roll back the database transaction.
            try {
                if (!$transaction->is_disposed() && $DB->is_transaction_started()) {
                    $transaction->rollback($error);
                }
            } finally {
                rebuild_course_cache($course->id, true);
            }
            throw $error;
        }
    }

    /**
     * Upsert KC records first, then synchronize cross-lesson prerequisite edges.
     *
     * @param int $courseid Target course ID.
     * @param array $lessons Export lessons indexed by lesson ID.
     * @param stdClass[] $existing Existing course KC records.
     * @return array Moodle KC IDs indexed by code.
     */
    private static function publish_kcs(int $courseid, array $lessons, array $existing): array {
        global $DB;
        $ids = array_column($existing, 'id', 'code');
        foreach ($lessons as $lessonid => $lesson) {
            $sortorder = 0;
            foreach ($lesson['kcs'] as $code => $kc) {
                $record = [
                    'courseid' => $courseid,
                    'lessonid' => $lessonid,
                    'code' => $code,
                    'name' => $kc['name'],
                    'description' => $kc['description'],
                    'sortorder' => $sortorder++,
                ];
                if (isset($ids[$code])) {
                    $DB->update_record('local_aitutor_kc', ['id' => $ids[$code]] + $record);
                } else {
                    $ids[$code] = $DB->insert_record('local_aitutor_kc', $record);
                }
            }
        }
        foreach ($lessons as $lesson) {
            foreach ($lesson['kcs'] as $code => $kc) {
                $prerequisites = array_map(static fn(string $ref): int => (int) $ids[$ref], $kc['prerequisites']);
                self::sync_links('local_aitutor_kc_prereq', ['kcid' => $ids[$code]], 'prereqkcid', $prerequisites);
            }
        }
        return $ids;
    }

    /**
     * Reconcile the links owned by one KC or question.
     *
     * @param string $table Plugin link table.
     * @param array $owner Conditions that identify the link owner.
     * @param string $field Linked ID field.
     * @param int[] $desired Target linked IDs.
     */
    private static function sync_links(string $table, array $owner, string $field, array $desired): void {
        global $DB;
        $existing = $DB->get_fieldset_select($table, $field, key($owner) . ' = ?', array_values($owner));
        foreach (array_diff($existing, $desired) as $id) {
            $DB->delete_records($table, $owner + [$field => $id]);
        }
        foreach (array_diff(array_unique($desired), $existing) as $id) {
            $DB->insert_record($table, $owner + [$field => $id]);
        }
    }

    /**
     * Create or reuse the lesson section, Book, and practice quiz.
     *
     * @param stdClass $course Target course.
     * @param string $lessonid Lesson identifier used for both module idnumbers.
     * @param array $lesson Exported lesson.
     * @return stdClass[] Book and Quiz course module records.
     */
    private static function publish_activities(stdClass $course, string $lessonid, array $lesson): array {
        global $DB;
        $modulekeys = ['course' => $course->id, 'idnumber' => $lessonid, 'deletioninprogress' => 0];
        $quizmoduleid = (int) $DB->get_field('modules', 'id', ['name' => 'quiz'], MUST_EXIST);
        // Book rows only: the practice quiz has its own lesson-level row with the same empty anchor.
        $lessonrows = $DB->get_records_sql(
            "SELECT lm.*
               FROM {local_aitutor_lesson_map} lm
          LEFT JOIN {course_modules} cm ON cm.id = lm.cmid
              WHERE lm.courseid = :courseid AND lm.lessonid = :lessonid
                AND (cm.id IS NULL OR cm.module <> :quizmodule)
           ORDER BY lm.id",
            ['courseid' => $course->id, 'lessonid' => $lessonid, 'quizmodule' => $quizmoduleid]
        );
        $lessonrows = array_column($lessonrows, null, 'anchor');
        $book = isset($lessonrows['']) ? get_coursemodule_from_id('book', $lessonrows['']->cmid, $course->id) : false;
        if (!$book || $book->deletioninprogress) {
            $book = self::find_module('book', $modulekeys);
        }
        $quiz = self::find_module('quiz', $modulekeys);
        $existing = $book ?: $quiz;
        $section = $existing
            ? $DB->get_record('course_sections', ['id' => $existing->section], '*', MUST_EXIST)
            : course_create_section($course);
        // A section created inside this request is missing from the cached modinfo until the cache is rebuilt.
        rebuild_course_cache($course->id, true);
        if ($section->name !== $lesson['title']) {
            course_update_section($course, $section, ['name' => $lesson['title']]);
        }
        $defaults = [
            'course' => $course->id,
            'section' => $section->section,
            'cmidnumber' => $lessonid,
            'visible' => 1,
            'introeditor' => ['text' => '', 'format' => FORMAT_HTML, 'itemid' => 0],
        ];

        $quizname = \core_text::substr("Luyện tập – {$lesson['title']}", 0, 255);
        $book = self::save_module($book, 'book', $lesson['title'], $defaults, $section);
        $quiz = self::save_module($quiz, 'quiz', $quizname, $defaults + [
            'preferredbehaviour' => 'interactive',
            'attempts' => 0,
            'timeopen' => 0,
            'timeclose' => 0,
            'timelimit' => 0,
            'grade' => 10,
            'sumgrades' => 0,
            'decimalpoints' => 2,
            'questiondecimalpoints' => -1,
            'grademethod' => 1,
            'overduehandling' => 'autosubmit',
            'graceperiod' => 0,
            'navmethod' => 'free',
            'canredoquestions' => 0,
            'attemptonlast' => 0,
            'showuserpicture' => 0,
            'showblocks' => 0,
            'completionattemptsexhausted' => 0,
            'completionminattempts' => 0,
            'allowofflineattempts' => 0,
            'quizpassword' => '',
            'subnet' => '',
            'browsersecurity' => '',
            'questionsperpage' => 1,
            'shuffleanswers' => 1,
            'attemptimmediately' => 1,
            'attemptopen' => 1,
            'attemptclosed' => 1,
            'correctnessduring' => 1,
            'correctnessimmediately' => 1,
            'correctnessopen' => 1,
            'correctnessclosed' => 1,
            'generalfeedbackimmediately' => 1,
            'generalfeedbackopen' => 1,
            'generalfeedbackclosed' => 1,
            'rightanswerimmediately' => 1,
            'rightansweropen' => 1,
            'rightanswerclosed' => 1,
            'attemptduring' => 1,
            'marksduring' => 1,
            'marksimmediately' => 1,
            'marksopen' => 1,
            'marksclosed' => 1,
            'specificfeedbackduring' => 1,
            'specificfeedbackimmediately' => 1,
            'specificfeedbackopen' => 1,
            'specificfeedbackclosed' => 1,
            'overallfeedbackimmediately' => 1,
            'overallfeedbackopen' => 1,
            'overallfeedbackclosed' => 1,
        ], $section);
        book_importer::publish($book, $lessonid, $lesson, $lessonrows);
        self::map_quiz($course, $lessonid, $lesson['title'], $quiz);
        return [$book, $quiz];
    }

    /**
     * Map the practice quiz to its lesson so the Tutor can resolve its scope on Quiz pages.
     *
     * @param stdClass $course Target course.
     * @param string $lessonid Lesson identifier.
     * @param string $title Lesson title.
     * @param stdClass $quiz Quiz course module.
     */
    private static function map_quiz(stdClass $course, string $lessonid, string $title, stdClass $quiz): void {
        global $DB;
        $keys = ['courseid' => $course->id, 'cmid' => $quiz->id, 'anchor' => ''];
        $record = $keys + ['lessonid' => $lessonid, 'title' => $title, 'chapterid' => null];
        $existing = $DB->get_record('local_aitutor_lesson_map', $keys);
        if (!$existing) {
            $DB->insert_record('local_aitutor_lesson_map', $record);
        } else if ($existing->lessonid !== $lessonid || $existing->title !== $title) {
            $DB->update_record('local_aitutor_lesson_map', ['id' => $existing->id] + $record);
        }
    }

    /**
     * Find a module by course, type and stable ID number.
     *
     * @param string $type Moodle module type.
     * @param array $conditions Course module conditions.
     * @return stdClass|false Existing course module.
     */
    private static function find_module(string $type, array $conditions): stdClass|false {
        global $DB;
        $moduleid = $DB->get_field('modules', 'id', ['name' => $type], MUST_EXIST);
        return $DB->get_record('course_modules', $conditions + ['module' => $moduleid], '*', IGNORE_MISSING);
    }

    /**
     * Create an activity or refresh its course position and display name.
     *
     * @param stdClass|false $cm Existing course module.
     * @param string $type Moodle module type.
     * @param string $name Activity name.
     * @param array $defaults Settings for new activities.
     * @param stdClass $section Target course section.
     * @return stdClass Course module.
     */
    private static function save_module(
        stdClass|false $cm,
        string $type,
        string $name,
        array $defaults,
        stdClass $section
    ): stdClass {
        if (!$cm) {
            $created = create_module((object) ($defaults + ['modulename' => $type, 'name' => $name]));
            return get_coursemodule_from_id($type, $created->coursemodule, $defaults['course'], false, MUST_EXIST);
        }
        if ($cm->idnumber !== $defaults['cmidnumber']) {
            set_coursemodule_idnumber($cm->id, $defaults['cmidnumber']);
        }
        if ((int) $cm->section !== (int) $section->id) {
            moveto_module($cm, $section);
        }
        set_coursemodule_name($cm->id, $name);
        return $cm;
    }
}
