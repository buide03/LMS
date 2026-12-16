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
$string['aitutor:manage'] = 'Quản trị cấu hình và dịch vụ web AI Tutor';
$string['aitutor:use'] = 'Sử dụng Trợ giảng AI';
$string['aitutor:viewescalations'] = 'Xem và xử lý cảnh báo Trợ giảng AI trong khoá học';
$string['aitutor:viewreports'] = 'Xem báo cáo học tập của Trợ giảng AI';
$string['alerts_card_acknowledged'] = 'Đã xác nhận xử lý';
$string['alerts_card_high'] = 'Mức độ khẩn cấp';
$string['alerts_card_open'] = 'Cảnh báo đang mở';
$string['alerts_card_total'] = 'Tổng số cảnh báo';
$string['alerts_col_activity'] = 'Hoạt động';
$string['alerts_col_reason'] = 'Lý do cảnh báo';
$string['alerts_col_status'] = 'Trạng thái';
$string['alerts_col_summary'] = 'Tóm tắt hội thoại AI';
$string['alerts_col_time'] = 'Thời điểm';
$string['alerts_col_urgency'] = 'Mức độ';
$string['chat_close'] = 'Đóng khung chat';
$string['chat_error'] = 'Trợ giảng AI tạm thời không phản hồi. Bạn thử lại sau một chút nhé.';
$string['chat_memory_notice'] = 'Trợ giảng AI ghi nhớ những gì bạn đã hỏi để hỗ trợ tốt hơn; thầy cô xem được bản tóm tắt.';
$string['chat_message'] = 'Bạn muốn hỏi gì?';
$string['chat_send'] = 'Gửi';
$string['chat_waiting'] = 'Trợ giảng AI đang trả lời…';
$string['enabled'] = 'Bật Trợ giảng AI';
$string['enabled_desc'] = 'Bật tích hợp Trợ giảng AI cho các khoá học và hoạt động được hỗ trợ.';
$string['error_analytics_log_unavailable'] = 'Không đọc được nhật ký chuẩn của Moodle để thống kê.';
$string['error_attempt_not_owned'] = 'Người dùng được chỉ định không phải chủ của lượt làm bài này.';
$string['error_exam_active'] = 'Trợ giảng AI tạm khoá trong lúc bạn làm bài kiểm tra.';
$string['error_exam_build'] = 'Không lưu được đề kiểm tra.';
$string['error_exam_has_attempts'] = 'Đề kiểm tra đã có lượt làm. Không thể thay đổi danh sách câu hỏi.';
$string['error_exam_id_in_use'] = 'Mã hoạt động kiểm tra đã được sử dụng.';
$string['error_exam_insufficient_questions'] =
    'Chương {$a->chapter} có {$a->eligible} câu hợp lệ, cần {$a->required} câu.';
