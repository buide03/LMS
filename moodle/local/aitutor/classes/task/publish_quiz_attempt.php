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

namespace local_aitutor\task;

use core\task\adhoc_task;
use curl;
use moodle_exception;

/**
 * Deliver a recorded quiz event using Moodle's ad hoc task retry mechanism.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
class publish_quiz_attempt extends adhoc_task {
    /**
     * Deliver the signed event to the Tutor service.
     */
    public function execute(): void {
        global $CFG;
        require_once($CFG->libdir . '/filelib.php');

        $secret = (string) get_config('local_aitutor', 'jwt_secret');
        $url = self::configured_endpoint();
        if ($secret === '' || $url === null) {
            throw new moodle_exception('error_quiz_event_delivery', 'local_aitutor');
        }

        $body = json_encode($this->get_custom_data(), JSON_THROW_ON_ERROR);
        $signature = self::signature($body, $secret);
        $client = $this->create_client(self::curl_settings($url));
        $client->setHeader([
            'Content-Type: application/json',
            'X-AITutor-Signature: ' . $signature,
        ]);
        $client->post($url, $body, [
            'CURLOPT_CONNECTTIMEOUT' => 3,
            'CURLOPT_TIMEOUT' => 15,
            'CURLOPT_FOLLOWLOCATION' => false,
        ]);
        $status = (int) ($client->get_info()['http_code'] ?? 0);
        $error = (string) $client->error;
        if ($status < 200 || $status >= 300 || $error !== '') {
            $error = str_replace([$signature, $secret], '[redacted]', $error);
            mtrace("Quiz event delivery failed (http_code=$status, curl_error=\"$error\").");
            throw new moodle_exception('error_quiz_event_delivery', 'local_aitutor');
        }
    }

    /**
     * Resolve the destination from server-controlled settings.
     *
     * @return string|null Full endpoint URL, if configured.
     */
    private static function configured_endpoint(): ?string {
        $baseurl = rtrim(trim((string) (
            getenv('AITUTOR_AGENT_INTERNAL_URL') ?: get_config('local_aitutor', 'agent_url')
        )), '/');
        return $baseurl === '' ? null : $baseurl . '/events/quiz_attempt';
    }

    /**
     * Select cURL settings for a quiz event destination.
     *
     * @param string $url Full request URL.
     * @return array Moodle cURL constructor settings.
     */
    public static function curl_settings(string $url): array {
        // Moodle blocks Docker's private network by default. Exempt only the exact quiz
        // endpoint derived from the server's env or admin config, never from the event.
        return ['ignoresecurity' => $url === self::configured_endpoint()];
    }

    /**
     * Create a fresh client for the single quiz event request.
     *
     * @param array $settings Moodle cURL constructor settings.
     * @return curl
     */
    protected function create_client(array $settings): curl {
        return new curl($settings);
    }

    /**
     * Sign the exact JSON bytes, scoped to the quiz event endpoint.
     *
     * @param string $body Encoded event.
     * @param string $secret Shared AITUTOR_JWT_SECRET.
     * @return string Hexadecimal HMAC.
     */
    public static function signature(string $body, string $secret): string {
        return hash_hmac('sha256', "aitutor:quiz_attempt:v1\n" . $body, $secret);
    }
}
