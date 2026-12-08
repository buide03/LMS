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
 * Store imported sections as Moodle Book chapters.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

namespace local_aitutor\local\import;

use context_module;
use core_tag_tag;
use mod_book\event\chapter_created;
use mod_book\event\chapter_deleted;
use mod_book\event\chapter_updated;
use stdClass;

/**
 * Publish Book chapters and their lesson anchors using the Book storage model.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
class book_importer {
    /**
     * Update managed chapters and synchronize the lesson map.
     *
     * @param stdClass $cm Book course module.
     * @param string $lessonid Exported lesson identifier.
     * @param array $lesson Exported lesson.
     * @param stdClass[] $rows Existing lesson mappings indexed by anchor.
     */
    public static function publish(stdClass $cm, string $lessonid, array $lesson, array $rows): void {
        global $CFG, $DB;

        require_once($CFG->dirroot . '/mod/book/locallib.php');

        $book = $DB->get_record('book', ['id' => $cm->instance], '*', MUST_EXIST);
        $context = context_module::instance($cm->id);
        $chapters = $DB->get_records('book_chapters', ['bookid' => $book->id], 'pagenum, id');
        $changed = false;
        $position = 0;
        foreach ($lesson['chapters'] as $anchor => $section) {
            $row = $rows[$anchor] ?? null;
            $chapter = $chapters[$row->chapterid ?? 0] ?? null;
            if ($chapter === null && $row !== null && (int) $row->cmid === (int) $cm->id) {
                // Lesson mappings created before chapterid was added can already have an HTML anchor.
                foreach ($chapters as $candidate) {
                    if (str_contains($candidate->content, 'id="' . $anchor . '"')) {
                        $chapter = $candidate;
                        break;
                    }
                }
            }
            [$chapterid, $updated] = self::save_chapter($book, $context, $chapter, $section, ++$position);
            $changed = $changed || $updated;
            unset($chapters[$chapterid], $rows[$anchor]);
            self::save_mapping($cm, $row, $lessonid, $anchor, $section['title'], $chapterid);
        }
        self::save_mapping($cm, $rows[''] ?? null, $lessonid, '', $lesson['title'], null);
        unset($rows['']);

        foreach ($rows as $row) {
            if ($chapter = ($chapters[$row->chapterid ?? 0] ?? null)) {
                core_tag_tag::remove_all_item_tags('mod_book', 'book_chapters', $chapter->id);
                get_file_storage()->delete_area_files($context->id, 'mod_book', 'chapter', $chapter->id);
                $DB->delete_records('book_chapters', ['id' => $chapter->id]);
                chapter_deleted::create_from_chapter($book, $context, $chapter)->trigger();
                unset($chapters[$chapter->id]);
                $changed = true;
            }
            $DB->delete_records('local_aitutor_lesson_map', ['id' => $row->id]);
        }
        // Keep manually added chapters in their relative order.
        foreach ($chapters as $chapter) {
            if ((int) $chapter->pagenum !== ++$position) {
                $DB->set_field('book_chapters', 'pagenum', $position, ['id' => $chapter->id]);
                $changed = true;
            }
        }
        if ($changed) {
            book_preload_chapters($book);
            $DB->set_field('book', 'revision', $book->revision + 1, ['id' => $book->id]);
        }
    }

    /**
     * Store one chapter and its files using the same records and events as mod_book.
     *
     * @param stdClass $book Activity instance.
     * @param context_module $context Book context.
     * @param stdClass|null $chapter Existing chapter.
     * @param array $section Rendered lesson section.
     * @param int $position Chapter page number.
     * @return array Chapter ID and whether it changed.
     */
    private static function save_chapter(
        stdClass $book,
        context_module $context,
        ?stdClass $chapter,
        array $section,
        int $position
    ): array {
        global $DB;
        $fields = [
            'bookid' => $book->id,
            'title' => $section['title'],
            'content' => $section['html'],
            'contentformat' => FORMAT_HTML,
            'pagenum' => $position,
            'subchapter' => 0,
        ];
        if ($chapter === null) {
            $created = $fields + ['importsrc' => '', 'timecreated' => time(), 'timemodified' => time()];
            $chapterid = (int) $DB->insert_record('book_chapters', $created);
            self::sync_files($context, $chapterid, $section['assets']);
            $eventchapter = $DB->get_record('book_chapters', ['id' => $chapterid], '*', MUST_EXIST);
            chapter_created::create_from_chapter($book, $context, $eventchapter)->trigger();
            return [$chapterid, true];
        }

        $chapterid = (int) $chapter->id;
        $fileschanged = self::sync_files($context, $chapterid, $section['assets']);
        $contentchanged = array_diff_assoc($fields, (array) $chapter);
        if ($fileschanged || $contentchanged) {
            $DB->update_record('book_chapters', $fields + ['id' => $chapterid, 'timemodified' => time()]);
            $eventchapter = $DB->get_record('book_chapters', ['id' => $chapterid], '*', MUST_EXIST);
            chapter_updated::create_from_chapter($book, $context, $eventchapter)->trigger();
            return [$chapterid, true];
        }
        return [$chapterid, false];
    }

    /**
     * Update the chapter file area while reusing images whose bytes are unchanged.
     *
     * @param context_module $context Book context.
     * @param int $chapterid Chapter item ID.
     * @param array $assets Image filenames mapped to absolute paths.
     * @return bool Whether any files changed.
     */
    private static function sync_files(context_module $context, int $chapterid, array $assets): bool {
        $fs = get_file_storage();
        $changed = false;
        foreach ($fs->get_area_files($context->id, 'mod_book', 'chapter', $chapterid, 'id', false) as $file) {
            $filename = $file->get_filename();
            if (
                $file->get_filepath() === '/' && isset($assets[$filename])
                && $file->get_contenthash() === sha1_file($assets[$filename])
            ) {
                unset($assets[$filename]);
                continue;
            }
            $file->delete();
            $changed = true;
        }
        foreach ($assets as $filename => $path) {
            $fs->create_file_from_pathname([
                'contextid' => $context->id,
                'component' => 'mod_book',
                'filearea' => 'chapter',
                'itemid' => $chapterid,
                'filepath' => '/',
                'filename' => $filename,
            ], $path);
            $changed = true;
        }
        return $changed;
    }

    /**
     * Store the lesson-level or chapter-level lookup row.
     *
     * @param stdClass $cm Book course module.
     * @param stdClass|null $row Existing lookup row.
     * @param string $lessonid Exported lesson identifier.
     * @param string $anchor Chapter anchor or the empty string for the lesson.
     * @param string $title Mapped section or lesson title.
     * @param int|null $chapterid Chapter ID when mapping an anchor.
     */
    private static function save_mapping(
        stdClass $cm,
        ?stdClass $row,
        string $lessonid,
        string $anchor,
        string $title,
        ?int $chapterid
    ): void {
        global $DB;
        $record = [
            'courseid' => $cm->course,
            'lessonid' => $lessonid,
            'cmid' => $cm->id,
            'anchor' => $anchor,
            'title' => $title,
            'chapterid' => $chapterid,
        ];
        if ($row === null) {
            $DB->insert_record('local_aitutor_lesson_map', $record);
        } else if (array_diff_assoc($record, (array) $row)) {
            $DB->update_record('local_aitutor_lesson_map', ['id' => $row->id] + $record);
        }
    }
}

