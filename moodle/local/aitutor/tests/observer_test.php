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

namespace local_aitutor;

use core\task\manager;
use curl;
use local_aitutor\task\publish_quiz_attempt;
use mod_quiz\quiz_attempt;
use moodle_exception;

defined('MOODLE_INTERNAL') || die();

global $CFG;
require_once($CFG->dirroot . '/mod/quiz/locallib.php');

/**
 * Tests for the quiz submission observer and signed delivery payload.
 *
 * @package    local_aitutor
 * @category   test
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 * @covers     \local_aitutor\observer
 * @covers     \local_aitutor\task\publish_quiz_attempt
 */
final class observer_test extends \advanced_testcase {
    /**
     * Queue only final graded outcomes for mapped questions in the attempt's course.
     */
    public function test_attempt_submitted_queues_course_scoped_outcomes(): void {
        global $DB;
        $this->resetAfterTest();
        $this->setAdminUser();
        set_config('enabled', 1, 'local_aitutor');

        $generator = $this->getDataGenerator();
        $course = $generator->create_course();
        $othercourse = $generator->create_course();
        $student = $generator->create_and_enrol($course, 'student');
        $quizgen = $generator->get_plugin_generator('mod_quiz');
        $quiz = $quizgen->create_instance(['course' => $course->id, 'sumgrades' => 2.0]);
        $qgen = $generator->get_plugin_generator('core_question');
        $category = $qgen->create_question_category();

        for ($slot = 1; $slot <= 2; $slot++) {
            $question = $qgen->create_question('shortanswer', 'frogtoad', [
                'category' => $category->id,
            ]);
            quiz_add_quiz_question($question->id, $quiz);
            foreach ([$course, $othercourse] as $mappedcourse) {
                $kcid = $DB->insert_record('local_aitutor_kc', (object) [
                    'courseid' => $mappedcourse->id,
                    'code' => $mappedcourse->id == $course->id ? "KC.$slot" : "OTHER.$slot",
                    'name' => 'Synthetic KC',
                ]);
                $DB->insert_record('local_aitutor_kc_question', (object) [
                    'kcid' => $kcid, 'questionid' => $question->id,
                ]);
            }
        }

        $this->setUser($student);
        $attempt = $quizgen->create_attempt($quiz->id, $student->id);
        $quizgen->submit_responses($attempt->id, [1 => 'frog', 2 => 'ungraded example text'], false, false);
        quiz_attempt::create($attempt->id)->process_finish(time(), false);

        $tasks = manager::get_adhoc_tasks(publish_quiz_attempt::class);
        $this->assertCount(1, $tasks);
        $data = reset($tasks)->get_custom_data();
        $this->assertSame((int) $attempt->id, $data->attempt_id);
        $this->assertSame((int) $student->id, $data->userid);
        $this->assertSame((int) $course->id, $data->courseid);
        $this->assertSame([
            ['slot' => 1, 'kc_codes' => ['KC.1'], 'correct' => true],
            ['slot' => 2, 'kc_codes' => ['KC.2'], 'correct' => false],
        ], json_decode(json_encode($data->questions), true));
        $this->assertStringNotContainsString('frog', json_encode($data));
        $this->assertStringNotContainsString('ungraded example text', json_encode($data));
    }

    /**
     * Verify that the signature covers the exact JSON bytes.
     */
    public function test_signature_covers_exact_payload_bytes(): void {
        $this->assertSame(
            '464ddc53aeedd40df8a19077322cefb0a598c01f9bd4b542f52221b0b7c09cf2',
            publish_quiz_attempt::signature('{"attempt_id":44}', 'unit-test-secret'),
        );
    }

