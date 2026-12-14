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
 * Course escalation records and notifications.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

namespace local_aitutor\local;

use context_course;
use core\clock;
use core\di;
use core\lock\lock;
use core\lock\lock_config;
use core\message\message;
use core_date;
use core_user;
use local_aitutor\external\get_enrolled_teachers;
use moodle_exception;
use moodle_url;
use stdClass;

/**
 * Manage the course-scoped lifecycle of an escalation.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
final class escalation {
    /** @var string[] Accepted Tutor escalation reason codes. */
    public const REASONS = ['wellbeing_concern', 'persistent_struggle', 'content_error', 'inappropriate_behavior'];

    /** @var int Sliding window for repeated reports about the same student and reason in a course. */
    private const WINDOW = 1800;

    /** @var int Minimum interval between notices for an open escalation. */
    private const UPDATE_INTERVAL = 600;

    /** @var int Delay before retrying a partially delivered notice. */
    private const RETRY_INTERVAL = 60;

    /**
     * Serialize event writes, acknowledgement, and delivery for the same scope.
     *
     * @param stdClass $scope Course, student and reason.
     * @return lock Held Moodle lock.
     */
    public static function lock_scope(stdClass $scope): lock {
        $key = $scope->courseid . ':' . $scope->userid . ':' . $scope->reason;
        $lock = lock_config::get_lock_factory('local_aitutor_escalation')->get_lock($key, 2);
        if (!$lock) {
            throw new moodle_exception('locktimeout', 'error');
        }
        return $lock;
    }

    /**
     * Check whether the current user may handle escalations for this course.
     *
     * @param context_course $context Course context.
     * @return bool Whether review is allowed.
     */
    public static function can_review(context_course $context): bool {
        return is_enrolled($context, null, '', true)
            && has_capability('local/aitutor:viewescalations', $context, null, false);
    }

    /**
     * Require active enrollment and the course escalation capability.
     *
     * @param context_course $context Course context.
     */
    public static function require_review(context_course $context): void {
        if (!self::can_review($context)) {
            throw new \moodle_exception('error_tutor_scope', 'local_aitutor');
        }
    }

    /**
     * Acknowledge only if the teacher saw every event currently in the timeline.
     *
     * @param context_course $context Course context.
     * @param int $id Escalation ID.
     * @param int $eventid The last appended event when the teacher loaded the page.
     */
    public static function acknowledge(context_course $context, int $id, int $eventid): void {
        global $DB;

        self::require_review($context);
        $conditions = ['id' => $id, 'courseid' => $context->instanceid];
        $row = $DB->get_record('local_aitutor_escalation', $conditions);
        if (!$row) {
            return;
        }
        $lock = self::lock_scope($row);
        try {
            if ($eventid === self::last_event_id($id)) {
                $DB->set_field('local_aitutor_escalation', 'status', 'acknowledged', $conditions);
            }
        } finally {
            $lock->release();
        }
    }

    /**
     * Return the latest event ID in insertion order, including late arrivals.
     *
     * @param int $id Escalation ID.
     * @return int Latest event ID.
     */
    private static function last_event_id(int $id): int {
        global $DB;
        return (int) $DB->get_field_sql(
            'SELECT MAX(id) FROM {local_aitutor_escalation_event} WHERE escalationid = ?',
            [$id],
        );
    }

    /**
     * Record a new report or merge it into the recent report while holding its scope lock.
     *
     * @param array $scope Course, student and reason fields.
     * @param string $urgency Validated urgency.
     * @param string $summary Redacted summary.
     * @param string $excerpt Redacted excerpt.
     * @param int $cmid Course module ID, or zero.
     * @param string $requestid Agent request ID.
     * @param int $occurredat Unix time of the student turn.
     * @param string $source Guard or tool.
     * @param int $now Current server time.
     * @return array Stored escalation and event ID.
     */
    public static function record(
        array $scope,
        string $urgency,
        string $summary,
        string $excerpt,
        int $cmid,
        string $requestid,
        int $occurredat,
        string $source,
        int $now,
    ): array {
        global $DB;
        $table = 'local_aitutor_escalation';
        $eventtable = 'local_aitutor_escalation_event';

        $existing = $DB->get_record($eventtable, ['requestid' => $requestid]);
        if ($existing) {
            $row = $DB->get_record($table, $scope + ['id' => $existing->escalationid], '*', MUST_EXIST);
            return [$row, (int) $existing->id];
        }

        $recent = $DB->get_records_select(
            $table,
            'courseid = :courseid AND userid = :userid AND reason = :reason
             AND timemodified > :windowstart AND timecreated < :windowend',
            $scope + ['windowstart' => $occurredat - self::WINDOW, 'windowend' => $occurredat + self::WINDOW],
            'timemodified DESC, id DESC',
            '*',
            0,
            1,
        );
        $row = reset($recent);
        if (!$row) {
            $row = (object) ($scope + [
                'cmid' => $cmid,
                'urgency' => $urgency,
                'summary' => $summary,
                'status' => 'open',
                'timecreated' => $occurredat,
                'timemodified' => $occurredat,
                'noticeversion' => 0,
                'lastnotifiedevent' => 0,
                'noticeevent' => 0,
                'lastnotifiedat' => 0,
                'notificationdue' => $now,
            ]);
            $row->id = $DB->insert_record($table, $row);
        } else {
            $changes = ['id' => $row->id, 'timecreated' => min($occurredat, $row->timecreated)];
            if ($occurredat >= $row->timemodified) {
                $changes += compact('cmid', 'summary') + ['timemodified' => $occurredat];
            }
            if ($urgency === 'high') {
                $changes['urgency'] = 'high';
            }
            if ($row->status === 'acknowledged') {
                // Include any outstanding events along with the report that reopened the escalation.
                $changes += ['status' => 'open', 'noticeevent' => 0, 'notificationdue' => $now];
            } else if (!$row->notificationdue) {
                $changes['notificationdue'] = max($now, $row->lastnotifiedat + self::UPDATE_INTERVAL);
            }
            $DB->update_record($table, $changes);
            $row = (object) ($changes + (array) $row);
        }
        $eventid = $DB->insert_record($eventtable, [
            'escalationid' => $row->id,
            'timecreated' => $occurredat,
            'excerpt' => $excerpt,
            'source' => $source,
            'requestid' => $requestid,
        ]);
        return [$row, (int) $eventid];
    }

    /**
     * Try one due notice while holding its scope lock.
     *
     * @param stdClass $row Escalation record, updated with the delivery state.
     * @param stdClass $course Moodle course.
     * @param stdClass $student Moodle user.
     */
    public static function send_due(stdClass $row, stdClass $course, stdClass $student): void {
        global $DB;

        $clock = di::get(clock::class);
        $now = $clock->time();
        if (!$row->notificationdue || $row->notificationdue > $now) {
            return;
        }

        $latest = self::last_event_id($row->id);
        if (!$row->noticeevent) {
            $row->noticeevent = $latest;
            $row->noticeversion++;
        }
        // Persist the event boundary before sending so retries keep the same notice URL and event range.
        $row->notificationdue = $now + self::RETRY_INTERVAL;
        $DB->update_record('local_aitutor_escalation', (object) [
            'id' => $row->id,
            'noticeevent' => $row->noticeevent,
            'noticeversion' => $row->noticeversion,
            'notificationdue' => $row->notificationdue,
        ]);

        $events = $DB->get_records_select(
            'local_aitutor_escalation_event',
            'escalationid = :id AND id > :sent AND id <= :end',
            ['id' => $row->id, 'sent' => $row->lastnotifiedevent, 'end' => $row->noticeevent],
            'timecreated ASC, id ASC',
        );
        if (self::send($row, $course, $student, $events)) {
            $row->lastnotifiedevent = $row->noticeevent;
            $row->lastnotifiedat = $clock->time();
            $row->noticeevent = 0;
            $row->notificationdue = $latest > $row->lastnotifiedevent ? $row->lastnotifiedat + self::UPDATE_INTERVAL : 0;
            $DB->update_record('local_aitutor_escalation', (object) [
                'id' => $row->id,
                'lastnotifiedevent' => $row->lastnotifiedevent,
                'lastnotifiedat' => $row->lastnotifiedat,
                'noticeevent' => $row->noticeevent,
                'notificationdue' => $row->notificationdue,
            ]);
        }
    }

    /**
     * Send the current notice to each active teacher whose Moodle notification is still missing.
     *
     * @param stdClass $row Escalation record.
     * @param stdClass $course Moodle course.
     * @param stdClass $student Moodle user.
     * @param array $events Events in this notice.
     * @return bool Whether every recipient has a notification, with at least one recipient.
     */
    private static function send(stdClass $row, stdClass $course, stdClass $student, array $events): bool {
        global $DB;
        $url = new moodle_url('/local/aitutor/escalations.php', [
            'id' => $course->id,
            'escalation' => $row->id,
            'notice' => $row->noticeversion,
        ]);
        $activity = get_fast_modinfo($course)->get_cms()[$row->cmid]->name ?? '';
        $teachers = get_enrolled_teachers::for_course($course);
        $complete = !empty($teachers);
        foreach ($teachers as $teacher) {
            $recipient = core_user::get_user($teacher['userid'], '*', MUST_EXIST);
            $match = [
                'component' => 'local_aitutor',
                'eventtype' => 'escalation',
                'useridto' => $recipient->id,
                'url' => $url->out(false),
                'escapedurl' => $url->out(true),
            ];
            // Moodle cast the old moodle_url object to an HTML-escaped string before storing it.
            if (
                $DB->record_exists_select(
                    'notifications',
                    'component = :component AND eventtype = :eventtype AND useridto = :useridto
                 AND contexturl IN (:url, :escapedurl)',
                    $match,
                )
            ) {
                continue;
            }

            $message = self::notification($row, $course, $activity, $student, $recipient, $url, $events);
            // A stored Moodle notification remains available if an output processor fails.
            if (!message_send($message) && !$message->savedmessageid) {
                $complete = false;
            }
        }
        return $complete;
    }

    /**
     * Build the plain-text Moodle notification in the recipient's language.
     *
     * @param stdClass $row Escalation record.
     * @param stdClass $course Moodle course.
     * @param string $activity Verified activity name.
     * @param stdClass $student Moodle user.
     * @param stdClass $recipient Teacher Moodle user.
     * @param moodle_url $url Scoped link to the escalation.
     * @param array $events Events in this notice.
     * @return message Moodle notification populated for delivery.
     */
    private static function notification(
        stdClass $row,
        stdClass $course,
        string $activity,
        stdClass $student,
        stdClass $recipient,
        moodle_url $url,
        array $events,
    ): message {
        global $CFG;

        $message = new message();
        $previouslang = force_current_language($recipient->lang ?: ($CFG->lang ?? 'en'));
        try {
            $timezone = core_date::get_user_timezone($recipient);
            $lines = [];
            foreach ($events as $event) {
                $lines[] = userdate($event->timecreated, '', $timezone) . "\n" . $event->excerpt;
            }
            $text = (object) [
                'student' => fullname($student),
                'course' => $course->fullname,
                'activity' => $activity ?: get_string('escalation_noactivity', 'local_aitutor'),
                'reason' => get_string('escalation_reason_' . $row->reason, 'local_aitutor'),
                'urgency' => get_string('escalation_urgency_' . $row->urgency, 'local_aitutor'),
                'summary' => $row->summary,
                'events' => implode("\n\n", $lines),
                'url' => $url->out(false),
            ];
            $subject = $row->lastnotifiedevent ? 'escalation_update_subject' : 'escalation_subject';
            $message->subject = get_string($subject, 'local_aitutor', $text->urgency);
            $message->fullmessage = get_string('escalation_notification', 'local_aitutor', $text);
            $message->contexturlname = get_string('escalation_list', 'local_aitutor');
        } finally {
            force_current_language($previouslang);
        }
        $message->component = 'local_aitutor';
        $message->name = 'escalation';
        $message->userfrom = core_user::get_noreply_user();
        $message->userto = $recipient;
        $message->fullmessageformat = FORMAT_PLAIN;
        $message->fullmessagehtml = '';
        $message->smallmessage = $message->subject;
        $message->notification = 1;
        $message->contexturl = $url->out(false);
        $message->courseid = $course->id;
        return $message;
    }
}
