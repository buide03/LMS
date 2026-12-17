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
 * Tests for the Tutor widget output hook.
 *
 * @package    local_aitutor
 * @category   test
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

namespace local_aitutor;

use context_module;
use core\hook\output\before_footer_html_generation;

/**
 * Checks visibility on supported Moodle activity pages.
 *
 * @package    local_aitutor
 * @category   test
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 * @covers     \local_aitutor\hook_callbacks
 */
final class hook_callbacks_test extends \advanced_testcase {
    /**
     * Render the widget hook as an enrolled student.
     *
     * @dataProvider widget_provider
     * @param string $activity Activity type.
     * @param string $script Moodle page script.
     * @param bool $enabled Whether Tutor is enabled.
     * @param string $agenturl Configured agent URL.
     * @param bool $allowed Whether the student has the Tutor capability.
     * @param bool $visible Whether the widget is expected to be injected.
     */
    public function test_widget_visibility(
        string $activity,
        string $script,
        bool $enabled,
        string $agenturl,
        bool $allowed,
        bool $visible
    ): void {
        global $DB;

        $this->resetAfterTest();
        set_config('enabled', (int) $enabled, 'local_aitutor');
        set_config('agent_url', $agenturl, 'local_aitutor');
        $generator = $this->getDataGenerator();
        $course = $generator->create_course();
        $student = $generator->create_and_enrol($course, 'student');
        $module = $generator->create_module($activity, ['course' => $course->id]);
        $cm = get_fast_modinfo($course)->get_cm($module->cmid);
        if (!$allowed) {
            $roleid = $DB->get_field('role', 'id', ['shortname' => 'student'], MUST_EXIST);
            assign_capability('local/aitutor:use', CAP_PROHIBIT, $roleid, context_module::instance($cm->id)->id);
        }
        $this->setUser($student);

        $page = new \moodle_page();
        $page->set_cm($cm, $course, $module);
        $page->set_url('/mod/' . $activity . '/' . $script . '.php', ['id' => $cm->id, 'attempt' => 12]);
        $page->set_pagetype('mod-' . $activity . '-' . $script);

        $hook = new before_footer_html_generation($page->get_renderer('core'));
        hook_callbacks::before_footer($hook);
        if ($visible) {
            $output = $hook->get_output();
            $this->assertStringContainsString('id="local-aitutor-chat"', $output);
            $this->assertStringContainsString('data-mascot-state="idle"', $output);
            $this->assertStringContainsString('aitutor-mascot-figure', $output);
            $this->assertStringContainsString('mascot', $output);
        } else {
            $this->assertSame('', $hook->get_output());
        }
    }

    /**
     * Provide page and permission combinations for visibility checks.
     *
     * @return array Widget visibility test cases.
     */
    public static function widget_provider(): array {
        $url = 'http://localhost:8765';
        return [
            'book' => ['book', 'view', true, $url, true, true],
            'quiz attempt' => ['quiz', 'attempt', true, $url, true, true],
            'quiz review' => ['quiz', 'review', true, $url, true, true],
            'quiz landing page' => ['quiz', 'view', true, $url, true, false],
            'disabled' => ['book', 'view', false, $url, true, false],
            'empty agent URL' => ['book', 'view', true, '', true, false],
            'no capability' => ['book', 'view', true, $url, false, false],
        ];
    }
}
