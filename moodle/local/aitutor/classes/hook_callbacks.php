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

        $bookurl = new moodle_url('/mod/book/view.php');
        $page->requires->strings_for_js(['chat_waiting', 'chat_error'], 'local_aitutor');
        $page->requires->js_call_amd('local_aitutor/chat', 'init', [[
            'cmid' => (int) $page->cm->id,
            'mode' => $mode,
            'attemptId' => $mode === 'exercise' ? (int) $page->url->param('attempt') : null,
            'bookUrl' => $bookurl->out(false),
        ]]);
        $hook->add_html($hook->renderer->render_from_template('local_aitutor/chat', []));
    }
}
