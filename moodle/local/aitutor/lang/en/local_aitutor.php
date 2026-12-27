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
$string['aitutor:createquiz'] = 'Upload worksheets and generate course quizzes with AI';
$string['aitutor:manage'] = 'Manage AI Tutor settings and web services';
$string['aitutor:use'] = 'Use AI Tutor';
$string['aitutor:viewescalations'] = 'Review AI Tutor escalations for a course';
$string['aitutor:viewreports'] = 'View AI Tutor student reports';
$string['alerts_card_acknowledged'] = 'Handled';
$string['alerts_card_high'] = 'High urgency';
$string['alerts_card_open'] = 'Open';
$string['alerts_col_activity'] = 'Activity';
$string['alerts_col_reason'] = 'Reason';
$string['alerts_col_status'] = 'Status';
$string['alerts_col_summary'] = 'AI conversation summary';
$string['alerts_col_time'] = 'Updated at';
$string['alerts_col_urgency'] = 'Urgency';
$string['chat_close'] = 'Close chat';
$string['chat_error'] = 'The AI Tutor is temporarily unavailable. Please try again in a moment.';
$string['chat_feedback_comment'] = 'Optional feedback';
$string['chat_feedback_down'] = 'This answer was not helpful';
$string['chat_feedback_error'] = 'Could not send feedback. Try again.';
$string['chat_feedback_thanks'] = 'Thank you for your feedback';
$string['chat_feedback_up'] = 'This answer was helpful';
$string['chat_launcher_hint'] = 'Ask me anything!';
$string['chat_memory_notice'] = 'The AI Tutor remembers your questions; your teachers see a summary.';
$string['chat_message'] = 'Ask me where you are stuck…';
$string['chat_prompt_quiz_check'] = 'Is my approach on the right track?';
$string['chat_prompt_quiz_concept'] = 'Which formula or theorem applies here?';
$string['chat_prompt_quiz_step1'] = 'Give me a hint for the first step';
$string['chat_prompt_read_example'] = 'Show me a simple worked example';
$string['chat_prompt_read_explain'] = 'Explain this part in more detail';
$string['chat_prompt_read_summary'] = 'Summarize the key points here';
$string['chat_send'] = 'Send';
$string['chat_state_idle'] = 'Ready to study with you';
$string['chat_state_listening'] = 'Listening to your question…';
$string['chat_state_speaking'] = 'Explaining step by step…';
$string['chat_state_thinking'] = 'Thinking of a helpful hint…';
$string['chat_waiting'] = 'The AI Tutor is responding…';
$string['chat_welcome_exercise'] =
    'Hi! I am looking at this exercise with you. Ask me how to start—I will guide you step by step!';
$string['chat_welcome_reading'] =
    'Hi! I am your AI Tutor companion. Pick a quick prompt below or ask me whenever a concept feels unclear!';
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
$string['gaps_card_incomplete'] = 'Not finished';
$string['gaps_card_incomplete_sub'] = 'In progress: {$a->partial} · Not started: {$a->nodata}';
$string['gaps_card_students'] = 'With gaps';
$string['gaps_card_theory_avg'] = 'Theory read';
$string['gaps_card_top'] = 'Top priority';
$string['gaps_chapter_short'] = 'Ch.{$a->num} ({$a->count} lessons)';
$string['gaps_class_hotspots'] = 'Common gaps:';
$string['gaps_col_level'] = 'Evaluation';
$string['gaps_col_misconceptions'] = 'AI misconceptions & evaluation notes';
$string['gaps_col_progress'] = 'Progress';
$string['gaps_col_recommendation'] = 'Study next';
$string['gaps_col_scores'] = 'Practice & exam scores';
$string['gaps_col_theory'] = 'Theory & reading time';
$string['gaps_col_topics'] = 'Knowledge gaps';
$string['gaps_exam_short'] = 'Exam';
$string['gaps_lesson_finish_theory'] = 'Finish reading';
$string['gaps_lesson_relearn'] = 'Re-study & retry';
$string['gaps_lesson_unstarted'] = 'Not studied yet';
$string['gaps_level_incomplete'] = 'Insufficient theory / practice';
$string['gaps_level_mastered'] = 'Mastered';
$string['gaps_level_no_data'] = 'Not started';
$string['gaps_level_reinforce'] = 'Needs reinforcement';
$string['gaps_level_urgent'] = 'Urgent support';
$string['gaps_more'] = 'More ({$a})';
$string['gaps_no_score_yet'] = 'no score yet';
$string['gaps_none_detected'] = 'No gaps detected yet';
$string['gaps_reason_few_quizzes'] =
    'Only {$a->done}/{$a->total} practice quizzes completed; finish remaining topics to verify mastery.';
