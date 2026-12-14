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
use context_user;
use core_question\category_manager;
use core_question\local\bank\question_version_status;
use core_tag_tag;
use mod_quiz\quiz_settings;
use qformat_xml;
use question_bank;
use RuntimeException;
use stdClass;
use stored_file;

/**
 * Reuse existing question bank entries when importing an export again.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
class question_importer {
    /**
     * Import missing questions and version changed questions in the lesson bank.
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
        if (!$questions) {
            return [];
        }

        $format = new qformat_xml();
        $format->setCategory($category);
        $format->setCourse($course);
        $format->set_display_progress(false);
        $fragments = array_column($questions, 'xml');
        ob_start();
        try {
            $forms = $format->readquestions(['<quiz>', ...$fragments, '</quiz>']);
        } finally {
            ob_end_clean();
        }
        if (!$forms || $format->importerrors || count($forms) !== count($questions)) {
            throw new RuntimeException("Moodle không đọc được câu hỏi của bài {$lessonid}.");
        }

        $existing = self::get_questions((int) $category->id);
        $desired = [];
        $grades = question_bank::fraction_options_full();
        foreach ($forms as $form) {
            $qid = $form->idnumber;
            foreach ($form->fraction ?? [] as $index => $fraction) {
                $grade = match_grade_options($grades, $fraction, 'error');
                if ($grade === false) {
                    throw new RuntimeException("Điểm đáp án không hợp lệ cho câu {$qid} của bài {$lessonid}.");
                }
                $form->fraction[$index] = $grade;
            }
            // Convert the fields imported by qformat_xml to the edit form required by save_question().
            foreach (['questiontext', 'generalfeedback'] as $field) {
                $form->$field = [
                    'text' => $form->$field,
                    'format' => $form->{$field . 'format'},
                    'itemid' => $form->{$field . 'itemid'} ?? null,
                ];
            }

            $entry = $existing[$qid] ?? null;
            $question = (object) ['qtype' => $form->qtype];
            $fields = get_object_vars($form);
            try {
                if ($entry && $entry->qtype === $form->qtype) {
                    if (
                        $entry->status === question_version_status::QUESTION_STATUS_READY
                        && !self::content_changed($form, question_bank::load_question_data($entry->questionid), $context)
                    ) {
                        $desired[$qid] = $entry;
                        continue;
                    }
                    $question->id = $entry->questionid;
                } else if ($entry) {
                    // Keep the old entry and its versions available to other references and attempts.
                    $DB->set_field('question_bank_entries', 'idnumber', null, ['id' => $entry->entryid]);
                }

                $form->category = (string) $category->id;
                $saved = question_bank::get_qtype($form->qtype)->save_question($question, $form);
                $tags = array_merge($form->coursetags ?? [], $form->tags ?? []);
                if ($tags) {
                    core_tag_tag::set_item_tags('core_question', 'question', $saved->id, $context, $tags);
                }
                $version = $DB->get_record('question_versions', ['questionid' => $saved->id], '*', MUST_EXIST);
                $desired[$qid] = (object) [
                    'entryid' => $version->questionbankentryid,
                    'questionid' => $saved->id,
                    'version' => $version->version,
                ];
            } finally {
                array_walk_recursive($fields, static function ($value, $key): void {
                    if ($key === 'itemid' && $value) {
                        file_clear_draft_area($value);
                    }
                });
            }
        }
        return $desired;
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
     * Find existing entries and prefer the latest ready version.
     *
     * @param int $categoryid Question category ID.
     * @return stdClass[] Question bank entries keyed by idnumber.
     */
    private static function get_questions(int $categoryid): array {
        global $DB;
        $sql = "SELECT entry.idnumber, entry.id AS entryid, version.questionid, version.version, version.status, question.qtype
                  FROM {question_bank_entries} entry
             LEFT JOIN {question_versions} version ON version.questionbankentryid = entry.id
                       AND version.version = (SELECT COALESCE(MAX(CASE WHEN v.status = :status THEN v.version END),
                                                              MAX(v.version))
                                                FROM {question_versions} v
                                               WHERE v.questionbankentryid = entry.id)
             LEFT JOIN {question} question ON question.id = version.questionid
                 WHERE entry.questioncategoryid = :categoryid AND entry.idnumber IS NOT NULL AND entry.idnumber <> ''";
        return $DB->get_records_sql($sql, [
            'categoryid' => $categoryid,
            'status' => question_version_status::QUESTION_STATUS_READY,
        ]);
    }

    /**
     * Compare the imported content against the stored question and type options.
     *
     * @param stdClass $form Parsed Moodle XML question.
     * @param stdClass $current Current version and type options.
     * @param context_course $context Question bank context.
     * @return bool Whether question content has changed.
     */
    private static function content_changed(stdClass $form, stdClass $current, context_course $context): bool {
        foreach (['questiontext', 'generalfeedback'] as $field) {
            if (self::text_changed($form->$field, $current, $field, $context, 'question', $field, $current->id)) {
                return true;
            }
        }
        if ($form->qtype === 'essay') {
            return self::text_changed(
                $form->graderinfo,
                $current->options,
                'graderinfo',
                $context,
                'qtype_essay',
                'graderinfo',
                $current->id
            );
        }
        $answers = array_values($current->options->answers);
        if (count($form->answer) !== count($answers)) {
            return true;
        }
        foreach ($answers as $index => $answer) {
            if ((float) $form->fraction[$index] !== (float) $answer->fraction) {
                return true;
            }
            $expected = $form->answer[$index];
            $changed = match ($form->qtype) {
                'multichoice' => self::text_changed($expected, $answer, 'answer', $context, 'question', 'answer', $answer->id),
                'numerical' => (is_numeric($expected) && is_numeric($answer->answer)
                        ? (float) $expected !== (float) $answer->answer : $expected !== $answer->answer)
                    || (float) $form->tolerance[$index] !== (float) $answer->tolerance,
                default => $expected !== $answer->answer,
            };
            if (
                $changed || self::text_changed(
                    $form->feedback[$index],
                    $answer,
                    'feedback',
                    $context,
                    'question',
                    'answerfeedback',
                    $answer->id
                )
            ) {
                return true;
            }
        }
        return false;
    }

    /**
     * Compare a Moodle editor field, including the files it references.
     *
     * @param array $expected Parsed editor field.
     * @param stdClass $current Stored record containing the text and format.
     * @param string $field Text field name on the record.
     * @param context_course $context Question bank context.
     * @param string $component Stored file component.
     * @param string $filearea Stored file area.
     * @param int $itemid Stored file item ID.
     * @return bool Whether the text, format or files have changed.
     */
    private static function text_changed(
        array $expected,
        stdClass $current,
        string $field,
        context_course $context,
        string $component,
        string $filearea,
        int $itemid
    ): bool {
        global $USER;
        $text = trim((string) $current->$field);
        if ($expected['text'] !== $text || ($text !== '' && $expected['format'] !== (int) $current->{$field . 'format'})) {
            return true;
        }
        $fs = get_file_storage();
        $draft = empty($expected['itemid']) ? [] : $fs->get_area_files(
            context_user::instance($USER->id)->id,
            'user',
            'draft',
            $expected['itemid'],
            'filepath, filename',
            false
        );
        $stored = $fs->get_area_files($context->id, $component, $filearea, $itemid, 'filepath, filename', false);
        $signature = static fn(stored_file $file): array => [
            $file->get_filepath(),
            $file->get_filename(),
            $file->get_contenthash(),
        ];
        return array_map($signature, array_values($draft)) !== array_map($signature, array_values($stored));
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
        $sql = "SELECT s.slot, s.id, r.questionbankentryid, r.version
                  FROM {quiz_slots} s
             LEFT JOIN {question_references} r ON r.itemid = s.id AND r.usingcontextid = :contextid
                       AND r.component = 'mod_quiz' AND r.questionarea = 'slot'
                 WHERE s.quizid = :quizid
              ORDER BY s.slot";
        $slots = $DB->get_records_sql($sql, ['contextid' => $context->id, 'quizid' => $quizid]);
        $desired = array_values($questions);
        $prefix = 0;
        foreach ($slots as $slot) {
            if (!isset($desired[$prefix]) || (int) $slot->questionbankentryid !== (int) $desired[$prefix]->entryid) {
                break;
            }
            $prefix++;
        }
        $shuffled = $DB->get_records('quiz_sections', ['quizid' => $quizid, 'shufflequestions' => 1], '', 'id');
        $structurechanged = $prefix !== count($slots) || $prefix !== count($desired) || $shuffled;
        if ($structurechanged && quiz_has_attempts($quizid)) {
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
        if ($structurechanged) {
            $quizsettings = quiz_settings::create($quizid);
            $slots = $DB->get_records_sql($sql, ['contextid' => $context->id, 'quizid' => $quizid]);
            $quizsettings->get_grade_calculator()->recompute_quiz_sumgrades();
        }
        $versionchanged = false;
        $structure = null;
        foreach (array_values($slots) as $index => $slot) {
            $version = (int) $desired[$index]->version;
            if ($version !== (int) $slot->version) {
                $structure ??= $quizsettings->get_structure();
                $versionchanged = $structure->update_slot_version((int) $slot->id, $version) || $versionchanged;
            }
        }
        if ($structurechanged || $versionchanged) {
            quiz_delete_previews($quiz);
        }
    }
}
