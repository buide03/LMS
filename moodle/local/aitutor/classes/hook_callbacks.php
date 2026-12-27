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
 * Moodle hook callbacks for navigation, home page, dashboard, my courses, participants search, and Tutor widget.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

namespace local_aitutor;

use context_course;
use context_module;
use core\hook\navigation\secondary_extend;
use core\hook\output\after_http_headers;
use core\hook\output\before_footer_html_generation;
use core\hook\output\before_http_headers;
use local_aitutor\local\course_report;
use local_aitutor\local\escalation;
use local_aitutor\local\exam_access;
use local_aitutor\local\home_page;
use local_aitutor\local\study_planner;
use local_aitutor\local\teacher_quiz_creator;
use moodle_url;
use navigation_node;

/**
 * Curates course navigation tabs and renders contextual UI enhancements.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
class hook_callbacks {
    /**
     * Point the course Reports tab to the 3-tab AI Tutor report hub and remove unused overflow tabs.
     *
     * @param secondary_extend $hook Secondary navigation extension hook.
     */
    public static function secondary_extend(secondary_extend $hook): void {
        global $PAGE;

        $secondary = $hook->get_secondaryview();
        $coursehome = $secondary->get('coursehome');
        $courseid = 0;
        if ($coursehome && $coursehome->action instanceof moodle_url) {
            $courseid = (int) ($coursehome->action->get_param('id') ?? 0);
        }
        if ($courseid <= 0 && $PAGE->course) {
            $courseid = (int) $PAGE->course->id;
        }
        if ($courseid <= 0 || $courseid === (int) SITEID) {
            return;
        }
        $context = context_course::instance($courseid);
        $canreports = course_report::can_view($context);
        $canalerts = escalation::can_review($context);

        if ($canreports || $canalerts) {
            $params = ['id' => $courseid];
            if (!$canreports) {
                $params['tab'] = 'alerts';
            }
            $target = new moodle_url('/local/aitutor/reports.php', $params);
            $reportsnode = $secondary->get('coursereports');
            if ($reportsnode) {
                $reportsnode->action = $target;
            } else {
                $secondary->add_node(
                    navigation_node::create(
                        get_string('reports'),
                        $target,
                        navigation_node::TYPE_CONTAINER,
                        null,
                        'coursereports'
                    )
                );
            }
        }

        $allowed = [
            'coursehome' => true,
            'participants' => true,
            'grades' => true,
        ];
        if ($canreports || $canalerts) {
            $allowed['coursereports'] = true;
        }
        if (has_capability('moodle/course:update', $context)) {
            $allowed['editsettings'] = true;
        }

        $toremove = [];
        foreach ($secondary->children as $child) {
            $key = (string) $child->key;
            if (!isset($allowed[$key])) {
                $toremove[] = [$child->key, $child->type];
            }
        }
        foreach ($toremove as [$key, $type]) {
            $secondary->children->remove($key, $type);
        }
    }

    /**
     * Redirect default Moodle course report index to the VCS report hub and seed default study plans.
     *
     * @param before_http_headers $hook Pre-header output hook.
     */
    public static function before_headers(before_http_headers $hook): void {
        global $USER;

        if (!isloggedin() || isguestuser()) {
            return;
        }
        $page = $hook->renderer->get_page();
        $pagetype = (string) $page->pagetype;

        $isreportindex = $pagetype === 'report-view'
            || ($page->has_set_url() && $page->url->compare(new moodle_url('/report/view.php'), URL_MATCH_BASE));
        if ($isreportindex && $page->course && (int) $page->course->id !== (int) SITEID) {
            $context = context_course::instance($page->course->id);
            $canreports = course_report::can_view($context);
            $canalerts = escalation::can_review($context);
            if ($canreports || $canalerts) {
                $params = ['id' => (int) $page->course->id];
                if (!$canreports) {
                    $params['tab'] = 'alerts';
                }
                redirect(new moodle_url('/local/aitutor/reports.php', $params));
            }
        }

        if ($pagetype === 'my-index' || str_starts_with($pagetype, 'calendar-')) {
            study_planner::ensure_default_plan((int) $USER->id);
        }
    }

    /**
     * Put the platform introduction, the dashboard study plan or the learner's course progress at the top of the page.
     *
     * Site home shows the introduction to everyone. "My courses" and the Dashboard share the my-index page type,
     * so the page layout tells them apart.
     *
     * @param after_http_headers $hook Hook fired right after the page header, at the start of the main region.
     */
    public static function after_headers(after_http_headers $hook): void {
        global $USER;

        $page = $hook->renderer->get_page();
        $pagetype = (string) $page->pagetype;
        if ($pagetype === 'site-index') {
            $user = isloggedin() && !isguestuser() ? $USER : null;
            $hook->add_html($hook->renderer->render_from_template('local_aitutor/home_intro', home_page::intro_context($user)));
            return;
        }
        if ($pagetype !== 'my-index' || !isloggedin() || isguestuser()) {
            return;
        }
        if ($page->pagelayout === 'mycourses') {
            $context = home_page::my_courses_context((int) $USER->id);
            if ($context !== null) {
                $hook->add_html($hook->renderer->render_from_template('local_aitutor/my_courses', $context));
            }
            return;
        }
        $context = study_planner::template_context((int) $USER->id, $page->url);
        if ($context !== null) {
            $hook->add_html($hook->renderer->render_from_template('local_aitutor/study_dashboard', $context));
        }
    }

    /**
     * Add the Calendar Study Planner, Participants Search, or Tutor chat template before Moodle finalises the footer.
     *
     * @param before_footer_html_generation $hook Footer output hook.
     */
    public static function before_footer(before_footer_html_generation $hook): void {
        global $DB, $USER;

        if (!isloggedin() || isguestuser()) {
            return;
        }

        $page = $hook->renderer->get_page();
        $pagetype = (string) $page->pagetype;
        if (str_starts_with($pagetype, 'calendar-')) {
            $context = study_planner::template_context((int) $USER->id, $page->url);
            if ($context !== null) {
                $page->requires->js_call_amd('local_aitutor/study_planner', 'init');
                $hook->add_html($hook->renderer->render_from_template('local_aitutor/study_planner', $context));
            }
            return;
        }

        if ($pagetype === 'course-view-participants') {
            if (
                $page->course && (int) $page->course->id !== (int) SITEID
                && has_capability('moodle/course:viewparticipants', context_course::instance($page->course->id))
            ) {
                $page->requires->js_call_amd('local_aitutor/participant_search', 'init');
                $hook->add_html($hook->renderer->render_from_template('local_aitutor/participant_search', []));
            }
            return;
        }

        if (str_starts_with($pagetype, 'course-view-') && $page->course && (int) $page->course->id !== (int) SITEID) {
            $courseid = (int) $page->course->id;
            $coursecontext = context_course::instance($courseid);
            if (teacher_quiz_creator::can_create($coursecontext)) {
                $page->requires->js_call_amd('local_aitutor/course_teacher_bar', 'init');
                $hook->add_html($hook->renderer->render_from_template('local_aitutor/course_teacher_bar', [
                    'createurl' => (new moodle_url('/local/aitutor/create_quiz.php', ['id' => $courseid]))->out(false),
                ]));
            }
            return;
        }

        if (
            !get_config('local_aitutor', 'enabled')
            || trim((string) get_config('local_aitutor', 'agent_url')) === ''
        ) {
            return;
        }

        $mode = match ($pagetype) {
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
        $page->requires->strings_for_js([
            'chat_waiting',
            'chat_error',
            'chat_state_idle',
            'chat_state_listening',
            'chat_state_thinking',
            'chat_state_speaking',
            'chat_feedback_up',
            'chat_feedback_down',
            'chat_feedback_comment',
            'chat_send',
            'chat_feedback_thanks',
            'chat_feedback_error',
        ], 'local_aitutor');
        $page->requires->js_call_amd('local_aitutor/chat', 'init', [[
            'cmid' => (int) $page->cm->id,
            'mode' => $mode,
            'attemptId' => $mode === 'exercise' ? (int) $page->url->param('attempt') : null,
            'bookUrl' => $bookurl->out(false),
            // Book sets the resolved chapter on the page URL even when the request omits chapterid.
            'bookChapterId' => $mode === 'reading' ? (int) $page->url->get_param('chapterid') : null,
            'chapterIds' => $chapterids,
        ]]);
        $mascoturl = $hook->renderer->image_url('mascot', 'local_aitutor')->out(false);
        $hook->add_html($hook->renderer->render_from_template('local_aitutor/chat', [
            'examlocked' => $examlocked,
            'mascoturl' => $mascoturl,
            'isreading' => $mode === 'reading',
        ]));
    }
}