$string['gaps_reason_low_theory'] =
    'Only {$a->read}/{$a->total} theory sections read ({$a->duration}); insufficient theory coverage.';
$string['gaps_reason_no_scores'] = 'No practice quiz or exam submitted yet to verify understanding.';
$string['gaps_reason_quiz_fallback'] = 'Incorrect answers recorded on {$a}; review core concepts and examples.';
$string['gaps_reason_skimmed'] =
    'Reading duration is very short ({$a->duration} across {$a->read} sections); review theory carefully.';
$string['gaps_rec_mastered'] = 'Completed required theory and practice scores; ready for comprehensive review.';
$string['gaps_rec_no_data'] = 'Remind student to start theory reading and practice quizzes.';
$string['gaps_rec_practice_tutor'] = 'Practice targeted exercises and review hints with AI Tutor.';
$string['gaps_rec_review_lessons'] = 'Re-read & practice: {$a}';
$string['gaps_step_exam'] = 'Take final exam:';
$string['gaps_step_finish'] = 'Finish in-progress:';
$string['gaps_step_next'] = 'Study next:';
$string['gaps_step_relearn'] = 'Review & retry (low score):';
$string['gaps_step_remaining'] = 'Unstudied chapters:';
$string['gaps_todo_quiz'] = 'quiz pending';
$string['gaps_top_start_ch1'] = 'Chapter 1: Arithmetic & Powers';
$string['gaps_unit_lessons'] = 'lessons';
$string['gaps_wrong_count'] = '{$a} missed';
$string['home_cta_courses'] = 'Go to my courses';
$string['home_cta_dashboard'] = 'See my study plan';
$string['home_cta_login'] = 'Log in to start';
$string['home_feature_plan'] = 'Pick a 7- or 14-day plan and get a reminder before each session.';
$string['home_feature_plan_title'] = 'Study plan and reminders';
$string['home_feature_practice'] = 'Try as often as you like, see right or wrong at once and read solutions after submitting.';
$string['home_feature_practice_title'] = 'Instantly marked practice';
$string['home_feature_read'] = 'Theory, formulas and worked examples, easy to read on any screen.';
$string['home_feature_read_title'] = 'Topic readings';
$string['home_feature_report'] = 'Teachers follow progress and knowledge gaps, and are alerted when you need help.';
$string['home_feature_report_title'] = 'Reports for teachers';
$string['home_feature_tutor'] = 'Step-by-step hints so you solve it yourself, never the answer; locked during exams.';
$string['home_feature_tutor_title'] = 'AI Tutor';
$string['home_features_heading'] = 'What VCS offers';
$string['home_greeting'] = 'Hi everyone!';
$string['home_lead'] = 'VCS is an online learning platform for lower-secondary students: short topic readings, '
    . 'instantly marked practice and an AI Tutor that walks with you as you master each topic.';
