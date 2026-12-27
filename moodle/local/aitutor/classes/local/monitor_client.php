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
 * Agent monitor HTTP client.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

namespace local_aitutor\local;

use cache;
use curl;

/**
 * Server-side client for aggregate agent health.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
final class monitor_client {
    /** @var string HMAC context shared with the agent monitor endpoint. */
    private const SIGNATURE_PREFIX = "aitutor:agent_monitor_summary:v1\n";

    /**
     * Fetch a summary, reusing a successful response for the same endpoint and period.
     *
     * @param int $days Number of Vietnam calendar days.
     * @param curl|null $client Optional Moodle HTTP client for testing.
     * @return array|null Summary, or null when unavailable.
     */
    public static function fetch(int $days, ?curl $client = null): ?array {
        global $CFG;
        require_once($CFG->libdir . '/filelib.php');

        $baseurl = rtrim(trim((string) (
            getenv('AITUTOR_AGENT_INTERNAL_URL') ?: get_config('local_aitutor', 'agent_url')
        )), '/');
        $secret = (string) get_config('local_aitutor', 'jwt_secret');
        if ($baseurl === '' || $secret === '') {
            return null;
        }

        $url = $baseurl . '/agent-monitor/summary';
        $key = hash('sha256', $url) . '_' . $days;
        $cache = cache::make('local_aitutor', 'monitor_summary');
        $cached = $cache->get($key);
        if ($cached !== false) {
            return $cached;
        }

        $body = json_encode(['timestamp' => time(), 'days' => $days], JSON_THROW_ON_ERROR);
        $client ??= new curl(['ignoresecurity' => true]);
        $client->setHeader([
            'Content-Type: application/json',
            'X-AITutor-Signature: ' . hash_hmac('sha256', self::SIGNATURE_PREFIX . $body, $secret),
        ]);
        $raw = $client->post($url, $body, [
            'CURLOPT_CONNECTTIMEOUT' => 2,
            'CURLOPT_TIMEOUT' => 5,
            'CURLOPT_FOLLOWLOCATION' => false,
        ]);
        if ($client->get_errno() || (string) $client->error !== '' || ($client->get_info()['http_code'] ?? 0) !== 200) {
            return null;
        }
        $summary = is_string($raw) ? json_decode($raw, true) : null;
        if (!is_array($summary) || !self::valid_summary($summary)) {
            return null;
        }
        $cache->set($key, $summary);
        return $summary;
    }

    /**
     * Validate the envelope and the fields the monitor renders.
     *
     * @param array $summary Decoded response.
     * @return bool Whether the summary can be rendered.
     */
    private static function valid_summary(array $summary): bool {
        if (
            !is_string($summary['generated_at'] ?? null) || strtotime($summary['generated_at']) === false ||
            !is_int($summary['alerts_today'] ?? null)
        ) {
            return false;
        }
        $required = [
            'agents' => ['agent', 'day', 'runs', 'errors', 'error_rate', 'p95_ms', 'cost_usd', 'blocked', 'refusals', 'is_eval'],
            'tutor_quality' => ['day', 'pass_rate', 'samples', 'up', 'down'],
            'alerts' => ['title', 'status', 'created_at', 'type'],
            'guard' => [],
        ];
        foreach ($required as $section => $fields) {
            $rows = $summary[$section] ?? null;
            if (!is_array($rows) || !array_is_list($rows)) {
                return false;
            }
            foreach ($rows as $row) {
                if (!is_array($row)) {
                    return false;
                }
                foreach ($fields as $field) {
                    if (!array_key_exists($field, $row)) {
                        return false;
                    }
                    $value = $row[$field];
                    $valid = match ($field) {
                        'created_at' => is_string($value) && strtotime($value) !== false,
                        'agent', 'day', 'title', 'status', 'type' => is_string($value),
                        'error_rate', 'p95_ms', 'pass_rate' => $value === null || is_numeric($value),
                        'cost_usd' => is_numeric($value),
                        'is_eval' => is_bool($value),
                        default => is_int($value),
                    };
                    if (!$valid) {
                        return false;
                    }
                }
            }
        }
        return true;
    }
}
