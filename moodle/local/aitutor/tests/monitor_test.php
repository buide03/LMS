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
 * Tests for the site administrator monitor.
 *
 * @package    local_aitutor
 * @category   test
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

namespace local_aitutor;

use cache;
use context_system;
use curl;
use local_aitutor\local\monitor_client;
use local_aitutor\local\monitor_page;
use moodle_exception;
use required_capability_exception;

/**
 * Verify access, signed requests, response handling, and caching.
 *
 * @package    local_aitutor
 * @category   test
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 * @covers     \local_aitutor\local\monitor_client
 * @covers     \local_aitutor\local\monitor_page
 */
final class monitor_test extends \advanced_testcase {
    /**
     * Prepare the Moodle cURL class and clear the monitor cache between tests.
     */
    protected function setUp(): void {
        global $CFG;
        parent::setUp();
        require_once($CFG->libdir . '/filelib.php');

        $this->resetAfterTest();
        set_config('agent_url', 'https://agent.example.invalid', 'local_aitutor');
        set_config('jwt_secret', 'monitor-test-secret', 'local_aitutor');
        cache::make('local_aitutor', 'monitor_summary')->purge();
    }

    /**
     * Only a site admin can pass the monitor's access check.
     */
    public function test_only_site_admin_can_open_monitor(): void {
        $this->setAdminUser();
        monitor_page::require_access();

        $generator = $this->getDataGenerator();
        $course = $generator->create_course();
        foreach (['editingteacher', 'student'] as $role) {
            $this->setUser($generator->create_and_enrol($course, $role));
            try {
                monitor_page::require_access();
                $this->fail('The monitor granted access to a course user.');
            } catch (required_capability_exception $exception) {
                $this->assertSame('nopermissions', $exception->errorcode);
            }
        }

        $context = context_system::instance();
        $delegated = $generator->create_user();
        $roleid = $generator->create_role();
        assign_capability('moodle/site:config', CAP_ALLOW, $roleid, $context->id);
        role_assign($roleid, $delegated->id, $context->id);
        $this->setUser($delegated);
        $this->assertTrue(has_capability('moodle/site:config', $context));
        $this->expectException(moodle_exception::class);
        $this->expectExceptionMessage(get_string('accessdenied', 'admin'));
        monitor_page::require_access();
    }

    /**
     * A valid JSON response is cached for the requesting period only.
     */
    public function test_fetch_signs_parses_and_reuses_cached_result(): void {
        $fixture = [
            'generated_at' => '2026-12-27T03:00:00+00:00',
            'agents' => [
                [
                    'day' => '2026-12-27',
                    'agent' => 'tutor_eval',
                    'runs' => 2,
                    'errors' => 1,
                    'error_rate' => 0.5,
                    'p95_ms' => 300,
                    'cost_usd' => '0.1000',
                    'blocked' => 0,
                    'refusals' => 0,
                    'is_eval' => true,
                ],
            ],
            'alerts' => [],
            'alerts_today' => 0,
            'tutor_quality' => [],
            'guard' => [],
        ];
        $headers = [];
        $client = $this->createMock(curl::class);
        $client->expects($this->once())->method('setHeader')->willReturnCallback(
            static function (array $requestheaders) use (&$headers): void {
                $headers = $requestheaders;
            }
        );
        $client->expects($this->once())->method('post')->willReturnCallback(
            function (string $url, string $body, array $options) use ($fixture, &$headers): string {
                $this->assertStringEndsWith('/agent-monitor/summary', $url);
                $this->assertSame(7, json_decode($body, true)['days']);
                $this->assertEqualsWithDelta(time(), json_decode($body, true)['timestamp'], 5);
                $signature = hash_hmac('sha256', "aitutor:agent_monitor_summary:v1\n" . $body, 'monitor-test-secret');
                $this->assertContains('X-AITutor-Signature: ' . $signature, $headers);
                $this->assertSame(2, $options['CURLOPT_CONNECTTIMEOUT']);
                $this->assertSame(5, $options['CURLOPT_TIMEOUT']);
                $this->assertFalse($options['CURLOPT_FOLLOWLOCATION']);
                return json_encode($fixture, JSON_THROW_ON_ERROR);
            }
        );
        $client->method('get_info')->willReturn(['http_code' => 200]);
        $this->assertSame($fixture, monitor_client::fetch(7, $client));
        $this->assertSame($fixture, monitor_client::fetch(7, $client));

        $otherclient = $this->createMock(curl::class);
        $otherclient->expects($this->once())->method('post')->willReturn('');
        $this->assertNull(monitor_client::fetch(1, $otherclient));
        $context = monitor_page::template_context(7, $fixture);
        $this->assertSame(2, $context['runs']);
        $this->assertTrue($context['agentgroups'][0]['rows'][0]['is_eval']);
        $this->assertSame('', $context['phoenixurl']);
        set_config('phoenix_url', 'https://phoenix.example.invalid', 'local_aitutor');
        $context = monitor_page::template_context(7, null);
        $this->assertSame('https://phoenix.example.invalid', $context['phoenixurl']);
        $this->assertFalse($context['available']);
    }

    /**
     * Dispatch failures are handled without caching an unsuccessful response.
     */
    public function test_fetch_handles_timeout_http_errors_and_invalid_json(): void {
        $cases = [
            [CURLE_OPERATION_TIMEDOUT, 0, false],
            [0, 503, '{"detail":"private connection error"}'],
            [0, 200, 'invalid JSON'],
            [0, 200, '{"agents":[]}'],
        ];
        foreach ($cases as [$errno, $status, $response]) {
            $client = $this->createMock(curl::class);
            $client->expects($this->once())->method('post')->willReturn($response);
            $client->method('get_errno')->willReturn($errno);
            $client->method('get_info')->willReturn(['http_code' => $status]);
            $this->assertNull(monitor_client::fetch(7, $client));
        }
        set_config('jwt_secret', '', 'local_aitutor');
        $client = $this->createMock(curl::class);
        $client->expects($this->never())->method('post');
        $this->assertNull(monitor_client::fetch(7, $client));
    }
}
