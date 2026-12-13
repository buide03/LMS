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
 * Import exported Moodle XML and synchronize a practice quiz.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

namespace local_aitutor\local\import;

use context_course;
use context_module;
use core_question\category_manager;
use core_question\local\bank\question_version_status;
use mod_quiz\quiz_settings;
use qformat_xml;
use RuntimeException;
use stdClass;

/**
 * Reuse existing question bank entries when importing an export again.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
class question_importer {
    /**
     * Import missing questions and questions with updated grading.
     *
     * @param stdClass $course Target course.
     * @param string $bookid Exported book identifier.
     * @param string $lessonid Exported lesson identifier.
     * @param array $questions Question XML fragments indexed by LMS question ID.
     * @return stdClass[] Ready question versions indexed by LMS question ID.
     */
    public static function import(stdClass $course, string $bookid, string $lessonid, array $questions): array {
        global $CFG, $DB;

        require_once($CFG->libdir . '/questionlib.php');
        require_once($CFG->dirroot . '/question/format.php');
        require_once($CFG->dirroot . '/question/format/xml/format.php');

        $context = context_course::instance($course->id);
        $root = question_get_top_category($context->id, true);
        $parent = self::get_category($context, (int) $root->id, $bookid);
        $category = self::get_category($context, (int) $parent->id, $lessonid);
        $existing = self::get_questions((int) $category->id);
        $missing = array_diff_key($questions, $existing);
        foreach (array_intersect_key($questions, $existing) as $qid => $question) {
            $entry = $existing[$qid];
            if ($entry->questionid && self::grading_changed($question, $entry)) {
                // Release the LMS identifier while leaving the original entry available to existing uses.
                $DB->set_field('question_bank_entries', 'idnumber', null, ['id' => $entry->entryid]);
                $missing[$qid] = $question;
            }
        }
        if ($missing) {
            $fragments = array_column($missing, 'xml');
            $path = make_request_directory() . '/questions.xml';
            $xml = "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<quiz>\n" . implode("\n", $fragments) . "\n</quiz>\n";
            if (file_put_contents($path, $xml) === false) {
                throw new RuntimeException("Không ghi được tệp XML tạm cho bài {$lessonid}.");
            }
            $format = new qformat_xml();
            $format->setCategory($category);
            $format->setCourse($course);
            $format->setFilename($path);
            $format->setMatchgrades('error');
            $format->setStoponerror(true);
            $format->setCatfromfile(false);
            $format->setContextfromfile(false);
            $format->set_display_progress(false);
            ob_start();
            try {
                $ok = $format->importpreprocess() && $format->importprocess() && $format->importpostprocess();
            } finally {
                ob_end_clean();
                unlink($path);
            }
            if (!$ok) {
                throw new RuntimeException("Moodle không nhập được câu hỏi của bài {$lessonid}.");
            }
            $existing = self::get_questions((int) $category->id);
        }
        $ordered = [];
        foreach (array_keys($questions) as $qid) {
            if (empty($existing[$qid]->questionid)) {
                throw new RuntimeException("Không tìm thấy phiên bản sẵn sàng cho câu {$qid}.");
            }
            $ordered[$qid] = $existing[$qid];
        }
        return $ordered;
    }

    /**
     * Match or create a question category within its parent.
     *
     * @param context_course $context Course question bank context.
     * @param int $parent Parent category ID.
     * @param string $name Category name.
     * @return stdClass Category record.
     */
    private static function get_category(context_course $context, int $parent, string $name): stdClass {
        global $DB;
        $conditions = ['contextid' => $context->id, 'parent' => $parent, 'name' => $name];
        $category = $DB->get_record('question_categories', $conditions);
        if (!$category) {
            $id = (new category_manager())->add_category("{$parent},{$context->id}", $name, '');
            $category = $DB->get_record('question_categories', ['id' => $id], '*', MUST_EXIST);
        }
        return $category;
    }

    /**
     * Find existing entries and their latest ready version.
     *
     * @param int $categoryid Question category ID.
     * @return stdClass[] Question bank entries keyed by idnumber.
     */
    private static function get_questions(int $categoryid): array {
        global $DB;
        $sql = "SELECT entry.idnumber, entry.id AS entryid, version.questionid, question.qtype, question.generalfeedback
                  FROM {question_bank_entries} entry
             LEFT JOIN {question_versions} version ON version.questionbankentryid = entry.id
                       AND version.version = (SELECT MAX(v.version)
                                                FROM {question_versions} v
                                               WHERE v.questionbankentryid = entry.id AND v.status = :status)
             LEFT JOIN {question} question ON question.id = version.questionid
                 WHERE entry.questioncategoryid = :categoryid AND entry.idnumber IS NOT NULL AND entry.idnumber <> ''";
        return $DB->get_records_sql($sql, [
            'categoryid' => $categoryid,
            'status' => question_version_status::QUESTION_STATUS_READY,
        ]);
    }

    /**
     * Check whether the exported grading requires replacing an imported bank entry.
     *
     * @param array $question Exported question metadata.
     * @param stdClass $entry Current Moodle bank entry and ready question.
     * @return bool Whether the grading has changed.
     */
    private static function grading_changed(array $question, stdClass $entry): bool {
        global $DB;
        if ($entry->qtype !== $question['type']) {
            return true;
        }
        if ($question['answers'] !== null) {
            $answers = $DB->get_fieldset_select('question_answers', 'answer', 'question = ?', [$entry->questionid]);
            sort($answers, SORT_STRING);
            sort($question['answers'], SORT_STRING);
            return $answers !== $question['answers'];
        }
        if ($question['graderinfo'] !== null) {
            $options = $DB->get_record('qtype_essay_options', ['questionid' => $entry->questionid], '*', MUST_EXIST);
            return trim($entry->generalfeedback) !== '' || trim($options->graderinfo) !== $question['graderinfo'];
        }
        return false;
    }

    /**
     * Bring the practice quiz slots up to date using the Moodle quiz APIs.
     *
     * @param int $quizid Moodle quiz instance ID.
     * @param stdClass[] $questions Desired question entries in difficulty order.
     */
    public static function sync_quiz(int $quizid, array $questions): void {
        global $CFG, $DB;

        require_once($CFG->dirroot . '/mod/quiz/locallib.php');
        $quizsettings = quiz_settings::create($quizid);
        $quiz = $quizsettings->get_quiz();
        $context = context_module::instance($quizsettings->get_cmid());
        $sql = "SELECT s.slot, r.questionbankentryid
                  FROM {quiz_slots} s
             LEFT JOIN {question_references} r ON r.itemid = s.id AND r.usingcontextid = :contextid
                       AND r.component = 'mod_quiz' AND r.questionarea = 'slot'
                 WHERE s.quizid = :quizid
              ORDER BY s.slot";
        $slots = $DB->get_records_sql_menu($sql, ['contextid' => $context->id, 'quizid' => $quizid]);
        $desired = array_values($questions);
        $prefix = 0;
        foreach ($slots as $entryid) {
            if (!isset($desired[$prefix]) || (int) $entryid !== (int) $desired[$prefix]->entryid) {
                break;
            }
            $prefix++;
        }
        $shuffled = $DB->get_records('quiz_sections', ['quizid' => $quizid, 'shufflequestions' => 1], '', 'id');
        if ($prefix === count($slots) && $prefix === count($desired) && !$shuffled) {
            return;
        }
        if (quiz_has_attempts($quizid)) {
            throw new RuntimeException("Quiz {$quiz->name} đã có lượt làm. Không thể đổi danh sách câu hỏi.");
        }

        foreach ($shuffled as $section) {
            $quizsettings->get_structure()->set_section_shuffle($section->id, false);
        }
        foreach (array_reverse(array_slice(array_keys($slots), $prefix)) as $slot) {
            // Moodle 4.5 can retain the deleted last slot in this structure's slot list.
            quiz_settings::create($quizid)->get_structure()->remove_slot($slot);
        }
        foreach (array_slice($desired, $prefix) as $question) {
            quiz_add_quiz_question($question->questionid, $quiz);
        }
        quiz_delete_previews($quiz);
        $quizsettings->get_grade_calculator()->recompute_quiz_sumgrades();
    }
}
