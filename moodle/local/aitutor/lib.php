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
 * Navigation callbacks for the AI Tutor.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    https://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

/**
 * Expose teacher reports and escalations in the navigation of an authorised course.
 *
 * @param navigation_node $navigation Course navigation.
 * @param stdClass $course Moodle course.
 * @param context_course $context Course context.
 */
function local_aitutor_extend_navigation_course(
    navigation_node $navigation,
    stdClass $course,
    context_course $context
): void {
    if (\local_aitutor\local\course_report::can_view($context)) {
        $navigation->add(
            get_string('report_title', 'local_aitutor'),
            new moodle_url('/local/aitutor/reports.php', ['id' => $course->id]),
        );
    }
    if (\local_aitutor\local\escalation::can_review($context)) {
        $navigation->add(
            get_string('escalation_list', 'local_aitutor'),
            new moodle_url('/local/aitutor/escalations.php', ['id' => $course->id]),
        );
    }
    if (\local_aitutor\local\teacher_quiz_creator::can_create($context)) {
        $navigation->add(
            get_string('quizgen_title', 'local_aitutor'),
            new moodle_url('/local/aitutor/create_quiz.php', ['id' => $course->id]),
        );
    }
}
