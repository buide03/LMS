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
 * Import an approved book export into an existing Moodle course.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

define('CLI_SCRIPT', true);

require(__DIR__ . '/../../../config.php');
require_once($CFG->libdir . '/clilib.php');

[$options, $unknown] = cli_get_params(
    ['courseid' => null, 'export' => null, 'dry-run' => false, 'help' => false],
    ['h' => 'help']
);
$usage = "Nhập nội dung đã duyệt vào khoá học Moodle có sẵn.\n\n"
    . "php local/aitutor/cli/import_course.php --courseid=<id> --export=<thư mục export> [--dry-run]\n\n"
    . "  --dry-run  Kiểm tra dữ liệu và in số bài, chapter, câu hỏi dự kiến nhập.\n";
if ($unknown) {
    cli_error('Tham số không hợp lệ: ' . implode(' ', $unknown));
}
if ($options['help']) {
    cli_writeln($usage);
    exit(0);
}
$courseid = filter_var($options['courseid'], FILTER_VALIDATE_INT, ['options' => ['min_range' => 1]]);
if (!$courseid || !is_string($options['export']) || trim($options['export']) === '') {
    cli_error($usage);
}
\core\session\manager::set_user(get_admin());

try {
    $map = \local_aitutor\local\import\course_importer::run($courseid, $options['export'], $options['dry-run']);
    if ($options['dry-run']) {
        cli_writeln("Dự kiến nhập {$map['lessons']} bài, {$map['chapters']} chapter, {$map['questions']} câu hỏi.");
    } else {
        $lessons = count(array_filter($map, 'is_array'));
        cli_writeln("Đã nhập {$lessons} bài vào khoá học {$courseid}. Đã ghi moodle_map.json.");
    }
} catch (Throwable $error) {
    cli_error($error->getMessage());
}

