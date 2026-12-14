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
 * Moodle output hook callbacks for the Tutor widget.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

namespace local_aitutor;

use context_module;
use core\hook\output\before_footer_html_generation;
use local_aitutor\local\exam_access;
use moodle_url;

/**
 * Renders the Tutor widget on supported activity pages.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
class hook_callbacks {
    /**
     * Add the chat template before Moodle finalises the footer and JavaScript.
     *
     * @param before_footer_html_generation $hook Footer output hook.
     */
    public static function before_footer(before_footer_html_generation $hook): void {
        global $DB, $USER;

        if (
            !get_config('local_aitutor', 'enabled')
            || trim((string) get_config('local_aitutor', 'agent_url')) === ''
            || !isloggedin() || isguestuser()
        ) {
            return;
        }

        $page = $hook->renderer->get_page();
        $mode = match ($page->pagetype) {
            'mod-book-view' => 'reading',
            'mod-quiz-attempt', 'mod-quiz-review' => 'exercise',
            default => null,
        };
        if ($mode === null || !$page->cm || !has_capability('local/aitutor:use', context_module::instance($page->cm->id))) {
            return;
        }
        if (exam_access::is_exam((int) $page->cm->id)) {
            return;
        }
        $examlocked = exam_access::is_active((int) $page->course->id, (int) $USER->id);

        $bookurl = new moodle_url('/mod/book/view.php');
        $sql = "SELECT lm.id, lm.cmid, lm.anchor, lm.chapterid, bc.hidden
                  FROM {local_aitutor_lesson_map} lm
                  JOIN {course_modules} cm ON cm.id = lm.cmid AND cm.course = lm.courseid
                  JOIN {modules} m ON m.id = cm.module AND m.name = 'book'
                  JOIN {book_chapters} bc ON bc.id = lm.chapterid AND bc.bookid = cm.instance
                 WHERE lm.courseid = :courseid AND cm.deletioninprogress = 0";
        $chapterids = [];
        $modules = get_fast_modinfo($page->course)->get_cms();
        foreach ($DB->get_records_sql($sql, ['courseid' => $page->course->id]) as $record) {
            $cm = $modules[$record->cmid] ?? null;
            if (!$cm || !$cm->uservisible || !has_capability('mod/book:read', $cm->context)) {
                continue;
            }
            if ($record->hidden && !has_capability('mod/book:viewhiddenchapters', $cm->context)) {
                continue;
            }
            $chapterids["{$record->cmid}#{$record->anchor}"] = (int) $record->chapterid;
        }
        $page->requires->strings_for_js(['chat_waiting', 'chat_error'], 'local_aitutor');
        $page->requires->js_call_amd('local_aitutor/chat', 'init', [[
            'cmid' => (int) $page->cm->id,
            'mode' => $mode,
            'attemptId' => $mode === 'exercise' ? (int) $page->url->param('attempt') : null,
            'bookUrl' => $bookurl->out(false),
            'chapterIds' => $chapterids,
        ]]);
        $hook->add_html($hook->renderer->render_from_template('local_aitutor/chat', ['examlocked' => $examlocked]));
    }
}
