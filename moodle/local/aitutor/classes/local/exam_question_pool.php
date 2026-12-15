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
 * Random question pools from the existing imported course bank.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

namespace local_aitutor\local;

use context_course;
use core_question\local\bank\condition;
use core_question\local\bank\filter_condition_manager;
use core_question\local\bank\question_version_status;
use core_tag_area;
use core_tag_tag;
use moodle_exception;
use qbank_tagquestion\tag_condition;

/**
 * Build Moodle 4.5 random filters across lesson categories in each chapter.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
final class exam_question_pool {
    /** @var string[] The imported question types that Moodle can grade automatically. */
    private const AUTO_TYPES = ['numerical', 'shortanswer', 'multichoice'];

    /**
     * Get the Moodle question tags identifying the eligible exam pools.
     *
     * @param int $courseid Course ID.
     * @param string $qtype Moodle question type.
     * @return string[] Pool tags for this question type.
     */
    public static function tags(int $courseid, string $qtype): array {
        $withessay = "local_aitutor_exam_{$courseid}_with_essay";
        if (in_array($qtype, self::AUTO_TYPES, true)) {
            return ["local_aitutor_exam_{$courseid}_auto", $withessay];
        }
        return $qtype === 'essay' ? [$withessay] : [];
    }

    /**
     * Read the chapter pools and validate their sizes before the exam transaction starts.
     *
     * @param int $courseid Course ID.
     * @param int $perchapter Requested number of slots from each chapter.
     * @param bool $includeessay Whether to include essays.
     * @return array The pool tag and ordered chapter categories and question tags.
     */
    public static function validate(int $courseid, int $perchapter, bool $includeessay): array {
        global $CFG, $DB;

        require_once($CFG->libdir . '/questionlib.php');
        $context = context_course::instance($courseid);
        $root = question_get_top_category($context->id);
        $conditions = filter_condition_manager::get_condition_classes();
        if (!isset($conditions['category'], $conditions['qtagids']) || !core_tag_tag::is_enabled('core_question', 'question')) {
            throw new moodle_exception('error_exam_question_filters', 'local_aitutor');
        }
        if (!$root) {
            throw new moodle_exception('error_exam_no_question_bank', 'local_aitutor');
        }

        $sql = "SELECT lesson.id, lesson.name, book.name AS bookid
                  FROM {question_categories} lesson
                  JOIN {question_categories} book ON book.id = lesson.parent AND book.contextid = lesson.contextid
                 WHERE book.parent = :root AND lesson.contextid = :contextid";
        $chapters = [];
        foreach ($DB->get_records_sql($sql, ['root' => $root->id, 'contextid' => $context->id]) as $category) {
            $prefix = preg_quote($category->bookid, '/');
            if (preg_match('/\A(' . $prefix . '\.C[0-9]+)\.(?:L[0-9]+|P[0-9]+|R)\z/', $category->name, $matches)) {
                $chapters[$matches[1]][] = (int) $category->id;
            }
        }
        if (!$chapters) {
            throw new moodle_exception('error_exam_no_question_bank', 'local_aitutor');
        }

        uksort($chapters, 'strnatcmp');
        $pooltag = self::tags($courseid, $includeessay ? 'essay' : 'numerical')[0];
        $pools = [];
        foreach ($chapters as $chapter => $categoryids) {
            sort($categoryids, SORT_NUMERIC);
            [$categories, $params] = $DB->get_in_or_equal($categoryids, SQL_PARAMS_NAMED);
            $sql = "SELECT q.id, q.qtype
                      FROM {question_bank_entries} qbe
                      JOIN {question_versions} qv ON qv.questionbankentryid = qbe.id
                      JOIN {question} q ON q.id = qv.questionid
                      JOIN {local_aitutor_question_src} src ON src.questionid = q.id
                     WHERE qbe.questioncategoryid {$categories} AND qbe.idnumber IS NOT NULL AND qbe.idnumber <> ''
                       AND q.parent = 0 AND qv.version = (
                           SELECT MAX(v.version) FROM {question_versions} v
                            WHERE v.questionbankentryid = qbe.id AND v.status = :ready
                       )";
            $eligible = 0;
            $questiontags = [];
            $questions = $DB->get_records_sql($sql, $params + ['ready' => question_version_status::QUESTION_STATUS_READY]);
            foreach ($questions as $question) {
                $tags = self::tags($courseid, $question->qtype);
                $questiontags[$question->id] = $tags;
                $eligible += (int) in_array($pooltag, $tags, true);
            }
            if ($eligible < $perchapter) {
                throw new moodle_exception('error_exam_insufficient_questions', 'local_aitutor', '', (object) [
                    'chapter' => $chapter,
                    'eligible' => $eligible,
                    'required' => $perchapter,
                ]);
            }
            $pools[] = ['categoryids' => $categoryids, 'questiontags' => $questiontags];
        }
        return ['tag' => $pooltag, 'chapters' => $pools];
    }

    /**
     * Backfill question tags and build the Moodle random filters for validated pools.
     *
     * @param int $courseid Course ID.
     * @param array $pools Validated pool tag and ordered chapters.
     * @return array One Moodle random slot filter per chapter, in natural chapter order.
     */
    public static function filters(int $courseid, array $pools): array {
        $context = context_course::instance($courseid);
        $collection = core_tag_area::get_collection('core_question', 'question');
        $filters = [];
        foreach ($pools['chapters'] as $chapter) {
            foreach ($chapter['questiontags'] as $questionid => $tags) {
                foreach ($tags as $tag) {
                    core_tag_tag::add_item_tag('core_question', 'question', $questionid, $context, $tag);
                }
            }
            $tagid = core_tag_tag::get_by_name($collection, $pools['tag'], 'id');
            $filters[] = ['filter' => [
                'category' => [
                    'jointype' => condition::JOINTYPE_DEFAULT,
                    'values' => $chapter['categoryids'],
                    'filteroptions' => ['includesubcategories' => false],
                ],
                'qtagids' => ['jointype' => tag_condition::JOINTYPE_DEFAULT, 'values' => [(int) $tagid->id]],
            ]];
        }
        return $filters;
    }
}
