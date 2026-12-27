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
 * Vietnamese language strings for local_aitutor.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

defined('MOODLE_INTERNAL') || die();

$string['agent_url'] = 'URL dịch vụ Agent';
$string['agent_url_desc'] = 'URL gốc của dịch vụ FastAPI AI Tutor (ví dụ: http://localhost/agent).';
$string['aitutor:createquiz'] = 'Tải tệp đề bài và tạo Quiz trong khóa học bằng AI';
$string['aitutor:manage'] = 'Quản trị cấu hình và dịch vụ web AI Tutor';
$string['aitutor:use'] = 'Sử dụng Trợ giảng AI';
$string['aitutor:viewescalations'] = 'Xem và xử lý cảnh báo Trợ giảng AI trong khóa học';
$string['aitutor:viewreports'] = 'Xem báo cáo học tập của Trợ giảng AI';
$string['alerts_card_acknowledged'] = 'Đã xử lý';
$string['alerts_card_high'] = 'Khẩn cấp';
$string['alerts_card_open'] = 'Đang mở';
$string['alerts_col_activity'] = 'Hoạt động';
$string['alerts_col_reason'] = 'Lý do cảnh báo';
$string['alerts_col_status'] = 'Trạng thái';
$string['alerts_col_summary'] = 'Tóm tắt hội thoại AI';
$string['alerts_col_time'] = 'Thời điểm';
$string['alerts_col_urgency'] = 'Mức độ';
$string['chat_close'] = 'Đóng khung chat';
$string['chat_error'] = 'Trợ giảng AI chưa trả lời được. Em thử lại sau ít phút nhé.';
$string['chat_feedback_comment'] = 'Góp ý (không bắt buộc)';
$string['chat_feedback_down'] = 'Câu trả lời chưa hữu ích';
$string['chat_feedback_error'] = 'Chưa gửi được góp ý. Bạn thử lại nhé.';
$string['chat_feedback_thanks'] = 'Cảm ơn bạn đã góp ý';
$string['chat_feedback_up'] = 'Câu trả lời hữu ích';
$string['chat_launcher_hint'] = 'Hỏi mình ngay nhé!';
$string['chat_memory_notice'] = 'Trợ giảng AI nhớ câu hỏi của em; thầy cô xem được bản tóm tắt.';
$string['chat_message'] = 'Nhập câu hỏi để trò chuyện cùng mình…';
$string['chat_prompt_quiz_check'] = 'Hướng làm này của mình đúng chưa?';
$string['chat_prompt_quiz_concept'] = 'Bài này áp dụng kiến thức nào?';
$string['chat_prompt_quiz_step1'] = 'Gợi ý giúp mình bước đầu tiên';
$string['chat_prompt_read_example'] = 'Cho mình 1 ví dụ dễ hiểu';
$string['chat_prompt_read_explain'] = 'Giải thích kỹ hơn phần này';
$string['chat_prompt_read_summary'] = 'Tóm tắt ý chính mục này giúp mình';
$string['chat_send'] = 'Gửi';
$string['chat_state_idle'] = 'Đang đồng hành cùng em';
$string['chat_state_listening'] = 'Đang lắng nghe câu hỏi của em…';
$string['chat_state_speaking'] = 'Đang giải thích cho em…';
$string['chat_state_thinking'] = 'Đang suy nghĩ gợi ý…';
$string['chat_waiting'] = 'Trợ giảng AI đang trả lời…';
$string['chat_welcome_exercise'] =
    'Chào em! Mình đang xem đề bài cùng em đây. Bí bước nào cứ hỏi mình nhé — mình sẽ gợi mở từng bước để em tự chinh phục đáp án!';
$string['chat_welcome_reading'] =
    'Chào em! Mình là Trợ giảng AI đồng hành cùng em. Chỗ nào chưa rõ, em chọn gợi ý nhanh hoặc hỏi mình nhé!';