    /**
     * Verify that only the configured endpoint can bypass cURL security.
     */
    public function test_curl_security_exception_matches_active_server_endpoint(): void {
        $this->resetAfterTest();
        $variable = 'AITUTOR_AGENT_INTERNAL_URL';
        $previous = getenv($variable);
        $adminurl = 'http://agent.example.invalid/agent/events/quiz_attempt';
        $internalurl = 'http://nginx/agent/events/quiz_attempt';
        set_config('agent_url', 'http://agent.example.invalid/agent', 'local_aitutor');

        try {
            putenv($variable);
            $this->assertTrue(publish_quiz_attempt::curl_settings($adminurl)['ignoresecurity']);
            $this->assertFalse(publish_quiz_attempt::curl_settings($internalurl)['ignoresecurity']);

            putenv($variable . '=http://nginx/agent/');
            $this->assertTrue(publish_quiz_attempt::curl_settings($internalurl)['ignoresecurity']);
            $this->assertFalse(publish_quiz_attempt::curl_settings($adminurl)['ignoresecurity']);
            $this->assertFalse(publish_quiz_attempt::curl_settings($internalurl . '?extra=1')['ignoresecurity']);
            $this->assertFalse(publish_quiz_attempt::curl_settings('http://nginx/agent/other')['ignoresecurity']);

            putenv($variable);
            unset_config('agent_url', 'local_aitutor');
            $this->assertFalse(publish_quiz_attempt::curl_settings($adminurl)['ignoresecurity']);
        } finally {
            putenv($previous === false ? $variable : $variable . '=' . $previous);
        }
    }

    /**
     * Verify delivery options, cron diagnostics and failure propagation for Moodle retry.
     *
     * @param int $status HTTP status reported by cURL.
     * @param string $error cURL error reported by Moodle.
     * @param string|null $loggederror Expected error after redaction, or null for success.
     * @dataProvider delivery_status_provider
     */
    public function test_task_delivery(int $status, string $error, ?string $loggederror): void {
        global $CFG;
        require_once($CFG->libdir . '/filelib.php');

        $this->resetAfterTest();
        $secret = 'unit-test-secret';
        $body = '{"attempt_id":44}';
        set_config('jwt_secret', $secret, 'local_aitutor');
        set_config('agent_url', 'http://nginx/agent', 'local_aitutor');

        $client = $this->createMock(curl::class);
        $client->error = $error;
        $client->expects($this->once())->method('setHeader')->with([
            'Content-Type: application/json',
            'X-AITutor-Signature: ' . publish_quiz_attempt::signature($body, $secret),
        ]);
        $client->expects($this->once())->method('post')->with(
            $this->callback(static fn(string $url): bool => publish_quiz_attempt::curl_settings($url)['ignoresecurity']),
            $body,
            ['CURLOPT_CONNECTTIMEOUT' => 3, 'CURLOPT_TIMEOUT' => 15, 'CURLOPT_FOLLOWLOCATION' => false],
        )->willReturn('response body must stay out of the task log');
        $client->method('get_info')->willReturn($status === 0 ? [] : ['http_code' => $status]);
        $task = $this->createPartialMock(publish_quiz_attempt::class, ['create_client']);
        $task->set_custom_data(['attempt_id' => 44]);
        $task->expects($this->once())->method('create_client')->with(['ignoresecurity' => true])->willReturn($client);

        if ($loggederror !== null) {
            $this->expectOutputString("Quiz event delivery failed (http_code=$status, curl_error=\"$loggederror\").\n");
            $this->expectException(moodle_exception::class);
        } else {
            $this->expectOutputString('');
        }
        $task->execute();
    }

    /**
     * Provide representative delivery responses.
     *
     * @return array HTTP status, cURL error and expected diagnostic error.
     */
    public static function delivery_status_provider(): array {
        return [
            'success' => [204, '', null],
            'redirect' => [307, '', ''],
            'HTTP failure' => [503, '', ''],
            'cURL failure' => [0, 'Could not resolve host', 'Could not resolve host'],
            'transport error after headers' => [200, 'Timed out: unit-test-secret', 'Timed out: [redacted]'],
        ];
    }
}