$string['error_exam_invalid_dates'] = 'Thời điểm đóng đề phải sau thời điểm mở đề.';
$string['error_exam_no_question_bank'] = 'Khoá học chưa có ngân hàng câu hỏi đã nhập theo chương.';
$string['error_exam_question_filters'] = 'Cần bật bộ lọc category và tag câu hỏi của Moodle để tạo đề kiểm tra.';
$string['error_invalid_jwt'] = 'Token JWT không hợp lệ.';
$string['error_jwt_expired'] = 'Token JWT đã hết hạn.';
$string['error_lesson_not_found'] = 'Không tìm thấy ánh xạ bài học cho hoạt động học tập này.';
$string['error_missing_jwt_secret'] = 'Chưa cấu hình khoá bí mật JWT.';
$string['error_quiz_event_delivery'] = 'Tạm thời không gửi được kết quả lượt làm bài đến Trợ giảng AI.';
$string['error_tutor_scope'] = 'Hoạt động nằm ngoài phạm vi của phiên Trợ giảng AI.';
$string['escalation_acknowledge'] = 'Đã xử lý';
$string['escalation_empty'] = 'Chưa có cảnh báo để hiển thị.';
$string['escalation_list'] = 'Cảnh báo từ Trợ giảng AI';
$string['escalation_noactivity'] = 'Không có thông tin hoạt động';
$string['escalation_notification'] = 'Học sinh: {$a->student}
Khoá học: {$a->course}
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
$string['gaps_card_incomplete'] = 'Chưa đủ lý thuyết & bài làm';
$string['gaps_card_incomplete_sub'] = 'Đang học dở: {$a->partial} · Chưa học: {$a->nodata}';
$string['gaps_card_students'] = 'Học sinh có lỗ hổng / điểm thấp';
$string['gaps_card_students_sub'] = 'Cần ôn tập củng cố thêm';
$string['gaps_card_theory_avg'] = 'Lý thuyết & Thời lượng TB';
$string['gaps_card_top'] = 'Phần ưu tiên cần học / chữa';
$string['gaps_card_top_sub'] = 'Trọng tâm cả lớp hiện tại';
$string['gaps_card_total'] = 'Tổng lỗ hổng AI phát hiện';
$string['gaps_card_total_sub'] = 'Từ Trợ giảng AI & bài làm sai';
$string['gaps_card_urgent'] = 'Cần hỗ trợ gấp';
$string['gaps_chapter_short'] = 'Chương {$a->num} ({$a->count} bài)';
$string['gaps_class_hotspots'] = 'Các mảng kiến thức nhiều học sinh trong lớp đang hổng nhất:';
$string['gaps_col_level'] = 'Đánh giá';
$string['gaps_col_misconceptions'] = 'Hiểu lầm AI & Nhận xét tiến độ';
$string['gaps_col_recommendation'] = 'Phần cần học trong khoá';
$string['gaps_col_scores'] = 'Điểm bài tập & Thi';
$string['gaps_col_theory'] = 'Lý thuyết & Thời lượng';
$string['gaps_col_topics'] = 'Kiến thức & chủ đề bị hổng';
$string['gaps_exam_short'] = 'Thi';
$string['gaps_heading_full'] = 'Thống kê kiến thức hổng & Phần cần học của từng học sinh trong khoá';
$string['gaps_lesson_finish_theory'] = 'Đọc nốt lý thuyết';
$string['gaps_lesson_relearn'] = 'Ôn & làm lại';
$string['gaps_lesson_unstarted'] = 'Chưa học';
$string['gaps_level_incomplete'] = 'Chưa đủ bài & lý thuyết';
$string['gaps_level_mastered'] = 'Nắm vững';
$string['gaps_level_no_data'] = 'Chưa bắt đầu';
$string['gaps_level_reinforce'] = 'Cần củng cố';
$string['gaps_level_urgent'] = 'Cần hỗ trợ gấp';
$string['gaps_no_score_yet'] = 'chưa có điểm';
$string['gaps_none_detected'] = 'Chưa phát hiện lỗ hổng';
$string['gaps_reason_few_quizzes'] =
    'Mới làm {$a->done}/{$a->total} đề luyện tập — chưa đủ điểm số bao phủ các chuyên đề của khoá.';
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
$string['gaps_subheading'] =
    'Xét đồng thời tỉ lệ & thời lượng hoàn thành lý thuyết, điểm số bài tập/kiểm tra và phân tích lỗi sai từ Trợ giảng AI.';