$string['enabled'] = 'Bật Trợ giảng AI';
$string['enabled_desc'] = 'Bật tích hợp Trợ giảng AI cho các khóa học và hoạt động được hỗ trợ.';
$string['error_analytics_log_unavailable'] = 'Không đọc được nhật ký chuẩn của Moodle để thống kê.';
$string['error_attempt_not_owned'] = 'Người dùng được chỉ định không phải chủ của lượt làm bài này.';
$string['error_exam_active'] = 'Trợ giảng AI tạm khóa trong lúc bạn làm bài kiểm tra.';
$string['error_exam_build'] = 'Không lưu được đề kiểm tra.';
$string['error_exam_has_attempts'] = 'Đề kiểm tra đã có lượt làm. Không thể thay đổi danh sách câu hỏi.';
$string['error_exam_id_in_use'] = 'Mã hoạt động kiểm tra đã được sử dụng.';
$string['error_exam_insufficient_questions'] =
    'Chương {$a->chapter} có {$a->eligible} câu hợp lệ, cần {$a->required} câu.';
$string['error_exam_invalid_dates'] = 'Thời điểm đóng đề phải sau thời điểm mở đề.';
$string['error_exam_no_question_bank'] = 'Khóa học chưa có ngân hàng câu hỏi đã nhập theo chương.';
$string['error_exam_question_filters'] = 'Cần bật bộ lọc category và tag câu hỏi của Moodle để tạo đề kiểm tra.';
$string['error_invalid_jwt'] = 'Token JWT không hợp lệ.';
$string['error_jwt_expired'] = 'Token JWT đã hết hạn.';
$string['error_lesson_not_found'] = 'Không tìm thấy ánh xạ bài học cho hoạt động học tập này.';
$string['error_missing_jwt_secret'] = 'Chưa cấu hình khóa bí mật JWT.';
$string['error_quiz_event_delivery'] = 'Tạm thời không gửi được kết quả lượt làm bài đến Trợ giảng AI.';
$string['error_tutor_scope'] = 'Hoạt động nằm ngoài phạm vi của phiên Trợ giảng AI.';
$string['escalation_acknowledge'] = 'Đã xử lý';
$string['escalation_empty'] = 'Chưa có cảnh báo để hiển thị.';
$string['escalation_list'] = 'Cảnh báo từ Trợ giảng AI';
$string['escalation_noactivity'] = 'Không có thông tin hoạt động';
$string['escalation_notification'] = 'Học sinh: {$a->student}
Khóa học: {$a->course}
Bài học: {$a->activity}
Lý do: {$a->reason}
Mức độ: {$a->urgency}
Tóm tắt: {$a->summary}
Trích đoạn lời học sinh:
{$a->events}
Xem cảnh báo: {$a->url}';
$string['escalation_reason_content_error'] = 'Nội dung bài học có lỗi';
$string['escalation_reason_inappropriate_behavior'] = 'Hành vi không phù hợp';
$string['escalation_reason_persistent_struggle'] = 'Học sinh vẫn gặp khó khăn sau khi được gợi ý';
$string['escalation_reason_wellbeing_concern'] = 'Học sinh cần hỗ trợ về tâm lý hoặc an toàn';
$string['escalation_record_details'] = 'Học sinh {$a->student} · Bài học {$a->activity}'
    . ' · {$a->time} · {$a->urgency} · {$a->status}';
