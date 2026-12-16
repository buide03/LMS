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
// along with Moodle.  If not, see <https://www.gnu.org/licenses/>.

/**
 * Tests for the VCS Calendar Study Planner and reminder notifications.
 *
 * @package    local_aitutor
 * @category   test
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

namespace local_aitutor;

use calendar_event;
use core\hook\output\before_footer_html_generation;
use core\hook\output\before_http_headers;
use invalid_parameter_exception;
use local_aitutor\local\study_planner;
use moodle_url;

/**
 * Verifies schedule generation, idempotent calendar updates, reminders, and dashboard hooks.
 *
 * @package    local_aitutor
 * @category   test
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 * @covers     \local_aitutor\local\study_planner
 */
final class study_planner_test extends \advanced_testcase {
    /**
     * Applying a plan populates calendar events idempotently and preserves manual user events.
     */
    public function test_apply_plan_is_idempotent_and_preserves_manual_events(): void {
        global $CFG, $DB;
        require_once($CFG->dirroot . '/calendar/lib.php');

        $this->resetAfterTest();
        $generator = $this->getDataGenerator();
        $course = $generator->create_course(['numsections' => 4]);
        $student = $generator->create_and_enrol($course, 'student');
        $generator->create_module('book', ['course' => $course->id, 'section' => 1, 'name' => 'Topic 1']);
        $generator->create_module('quiz', ['course' => $course->id, 'section' => 2, 'name' => 'Practice 2']);
        $generator->create_module('book', ['course' => $course->id, 'section' => 3, 'name' => 'Topic 3']);
        $exam = $generator->create_module('quiz', ['course' => $course->id, 'section' => 4, 'name' => 'Final Exam']);
        $DB->insert_record('local_aitutor_exam', [
            'courseid' => $course->id,
            'cmid' => $exam->cmid,
            'created' => 1700000000,
        ]);

        calendar_event::create((object) [
            'name' => 'Manual personal reminder',
            'description' => '',
            'format' => FORMAT_HTML,
            'courseid' => 0,
            'groupid' => 0,
            'userid' => $student->id,
            'eventtype' => 'user',
            'timestart' => 1765800000,
            'timeduration' => 900,
            'visible' => 1,
            'uuid' => 'manual_keep',
        ], false);

        $sink = $this->redirectMessages();
        $first = study_planner::apply_plan((int) $student->id, study_planner::PLAN_BALANCED, '19:30', true, 0, 1765846800);
        $this->assertSame(4, $first['count']);
        $this->assertCount(1, $sink->get_messages());

        $second = study_planner::apply_plan((int) $student->id, study_planner::PLAN_INTENSIVE, '08:00', false, 0, 1765846800);
        $this->assertSame(3, $second['count']);
        $this->assertCount(1, $sink->get_messages());
        $sink->close();

        $events = $DB->get_records('event', ['userid' => $student->id, 'eventtype' => 'user']);
        $this->assertCount(4, $events);
        $this->assertTrue($DB->record_exists('event', ['userid' => $student->id, 'uuid' => 'manual_keep']));
    }

    /**
     * Due reminder notifications are sent once per scheduled milestone within the lead window.
     */
    public function test_send_due_reminders_deduplicates_deliveries(): void {
        global $DB;

        $this->resetAfterTest();
        $generator = $this->getDataGenerator();
        $course = $generator->create_course(['numsections' => 2]);
        $student = $generator->create_and_enrol($course, 'student');
        $generator->create_module('book', ['course' => $course->id, 'section' => 1, 'name' => 'Algebra']);

        $anchor = 1765846800;
        study_planner::apply_plan((int) $student->id, study_planner::PLAN_BALANCED, '19:30', true, 0, $anchor);
        $event = $DB->get_record_select(
            'event',
            "userid = :userid AND eventtype = 'user'",
            ['userid' => $student->id],
            '*',
            MUST_EXIST
        );

        $sink = $this->redirectMessages();
        $this->assertSame(0, study_planner::send_due_reminders((int) $event->timestart - 7200));
        $this->assertSame(1, study_planner::send_due_reminders((int) $event->timestart - 900));
        $this->assertSame(0, study_planner::send_due_reminders((int) $event->timestart - 600));
        $messages = $sink->get_messages();
        $sink->close();

        $this->assertCount(1, $messages);
        $this->assertSame('study_reminder', $messages[0]->eventtype);

        set_user_preference('local_aitutor_study_notify', '0', $student->id);
        set_user_preference('local_aitutor_study_notified', '[]', $student->id);
        $this->assertSame(0, study_planner::send_due_reminders((int) $event->timestart - 300));
    }

