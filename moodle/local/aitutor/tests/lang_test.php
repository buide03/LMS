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
 * Tests that language packs are complete.
 *
 * @package    local_aitutor
 * @category   test
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

namespace local_aitutor;

/**
 * Checks Vietnamese and English strings cover the same keys.
 *
 * @package    local_aitutor
 * @category   test
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 * @coversNothing
 */
final class lang_test extends \advanced_testcase {
    /**
     * Load a language file.
     *
     * @param string $lang Language code.
     * @return array Strings.
     */
    private function load(string $lang): array {
        global $CFG;
        $string = [];
        include($CFG->dirroot . '/local/aitutor/lang/' . $lang . '/local_aitutor.php');
        return $string;
    }

    /**
     * Both languages define identical non-empty string keys.
     */
    public function test_en_and_vi_have_same_keys(): void {
        $en = $this->load('en');
        $vi = $this->load('vi');
        $this->assertNotEmpty($en);
        $this->assertSame([], array_values(array_diff(array_keys($en), array_keys($vi))), 'Missing in vi');
        $this->assertSame([], array_values(array_diff(array_keys($vi), array_keys($en))), 'Missing in en');
        foreach ($vi as $key => $value) {
            $this->assertNotSame('', trim($value), $key);
        }
    }
}
