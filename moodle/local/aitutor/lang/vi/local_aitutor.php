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
$string['error_invalid_jwt'] = 'Token JWT không hợp lệ.';
$string['error_jwt_expired'] = 'Token JWT đã hết hạn.';
$string['error_lesson_not_found'] = 'Không tìm thấy ánh xạ bài học cho hoạt động học tập này.';
$string['error_missing_jwt_secret'] = 'Chưa cấu hình khoá bí mật JWT.';
$string['error_quiz_event_delivery'] = 'Tạm thời không gửi được kết quả lượt làm bài đến Trợ giảng AI.';
$string['error_tutor_scope'] = 'Hoạt động nằm ngoài phạm vi của phiên Trợ giảng AI.';
$string['jwt_secret'] = 'Khoá bí mật JWT';
$string['jwt_secret_desc'] = 'Khoá bí mật dùng chung chuẩn HS256 để ký token ngắn hạn gửi tới dịch vụ Agent.';
$string['pluginname'] = 'Trợ giảng AI';