    /**
     * The dashboard context describes the next session, the reminder tag and roadmap progress.
     */
    public function test_template_context_reports_next_session_reminder_and_progress(): void {
        global $DB;

        $this->resetAfterTest();
        $generator = $this->getDataGenerator();
        $course = $generator->create_course(['numsections' => 3]);
        $student = $generator->create_and_enrol($course, 'student');
        $generator->create_module('book', ['course' => $course->id, 'section' => 1, 'name' => 'Algebra']);
        $generator->create_module('quiz', ['course' => $course->id, 'section' => 2, 'name' => 'Practice']);

        study_planner::apply_plan((int) $student->id, study_planner::PLAN_BALANCED, '19:30', true, 0, 1765846800);
        $events = array_values($DB->get_records_select(
            'event',
            "userid = :userid AND eventtype = 'user'",
            ['userid' => $student->id],
            'timestart ASC'
        ));
        $first = $events[0];
        $tz = \core_date::get_user_timezone_object($student);
        $clock = fn(int $time): string => (new \DateTimeImmutable('@' . $time))->setTimezone($tz)->format('H:i');
        $url = new moodle_url('/my/');

        $before = study_planner::template_context((int) $student->id, $url, (int) $first->timestart - 3600);
        $this->assertSame(get_string('planner_when_today', 'local_aitutor', $clock((int) $first->timestart)), $before['nextwhen']);
        $this->assertSame(
            get_string('planner_reminder_tag', 'local_aitutor', get_string(
                'planner_when_today',
                'local_aitutor',
                $clock((int) $first->timestart - 1800)
            )),
            $before['reminder']
        );
        $this->assertStringStartsNotWith('[', $before['nexttitle']);
        $this->assertContains($before['nextkind'], ['theory', 'practice', 'exam']);
        $this->assertSame(0, $before['passedsessions']);
        $this->assertSame(0, $before['progresspct']);
        $this->assertTrue($before['haslater']);
        $this->assertSame(
            get_string('planner_when_tomorrow', 'local_aitutor', $clock((int) $events[1]->timestart)),
            $before['latersessions'][0]['when']
        );

        $after = study_planner::template_context(
            (int) $student->id,
            $url,
            (int) $first->timestart + (int) $first->timeduration + 60
        );
        $this->assertSame(1, $after['passedsessions']);
        $this->assertSame((int) round(100 / count($events)), $after['progresspct']);

        set_user_preference('local_aitutor_study_notify', '0', $student->id);
        $muted = study_planner::template_context((int) $student->id, $url, (int) $first->timestart - 3600);
        $this->assertSame('', $muted['reminder']);
    }

    /**
     * Invalid plan identifiers and malformed study times are rejected.
     */
    public function test_rejects_invalid_plan_or_time(): void {
        $this->resetAfterTest();
        $generator = $this->getDataGenerator();
        $course = $generator->create_course();
        $student = $generator->create_and_enrol($course, 'student');

        try {
            study_planner::apply_plan((int) $student->id, 'unknown', '19:30', false);
            $this->fail('Expected invalid plan exception.');
        } catch (invalid_parameter_exception $e) {
            $this->assertStringContainsString('Invalid study plan', $e->getMessage());
        }

        $this->expectException(invalid_parameter_exception::class);
        study_planner::apply_plan((int) $student->id, study_planner::PLAN_BALANCED, '29:99', false);
    }

    /**
     * Calendar hooks auto-seed the default plan and inject the planner card markup above the calendar.
     */
    public function test_calendar_hooks_seed_and_render_planner(): void {
        global $DB;

        $this->resetAfterTest();
        $generator = $this->getDataGenerator();
        $course = $generator->create_course(['numsections' => 2]);
        $student = $generator->create_and_enrol($course, 'student');
        $generator->create_module('book', ['course' => $course->id, 'section' => 1, 'name' => 'Geometry']);

        $this->setUser($student);
        $page = new \moodle_page();
        $page->set_context(\context_system::instance());
        $page->set_url(new moodle_url('/calendar/view.php', ['view' => 'month']));
        $page->set_pagetype('calendar-month');
        $renderer = $page->get_renderer('core');

        $headerhook = new before_http_headers($renderer);
        hook_callbacks::before_headers($headerhook);
        $this->assertGreaterThan(0, $DB->count_records('event', ['userid' => $student->id, 'eventtype' => 'user']));

        $footerhook = new before_footer_html_generation($renderer);
        hook_callbacks::before_footer($footerhook);
        $this->assertStringContainsString('id="local-aitutor-study-planner"', $footerhook->get_output());
        $this->assertStringContainsString('data-region="live-clock"', $footerhook->get_output());
        $this->assertStringContainsString('data-region="live-date"', $footerhook->get_output());
    }
}
