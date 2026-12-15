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
 * External functions and service definitions for local_aitutor.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

defined('MOODLE_INTERNAL') || die();

$functions = [
    'local_aitutor_get_token' => [
        'classname' => 'local_aitutor\\external\\get_token',
        'methodname' => 'execute',
        'description' => 'Issue a short-lived Tutor token for the current user and course module.',
        'type' => 'read',
        'ajax' => true,
        'capabilities' => 'local/aitutor:use',
    ],
    'local_aitutor_get_lesson_context' => [
        'classname' => 'local_aitutor\external\get_lesson_context',
        'methodname' => 'execute',
        'description' => 'Return lesson mapping context and ordered sections for a course module.',
        'type' => 'read',
        'ajax' => false,
        'capabilities' => 'local/aitutor:manage',
    ],
    'local_aitutor_get_attempt_detail' => [
        'classname' => 'local_aitutor\external\get_attempt_detail',
        'methodname' => 'execute',
        'description' => 'Return quiz attempt question details with answer hiding while not finished.',
        'type' => 'read',
        'ajax' => false,
        'capabilities' => 'local/aitutor:manage',
    ],
    'local_aitutor_get_reference_solution' => [
        'classname' => 'local_aitutor\external\get_reference_solution',
        'methodname' => 'execute',
        'description' => 'Return the approved solution for the private Tutor output guard.',
        'type' => 'read',
        'ajax' => false,
        'capabilities' => 'local/aitutor:manage',
    ],
    'local_aitutor_get_enrolled_teachers' => [
        'classname' => 'local_aitutor\external\get_enrolled_teachers',
        'methodname' => 'execute',
        'description' => 'Return active enrolled teachers and editing teachers for a course.',
        'type' => 'read',
        'ajax' => false,
        'capabilities' => 'local/aitutor:manage',
    ],
    'local_aitutor_get_course_activity' => [
        'classname' => 'local_aitutor\external\get_course_activity',
        'methodname' => 'execute',
        'description' => 'Return course enrolments and learning activity for the analytics service.',
        'type' => 'read',
        'ajax' => false,
        'capabilities' => 'local/aitutor:manage',
    ],
    'local_aitutor_notify_teachers' => [
        'classname' => 'local_aitutor\external\notify_teachers',
        'methodname' => 'execute',
        'description' => 'Record a Tutor escalation and notify the enrolled teachers of the course.',
        'type' => 'write',
        'ajax' => false,
        'capabilities' => 'local/aitutor:manage',
    ],
];

$services = [
    'AI Tutor service' => [
        'functions' => [
            'local_aitutor_get_lesson_context',
            'local_aitutor_get_attempt_detail',
            'local_aitutor_get_reference_solution',
            'local_aitutor_get_enrolled_teachers',
            'local_aitutor_get_course_activity',
            'local_aitutor_notify_teachers',
        ],
        'restrictedusers' => 1,
        'enabled' => 1,
        'shortname' => 'local_aitutor_service',
        'requiredcapability' => 'local/aitutor:manage',
        'downloadfiles' => 0,
        'uploadfiles' => 0,
    ],
];