$string['gaps_todo_quiz'] = 'chưa làm BT';
$string['gaps_top_start_ch1'] = 'Chương 1: Số học & Lũy thừa';
$string['gaps_unit_lessons'] = 'bài';
$string['gaps_wrong_count'] = 'sai {$a} câu';
$string['jwt_secret'] = 'Khoá bí mật JWT';
$string['jwt_secret_desc'] = 'Khoá bí mật dùng chung chuẩn HS256 để ký token ngắn hạn gửi tới dịch vụ Agent.';
$string['messageprovider:escalation'] = 'Cảnh báo khoá học từ Trợ giảng AI';
$string['messageprovider:study_reminder'] = 'Thông báo nhắc lịch học VCS';
$string['participants_search_empty'] = 'Không tìm thấy học sinh nào khớp tên hoặc mã số.';
$string['participants_search_label'] = 'Tìm kiếm học sinh';
$string['participants_search_placeholder'] = 'Nhập họ tên hoặc mã số học sinh (gõ có dấu hay không dấu đều được)...';
$string['participants_search_result'] = 'Đang hiển thị {$a->shown}/{$a->total} người';
$string['planner_applied_toast'] = 'Đã gắn "{$a->plan}" ({$a->count} buổi · khung {$a->time}) lên Lịch học của bạn.';
$string['planner_apply_btn'] = 'Áp dụng lên Lịch & Bật thông báo';
$string['planner_badge_balanced'] = 'Khuyên dùng · 7 ngày';
$string['planner_badge_intensive'] = 'Cấp tốc · Trong ngày';
$string['planner_badge_relaxed'] = 'Chắc gốc · 14 ngày';
$string['planner_confirm_body'] =
    'Lộ trình "{$a->plan}" cho khoá {$a->course} ({$a->count} buổi, khung {$a->time}) đã gắn lên Lịch kèm nhắc giờ.';
$string['planner_confirm_subject'] = 'Đã bật lịch học VCS: {$a}';
$string['planner_desc_balanced'] =
    '45 phút/ngày chia đều 7 chuyên đề (Lý thuyết + Bài tập cùng Trợ giảng AI) và ngày cuối Kiểm tra tổng hợp.';
$string['planner_desc_intensive'] =
    'Chia gọn kiến thức thành 2 ca ôn trọng tâm kèm 1 ca Kiểm tra tổng hợp ngay trong hôm nay.';
$string['planner_desc_relaxed'] =
    '30 phút/ngày trong 14 buổi nhỏ giúp nắm chắc từng dạng bài và luyện kỹ trước khi thi tổng hợp.';
$string['planner_event_exam_guide'] = 'Làm đề kiểm tra tổng hợp độc lập (Trợ giảng AI tạm khoá trong lúc làm bài).';
$string['planner_event_study_guide'] = 'Đọc lý thuyết trọng tâm, làm bài tập tự luyện và hỏi Trợ giảng AI khi vướng.';
$string['planner_heading'] = 'Gợi ý phân chia lịch học & Thông báo nhắc học';
$string['planner_legend_exam'] = 'Kiểm tra tổng hợp';
$string['planner_legend_practice'] = 'Luyện tập chuyên đề';
$string['planner_legend_theory'] = 'Lý thuyết & Trợ giảng AI';
$string['planner_legend_today'] = 'Hôm nay';
$string['planner_next_label'] = 'Nhắc lịch học sắp tới';
$string['planner_notify_active'] = 'Thông báo: Đang bật';
$string['planner_notify_muted'] = 'Thông báo: Đang tắt';
$string['planner_notify_toggle'] = 'Gửi thông báo nhắc trước giờ học 30 phút';
$string['planner_open_lesson'] = 'Vào học ngay';
$string['planner_plan_balanced'] = 'Lộ trình 7 ngày cân bằng';
$string['planner_plan_intensive'] = 'Ôn cấp tốc trong ngày';
$string['planner_plan_relaxed'] = 'Lộ trình 14 ngày chắc gốc';
$string['planner_reminder_body'] = 'Sắp đến giờ học trên VCS: {$a->session} ({$a->time}). Vào bài học: {$a->url}';
$string['planner_reminder_subject'] = 'Nhắc lịch học VCS: {$a}';
$string['planner_session_title'] = 'Buổi {$a->num}: {$a->topic}';
$string['planner_subheading'] =
    'Chọn nhịp độ phù hợp để hệ thống tự chia buổi học lên Lịch tháng và gửi thông báo nhắc trước giờ học.';
