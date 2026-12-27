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
 * Site administrator page for agent health.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

use local_aitutor\local\monitor_client;
use local_aitutor\local\monitor_page;

require_once(__DIR__ . '/../../config.php');
require_once($CFG->libdir . '/adminlib.php');

monitor_page::require_access();
$days = optional_param('days', 7, PARAM_INT);
if (!in_array($days, monitor_page::PERIODS, true)) {
    $days = 7;
}
admin_externalpage_setup('local_aitutor_monitor', '', ['days' => $days]);

$summary = monitor_client::fetch($days);
echo $OUTPUT->header();
echo $OUTPUT->heading(get_string('monitor_title', 'local_aitutor'));
echo $OUTPUT->render_from_template('local_aitutor/monitor', monitor_page::template_context($days, $summary));
echo $OUTPUT->footer();
