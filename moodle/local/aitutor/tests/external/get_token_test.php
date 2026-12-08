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
 * Tests for the Tutor token AJAX function.
 *
 * @package    local_aitutor
 * @category   test
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

namespace local_aitutor\external;

use context_module;
use core_external\external_api;
use local_aitutor\jwt;

/**
 * Verifies JWT scope, lifetime and access checks.
 *
 * @package    local_aitutor
 * @category   test
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 * @covers     \local_aitutor\external\get_token
 */
final class get_token_test extends \advanced_testcase {
    /**
     * Create an accessible Book or Quiz with an enrolled student and Tutor configured.
     *
     * @param string $activity Activity type.
     * @return array Course, student and course module ID.
     */
    private function create_fixture(string $activity = 'book'): array {
        $this->resetAfterTest();
        $generator = $this->getDataGenerator();
        $course = $generator->create_course();
        $student = $generator->create_and_enrol($course, 'student');
        $module = $generator->create_module($activity, ['course' => $course->id]);
        set_config('agent_url', 'http://localhost:8765/agent', 'local_aitutor');
        set_config('enabled', 1, 'local_aitutor');
        set_config('jwt_secret', 'test-signing-key', 'local_aitutor');
        $this->setUser($student);

        return [$course, $student, (int) $module->cmid];
    }

    /**
     * A student receives an activity-scoped token valid for five minutes.
     *
     * @dataProvider activity_provider
     * @param string $activity Activity type.
     */
    public function test_issues_scoped_token_for_student(string $activity): void {
        [$course, $student, $cmid] = $this->create_fixture($activity);
        $result = external_api::clean_returnvalue(get_token::execute_returns(), get_token::execute($cmid));
        $claims = jwt::verify_token($result['token']);

        $this->assertSame((string) $student->id, $claims['sub']);
        $this->assertSame((int) $course->id, $claims['courseid']);
        $this->assertSame($cmid, $claims['cmid']);
        $this->assertSame('student', $claims['role']);
        $this->assertSame(300, $claims['exp'] - $claims['iat']);
        $this->assertSame($claims['exp'], $result['expires_at']);
        $this->assertSame('http://localhost:8765/agent', $result['agent_url']);
    }

    /**
     * Provide the Moodle activity types supported by the widget.
     *
     * @return array Activity types.
     */
    public static function activity_provider(): array {
        return ['Book' => ['book'], 'Quiz' => ['quiz']];
    }

    /**
     * The caller must be logged in.
     */
    public function test_rejects_logged_out_user(): void {
        [, , $cmid] = $this->create_fixture();
        $this->setUser();
        $this->expectException(\require_login_exception::class);
        get_token::execute($cmid);
    }

    /**
     * A student cannot request tokens for modules in an inaccessible course.
     */
    public function test_rejects_user_outside_course(): void {
        [, , $cmid] = $this->create_fixture();
        $this->setUser($this->getDataGenerator()->create_user());
        $this->expectException(\require_login_exception::class);
        get_token::execute($cmid);
    }

    /**
     * An override in the module context prevents token issuance.
     */
    public function test_requires_use_capability_in_module_context(): void {
        global $DB;

        [, $student, $cmid] = $this->create_fixture();
        $roleid = $DB->get_field('role', 'id', ['shortname' => 'student'], MUST_EXIST);
        assign_capability('local/aitutor:use', CAP_PROHIBIT, $roleid, context_module::instance($cmid)->id);
        $this->setUser($student);
        $this->expectException(\required_capability_exception::class);
        get_token::execute($cmid);
    }

    /**
     * A stale open widget cannot obtain a token after chat becomes unavailable.
     *
     * @dataProvider unavailable_config_provider
     * @param string $setting Setting to remove.
     */
    public function test_rejects_unavailable_chat(string $setting): void {
        [, , $cmid] = $this->create_fixture();
        unset_config($setting, 'local_aitutor');

        $this->expectException(\moodle_exception::class);
        $this->expectExceptionMessage(get_string('chat_error', 'local_aitutor'));
        get_token::execute($cmid);
    }

    /**
     * Provide configuration keys required by the widget.
     *
     * @return array Configuration keys.
     */
    public static function unavailable_config_provider(): array {
        return ['disabled' => ['enabled'], 'missing URL' => ['agent_url']];
    }

    /**
     * A non-positive course module ID is rejected.
     */
    public function test_rejects_invalid_cmid(): void {
        $this->expectException(\invalid_parameter_exception::class);
        get_token::execute(0);
    }
}