$string['planner_tag_exam'] = '[Kiểm tra]';
$string['planner_tag_practice'] = '[Luyện tập]';
$string['planner_tag_theory'] = '[Lý thuyết]';
$string['planner_task_send_reminders'] = 'Gửi thông báo nhắc lịch học VCS';
$string['planner_time_0800'] = '08:00 (Buổi sáng)';
$string['planner_time_1430'] = '14:30 (Buổi chiều)';
$string['planner_time_1930'] = '19:30 (Buổi tối · Gợi ý)';
$string['planner_time_2030'] = '20:30 (Buổi tối muộn)';
$string['planner_time_label'] = 'Khung giờ nhắc học';
$string['planner_today_prefix'] = 'Hôm nay';
$string['planner_today_synced'] = 'Đồng bộ đúng theo lịch thực tế bên ngoài (CN → T2..T7 · Giờ Việt Nam)';
$string['planner_view_calendar'] = 'Xem Lịch học VCS';
$string['pluginname'] = 'Trợ giảng AI';
$string['report_agent_offline'] =
    'Chưa kết nối được số liệu Trợ giảng AI; vẫn hiển thị đầy đủ kết quả đọc bài, luyện tập và thi trên Moodle.';
$string['report_back_to_class'] = 'Quay lại thống kê cả lớp';
$string['report_card_exams'] = 'Kiểm tra tổng hợp';
$string['report_card_practice'] = 'Độ chính xác luyện tập';
$string['report_card_reading'] = 'Đọc lý thuyết';
$string['report_card_students'] = 'Học sinh tham gia';
$string['report_card_tutor'] = 'Trợ giảng AI & KC';
$string['report_col_accuracy'] = 'Độ chính xác BT';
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
$string['report_download_csv'] = 'Tải CSV';
$string['report_download_xlsx'] = 'Xuất Excel (.xlsx)';
$string['report_empty_exams'] = 'Khoá học chưa có đề kiểm tra tổng hợp nào.';
$string['report_empty_kc'] = 'Chưa có dữ liệu mức độ nắm vững theo KC.';
$string['report_empty_lessons'] = 'Khoá học chưa có bài đọc hoặc đề luyện tập đang hiển thị.';
$string['report_empty_misconceptions'] = 'Không có hiểu lầm đang mở.';
$string['report_empty_sessions'] = 'Chưa có phiên trao đổi hoàn tất với Trợ giảng AI.';
$string['report_empty_students'] = 'Chưa có học sinh nào đang ghi danh trong khoá học này.';
$string['report_exam_finished'] = 'Đã nộp';
$string['report_exam_inprogress'] = 'Đang làm';
$string['report_exam_not_started'] = 'Chưa làm';
$string['report_level_not_yet'] = 'còn vướng';
$string['report_level_partial'] = 'hiểu một phần';
$string['report_level_understood'] = 'đã hiểu';
$string['report_level_unknown'] = 'chưa rõ';
$string['report_review_attempt'] = 'Xem bài làm';
$string['report_search_placeholder'] = 'Tìm nhanh theo họ tên, mã học sinh (VS...) hoặc chủ đề...';
$string['report_section_exams'] = 'Kết quả bài kiểm tra tổng hợp';
$string['report_section_kc'] = 'Mức độ nắm vững kiến thức (KC)';
$string['report_section_lessons'] = 'Tiến độ từng bài học (Lý thuyết & Bài tập tự luyện)';
$string['report_section_misconceptions'] = 'Hiểu lầm đang mở cần lưu ý';
$string['report_section_sessions'] = 'Tóm tắt các phiên trao đổi với Trợ giảng AI';
$string['report_session_meta'] = '{$a->time} · {$a->turns} lượt hỏi · gợi ý tối đa bậc {$a->hint}';
$string['report_tab_alerts'] = 'Cảnh báo từ Trợ giảng AI';
$string['report_tab_gaps'] = 'Thống kê kiến thức học sinh hổng do AI tổng hợp';
$string['report_tab_results'] = 'Thống kê kết quả học sinh';
$string['report_title'] = 'Thống kê kết quả học sinh';
$string['report_unit_attempts'] = 'lượt';
$string['report_unit_chapters'] = 'mục';
$string['report_unit_minutes'] = 'phút';
$string['report_unit_quizzes'] = 'đề';
$string['report_unit_sessions'] = 'phiên';
$string['report_unit_turns'] = 'lượt';
$string['report_unit_weak_kc'] = 'KC yếu';
