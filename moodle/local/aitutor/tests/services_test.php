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
 * Tests for the web service definitions.
 *
 * @package    local_aitutor
 * @category   test
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

namespace local_aitutor;

/**
 * Checks db/services.php and db/access.php are consistent and read-only.
 *
 * @package    local_aitutor
 * @category   test
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 * @coversNothing
 */
final class services_test extends \advanced_testcase {
    /**
     * Load db/services.php.
     *
     * @return array Functions and services.
     */
    private function load_services(): array {
        global $CFG;
        $functions = [];
        $services = [];
        include($CFG->dirroot . '/local/aitutor/db/services.php');
        return [$functions, $services];
    }

    /**
     * Every declared function is read-only, resolvable and part of local_aitutor_service.
     */
    public function test_functions_are_read_only_and_in_service(): void {
        [$functions, $services] = $this->load_services();

        $expected = [
            'local_aitutor_get_lesson_context',
            'local_aitutor_get_attempt_detail',
            'local_aitutor_get_enrolled_teachers',
        ];
        $this->assertEqualsCanonicalizing($expected, array_keys($functions));

        $service = null;
        foreach ($services as $candidate) {
            if ($candidate['shortname'] === 'local_aitutor_service') {
                $service = $candidate;
            }
        }
        $this->assertNotNull($service);
        $this->assertEqualsCanonicalizing($expected, $service['functions']);
        $this->assertSame(1, $service['restrictedusers']);
        $this->assertSame('local/aitutor:manage', $service['requiredcapability']);

        foreach ($functions as $name => $definition) {
            $this->assertSame('read', $definition['type'], $name);
            $this->assertFalse($definition['ajax'], $name);
            $this->assertTrue(class_exists($definition['classname']), $name);
            $info = \core_external\external_api::external_function_info($name);
            $this->assertNotEmpty($info->parameters_desc, $name);
        }
    }

    /**
     * The three capabilities exist.
     */
    public function test_capabilities_exist(): void {
        foreach (['use', 'viewreports', 'manage'] as $cap) {
            $this->assertNotNull(get_capability_info('local/aitutor:' . $cap), $cap);
        }
    }
}