$string['home_stat_courses'] = 'courses';
$string['home_stat_lessons'] = 'lessons';
$string['home_stat_practice'] = 'practice quizzes';
$string['home_step1'] = 'Open the topic reading on your study plan.';
$string['home_step1_title'] = 'Read';
$string['home_step2'] = 'Do the practice quiz and ask the AI Tutor when you are stuck.';
$string['home_step2_title'] = 'Practise';
$string['home_step3'] = 'Take the final test to see how far you have come.';
$string['home_step3_title'] = 'Check';
$string['home_steps_heading'] = 'How it works';
$string['home_title'] = 'Learn secondary-school maths on a clear path, with an AI Tutor at your side';
$string['jwt_secret'] = 'JWT shared secret';
$string['jwt_secret_desc'] = 'Shared HS256 secret used to sign short-lived tokens for the Agent service.';
$string['messageprovider:escalation'] = 'AI Tutor course escalations';
$string['messageprovider:study_reminder'] = 'VCS study schedule reminders';
$string['monitor_agent'] = 'Agent';
$string['monitor_agents'] = 'Agent activity';
$string['monitor_alerts'] = 'Recent alerts';
$string['monitor_blocked'] = 'Blocked';
$string['monitor_cost'] = 'Cost (USD)';
$string['monitor_day'] = 'Day';
$string['monitor_days'] = '{$a} days';
$string['monitor_down'] = 'Not helpful';
$string['monitor_error_rate'] = '% errors';
$string['monitor_eval'] = 'eval';
$string['monitor_new_alerts'] = 'New alerts';
$string['monitor_no_alerts'] = 'No alerts';
$string['monitor_no_data'] = 'No data';
$string['monitor_open_phoenix'] = 'Open Phoenix';
$string['monitor_p95'] = 'p95 (ms)';
$string['monitor_pass_rate'] = 'Pass rate';
$string['monitor_period'] = 'Reporting period';
$string['monitor_quality'] = 'Tutor quality';
$string['monitor_refusals'] = 'Refusals';
$string['monitor_runs'] = 'Runs';
$string['monitor_samples'] = 'Samples';
$string['monitor_status_failed'] = 'Failed';
$string['monitor_status_queued'] = 'Queued';
$string['monitor_status_sending'] = 'Sending';
$string['monitor_status_sent'] = 'Sent';
$string['monitor_status_suppressed'] = 'Suppressed';
$string['monitor_status_uncertain'] = 'Unconfirmed';
$string['monitor_status_unknown'] = 'Unknown';
$string['monitor_title'] = 'Agent monitor';
$string['monitor_today'] = 'Today';
$string['monitor_total_runs'] = 'Total runs';
$string['monitor_unavailable'] = 'The agent monitor is temporarily unavailable.';
$string['monitor_up'] = 'Helpful';
$string['mycourses_complete'] = 'You have finished every lesson.';
$string['mycourses_continue'] = 'Continue';
$string['mycourses_exam'] = 'Exam';
$string['mycourses_lessons'] = '{$a->done}/{$a->total} lessons done';
$string['mycourses_next'] = 'Next: {$a}';
$string['mycourses_practice'] = 'Practice';
$string['mycourses_progress'] = 'Course progress';
$string['mycourses_review'] = 'Review';
$string['mycourses_score'] = '{$a}/10';
$string['mycourses_start'] = 'Start';
$string['mycourses_theory'] = 'Theory';
$string['participants_search_empty'] = 'No matching students.';
$string['participants_search_label'] = 'Find a student';
$string['participants_search_placeholder'] = 'Search by name or student code';
$string['participants_search_result'] = 'Showing {$a->shown}/{$a->total}';
$string['phoenix_url'] = 'Phoenix URL';
$string['phoenix_url_desc'] = 'Optional HTTP or HTTPS link to Phoenix from the agent monitor.';
$string['planner_applied_toast'] = 'Applied "{$a->plan}" ({$a->count} sessions at {$a->time}) to your Calendar.';
$string['planner_apply_btn'] = 'Save plan';
$string['planner_badge_balanced'] = 'Recommended';
$string['planner_badge_intensive'] = 'Same day';
$string['planner_badge_relaxed'] = '14 days';
$string['planner_change'] = 'Change';
$string['planner_confirm_body'] =
    'Your "{$a->plan}" schedule for {$a->course} ({$a->count} sessions at {$a->time}) is now on your Calendar.';
