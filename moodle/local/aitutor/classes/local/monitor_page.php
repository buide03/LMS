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
 * Site administrator monitor presentation.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

namespace local_aitutor\local;

use DateTimeImmutable;
use DateTimeZone;
use moodle_exception;
use moodle_url;

/**
 * Access and template data for the site-admin monitor.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
final class monitor_page {
    /** @var int[] Periods offered by the monitor. */
    public const PERIODS = [1, 7, 30];

    /** @var string Calendar timezone used by the agent reports. */
    private const TIMEZONE = 'Asia/Ho_Chi_Minh';

    /**
     * Require an actual site administrator, including on direct page requests.
     */
    public static function require_access(): void {
        require_admin();
        if (!is_siteadmin()) {
            throw new moodle_exception('accessdenied', 'admin');
        }
    }

    /**
     * Prepare display data for the Mustache template.
     *
     * @param int $days Selected window.
     * @param array|null $summary Agent response when available.
     * @return array Template context.
     */
    public static function template_context(int $days, ?array $summary): array {
        $options = [];
        foreach (self::PERIODS as $period) {
            $url = new moodle_url('/local/aitutor/monitor.php', ['days' => $period]);
            $options[] = [
                'url' => $url->out(false),
                'label' => get_string('monitor_days', 'local_aitutor', $period),
                'selected' => $days === $period,
            ];
        }
        $phoenixurl = trim((string) get_config('local_aitutor', 'phoenix_url'));
        $context = [
            'options' => $options,
            'phoenixurl' => preg_match('~^https?://~i', $phoenixurl) ? clean_param($phoenixurl, PARAM_URL) : '',
            'available' => $summary !== null,
        ];
        if ($summary === null) {
            return $context;
        }

        $timezone = new DateTimeZone(self::TIMEZONE);
        $today = (new DateTimeImmutable($summary['generated_at']))->setTimezone($timezone)->format('Y-m-d');
        $runs = 0;
        $errors = 0;
        $cost = 0.0;
        $groups = [];
        foreach ($summary['agents'] as $row) {
            if ($row['day'] === $today) {
                $runs += (int) $row['runs'];
                $errors += (int) $row['errors'];
                $cost += (float) $row['cost_usd'];
            }
            $row['rate'] = self::percent($row['error_rate']);
            $row['p95'] = $row['p95_ms'] === null ? '—' : format_float((float) $row['p95_ms'], 1);
            $row['cost'] = format_float((float) $row['cost_usd'], 4);
            $groups[$row['day']]['day'] = $row['day'];
            $groups[$row['day']]['rows'][] = $row;
        }

        $quality = [];
        foreach ($summary['tutor_quality'] as $row) {
            $row['rate'] = self::percent($row['pass_rate']);
            $quality[] = $row;
        }
        $alerts = [];
        $statuses = ['queued', 'sending', 'sent', 'suppressed', 'uncertain', 'failed'];
        foreach ($summary['alerts'] as $alert) {
            $status = in_array($alert['status'], $statuses, true) ? $alert['status'] : 'unknown';
            $alert['statuslabel'] = get_string('monitor_status_' . $status, 'local_aitutor');
            $alert['time'] = (new DateTimeImmutable((string) $alert['created_at']))->setTimezone($timezone)->format('d/m H:i');
            $alerts[] = $alert;
        }
        return $context + [
            'runs' => $runs,
            'rate' => self::percent($runs ? $errors / $runs : null),
            'cost' => format_float($cost, 4),
            'alertstoday' => $summary['alerts_today'],
            'agentgroups' => array_values($groups),
            'hasagents' => (bool) $groups,
            'quality' => $quality,
            'hasquality' => (bool) $quality,
            'alerts' => $alerts,
            'hasalerts' => (bool) $alerts,
        ];
    }

    /**
     * Format a fractional rate as a localized percentage.
     *
     * @param float|null $rate Fractional rate when a denominator is available.
     * @return string Display percentage or placeholder.
     */
    private static function percent(?float $rate): string {
        return $rate === null ? '—' : format_float($rate * 100, 1) . '%';
    }
}