$string['escalation_status_acknowledged'] = 'Đã xử lý';
$string['escalation_status_open'] = 'Cần xử lý';
$string['escalation_subject'] = 'Cảnh báo từ Trợ giảng AI ({$a})';
$string['escalation_task_send_updates'] = 'Gửi cảnh báo đang chờ từ Trợ giảng AI';
$string['escalation_timeline'] = 'Dòng thời gian';
$string['escalation_update_subject'] = 'Cập nhật cảnh báo từ Trợ giảng AI ({$a})';
$string['escalation_urgency_high'] = 'Khẩn cấp';
$string['escalation_urgency_normal'] = 'Thông thường';
$string['exam_section'] = 'Kiểm tra';
$string['gaps_card_incomplete'] = 'Học chưa đủ';
$string['gaps_card_incomplete_sub'] = 'Đang học: {$a->partial} · Chưa học: {$a->nodata}';
$string['gaps_card_students'] = 'Có lỗ hổng';
$string['gaps_card_theory_avg'] = 'Đọc lý thuyết';
$string['gaps_card_top'] = 'Cần ôn nhất';
$string['gaps_chapter_short'] = 'Chương {$a->num} ({$a->count} bài)';
$string['gaps_class_hotspots'] = 'Cả lớp hổng nhiều:';
$string['gaps_col_level'] = 'Đánh giá';
$string['gaps_col_misconceptions'] = 'Hiểu lầm AI & Nhận xét tiến độ';
$string['gaps_col_progress'] = 'Tiến độ';
$string['gaps_col_recommendation'] = 'Cần học tiếp';
$string['gaps_col_scores'] = 'Điểm bài tập & Thi';
$string['gaps_col_theory'] = 'Lý thuyết & Thời lượng';
$string['gaps_col_topics'] = 'Kiến thức hổng';
$string['gaps_exam_short'] = 'Thi';
$string['gaps_lesson_finish_theory'] = 'Đọc nốt lý thuyết';
$string['gaps_lesson_relearn'] = 'Ôn & làm lại';
$string['gaps_lesson_unstarted'] = 'Chưa học';
$string['gaps_level_incomplete'] = 'Chưa đủ bài & lý thuyết';
$string['gaps_level_mastered'] = 'Nắm vững';
$string['gaps_level_no_data'] = 'Chưa bắt đầu';
$string['gaps_level_reinforce'] = 'Cần củng cố';
$string['gaps_level_urgent'] = 'Cần hỗ trợ gấp';
$string['gaps_more'] = 'Xem thêm ({$a})';
$string['gaps_no_score_yet'] = 'chưa có điểm';
$string['gaps_none_detected'] = 'Chưa phát hiện lỗ hổng';
$string['gaps_reason_few_quizzes'] =
    'Mới làm {$a->done}/{$a->total} đề luyện tập — chưa đủ điểm số bao phủ các chuyên đề của khóa.';
$string['gaps_reason_low_theory'] =
    'Mới xem {$a->read}/{$a->total} mục lý thuyết (thời lượng {$a->duration}) — chưa học đủ lý thuyết.';
$string['gaps_reason_no_scores'] = 'Chưa nộp đề luyện tập hay bài kiểm tra nào để đánh giá điểm số.';
$string['gaps_reason_quiz_fallback'] = 'Còn làm sai câu hỏi thuộc phần "{$a}", cần xem lại lý thuyết và ví dụ mẫu.';
$string['gaps_reason_skimmed'] =
    'Thời lượng đọc lý thuyết quá ngắn ({$a->duration} cho {$a->read} mục) — cần đọc kỹ lại bài học.';
$string['gaps_rec_mastered'] = 'Đã hoàn thành đủ thời lượng lý thuyết và đạt điểm tốt các phần đã học.';
$string['gaps_rec_no_data'] = 'Nhắc học sinh bắt đầu đọc lý thuyết và làm bài tập tự luyện.';
$string['gaps_rec_practice_tutor'] = 'Luyện thêm bài tập và hỏi gợi ý từng bước với Trợ giảng AI.';
$string['gaps_rec_review_lessons'] = 'Ôn lại bài: {$a}';
$string['gaps_step_exam'] = 'Cần làm đề thi:';
$string['gaps_step_finish'] = 'Hoàn thành bài đang dở:';
$string['gaps_step_next'] = 'Học tiếp ngay:';
$string['gaps_step_relearn'] = 'Ôn & làm lại (điểm thấp):';
$string['gaps_step_remaining'] = 'Chưa học:';
$string['gaps_todo_quiz'] = 'chưa làm BT';
$string['gaps_top_start_ch1'] = 'Chương 1: Số học & Lũy thừa';
$string['gaps_unit_lessons'] = 'bài';
$string['gaps_wrong_count'] = 'sai {$a} câu';
$string['home_cta_courses'] = 'Vào khóa học của tôi';
$string['home_cta_dashboard'] = 'Xem lịch học';
$string['home_cta_login'] = 'Đăng nhập để bắt đầu';
$string['home_feature_plan'] = 'Chọn lộ trình 7 hoặc 14 ngày, nhận thông báo trước mỗi buổi học.';
$string['home_feature_plan_title'] = 'Lịch học và nhắc nhở';
$string['home_feature_practice'] = 'Làm bài nhiều lần, biết đúng sai ngay và xem lời giải sau khi nộp.';
$string['home_feature_practice_title'] = 'Luyện tập chấm ngay';
$string['home_feature_read'] = 'Lý thuyết, công thức và ví dụ mẫu tóm gọn, đọc rõ trên máy tính và điện thoại.';
$string['home_feature_read_title'] = 'Bài đọc theo chủ đề';
$string['home_feature_report'] = 'Thầy cô theo dõi tiến độ, kiến thức còn hổng và nhận cảnh báo khi em cần giúp.';
$string['home_feature_report_title'] = 'Báo cáo cho giáo viên';
$string['home_feature_tutor'] = 'Gợi ý từng bước để em tự giải, không đưa sẵn đáp án; tự khóa khi em làm bài kiểm tra.';
$string['home_feature_tutor_title'] = 'Trợ giảng AI';
$string['home_features_heading'] = 'Trên VCS có gì?';
$string['home_greeting'] = 'Chào các bạn!';
$string['home_lead'] = 'VCS là nền tảng học trực tuyến cho học sinh THCS: '
    . 'bài đọc ngắn gọn theo chủ đề, bài luyện tập chấm ngay và '
    . 'Trợ giảng AI sẽ đồng hành cùng bạn chinh phục kiến thức.';
