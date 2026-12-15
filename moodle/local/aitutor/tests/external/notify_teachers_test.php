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
 * Tests for the escalation web service and teacher access.
 *
 * @package    local_aitutor
 * @category   test
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

namespace local_aitutor\external;

use context_course;
use context_system;
use core_external\external_api;
use core_external\util;
use local_aitutor\local\escalation;
use local_aitutor\task\send_escalation_updates;
use moodle_exception;
use stdClass;

/**
 * Cover escalation routing, coalescing, and course review permissions.
 *
 * @package    local_aitutor
 * @category   test
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 * @covers     \local_aitutor\external\notify_teachers
 * @covers     \local_aitutor\local\escalation
 * @covers     \local_aitutor\task\send_escalation_updates
 */
final class notify_teachers_test extends \advanced_testcase {
    /**
     * Create a permanent token for the current service user.
     *
     * @param string $service Service short name.
     * @return string Token presented to the REST function.
     */
    private function service_token(string $service = 'local_aitutor_service'): string {
        global $DB, $USER;
        $ws = $DB->get_record('external_services', ['shortname' => $service], '*', MUST_EXIST);
        $membership = ['externalserviceid' => $ws->id, 'userid' => $USER->id];
        if (!$DB->record_exists('external_services_users', $membership)) {
            $DB->insert_record('external_services_users', (object) $membership);
        }
        return util::generate_token(EXTERNAL_TOKEN_PERMANENT, $ws, $USER->id, context_system::instance());
    }

    /**
     * Invoke the service with the same token parameter used by Moodle REST.
     *
     * @param string $token Token for the REST request.
     * @param stdClass $course Student course.
     * @param stdClass $student Target student.
     * @param array $changes Optional escalation field overrides.
     * @return array Service receipt before REST serialization.
     */
    private function notify(string $token, stdClass $course, stdClass $student, array $changes = []): array {
        $params = $changes + [
            'courseid' => (int) $course->id,
            'userid' => (int) $student->id,
            'reason' => 'wellbeing_concern',
            'urgency' => 'normal',
            'summary' => 'Needs support',
            'excerpt' => 'A redacted excerpt',
        ];
        $post = $_POST;
        try {
            $_POST['wstoken'] = $token;
            return notify_teachers::execute(...$params);
        } finally {
            $_POST = $post;
        }
    }

    /**
     * A missing, expired, or different service token cannot write an escalation.
     */
    public function test_only_the_restricted_service_token_is_allowed(): void {
        global $DB;
        $this->resetAfterTest();
        $this->setAdminUser();
        $generator = $this->getDataGenerator();
        $course = $generator->create_course();
        $student = $generator->create_and_enrol($course, 'student');
        $DB->insert_record('external_services', (object) [
            'name' => 'Another service',
            'shortname' => 'another_service',
            'enabled' => 1,
            'restrictedusers' => 1,
            'timecreated' => time(),
            'downloadfiles' => 0,
            'uploadfiles' => 0,
        ]);
        $expired = $this->service_token();
        $DB->set_field('external_tokens', 'validuntil', time() - 1, ['token' => $expired]);
        foreach (['', $expired, $this->service_token('another_service')] as $token) {
            try {
                $this->notify($token, $course, $student);
                $this->fail('The request unexpectedly wrote an escalation.');
            } catch (moodle_exception $exception) {
                $this->assertSame('error_tutor_scope', $exception->errorcode);
            }
        }
        $this->assertSame(0, $DB->count_records('local_aitutor_escalation'));
    }

