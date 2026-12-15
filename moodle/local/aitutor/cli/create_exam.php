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
 * Create a comprehensive exam from the imported Moodle question bank.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

define('CLI_SCRIPT', true);

require(__DIR__ . '/../../../config.php');
require_once($CFG->libdir . '/clilib.php');

/**
 * Parse an optional date in the site timezone or a Unix timestamp.
 *
 * @param string|null $value Date text, integer timestamp, or null.
 * @param string $option CLI option name for the error.
 * @return int|null
 */
function local_aitutor_exam_time(?string $value, string $option): ?int {
    if ($value === null) {
        return null;
    }
    $timestamp = filter_var($value, FILTER_VALIDATE_INT, ['options' => ['min_range' => 0]]);
    if ($timestamp !== false) {
        return $timestamp;
    }
    try {
        $timezone = \core_date::get_server_timezone_object();
        $date = new DateTimeImmutable($value, $timezone);
        $errors = DateTimeImmutable::getLastErrors();
        if (trim($value) !== '' && $date->getTimestamp() > 0 && $errors === false) {
            return $date->getTimestamp();
        }
    } catch (Exception $error) {
        throw new InvalidArgumentException("Thời điểm --{$option} không hợp lệ.", 0, $error);
    }
    throw new InvalidArgumentException("Thời điểm --{$option} không hợp lệ.");
}

[$options, $unknown] = cli_get_params([
    'courseid' => null,
    'name' => null,
    'per-chapter' => null,
    'timelimit' => null,
    'open' => null,
    'close' => null,
    'attempts' => '1',
    'include-essay' => false,
    'help' => false,
], ['h' => 'help']);
$usage = <<<HELP
Tạo hoặc cập nhật đề kiểm tra tổng hợp.

php local/aitutor/cli/create_exam.php --courseid=7 --name="Kiểm tra tổng hợp" --per-chapter=N --timelimit=MIN
  [--open="2026-12-16T08:00:00+07:00"] [--close="2026-12-16T10:00:00+07:00"] [--attempts=1] [--include-essay]

Dùng cùng tên trong một khoá để cập nhật đề. Dùng 0 để xoá giờ mở hoặc đóng.
Nếu không đặt giờ đóng, Moodle giữ điểm và đáp án ở trạng thái ẩn.
HELP;
if ($unknown) {
    cli_error('Tham số không hợp lệ: ' . implode(' ', $unknown));
}
if ($options['help']) {
    cli_writeln($usage);
    exit(0);
}
$numbers = [];
foreach (['courseid', 'per-chapter', 'timelimit', 'attempts'] as $option) {
    $numbers[$option] = filter_var($options[$option], FILTER_VALIDATE_INT, ['options' => ['min_range' => 1]]);
    if ($numbers[$option] === false) {
        cli_error($usage);
    }
}
if (!is_string($options['name']) || trim($options['name']) === '') {
    cli_error($usage);
}

\core\session\manager::set_user(get_admin());
try {
    $cmid = \local_aitutor\local\exam_builder::run(
        $numbers['courseid'],
        $options['name'],
        $numbers['per-chapter'],
        $numbers['timelimit'],
        local_aitutor_exam_time($options['open'], 'open'),
        local_aitutor_exam_time($options['close'], 'close'),
        $numbers['attempts'],
        $options['include-essay'],
    );
    cli_writeln("Đã lưu đề kiểm tra, mã hoạt động {$cmid}.");
} catch (moodle_exception $error) {
    cli_error(get_string_manager()->get_string($error->errorcode, $error->module, $error->a, 'vi'));
} catch (Throwable $error) {
    cli_error($error->getMessage());
}
