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
$string['jwt_secret'] = 'Khoá bí mật JWT';
$string['jwt_secret_desc'] = 'Khoá bí mật dùng chung chuẩn HS256 để ký token ngắn hạn gửi tới dịch vụ Agent.';
$string['messageprovider:escalation'] = 'Cảnh báo khoá học từ Trợ giảng AI';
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
$string['report_download_csv'] = 'Tải CSV kết quả lớp';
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
$string['report_section_exams'] = 'Kết quả bài kiểm tra tổng hợp';
$string['report_section_kc'] = 'Mức độ nắm vững kiến thức (KC)';
$string['report_section_lessons'] = 'Tiến độ từng bài học (Lý thuyết & Bài tập tự luyện)';
$string['report_section_misconceptions'] = 'Hiểu lầm đang mở cần lưu ý';
$string['report_section_sessions'] = 'Tóm tắt các phiên trao đổi với Trợ giảng AI';
$string['report_session_meta'] = '{$a->time} · {$a->turns} lượt hỏi · gợi ý tối đa bậc {$a->hint}';
$string['report_title'] = 'Thống kê kết quả học sinh';
$string['report_unit_attempts'] = 'lượt';
$string['report_unit_chapters'] = 'mục';
$string['report_unit_minutes'] = 'phút';
$string['report_unit_quizzes'] = 'đề';
$string['report_unit_sessions'] = 'phiên';
$string['report_unit_turns'] = 'lượt';
$string['report_unit_weak_kc'] = 'KC yếu';