    /**
     * Only active course teachers receive the notification, and the same request is recorded once.
     */
    public function test_delivery_records_the_escalation_and_deduplicates_retries(): void {
        global $DB;
        $this->resetAfterTest();
        $this->setAdminUser();
        $generator = $this->getDataGenerator();
        $course = $generator->create_course(['fullname' => 'Course for escalation']);
        $other = $generator->create_course();
        $student = $generator->create_and_enrol($course, 'student', ['firstname' => 'Test student']);
        $editing = $generator->create_and_enrol($course, 'editingteacher');
        $teacher = $generator->create_and_enrol($course, 'teacher');
        $generator->create_and_enrol($course, 'teacher', ['suspended' => 1]);
        $generator->create_and_enrol($other, 'teacher');
        $activity = $generator->create_module('book', ['course' => $course->id, 'name' => 'Sample lesson']);
        $sink = $this->redirectMessages();
        $token = $this->service_token();
        $now = time();
        $event = ['cmid' => (int) $activity->cmid, 'requestid' => str_repeat('a', 32), 'occurredat' => $now - 60];
        $receipt = $this->notify($token, $course, $student, $event);
        $this->assertTrue($receipt['notified']);
        $wire = external_api::clean_returnvalue(notify_teachers::execute_returns(), $receipt);
        $this->assertSame(1, (int) $wire['notified']);
        $messages = $sink->get_messages();
        $this->assertEqualsCanonicalizing(
            [(int) $teacher->id, (int) $editing->id],
            array_map(static fn(stdClass $message): int => (int) $message->useridto, $messages),
        );
        foreach ($messages as $message) {
            $this->assertSame('escalation', $message->eventtype);
            $this->assertStringContainsString('Test student', $message->fullmessage);
            $this->assertStringContainsString('Course for escalation', $message->fullmessage);
            $this->assertStringContainsString('Sample lesson', $message->fullmessage);
            $this->assertStringContainsString('A redacted excerpt', $message->fullmessage);
            $this->assertStringContainsString('/local/aitutor/escalations.php', $message->contexturl);
        }
        $this->assertSame($receipt, $this->notify($token, $course, $student, ['excerpt' => 'Replacement'] + $event));
        $sink->close();
        $record = $DB->get_record('local_aitutor_escalation', ['id' => $receipt['escalation_id']], '*', MUST_EXIST);
        $report = $DB->get_record('local_aitutor_escalation_event', ['escalationid' => $record->id], '*', MUST_EXIST);
        $this->assertSame('A redacted excerpt', $report->excerpt);
        $this->assertSame('tool', $report->source);
        $this->assertSame('open', $record->status);
        $this->assertSame('high', $record->urgency);
        $this->assertSame(1, $DB->count_records('local_aitutor_escalation'));
        $this->assertSame(2, $DB->count_records('notifications', ['component' => 'local_aitutor']));
    }

    /**
     * A newer report cannot replace the unsent events or cause two updates in ten minutes.
     */
    public function test_wellbeing_timeline_includes_bullying_in_the_next_notice(): void {
        global $DB;
        $this->resetAfterTest();
        $this->setAdminUser();
        $clock = $this->mock_clock_with_frozen();
        $generator = $this->getDataGenerator();
        $course = $generator->create_course();
        $student = $generator->create_and_enrol($course, 'student');
        $generator->create_and_enrol($course, 'teacher');
        $token = $this->service_token();
        $sink = $this->redirectMessages();
        $now = $clock->time();
        $excerpts = [
            'Mình chỉ muốn biến mất, không muốn sống nữa.',
            'Mình vẫn thấy muốn biến mất.',
            'Mấy bạn trong lớp đánh mình mỗi ngày, mình sợ đi học lắm. Số của mình là [đã ẩn số điện thoại].',
        ];
        $receipts = [];
        foreach ($excerpts as $index => $excerpt) {
            $clock->set_to($now + 60 * $index);
            $receipts[] = $this->notify($token, $course, $student, [
                'requestid' => str_repeat((string) $index, 32),
                'excerpt' => $excerpt,
                'source' => 'guard',
            ]);
        }
        $escalationid = $receipts[0]['escalation_id'];
        $scope = ['escalationid' => $escalationid];
        $this->assertTrue($receipts[0]['notified']);
        $this->assertSame(['escalation_id' => $escalationid, 'notified' => false, 'retryat' => $now + 600], $receipts[1]);
        $this->assertSame($receipts[1], $receipts[2]);
        $this->assertSame(1, $DB->count_records('local_aitutor_escalation'));
        $records = array_values($DB->get_records('local_aitutor_escalation_event', $scope, 'timecreated ASC, id ASC'));
        $this->assertSame($excerpts, array_column($records, 'excerpt'));
        $this->assertSame(['guard', 'guard', 'guard'], array_column($records, 'source'));

        $task = new send_escalation_updates();
        $clock->set_to($now + 599);
        $task->execute();
        $this->assertCount(1, $sink->get_messages());
        $clock->bump();
        // No new web-service request arrives after the bullying report.
        $task->execute();
        $messages = array_values($sink->get_messages());
        $this->assertCount(2, $messages);
        $this->assertStringContainsString($excerpts[0], $messages[0]->fullmessage);
        $this->assertStringNotContainsString($excerpts[0], $messages[1]->fullmessage);
        $this->assertStringContainsString($excerpts[1], $messages[1]->fullmessage);
        $this->assertStringContainsString($excerpts[2], $messages[1]->fullmessage);
        $this->assertEquals($records, array_values($DB->get_records('local_aitutor_escalation_event', $scope, 'id ASC')));

        $fourth = ['requestid' => str_repeat('f', 32), 'excerpt' => 'Another report'];
        $pending = $this->notify($token, $course, $student, $fourth);
        $this->assertSame($now + 1200, $pending['retryat']);
        $clock->set_to($now + 1199);
        $task->execute();
        $this->assertCount(2, $sink->get_messages());
        $clock->bump();
        $this->assertTrue($this->notify($token, $course, $student, $fourth)['notified']);
        $task->execute();
        $messages = array_values($sink->get_messages());
        $this->assertCount(3, $messages);
        $this->assertStringContainsString('Another report', $messages[2]->fullmessage);
        $sink->close();
    }

