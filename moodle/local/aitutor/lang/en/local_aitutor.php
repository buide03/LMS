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
$string['error_invalid_jwt'] = 'Invalid JWT token.';
$string['error_jwt_expired'] = 'JWT token has expired.';
$string['error_lesson_not_found'] = 'No lesson mapping was found for the given course module.';
$string['error_missing_jwt_secret'] = 'JWT secret is not configured.';
$string['error_quiz_event_delivery'] = 'The quiz result could not be sent to the AI Tutor.';
$string['error_tutor_scope'] = 'The activity is outside the Tutor session scope.';
$string['jwt_secret'] = 'JWT shared secret';
$string['jwt_secret_desc'] = 'Shared HS256 secret used to sign short-lived tokens for the Agent service.';
$string['pluginname'] = 'AI Tutor';
