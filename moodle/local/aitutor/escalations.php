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
 * Review and acknowledge AI Tutor escalations in a course.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

use local_aitutor\local\escalation;

require_once(__DIR__ . '/../../config.php');

$id = required_param('id', PARAM_INT);
$selected = optional_param('escalation', 0, PARAM_INT);
$page = max(0, optional_param('page', 0, PARAM_INT));
$course = get_course($id);
require_login($course, false);
$context = context_course::instance($id);
escalation::require_review($context);

$listurl = new moodle_url('/local/aitutor/escalations.php', ['id' => $id]);
$url = new moodle_url($listurl, $selected ? ['escalation' => $selected] : ['page' => $page]);
if (data_submitted()) {
    require_sesskey();
    escalation::acknowledge($context, required_param('acknowledge', PARAM_INT), required_param('event', PARAM_INT));
    redirect($url);
}

$title = get_string('escalation_list', 'local_aitutor');
$PAGE->set_url($url);
navigation_node::override_active_url(new moodle_url('/local/aitutor/reports.php', ['id' => $id]));
$PAGE->set_title($title);
$PAGE->set_heading(format_string($course->fullname));
$PAGE->set_pagelayout('incourse');
$PAGE->set_cacheable(false);
$scope = ['courseid' => $id];
if ($selected) {
    $scope['id'] = $selected;
}
$perpage = 25;
$records = $DB->get_records('local_aitutor_escalation', $scope, 'timemodified DESC, id DESC', '*', $page * $perpage, $perpage);
$modinfo = get_fast_modinfo($course);

echo $OUTPUT->header();
echo $OUTPUT->heading($title);
if ($selected) {
    echo html_writer::link($listurl, $title);
}
if (!$records) {
    echo $OUTPUT->notification(get_string('escalation_empty', 'local_aitutor'), 'info');
}
foreach ($records as $record) {
    $student = core_user::get_user($record->userid);
    $activity = $modinfo->get_cms()[$record->cmid]->name ?? '';
    $details = (object) [
        'student' => $student ? fullname($student) : get_string('unknownuser'),
        'activity' => $activity ?: get_string('escalation_noactivity', 'local_aitutor'),
        'time' => userdate($record->timemodified),
        'urgency' => get_string('escalation_urgency_' . $record->urgency, 'local_aitutor'),
        'status' => get_string('escalation_status_' . $record->status, 'local_aitutor'),
    ];
    echo html_writer::start_tag('section', ['class' => 'border rounded p-3 my-3']);
    echo $OUTPUT->heading(get_string('escalation_reason_' . $record->reason, 'local_aitutor'), 3);
    echo html_writer::tag('p', s(get_string('escalation_record_details', 'local_aitutor', $details)));
    echo html_writer::tag('p', s($record->summary));
    $events = $DB->get_records('local_aitutor_escalation_event', ['escalationid' => $record->id], 'timecreated ASC, id ASC');
    echo $OUTPUT->heading(get_string('escalation_timeline', 'local_aitutor'), 4);
    echo html_writer::start_tag('ol');
    foreach ($events as $event) {
        echo html_writer::start_tag('li');
        echo userdate_htmltime($event->timecreated);
        echo html_writer::tag('blockquote', nl2br(s($event->excerpt)));
        echo html_writer::end_tag('li');
    }
    echo html_writer::end_tag('ol');
    if ($record->status === 'open' && $events) {
        $action = new moodle_url($url, ['acknowledge' => $record->id, 'event' => max(array_keys($events))]);
        echo $OUTPUT->single_button($action, get_string('escalation_acknowledge', 'local_aitutor'), 'post');
    }
    echo html_writer::end_tag('section');
}
if (!$selected) {
    echo $OUTPUT->paging_bar($DB->count_records('local_aitutor_escalation', $scope), $page, $perpage, $listurl);
}
echo $OUTPUT->footer();