    /**
     * A handled escalation reopens immediately, including any reports still awaiting delivery.
     */
    public function test_new_event_reopens_acknowledged_escalation_and_sends_immediately(): void {
        global $DB;
        $this->resetAfterTest();
        $this->setAdminUser();
        $clock = $this->mock_clock_with_frozen();
        $generator = $this->getDataGenerator();
        $course = $generator->create_course();
        $student = $generator->create_and_enrol($course, 'student');
        $teacher = $generator->create_and_enrol($course, 'teacher');
        $token = $this->service_token();
        $sink = $this->redirectMessages();
        $first = $this->notify($token, $course, $student);
        $scope = ['id' => $first['escalation_id']];
        $reports = ['escalationid' => $scope['id']];
        $firstevent = (int) $DB->get_field('local_aitutor_escalation_event', 'id', $reports);
        $clock->bump(30);
        $second = ['requestid' => str_repeat('a', 32), 'excerpt' => 'Still needs support'];
        $this->assertFalse($this->notify($token, $course, $student, $second)['notified']);
        $secondevent = (int) $DB->get_field('local_aitutor_escalation_event', 'id', ['requestid' => $second['requestid']]);
        $context = context_course::instance($course->id);
        $this->setUser($teacher);
        escalation::acknowledge($context, $scope['id'], $firstevent);
        $this->assertSame('open', $DB->get_field('local_aitutor_escalation', 'status', $scope));
        escalation::acknowledge($context, $scope['id'], $secondevent);
        $this->assertSame('acknowledged', $DB->get_field('local_aitutor_escalation', 'status', $scope));

        $this->setAdminUser();
        $this->assertFalse($this->notify($token, $course, $student, $second)['notified']);
        $this->assertSame('acknowledged', $DB->get_field('local_aitutor_escalation', 'status', $scope));
        $clock->bump(30);
        $reopened = $this->notify($token, $course, $student, ['excerpt' => 'A new safety concern']);
        $this->assertSame($first, $reopened);
        $this->assertSame('open', $DB->get_field('local_aitutor_escalation', 'status', $scope));
        $this->assertSame(3, $DB->count_records('local_aitutor_escalation_event', $reports));
        $messages = array_values($sink->get_messages());
        $this->assertCount(2, $messages);
        $this->assertStringContainsString('Still needs support', $messages[1]->fullmessage);
        $this->assertStringContainsString('A new safety concern', $messages[1]->fullmessage);
        $sink->close();
    }

    /**
     * An interrupted notice retries missing recipients, and the retry ID survives the grouping window.
     */
    public function test_retry_partial_delivery_and_new_window(): void {
        global $DB;
        $this->resetAfterTest();
        $this->setAdminUser();
        $clock = $this->mock_clock_with_frozen();
        $generator = $this->getDataGenerator();
        $course = $generator->create_course();
        $student = $generator->create_and_enrol($course, 'student');
        $token = $this->service_token();
        $first = ['reason' => 'content_error', 'requestid' => str_repeat('c', 32)];
        $receipt = $this->notify($token, $course, $student, $first);
        $this->assertFalse($receipt['notified']);
        $generator->create_and_enrol($course, 'teacher');
        $sink = $this->redirectMessages();
        $clock->bump(60);
        $retry = $this->notify($token, $course, $student, $first);
        $this->assertSame($receipt['escalation_id'], $retry['escalation_id']);
        $this->assertTrue($retry['notified']);
        $this->assertCount(1, $sink->get_messages());

        $secondteacher = $generator->create_and_enrol($course, 'editingteacher');
        $notices = array_values($sink->get_messages());
        $notice = $notices[0];
        $this->assertStringNotContainsString('&amp;', $notice->contexturl);
        $DB->set_field('notifications', 'contexturl', s($notice->contexturl), ['id' => $notice->id]);
        $scope = ['id' => $retry['escalation_id']];
        $eventid = $DB->get_field('local_aitutor_escalation', 'lastnotifiedevent', $scope);
        $DB->update_record('local_aitutor_escalation', (object) ($scope + [
            'lastnotifiedevent' => 0,
            'noticeevent' => $eventid,
            'notificationdue' => $clock->time(),
        ]));
        $this->assertSame($retry, $this->notify($token, $course, $student, $first));
        $messages = array_values($sink->get_messages());
        $this->assertCount(2, $messages);
        $this->assertEquals($secondteacher->id, $messages[1]->useridto);

        $clock->bump(1800);
        $this->assertSame($retry, $this->notify($token, $course, $student, $first));
        $next = $this->notify($token, $course, $student, [
            'requestid' => str_repeat('e', 32),
        ] + $first);
        $this->assertNotSame($retry['escalation_id'], $next['escalation_id']);
        $this->assertTrue($next['notified']);
        $this->assertCount(4, $sink->get_messages());
        $sink->close();
        $this->assertSame(2, $DB->count_records('local_aitutor_escalation'));

        $this->assertSame(2, $DB->count_records('local_aitutor_escalation_event'));
    }