$string['home_stat_courses'] = 'khóa học';
$string['home_stat_lessons'] = 'bài học';
$string['home_stat_practice'] = 'bài luyện tập';
$string['home_step1'] = 'Mở bài đọc của chủ đề theo lịch học.';
$string['home_step1_title'] = 'Đọc bài';
$string['home_step2'] = 'Làm bài luyện tập; vướng chỗ nào thì hỏi Trợ giảng AI.';
$string['home_step2_title'] = 'Luyện tập';
$string['home_step3'] = 'Cuối lộ trình, làm bài kiểm tra tổng hợp để biết mình tiến bộ đến đâu.';
$string['home_step3_title'] = 'Kiểm tra';
$string['home_steps_heading'] = 'Học thế nào?';
$string['home_title'] = 'Học Toán THCS theo lộ trình, có Trợ giảng AI bên cạnh';
$string['jwt_secret'] = 'Khóa bí mật JWT';
$string['jwt_secret_desc'] = 'Khóa bí mật dùng chung chuẩn HS256 để ký token ngắn hạn gửi tới dịch vụ Agent.';
$string['messageprovider:escalation'] = 'Cảnh báo khóa học từ Trợ giảng AI';
$string['messageprovider:study_reminder'] = 'Thông báo nhắc lịch học VCS';
$string['monitor_agent'] = 'Agent';
$string['monitor_agents'] = 'Hoạt động agent';
$string['monitor_alerts'] = 'Cảnh báo gần đây';
$string['monitor_blocked'] = 'Chặn';
$string['monitor_cost'] = 'Chi phí (USD)';
$string['monitor_day'] = 'Ngày';
$string['monitor_days'] = '{$a} ngày';
$string['monitor_down'] = 'Không hữu ích';
$string['monitor_error_rate'] = '% lỗi';
$string['monitor_eval'] = 'eval';
$string['monitor_new_alerts'] = 'Cảnh báo mới';
$string['monitor_no_alerts'] = 'Chưa có cảnh báo';
$string['monitor_no_data'] = 'Chưa có dữ liệu';
$string['monitor_open_phoenix'] = 'Mở Phoenix';
$string['monitor_p95'] = 'p95 (ms)';
$string['monitor_pass_rate'] = 'Tỉ lệ đạt';
$string['monitor_period'] = 'Khoảng thời gian';
$string['monitor_quality'] = 'Chất lượng Tutor';
$string['monitor_refusals'] = 'Từ chối';
$string['monitor_runs'] = 'Lượt';
$string['monitor_samples'] = 'Số mẫu';
$string['monitor_status_failed'] = 'Gửi lỗi';
$string['monitor_status_queued'] = 'Chờ gửi';
$string['monitor_status_sending'] = 'Đang gửi';
$string['monitor_status_sent'] = 'Đã gửi';
$string['monitor_status_suppressed'] = 'Bỏ qua';
$string['monitor_status_uncertain'] = 'Chưa xác nhận';
$string['monitor_status_unknown'] = 'Không rõ';
$string['monitor_title'] = 'Giám sát agent';
$string['monitor_today'] = 'Hôm nay';
$string['monitor_total_runs'] = 'Tổng lượt';
$string['monitor_unavailable'] = 'Tạm thời không tải được dữ liệu giám sát.';
$string['monitor_up'] = 'Hữu ích';
$string['mycourses_complete'] = 'Em đã hoàn thành tất cả bài học.';
$string['mycourses_continue'] = 'Học tiếp';
$string['mycourses_exam'] = 'Kiểm tra';
$string['mycourses_lessons'] = '{$a->done}/{$a->total} bài đã xong';
$string['mycourses_next'] = 'Tiếp theo: {$a}';
$string['mycourses_practice'] = 'Luyện tập';
$string['mycourses_progress'] = 'Tiến độ khóa học';
$string['mycourses_review'] = 'Ôn lại';
$string['mycourses_score'] = '{$a}/10';
$string['mycourses_start'] = 'Bắt đầu học';
$string['mycourses_theory'] = 'Lý thuyết';
$string['participants_search_empty'] = 'Không tìm thấy học sinh phù hợp.';
$string['participants_search_label'] = 'Tìm học sinh';
$string['participants_search_placeholder'] = 'Tìm theo tên hoặc mã học sinh';
$string['participants_search_result'] = 'Hiển thị {$a->shown}/{$a->total}';
$string['phoenix_url'] = 'URL Phoenix';
$string['phoenix_url_desc'] = 'Liên kết HTTP hoặc HTTPS tới Phoenix trên trang giám sát. Có thể để trống.';
$string['planner_applied_toast'] = 'Đã gắn "{$a->plan}" ({$a->count} buổi · khung {$a->time}) lên Lịch học của bạn.';
$string['planner_apply_btn'] = 'Lưu lịch học';
$string['planner_badge_balanced'] = 'Khuyên dùng';
$string['planner_badge_intensive'] = 'Trong ngày';
$string['planner_badge_relaxed'] = '14 ngày';
$string['planner_change'] = 'Đổi lịch';
$string['planner_confirm_body'] =
    'Lộ trình "{$a->plan}" cho khóa {$a->course} ({$a->count} buổi, khung {$a->time}) đã gắn lên Lịch kèm nhắc giờ.';