$string['planner_confirm_subject'] = 'VCS study schedule enabled: {$a}';
$string['planner_desc_balanced'] = '7 sessions, 45 minutes a day, exam on the last day.';
$string['planner_desc_intensive'] = '2 review blocks and the exam, all today.';
$string['planner_desc_relaxed'] = '14 sessions, 30 minutes a day.';
$string['planner_empty'] = 'No sessions yet. Pick a plan and select Save plan.';
$string['planner_event_exam_guide'] = 'Complete the comprehensive assessment independently (AI Tutor pauses during exam).';
$string['planner_event_study_guide'] = 'Read the theory summary, solve practice exercises, and ask AI Tutor for hints.';
$string['planner_heading'] = 'Study plan';
$string['planner_legend_exam'] = 'Exam';
$string['planner_legend_practice'] = 'Practice';
$string['planner_legend_theory'] = 'Theory';
$string['planner_next_label'] = 'Next session';
$string['planner_notify_active'] = 'reminder 30 min before';
$string['planner_notify_muted'] = 'no reminder';
$string['planner_notify_toggle'] = 'Remind me 30 minutes before';
$string['planner_open_lesson'] = 'Start';
$string['planner_plan_balanced'] = '7-day plan';
$string['planner_plan_intensive'] = 'Same-day review';
$string['planner_plan_relaxed'] = '14-day plan';
$string['planner_progress'] = '{$a->done}/{$a->total} sessions passed';
$string['planner_reminder_body'] = 'Upcoming VCS study session: {$a->session} ({$a->time}). Open lesson: {$a->url}';
$string['planner_reminder_off'] = 'Reminders off';
$string['planner_reminder_subject'] = 'Study reminder: {$a}';
$string['planner_reminder_tag'] = 'Reminder: {$a}';
$string['planner_roadmap'] = 'Roadmap';
$string['planner_session_title'] = 'Session {$a->num}: {$a->topic}';
$string['planner_setup'] = 'Set up your plan';
$string['planner_tag_exam'] = '[Exam]';
$string['planner_tag_practice'] = '[Practice]';
$string['planner_tag_theory'] = '[Theory]';
$string['planner_task_send_reminders'] = 'Send VCS study schedule reminder notifications';
$string['planner_time_0800'] = '08:00 morning';
$string['planner_time_1430'] = '14:30 afternoon';
$string['planner_time_1930'] = '19:30 evening';
$string['planner_time_2030'] = '20:30 evening';
$string['planner_time_label'] = 'Study time';
$string['planner_title_dashboard'] = 'My study plan';
$string['planner_upcoming'] = 'Coming up';
$string['planner_view_calendar'] = 'View study calendar';
$string['planner_when_date'] = '{$a->date}, {$a->time}';
$string['planner_when_today'] = 'Today, {$a}';
$string['planner_when_tomorrow'] = 'Tomorrow, {$a}';
$string['pluginname'] = 'AI Tutor';
$string['quizgen_add_question'] = 'Add question';
$string['quizgen_back_course'] = 'Back to course';
$string['quizgen_banner_title'] = 'Create an exam or practice quiz from a PDF or Word file.';
$string['quizgen_btn_extract'] = 'Analyse file';
$string['quizgen_btn_publish'] = 'Publish to course';
$string['quizgen_btn_reupload'] = 'Use another file';
$string['quizgen_create_another'] = 'Create another';
$string['quizgen_diff_easy'] = 'Easy';
$string['quizgen_diff_hard'] = 'Hard';
$string['quizgen_diff_medium'] = 'Medium';
$string['quizgen_err_agent_failed'] = 'AI could not analyze this worksheet. Please review the file and try again.';
$string['quizgen_err_agent_unconfigured'] = 'The AI Agent service is not configured yet.';
$string['quizgen_err_agent_unreachable'] = 'Could not reach the AI Agent service. Please try again in a moment.';
$string['quizgen_err_course_locked'] = 'This course is currently being updated. Please retry in a few seconds.';
$string['quizgen_err_empty_input'] = 'Please upload a worksheet file (.pdf, .docx, .txt, .md) or paste question text.';
$string['quizgen_err_empty_stem'] = 'Every selected question must have non-empty question text.';
$string['quizgen_err_file_too_large'] = 'The uploaded file exceeds the 15 MB limit.';
$string['quizgen_err_invalid_name'] = 'Please enter a valid Quiz title (up to 255 characters).';
$string['quizgen_err_invalid_qtype'] = 'Unsupported question type selected.';
$string['quizgen_err_mcq_answer'] = 'Each multiple-choice question must specify a valid correct option (A, B, C, or D).';
$string['quizgen_err_mcq_choices'] = 'Each multiple-choice question requires at least two non-empty choices.';
$string['quizgen_err_no_questions'] = 'AI did not find any valid questions in the uploaded document.';
$string['quizgen_err_none_selected'] = 'Please select at least one question to include in the Quiz.';
$string['quizgen_err_numeric_answer'] = 'Numeric questions must have a valid number as the answer.';
$string['quizgen_err_short_answer'] = 'Short-answer questions must have a non-empty expected answer.';
$string['quizgen_err_upload_failed'] = 'File upload failed. Please choose the file again.';
$string['quizgen_extracting_wait'] = 'Reading the file, about 15–45 seconds…';
$string['quizgen_field_answer'] = 'Correct answer';
$string['quizgen_field_attempts'] = 'Max attempts (0 = unlimited)';
$string['quizgen_field_file'] = 'File';
$string['quizgen_field_kc'] = 'Knowledge component (KC)';
$string['quizgen_field_mode'] = 'Type';
$string['quizgen_field_name'] = 'Title';
$string['quizgen_field_note'] = 'Note for the AI';
$string['quizgen_field_paste'] = 'Or paste the questions';
$string['quizgen_field_section'] = 'Section';
$string['quizgen_field_solution'] = 'Reference solution / grading guide';
$string['quizgen_field_stem'] = 'Question (LaTeX in $...$)';
$string['quizgen_field_timelimit'] = 'Time limit (minutes, 0 = none)';
$string['quizgen_field_tolerance'] = 'Numeric tolerance';
$string['quizgen_file_help'] = 'PDF (including scans), .docx, .txt or .md; up to 15 MB.';
$string['quizgen_heading'] = 'Create a quiz with AI';
$string['quizgen_kc_none'] = '— No KC —';
$string['quizgen_mode_exam_desc'] = 'AI Tutor is locked; the score out of 10 goes to reports.';
$string['quizgen_mode_exam_short'] = 'Exam (AI Tutor locked)';
$string['quizgen_mode_exam_title'] = 'Exam';
$string['quizgen_mode_practice_desc'] = 'AI Tutor gives step-by-step hints without revealing answers.';
$string['quizgen_mode_practice_short'] = 'Practice (AI Tutor on)';
$string['quizgen_mode_practice_title'] = 'Practice';
$string['quizgen_more_options'] = 'More options';
$string['quizgen_name_placeholder'] = 'e.g. Midterm Exam - Grade 9 Math';
$string['quizgen_note_placeholder'] = 'e.g. only the first 10 multiple-choice questions';
$string['quizgen_open_quiz'] = 'Open quiz';
$string['quizgen_paste_placeholder'] = 'Paste from Word, Google Docs or Zalo';
$string['quizgen_qtype_essay'] = 'Essay (teacher graded)';
$string['quizgen_qtype_mcq'] = 'Multiple choice A–D';
$string['quizgen_qtype_numeric'] = 'Numeric';
$string['quizgen_qtype_short'] = 'Short answer';
$string['quizgen_question_num'] = 'Question {$a}';
$string['quizgen_review_heading'] = 'Extracted questions ({$a})';
$string['quizgen_section_exam_end'] = 'Exam section (end of course)';
$string['quizgen_settings_heading'] = 'Quiz details';
$string['quizgen_subheading'] = 'AI extracts questions and answers; you review them before publishing.';
$string['quizgen_success_body'] = '"{$a->name}" has {$a->count} questions ({$a->mode}). Students can start now.';
$string['quizgen_success_heading'] = 'Quiz published';
$string['quizgen_title'] = 'Create quiz with AI';
$string['quizgen_toolbar_btn'] = 'Create quiz with AI';
$string['report_agent_offline'] = 'AI Tutor data is unavailable; everything else is complete.';
$string['report_back_to_class'] = 'Whole class';
$string['report_card_exams'] = 'Exam';
$string['report_card_practice'] = 'Practice accuracy';
$string['report_card_reading'] = 'Theory reading';
$string['report_card_students'] = 'Active students';
$string['report_card_tutor'] = 'AI Tutor';
$string['report_col_activity'] = 'Last activity';
$string['report_col_alerts'] = 'Open alerts';
$string['report_col_attempts'] = 'Attempts';
$string['report_col_best_score'] = 'Best score';
$string['report_col_code'] = 'Student ID';
$string['report_col_duration'] = 'Duration';
$string['report_col_exam'] = 'Exam';
$string['report_col_exam_score'] = 'Exam score (/10)';
$string['report_col_exam_status'] = 'Exam status';
$string['report_col_finished_at'] = 'Submitted at';
$string['report_col_kc'] = 'Knowledge component';
$string['report_col_lesson'] = 'Lesson';
$string['report_col_mastery'] = 'KC mastery';
$string['report_col_practice_accuracy'] = 'Practice accuracy';
$string['report_col_practice_attempts'] = 'Practice attempts';
$string['report_col_practice_done'] = 'Practice quizzes';
$string['report_col_questions'] = 'Correct / total';
$string['report_col_reading'] = 'Theory read';
$string['report_col_review'] = 'Attempt review';
$string['report_col_student'] = 'Student';
$string['report_col_trend'] = '7-day trend';
$string['report_col_tutor_turns'] = 'AI Tutor turns';
$string['report_download'] = 'Download';
$string['report_download_csv'] = 'CSV';
$string['report_download_xlsx'] = 'Excel';
$string['report_empty_exams'] = 'No comprehensive exam has been configured for this course yet.';
$string['report_empty_kc'] = 'No KC mastery records are available yet.';
$string['report_empty_lessons'] = 'No lessons or practice quizzes are visible in this course.';
$string['report_empty_misconceptions'] = 'No open misconceptions recorded.';
$string['report_empty_sessions'] = 'No completed AI Tutor sessions recorded yet.';
$string['report_empty_students'] = 'No active students are enrolled in this course.';
$string['report_exam_finished'] = 'Submitted';
$string['report_exam_inprogress'] = 'In progress';
$string['report_exam_not_started'] = 'Not started';
$string['report_level_not_yet'] = 'still stuck';
$string['report_level_partial'] = 'partially understood';
$string['report_level_understood'] = 'understood';
$string['report_level_unknown'] = 'unclear';
$string['report_review_attempt'] = 'View attempt';
$string['report_search_placeholder'] = 'Search student, code or topic';
$string['report_section_exams'] = 'Exams';
$string['report_section_kc'] = 'KC mastery';
$string['report_section_lessons'] = 'Progress by lesson';
$string['report_section_misconceptions'] = 'Open misconceptions';
$string['report_section_sessions'] = 'AI Tutor sessions';
$string['report_session_meta'] = '{$a->time} · {$a->turns} turns · max hint level {$a->hint}';
$string['report_tab_alerts'] = 'Alerts';
$string['report_tab_gaps'] = 'Knowledge gaps';
$string['report_tab_results'] = 'Results';
$string['report_title'] = 'Learning report';
$string['report_unit_attempts'] = 'attempts';
$string['report_unit_chapters'] = 'sections';
$string['report_unit_minutes'] = 'min';
$string['report_unit_quizzes'] = 'quizzes';
$string['report_unit_sessions'] = 'sessions';
$string['report_unit_turns'] = 'turns';
$string['report_unit_weak_kc'] = 'weak KC';
