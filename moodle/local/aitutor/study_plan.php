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
 * Form endpoint applying a suggested study schedule onto the user's Moodle Calendar.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

use core\output\notification;
use local_aitutor\local\study_planner;

require_once(__DIR__ . '/../../config.php');

require_login();
if (isguestuser()) {
    throw new moodle_exception('noguest');
}
require_sesskey();

$plan = required_param('plan', PARAM_ALPHA);
$studytime = required_param('studytime', PARAM_TEXT);
$notify = optional_param('notify', 0, PARAM_BOOL);
$courseid = optional_param('courseid', 0, PARAM_INT);
$returnpath = optional_param('returnurl', '/my/', PARAM_LOCALURL);

$target = $returnpath !== '' ? new moodle_url($returnpath) : new moodle_url('/my/');

$summary = study_planner::apply_plan((int) $USER->id, $plan, $studytime, (bool) $notify, $courseid);
$toast = get_string('planner_applied_toast', 'local_aitutor', (object) [
    'plan' => get_string('planner_plan_' . $summary['plan'], 'local_aitutor'),
    'count' => $summary['count'],
    'time' => $summary['time'],
]);

redirect($target, $toast, null, notification::NOTIFY_SUCCESS);