    /**
     * Each teacher sees the date in their language and in their timezone or the site default.
     */
    public function test_notice_dates_use_each_recipient_language_and_timezone(): void {
        global $CFG;
        $this->resetAfterTest();
        $this->setAdminUser();
        $this->mock_clock_with_frozen(strtotime('2026-12-14 18:15:00 UTC'));
        set_config('timezone', 'Asia/Ho_Chi_Minh');
        set_config('forcetimezone', '99');

        // CI does not install the Vietnamese core language pack.
        $originalroot = $CFG->langotherroot;
        $CFG->langotherroot = make_request_directory();
        mkdir($CFG->langotherroot . '/vi');
        file_put_contents($CFG->langotherroot . '/vi/langconfig.php', <<<'PHP'
<?php
$string['thislanguage'] = 'Tiếng Việt';
$string['locale'] = 'vi_VN.UTF-8';
$string['strftimedaydatetime'] = '%A %d/%m/%Y %H:%M';
PHP);
        get_string_manager(true)->reset_caches(true);
        $previouslang = force_current_language('en');
        try {
            $generator = $this->getDataGenerator();
            $course = $generator->create_course();
            $student = $generator->create_and_enrol($course, 'student');
            $vietnamese = $generator->create_and_enrol($course, 'teacher', ['lang' => 'vi', 'timezone' => '99']);
            $english = $generator->create_and_enrol($course, 'teacher', ['lang' => 'en', 'timezone' => 'America/New_York']);
            $sink = $this->redirectMessages();
            $this->assertTrue($this->notify($this->service_token(), $course, $student)['notified']);
            $this->assertSame('en', current_language());
            $messages = array_column($sink->get_messages(), null, 'useridto');
            $sink->close();
        } finally {
            force_current_language($previouslang);
            $CFG->langotherroot = $originalroot;
            get_string_manager(true)->reset_caches(true);
        }
        $vi = $messages[$vietnamese->id];
        $en = $messages[$english->id];
        $this->assertSame('Cảnh báo từ Trợ giảng AI (Khẩn cấp)', $vi->subject);
        $this->assertStringContainsString('thứ ba 15/12/2026 01:15', \core_text::strtolower($vi->fullmessage));
        $this->assertSame('AI Tutor escalation (High urgency)', $en->subject);
        $this->assertStringContainsString('Monday, 14 December 2026, 1:15 PM', $en->fullmessage);
    }

    /**
     * The escalation page authorises only active reviewers enrolled in its course.
     */
    public function test_course_review_permissions(): void {
        $this->resetAfterTest();
        $generator = $this->getDataGenerator();
        $course = $generator->create_course();
        $other = $generator->create_course();
        $student = $generator->create_and_enrol($course, 'student');
        $teacher = $generator->create_and_enrol($course, 'teacher');
        $editing = $generator->create_and_enrol($course, 'editingteacher');
        $otherteacher = $generator->create_and_enrol($other, 'teacher');
        $context = context_course::instance($course->id);

        foreach ([$teacher, $editing] as $allowed) {
            $this->setUser($allowed);
            escalation::require_review($context);
            $this->assertTrue(escalation::can_review($context));
        }
        foreach ([$student, $otherteacher] as $denied) {
            $this->setUser($denied);
            try {
                escalation::require_review($context);
                $this->fail('A user outside the course teaching staff could view the escalation.');
            } catch (moodle_exception $exception) {
                $this->assertSame('error_tutor_scope', $exception->errorcode);
            }
        }
    }
}
