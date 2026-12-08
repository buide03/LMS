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
 * Tests for the get_enrolled_teachers external function.
 *
 * @package    local_aitutor
 * @category   test
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

namespace local_aitutor\external;

use core_external\external_api;

/**
 * Tests for {@see \local_aitutor\external\get_enrolled_teachers}.
 *
 * @package    local_aitutor
 * @category   test
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 * @covers     \local_aitutor\external\get_enrolled_teachers
 */
final class get_enrolled_teachers_test extends \advanced_testcase {
    /**
     * Only active teachers and editing teachers of the course are returned.
     */
    public function test_returns_active_teachers_only(): void {
        $this->resetAfterTest();
        $this->setAdminUser();
        $gen = $this->getDataGenerator();
        $course = $gen->create_course();
        $other = $gen->create_course();

        $editing = $gen->create_and_enrol($course, 'editingteacher');
        $teacher = $gen->create_and_enrol($course, 'teacher');
        $gen->create_and_enrol($course, 'student');
        $gen->create_and_enrol($course, 'teacher', null, 'manual', 0, 0, ENROL_USER_SUSPENDED);
        $gen->create_and_enrol($course, 'teacher', ['suspended' => 1]);
        $gen->create_and_enrol($other, 'editingteacher');

        $result = get_enrolled_teachers::execute((int) $course->id);
        $result = external_api::clean_returnvalue(get_enrolled_teachers::execute_returns(), $result);

        $byid = array_column($result, null, 'userid');
        $this->assertCount(2, $result);
        $this->assertSame(['editingteacher'], $byid[$editing->id]['roles']);
        $this->assertSame(['teacher'], $byid[$teacher->id]['roles']);
        $this->assertSame(fullname($editing), $byid[$editing->id]['fullname']);
    }

    /**
     * A course without teachers returns an empty list.
     */
    public function test_course_without_teachers(): void {
        $this->resetAfterTest();
        $this->setAdminUser();
        $gen = $this->getDataGenerator();
        $course = $gen->create_course();
        $gen->create_and_enrol($course, 'student');

        $this->assertSame([], get_enrolled_teachers::execute((int) $course->id));
    }

    /**
     * An invalid course id is rejected.
     */
    public function test_invalid_course(): void {
        $this->resetAfterTest();
        $this->setAdminUser();
        $this->expectException(\invalid_parameter_exception::class);
        get_enrolled_teachers::execute(0);
    }

    /**
     * Callers without the manage capability are denied.
     */
    public function test_requires_manage_capability(): void {
        $this->resetAfterTest();
        $gen = $this->getDataGenerator();
        $course = $gen->create_course();
        $student = $gen->create_and_enrol($course, 'student');
        $this->setUser($student);
        $this->expectException(\required_capability_exception::class);
        get_enrolled_teachers::execute((int) $course->id);
    }
}
