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