$string['planner_confirm_subject'] = 'Đã bật lịch học VCS: {$a}';
$string['planner_desc_balanced'] = '7 buổi, 45 phút mỗi ngày, buổi cuối làm kiểm tra.';
$string['planner_desc_intensive'] = '2 buổi ôn và 1 bài kiểm tra ngay hôm nay.';
$string['planner_desc_relaxed'] = '14 buổi, 30 phút mỗi ngày, ôn kỹ từng dạng bài.';
$string['planner_empty'] = 'Chưa có buổi học nào. Chọn lộ trình rồi bấm Lưu lịch học.';
$string['planner_event_exam_guide'] = 'Làm đề kiểm tra tổng hợp độc lập (Trợ giảng AI tạm khóa trong lúc làm bài).';
$string['planner_event_study_guide'] = 'Đọc lý thuyết trọng tâm, làm bài tập tự luyện và hỏi Trợ giảng AI khi vướng.';
$string['planner_heading'] = 'Lịch học';
$string['planner_legend_exam'] = 'Kiểm tra';
$string['planner_legend_practice'] = 'Luyện tập';
$string['planner_legend_theory'] = 'Lý thuyết';
$string['planner_next_label'] = 'Buổi học tới';
$string['planner_notify_active'] = 'nhắc trước 30 phút';
$string['planner_notify_muted'] = 'không nhắc';
$string['planner_notify_toggle'] = 'Nhắc em trước 30 phút';
$string['planner_open_lesson'] = 'Vào học';
$string['planner_plan_balanced'] = 'Lộ trình 7 ngày';
$string['planner_plan_intensive'] = 'Ôn trong ngày';
$string['planner_plan_relaxed'] = 'Lộ trình 14 ngày';
$string['planner_progress'] = 'Đã qua {$a->done}/{$a->total} buổi';
$string['planner_reminder_body'] = 'Sắp đến giờ học trên VCS: {$a->session} ({$a->time}). Vào bài học: {$a->url}';
$string['planner_reminder_off'] = 'Đang tắt nhắc học';
$string['planner_reminder_subject'] = 'Nhắc lịch học VCS: {$a}';
$string['planner_reminder_tag'] = 'Nhắc học: {$a}';
$string['planner_roadmap'] = 'Lộ trình';
$string['planner_session_title'] = 'Buổi {$a->num}: {$a->topic}';
$string['planner_setup'] = 'Thiết lập lịch học';
$string['planner_tag_exam'] = '[Kiểm tra]';
$string['planner_tag_practice'] = '[Luyện tập]';
$string['planner_tag_theory'] = '[Lý thuyết]';
$string['planner_task_send_reminders'] = 'Gửi thông báo nhắc lịch học VCS';
$string['planner_time_0800'] = '08:00 sáng';
$string['planner_time_1430'] = '14:30 chiều';
$string['planner_time_1930'] = '19:30 tối';
$string['planner_time_2030'] = '20:30 tối';
$string['planner_time_label'] = 'Giờ học';
$string['planner_title_dashboard'] = 'Lịch học của em';
$string['planner_upcoming'] = 'Các buổi tiếp theo';
$string['planner_view_calendar'] = 'Xem Lịch học VCS';
$string['planner_when_date'] = '{$a->date}, {$a->time}';
$string['planner_when_today'] = 'Hôm nay, {$a}';
$string['planner_when_tomorrow'] = 'Ngày mai, {$a}';
$string['pluginname'] = 'Trợ giảng AI';
$string['quizgen_add_question'] = 'Thêm câu hỏi';
$string['quizgen_back_course'] = 'Quay lại khóa học';
$string['quizgen_banner_title'] = 'Tạo đề kiểm tra hoặc bài luyện tập từ tệp PDF, Word.';
$string['quizgen_btn_extract'] = 'Phân tích đề';
$string['quizgen_btn_publish'] = 'Đăng đề vào khóa học';
$string['quizgen_btn_reupload'] = 'Chọn tệp khác';
$string['quizgen_create_another'] = 'Tạo đề khác';
$string['quizgen_diff_easy'] = 'Dễ';
$string['quizgen_diff_hard'] = 'Khó';
$string['quizgen_diff_medium'] = 'Trung bình';
$string['quizgen_err_agent_failed'] = 'AI chưa phân tích được tệp đề này. Vui lòng kiểm tra lại tệp và thử lại.';
$string['quizgen_err_agent_unconfigured'] = 'Chưa cấu hình kết nối tới dịch vụ AI Agent.';
$string['quizgen_err_agent_unreachable'] = 'Không kết nối được tới dịch vụ AI Agent. Vui lòng thử lại sau ít giây.';
$string['quizgen_err_course_locked'] = 'Khóa học đang được cập nhật dữ liệu. Vui lòng thử lại sau vài giây.';
$string['quizgen_err_empty_input'] = 'Vui lòng chọn tệp đề bài (.pdf, .docx, .txt, .md) hoặc dán nội dung câu hỏi.';
$string['quizgen_err_empty_stem'] = 'Mọi câu hỏi được tích chọn đều phải có nội dung câu hỏi.';
$string['quizgen_err_file_too_large'] = 'Tệp tải lên vượt quá giới hạn 15 MB.';
$string['quizgen_err_invalid_name'] = 'Vui lòng nhập tên đề hợp lệ (tối đa 255 ký tự).';
$string['quizgen_err_invalid_qtype'] = 'Loại câu hỏi không hợp lệ.';
$string['quizgen_err_mcq_answer'] = 'Câu hỏi trắc nghiệm phải có đáp án đúng thuộc một trong các lựa chọn đã điền (A, B, C, D).';
$string['quizgen_err_mcq_choices'] = 'Câu hỏi trắc nghiệm cần ít nhất 2 phương án trả lời không trống.';
$string['quizgen_err_no_questions'] = 'AI không tìm thấy câu hỏi nào trong tài liệu đã tải lên.';
$string['quizgen_err_none_selected'] = 'Vui lòng tích chọn ít nhất 1 câu hỏi để đưa vào đề Quiz.';
$string['quizgen_err_numeric_answer'] = 'Câu hỏi điền số phải có đáp án là một giá trị số hợp lệ.';
$string['quizgen_err_short_answer'] = 'Câu hỏi trả lời ngắn phải có đáp án chuẩn không trống.';
$string['quizgen_err_upload_failed'] = 'Tải tệp lên không thành công. Vui lòng chọn lại tệp.';
$string['quizgen_extracting_wait'] = 'AI đang đọc đề, khoảng 15–45 giây…';
$string['quizgen_field_answer'] = 'Đáp án đúng';
$string['quizgen_field_attempts'] = 'Số lượt làm (0 = không giới hạn)';
$string['quizgen_field_file'] = 'Tệp đề';
$string['quizgen_field_kc'] = 'Chủ đề kiến thức (KC)';
$string['quizgen_field_mode'] = 'Loại đề';
$string['quizgen_field_name'] = 'Tên đề';
$string['quizgen_field_note'] = 'Ghi chú cho AI';
$string['quizgen_field_paste'] = 'Hoặc dán nội dung đề';
$string['quizgen_field_section'] = 'Đặt vào mục';
$string['quizgen_field_solution'] = 'Lời giải / hướng dẫn chấm';
$string['quizgen_field_stem'] = 'Đề bài (công thức viết trong $...$)';
$string['quizgen_field_timelimit'] = 'Thời gian (phút, 0 = không giới hạn)';
$string['quizgen_field_tolerance'] = 'Sai số cho phép';
$string['quizgen_file_help'] = 'PDF (kể cả bản scan), .docx, .txt, .md; tối đa 15 MB.';
$string['quizgen_heading'] = 'Tạo đề bằng AI';
$string['quizgen_kc_none'] = '— Không gắn KC —';
$string['quizgen_mode_exam_desc'] = 'Khóa Trợ giảng AI khi làm bài; điểm /10 vào báo cáo.';
$string['quizgen_mode_exam_short'] = 'Kiểm tra (khóa Trợ giảng AI)';
$string['quizgen_mode_exam_title'] = 'Kiểm tra';
$string['quizgen_mode_practice_desc'] = 'Trợ giảng AI gợi ý từng bước, không lộ đáp án.';
$string['quizgen_mode_practice_short'] = 'Luyện tập (có Trợ giảng AI)';
$string['quizgen_mode_practice_title'] = 'Luyện tập';
$string['quizgen_more_options'] = 'Tùy chọn khác';
$string['quizgen_name_placeholder'] = 'Ví dụ: Kiểm tra giữa kỳ Toán 9';
$string['quizgen_note_placeholder'] = 'Ví dụ: chỉ lấy 10 câu trắc nghiệm đầu';
$string['quizgen_open_quiz'] = 'Mở đề';
$string['quizgen_paste_placeholder'] = 'Dán đề từ Word, Google Docs hoặc Zalo';
$string['quizgen_qtype_essay'] = 'Tự luận (GV chấm)';
$string['quizgen_qtype_mcq'] = 'Trắc nghiệm A–D';
$string['quizgen_qtype_numeric'] = 'Điền số';
$string['quizgen_qtype_short'] = 'Trả lời ngắn';
$string['quizgen_question_num'] = 'Câu {$a}';
$string['quizgen_review_heading'] = 'Câu hỏi AI đã tách ({$a})';
$string['quizgen_section_exam_end'] = 'Mục Kiểm tra (cuối khóa)';
$string['quizgen_settings_heading'] = 'Thông tin đề';
$string['quizgen_subheading'] = 'AI tách câu hỏi và đáp án từ tệp; thầy cô duyệt lại rồi đăng.';
$string['quizgen_success_body'] = 'Đề "{$a->name}" có {$a->count} câu ({$a->mode}). Học sinh làm được ngay.';
$string['quizgen_success_heading'] = 'Đã đăng đề vào khóa học';
$string['quizgen_title'] = 'Tạo đề bằng AI';
$string['quizgen_toolbar_btn'] = 'Tạo đề bằng AI';
$string['report_agent_offline'] = 'Chưa lấy được số liệu Trợ giảng AI; các số liệu khác vẫn đầy đủ.';
$string['report_back_to_class'] = 'Cả lớp';
$string['report_card_exams'] = 'Kiểm tra';
$string['report_card_practice'] = 'Luyện tập đúng';
$string['report_card_reading'] = 'Đọc lý thuyết';
$string['report_card_students'] = 'Học sinh tham gia';
$string['report_card_tutor'] = 'Trợ giảng AI';
$string['report_col_activity'] = 'Hoạt động gần nhất';
$string['report_col_alerts'] = 'Cảnh báo mở';
$string['report_col_attempts'] = 'Số lượt nộp';
$string['report_col_best_score'] = 'Kết quả cao nhất';
$string['report_col_code'] = 'Mã HS';
$string['report_col_duration'] = 'Thời gian làm';
$string['report_col_exam'] = 'Đề kiểm tra';
$string['report_col_exam_score'] = 'Điểm kiểm tra (/10)';
$string['report_col_exam_status'] = 'Trạng thái thi';
$string['report_col_finished_at'] = 'Thời điểm nộp';
$string['report_col_kc'] = 'Mã kiến thức (KC)';
$string['report_col_lesson'] = 'Bài học';
$string['report_col_mastery'] = 'Nắm vững KC';
$string['report_col_practice_accuracy'] = 'Độ chính xác luyện tập';
$string['report_col_practice_attempts'] = 'Lượt luyện tập';
$string['report_col_practice_done'] = 'Bài tập tự luyện';
$string['report_col_questions'] = 'Số câu đúng';
$string['report_col_reading'] = 'Đọc lý thuyết';
$string['report_col_review'] = 'Bài làm';
$string['report_col_student'] = 'Học sinh';
$string['report_col_trend'] = 'Xu hướng 7 ngày';
$string['report_col_tutor_turns'] = 'Hỏi Trợ giảng AI';
$string['report_download'] = 'Tải về';
$string['report_download_csv'] = 'CSV';
$string['report_download_xlsx'] = 'Excel';
$string['report_empty_exams'] = 'Khóa học chưa có đề kiểm tra tổng hợp nào.';
$string['report_empty_kc'] = 'Chưa có dữ liệu mức độ nắm vững theo KC.';
$string['report_empty_lessons'] = 'Khóa học chưa có bài đọc hoặc đề luyện tập đang hiển thị.';
$string['report_empty_misconceptions'] = 'Không có hiểu lầm đang mở.';
$string['report_empty_sessions'] = 'Chưa có phiên trao đổi hoàn tất với Trợ giảng AI.';
$string['report_empty_students'] = 'Chưa có học sinh nào đang ghi danh trong khóa học này.';
$string['report_exam_finished'] = 'Đã nộp';
$string['report_exam_inprogress'] = 'Đang làm';
$string['report_exam_not_started'] = 'Chưa làm';
$string['report_level_not_yet'] = 'còn vướng';
$string['report_level_partial'] = 'hiểu một phần';
$string['report_level_understood'] = 'đã hiểu';
$string['report_level_unknown'] = 'chưa rõ';
$string['report_review_attempt'] = 'Xem bài làm';
$string['report_search_placeholder'] = 'Tìm học sinh, mã số hoặc chủ đề';
$string['report_section_exams'] = 'Bài kiểm tra';
$string['report_section_kc'] = 'Nắm vững theo KC';
$string['report_section_lessons'] = 'Tiến độ từng bài';
$string['report_section_misconceptions'] = 'Hiểu lầm cần lưu ý';
$string['report_section_sessions'] = 'Phiên hỏi Trợ giảng AI';
$string['report_session_meta'] = '{$a->time} · {$a->turns} lượt hỏi · gợi ý tối đa bậc {$a->hint}';
$string['report_tab_alerts'] = 'Cảnh báo';
$string['report_tab_gaps'] = 'Kiến thức hổng';
$string['report_tab_results'] = 'Kết quả';
$string['report_title'] = 'Báo cáo học tập';
$string['report_unit_attempts'] = 'lượt';
$string['report_unit_chapters'] = 'mục';
$string['report_unit_minutes'] = 'phút';
$string['report_unit_quizzes'] = 'đề';
$string['report_unit_sessions'] = 'phiên';
$string['report_unit_turns'] = 'lượt';
$string['report_unit_weak_kc'] = 'KC yếu';
