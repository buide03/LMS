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
 * English language strings for local_aitutor.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

defined('MOODLE_INTERNAL') || die();

$string['agent_url'] = 'Agent service URL';
$string['agent_url_desc'] = 'Base URL of the AI Tutor FastAPI service (for example, http://localhost/agent).';
$string['aitutor:manage'] = 'Manage AI Tutor settings and web services';
$string['aitutor:use'] = 'Use AI Tutor';
$string['aitutor:viewescalations'] = 'Review AI Tutor escalations for a course';
$string['aitutor:viewreports'] = 'View AI Tutor student reports';
$string['chat_close'] = 'Close chat';
$string['chat_error'] = 'The AI Tutor is temporarily unavailable. Please try again in a moment.';
$string['chat_memory_notice'] = 'The AI Tutor remembers what you asked to help you learn. Your teachers can see a summary.';
$string['chat_message'] = 'What would you like to ask?';
$string['chat_send'] = 'Send';
$string['chat_waiting'] = 'The AI Tutor is responding…';
$string['enabled'] = 'Enable AI Tutor';
$string['enabled_desc'] = 'Enable AI Tutor integration across supported courses and activities.';
$string['error_analytics_log_unavailable'] = 'The standard Moodle log is unavailable for analytics.';
$string['error_attempt_not_owned'] = 'The specified user does not own this quiz attempt.';
$string['error_exam_active'] = 'The AI Tutor is locked while you are taking an exam.';
$string['error_exam_build'] = 'The exam could not be saved.';
$string['error_exam_has_attempts'] = 'The exam already has attempts. Its questions cannot be changed.';
$string['error_exam_id_in_use'] = 'The exam activity ID is already in use.';
$string['error_exam_insufficient_questions'] =
    'Chapter {$a->chapter} has {$a->eligible} eligible questions but needs {$a->required}.';
$string['error_exam_invalid_dates'] = 'The exam closing time must be after its opening time.';
$string['error_exam_no_question_bank'] = 'The course has no question bank imported by chapter.';
$string['error_exam_question_filters'] = 'Enable the Moodle question category and tag filters to create an exam.';
$string['error_invalid_jwt'] = 'Invalid JWT token.';
$string['error_jwt_expired'] = 'JWT token has expired.';
$string['error_lesson_not_found'] = 'No lesson mapping was found for the given course module.';
$string['error_missing_jwt_secret'] = 'JWT secret is not configured.';
$string['error_quiz_event_delivery'] = 'The quiz result could not be sent to the AI Tutor.';
$string['error_tutor_scope'] = 'The activity is outside the Tutor session scope.';
$string['escalation_acknowledge'] = 'Mark as handled';
$string['escalation_empty'] = 'There are no escalations to display.';
$string['escalation_list'] = 'AI Tutor escalations';
$string['escalation_noactivity'] = 'Course activity unavailable';
$string['escalation_notification'] = 'Student: {$a->student}
Course: {$a->course}
Activity: {$a->activity}
Reason: {$a->reason}
Urgency: {$a->urgency}
Summary: {$a->summary}
Student reports:
{$a->events}
Review: {$a->url}';
$string['escalation_reason_content_error'] = 'Lesson content error';
$string['escalation_reason_inappropriate_behavior'] = 'Inappropriate behaviour';
$string['escalation_reason_persistent_struggle'] = 'Persistent difficulty with schoolwork';
$string['escalation_reason_wellbeing_concern'] = 'Student safety or wellbeing concern';
$string['escalation_record_details'] = 'Student {$a->student} · Activity {$a->activity}'
    . ' · {$a->time} · {$a->urgency} · {$a->status}';
$string['escalation_status_acknowledged'] = 'Handled';
$string['escalation_status_open'] = 'Open';
$string['escalation_subject'] = 'AI Tutor escalation ({$a})';
$string['escalation_task_send_updates'] = 'Send pending AI Tutor escalation notifications';
$string['escalation_timeline'] = 'Report timeline';
$string['escalation_update_subject'] = 'AI Tutor escalation update ({$a})';
$string['escalation_urgency_high'] = 'High urgency';
$string['escalation_urgency_normal'] = 'Normal urgency';
$string['exam_section'] = 'Exam';
$string['jwt_secret'] = 'JWT shared secret';
$string['jwt_secret_desc'] = 'Shared HS256 secret used to sign short-lived tokens for the Agent service.';
$string['messageprovider:escalation'] = 'AI Tutor course escalations';
$string['pluginname'] = 'AI Tutor';
