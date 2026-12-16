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
 * Tests for the Participants page name search hook.
 *
 * @package    local_aitutor
 * @category   test
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

namespace local_aitutor;

use context_course;
use core\hook\output\before_footer_html_generation;
use moodle_url;

/**
 * Checks that only users allowed to list participants receive the search box.
 *
 * @package    local_aitutor
 * @category   test
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 * @covers     \local_aitutor\hook_callbacks
 */
final class participant_search_test extends \advanced_testcase {
    /**
     * Render the footer hook on the Participants page for a user.
     *
     * @param \stdClass $course Course record.
     * @param \stdClass $user Viewing user.
     * @return string Hook output.
     */
    private function render_participants_footer(\stdClass $course, \stdClass $user): string {
        $this->setUser($user);
        $page = new \moodle_page();
        $page->set_course($course);
        $page->set_context(context_course::instance($course->id));
        $page->set_url(new moodle_url('/user/index.php', ['id' => $course->id]));
        $page->set_pagetype('course-view-participants');

        $hook = new before_footer_html_generation($page->get_renderer('core'));
        hook_callbacks::before_footer($hook);
        return $hook->get_output();
    }

    /**
     * Teachers get the search box on the Participants page.
     */
    public function test_teacher_sees_search_box(): void {
        $this->resetAfterTest();
        $generator = $this->getDataGenerator();
        $course = $generator->create_course();
        $teacher = $generator->create_and_enrol($course, 'teacher');

        $output = $this->render_participants_footer($course, $teacher);
        $this->assertStringContainsString('id="local-aitutor-participant-search"', $output);
        $this->assertStringContainsString('type="search"', $output);
    }

    /**
     * Students without the participants capability get nothing.
     */
    public function test_student_without_capability_gets_no_search_box(): void {
        global $DB;

        $this->resetAfterTest();
        $generator = $this->getDataGenerator();
        $course = $generator->create_course();
        $student = $generator->create_and_enrol($course, 'student');
        $roleid = $DB->get_field('role', 'id', ['shortname' => 'student'], MUST_EXIST);
        assign_capability(
            'moodle/course:viewparticipants',
            CAP_PREVENT,
            $roleid,
            context_course::instance($course->id)->id,
            true
        );

        $this->assertSame('', $this->render_participants_footer($course, $student));
    }

    /**
     * Guests never receive the search box.
     */
    public function test_guest_gets_no_search_box(): void {
        $this->resetAfterTest();
        $course = $this->getDataGenerator()->create_course();

        $this->assertSame('', $this->render_participants_footer($course, guest_user()));
    }
}
