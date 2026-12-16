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
 * Suggested study schedule builder and reminder notifications for Moodle Calendar.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

namespace local_aitutor\local;

use calendar_event;
use context_course;
use core\clock;
use core\di;
use core\message\message;
use core_date;
use core_user;
use DateTimeImmutable;
use invalid_parameter_exception;
use moodle_url;
use stdClass;

/**
 * Generates personal study calendar milestones and delivers reminder notifications.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
final class study_planner {
    /** @var string Same-day intensive review track. */
    public const PLAN_INTENSIVE = 'intensive';

    /** @var string Recommended 7-day balanced study track. */
    public const PLAN_BALANCED = 'balanced';

    /** @var string Gentle 14-day study track. */
    public const PLAN_RELAXED = 'relaxed';

    /** @var string Default daily reminder time (HH:MM). */
    public const DEFAULT_TIME = '19:30';

    /** @var string Prefix stored in event.uuid for managed planner milestones. */
    public const UUID_PREFIX = 'vcs_plan_';

    /** @var int Lead window in seconds before a session starts (30 minutes). */
    private const REMINDER_LEAD = 1800;

    /** @var int Grace window in seconds after a session starts (15 minutes). */
    private const REMINDER_GRACE = 900;

    /**
     * Return supported study schedule preset identifiers.
     *
     * @return string[] Valid preset keys.
     */
    public static function valid_plans(): array {
        return [
            self::PLAN_INTENSIVE,
            self::PLAN_BALANCED,
            self::PLAN_RELAXED,
        ];
    }

    /**
     * Return preset daily time slots offered in the planner UI.
     *
     * @return string[] Valid HH:MM time strings.
     */
    public static function valid_times(): array {
        return ['08:00', '14:30', '19:30', '20:30'];
    }

    /**
     * Resolve the primary study course for a user on Dashboard or Calendar pages.
     *
     * @param int $userid Target Moodle user ID.
     * @param int $courseid Optional explicit course ID.
     * @return stdClass|null Matching course record or null when none is accessible.
     */
    public static function resolve_course(int $userid, int $courseid = 0): ?stdClass {
        global $DB;

        if ($userid <= 0) {
            return null;
        }
        if ($courseid > 0 && $courseid !== (int) SITEID) {
            $explicit = $DB->get_record('course', ['id' => $courseid]);
            if ($explicit && self::can_access_course($userid, $explicit)) {
                return $explicit;
            }
        }

        $enrolled = enrol_get_users_courses($userid, true, '*');
        if (!empty($enrolled)) {
            foreach ($enrolled as $candidate) {
                if ($DB->record_exists('local_aitutor_lesson_map', ['courseid' => $candidate->id])) {
                    return get_course($candidate->id);
                }
            }
            $first = reset($enrolled);
            return get_course($first->id);
        }

        $courses = $DB->get_records_select(
            'course',
            'id <> :siteid AND visible = 1',
            ['siteid' => SITEID],
            'sortorder ASC, id ASC'
        );
        foreach ($courses as $candidate) {
            if (
                self::can_access_course($userid, $candidate)
                && $DB->record_exists('local_aitutor_lesson_map', ['courseid' => $candidate->id])
            ) {
                return $candidate;
            }
        }
        foreach ($courses as $candidate) {
            if (self::can_access_course($userid, $candidate)) {
                return $candidate;
            }
        }
        return null;
    }

    /**
     * Build ordered study milestones for a course and schedule track.
     *
     * @param stdClass $course Moodle course record.
     * @param string $plan Plan identifier (intensive, balanced, relaxed).
     * @param string $studytime Preferred daily time in HH:MM format.
     * @param stdClass $user Target Moodle user for timezone and language formatting.
     * @param int $now Reference Unix timestamp, or 0 for current clock time.
     * @return array Planned calendar milestones.
     */
    public static function build_sessions(
        stdClass $course,
        string $plan,
        string $studytime,
        stdClass $user,
        int $now = 0
    ): array {
        if (!in_array($plan, self::valid_plans(), true)) {
            throw new invalid_parameter_exception('Invalid study plan preset.');
        }
        if (!preg_match('/^(?:[01]\d|2[0-3]):[0-5]\d$/', $studytime)) {
            throw new invalid_parameter_exception('Invalid study time format.');
        }

        $now = $now > 0 ? $now : di::get(clock::class)->time();
        [$hour, $minute] = array_map('intval', explode(':', $studytime));
        $tz = core_date::get_user_timezone_object($user);
        $base = (new DateTimeImmutable('@' . $now))->setTimezone($tz)->setTime($hour, $minute, 0);

        [$topics, $exam] = self::extract_course_topics($course, (int) $user->id);
        if (empty($topics)) {
            $courseurl = (new moodle_url('/course/view.php', ['id' => $course->id]))->out(false);
            $topics = [[
                'title' => format_string($course->fullname),
                'url' => $courseurl,
            ]];
        }

        $targetbuckets = match ($plan) {
            self::PLAN_INTENSIVE => 2,
            self::PLAN_BALANCED => 7,
            self::PLAN_RELAXED => 13,
        };
        $duration = $plan === self::PLAN_RELAXED ? 1800 : 2700;
        $groups = self::partition_topics($topics, min($targetbuckets, count($topics)));

        $sessions = [];
        foreach ($groups as $idx => $group) {
            $first = $group[0];
            $last = $group[count($group) - 1];
            $range = count($group) === 1
                ? $first['title']
                : ($first['title'] . ' → ' . $last['title']);
            $step = $idx + 1;

            if ($plan === self::PLAN_INTENSIVE) {
                $slotstart = $base->modify('+' . ($idx * 2) . ' hours');
                $kind = $idx === 0 ? 'theory' : 'practice';
            } else {
                $slotstart = $base->modify('+' . $idx . ' days');
                $kind = ($idx % 2 === 0) ? 'theory' : 'practice';
            }

            $tagkey = $kind === 'theory' ? 'planner_tag_theory' : 'planner_tag_practice';
            $title = get_string($tagkey, 'local_aitutor') . ' '
                . get_string('planner_session_title', 'local_aitutor', (object) [
                    'num' => $step,
                    'topic' => $range,
                ]);
            $sessions[] = [
                'title' => $title,
                'kind' => $kind,
                'timestart' => $slotstart->getTimestamp(),
                'timeduration' => $duration,
                'url' => $first['url'],
                'description' => self::format_session_description($course, $group, $first['url'], false),
            ];
        }

        if ($exam !== null) {
            $examstart = $plan === self::PLAN_INTENSIVE
                ? $base->modify('+' . (count($groups) * 2) . ' hours')
                : $base->modify('+' . count($groups) . ' days');
            $examtitle = get_string('planner_tag_exam', 'local_aitutor') . ' ' . $exam['title'];
            $sessions[] = [
                'title' => $examtitle,
                'kind' => 'exam',
                'timestart' => $examstart->getTimestamp(),
                'timeduration' => 1200,
                'url' => $exam['url'],
                'description' => self::format_session_description($course, [$exam], $exam['url'], true),
            ];
        }

        return $sessions;
    }

    /**
     * Replace the user's managed study calendar milestones and optionally send a confirmation notice.
     *
     * @param int $userid Target Moodle user ID.
     * @param string $plan Preset identifier.
     * @param string $studytime Preferred time in HH:MM format.
     * @param bool $notify Whether reminder notifications are enabled.
     * @param int $courseid Optional explicit course ID.
     * @param int $now Optional reference Unix timestamp.
     * @return array Summary of created events.
     */
    public static function apply_plan(
        int $userid,
        string $plan,
        string $studytime,
        bool $notify,
        int $courseid = 0,
        int $now = 0
    ): array {
        global $CFG;
        require_once($CFG->dirroot . '/calendar/lib.php');

        $user = core_user::get_user($userid, '*', MUST_EXIST);
        $course = self::resolve_course($userid, $courseid);
        if (!$course) {
            throw new invalid_parameter_exception('No accessible course available for study planning.');
        }

        $now = $now > 0 ? $now : di::get(clock::class)->time();
        $previouslang = force_current_language($user->lang ?: ($CFG->lang ?? 'vi'));
        try {
            $sessions = self::build_sessions($course, $plan, $studytime, $user, $now);
        } finally {
            force_current_language($previouslang);
        }

        self::clear_user_events($userid);
        foreach ($sessions as $idx => $session) {
            $event = (object) [
                'name' => $session['title'],
                'description' => $session['description'],
                'format' => FORMAT_HTML,
                'courseid' => 0,
                'groupid' => 0,
                'userid' => $userid,
                'modulename' => '',
                'instance' => 0,
                'eventtype' => 'user',
                'type' => CALENDAR_EVENT_TYPE_STANDARD,
                'timestart' => $session['timestart'],
                'timeduration' => $session['timeduration'],
                'timesort' => $session['timestart'],
                'visible' => 1,
                'uuid' => self::UUID_PREFIX . $plan . '_' . ($idx + 1),
                'location' => $session['url'],
            ];
            calendar_event::create($event, false);
        }

        set_user_preference('local_aitutor_study_plan', $plan, $userid);
        set_user_preference('local_aitutor_study_time', $studytime, $userid);
        set_user_preference('local_aitutor_study_notify', $notify ? '1' : '0', $userid);
        set_user_preference('local_aitutor_study_notified', '[]', $userid);

        if ($notify) {
            self::send_confirmation_notification($user, $course, $plan, $studytime, count($sessions));
        }

        return [
            'count' => count($sessions),
            'plan' => $plan,
            'time' => $studytime,
            'notify' => $notify,
            'courseid' => (int) $course->id,
        ];
    }

    /**
     * Seed the default balanced 7-day study schedule once for a user if none exists yet.
     *
     * @param int $userid Target Moodle user ID.
     * @param stdClass|null $course Optional pre-resolved course.
     * @param int $now Optional reference Unix timestamp.
     * @return bool True if a new schedule was seeded, false if already initialised.
     */
    public static function ensure_default_plan(int $userid, ?stdClass $course = null, int $now = 0): bool {
        global $DB;

        if ($userid <= 0 || isguestuser($userid)) {
            return false;
        }
        $existingpref = get_user_preferences('local_aitutor_study_plan', null, $userid);
        $like = $DB->sql_like('uuid', ':prefix');
        $hasevents = $DB->record_exists_select(
            'event',
            "userid = :userid AND eventtype = 'user' AND {$like}",
            ['userid' => $userid, 'prefix' => self::UUID_PREFIX . '%']
        );
        if ($existingpref !== null || $hasevents) {
            return false;
        }

        $course = $course ?? self::resolve_course($userid);
        if (!$course) {
            return false;
        }

        self::apply_plan($userid, self::PLAN_BALANCED, self::DEFAULT_TIME, true, (int) $course->id, $now);
        return true;
    }

    /**
     * Seed default study schedules for all active enrolled course members and site admins.
     *
     * @param stdClass $course Target Moodle course.
     * @param int $now Optional reference Unix timestamp.
     * @return int Number of newly seeded users.
     */
    public static function seed_active_users(stdClass $course, int $now = 0): int {
        $context = context_course::instance($course->id);
        $users = get_enrolled_users($context, '', 0, 'u.*', 'u.id ASC', 0, 0, true);
        foreach (get_admins() as $admin) {
            $users[$admin->id] = $admin;
        }

        $seeded = 0;
        foreach ($users as $user) {
            if (empty($user->deleted) && empty($user->suspended)) {
                if (self::ensure_default_plan((int) $user->id, $course, $now)) {
                    $seeded++;
                }
            }
        }
        return $seeded;
    }

    /**
     * Deliver Moodle notifications for upcoming study sessions within the reminder window.
     *
     * @param int $now Optional reference Unix timestamp.
     * @return int Number of notifications delivered.
     */
    public static function send_due_reminders(int $now = 0): int {
        global $CFG, $DB;

        $now = $now > 0 ? $now : di::get(clock::class)->time();
        $like = $DB->sql_like('uuid', ':prefix');
        $events = $DB->get_records_select(
            'event',
            "eventtype = 'user' AND visible = 1 AND {$like}
             AND timestart >= :windowfrom AND timestart <= :windowto",
            [
                'prefix' => self::UUID_PREFIX . '%',
                'windowfrom' => $now - self::REMINDER_GRACE,
                'windowto' => $now + self::REMINDER_LEAD,
            ],
            'timestart ASC, id ASC'
        );

        $sent = 0;
        foreach ($events as $event) {
            $userid = (int) $event->userid;
            if ($userid <= 0 || get_user_preferences('local_aitutor_study_notify', '1', $userid) !== '1') {
                continue;
            }
            $user = $DB->get_record('user', ['id' => $userid, 'deleted' => 0, 'suspended' => 0]);
            if (!$user) {
                continue;
            }

            $token = $event->id . ':' . $event->timestart;
            $raw = get_user_preferences('local_aitutor_study_notified', '[]', $userid);
            $history = json_decode((string) $raw, true);
            $history = is_array($history) ? $history : [];
            if (in_array($token, $history, true)) {
                continue;
            }

            $targeturl = !empty($event->location) && str_starts_with((string) $event->location, 'http')
                ? (string) $event->location
                : (new moodle_url('/my/'))->out(false);

            $previouslang = force_current_language($user->lang ?: ($CFG->lang ?? 'vi'));
            try {
                $tz = core_date::get_user_timezone($user);
                $timestr = userdate((int) $event->timestart, get_string('strftimedaydatetime', 'langconfig'), $tz);
                $subject = get_string('planner_reminder_subject', 'local_aitutor', $event->name);
                $body = get_string('planner_reminder_body', 'local_aitutor', (object) [
                    'session' => $event->name,
                    'time' => $timestr,
                    'url' => $targeturl,
                ]);
                $urlname = get_string('planner_open_lesson', 'local_aitutor');
            } finally {
                force_current_language($previouslang);
            }

            $msg = new message();
            $msg->component = 'local_aitutor';
            $msg->name = 'study_reminder';
            $msg->userfrom = core_user::get_noreply_user();
            $msg->userto = $user;
            $msg->subject = $subject;
            $msg->fullmessage = $body;
            $msg->fullmessageformat = FORMAT_PLAIN;
            $msg->fullmessagehtml = '';
            $msg->smallmessage = $subject;
            $msg->notification = 1;
            $msg->contexturl = $targeturl;
            $msg->contexturlname = $urlname;
            $msg->courseid = SITEID;

            if (message_send($msg) || !empty($msg->savedmessageid)) {
                $history[] = $token;
                if (count($history) > 40) {
                    $history = array_slice($history, -40);
                }
                set_user_preference('local_aitutor_study_notified', json_encode($history), $userid);
                $sent++;
            }
        }

        return $sent;
    }

    /**
     * Build template data for rendering the Calendar Study Planner card.
     *
     * @param int $userid Logged-in user ID.
     * @param moodle_url $returnurl Page URL to return to after form submission.
     * @param int $now Optional reference Unix timestamp.
     * @return array|null Mustache context or null when no course is available.
     */
    public static function template_context(int $userid, moodle_url $returnurl, int $now = 0): ?array {
        global $DB;

        $course = self::resolve_course($userid);
        if (!$course) {
            return null;
        }

        $now = $now > 0 ? $now : di::get(clock::class)->time();
        $plan = (string) get_user_preferences('local_aitutor_study_plan', self::PLAN_BALANCED, $userid);
        if (!in_array($plan, self::valid_plans(), true)) {
            $plan = self::PLAN_BALANCED;
        }
        $time = (string) get_user_preferences('local_aitutor_study_time', self::DEFAULT_TIME, $userid);
        if (!in_array($time, self::valid_times(), true)) {
            $time = self::DEFAULT_TIME;
        }
        $notify = get_user_preferences('local_aitutor_study_notify', '1', $userid) === '1';

        $like = $DB->sql_like('uuid', ':prefix');
        $total = $DB->count_records_select(
            'event',
            "userid = :userid AND eventtype = 'user' AND {$like}",
            ['userid' => $userid, 'prefix' => self::UUID_PREFIX . '%']
        );
        $upcoming = $DB->get_records_select(
            'event',
            "userid = :userid AND eventtype = 'user' AND {$like} AND (timestart + timeduration) >= :now",
            ['userid' => $userid, 'prefix' => self::UUID_PREFIX . '%', 'now' => $now],
            'timestart ASC, id ASC',
            '*',
            0,
            3
        );
        $next = reset($upcoming) ?: null;
        $user = core_user::get_user($userid, '*', MUST_EXIST);
        $tz = core_date::get_user_timezone($user);
        $passed = $DB->count_records_select(
            'event',
            "userid = :userid AND eventtype = 'user' AND {$like} AND (timestart + timeduration) < :now",
            ['userid' => $userid, 'prefix' => self::UUID_PREFIX . '%', 'now' => $now]
        );

        $plans = [];
        foreach (self::valid_plans() as $key) {
            $plans[] = [
                'key' => $key,
                'selected' => $key === $plan,
                'recommended' => $key === self::PLAN_BALANCED,
                'badge' => get_string('planner_badge_' . $key, 'local_aitutor'),
                'title' => get_string('planner_plan_' . $key, 'local_aitutor'),
                'desc' => get_string('planner_desc_' . $key, 'local_aitutor'),
            ];
        }

        $times = [];
        foreach (self::valid_times() as $slot) {
            $times[] = [
                'value' => $slot,
                'selected' => $slot === $time,
                'label' => get_string('planner_time_' . str_replace(':', '', $slot), 'local_aitutor'),
            ];
        }

        $courseurl = (new moodle_url('/course/view.php', ['id' => $course->id]))->out(false);
        $nexturl = $next && !empty($next->location) && str_starts_with((string) $next->location, 'http')
            ? (string) $next->location
            : $courseurl;

        $tzobj = core_date::get_user_timezone_object($user);
        $nowdt = (new DateTimeImmutable('@' . $now))->setTimezone($tzobj);

        $sessions = [];
        foreach ($upcoming as $event) {
            $sessions[] = self::session_summary($event, $nowdt, $tzobj, $courseurl);
        }
        $reminder = '';
        if ($next && $notify) {
            $reminder = get_string('planner_reminder_tag', 'local_aitutor', self::relative_when(
                (int) $next->timestart - self::REMINDER_LEAD,
                $nowdt,
                $tzobj
            ));
        }

        return [
            'actionurl' => (new moodle_url('/local/aitutor/study_plan.php'))->out(false),
            'sesskey' => sesskey(),
            'courseid' => (int) $course->id,
            'coursename' => format_string($course->fullname),
            'returnurl' => $returnurl->out_as_local_url(false),
            'todayfull' => userdate($now, get_string('strftimedaydate', 'langconfig'), $tz),
            'todayclock' => $nowdt->format('H:i'),
            'todaytz' => $tzobj->getName(),
            'notify' => $notify,
            'totalsessions' => $total,
            'hasnext' => $next !== null,
            'nextname' => $next ? $next->name : '',
            'nexttime' => $next
                ? userdate((int) $next->timestart, get_string('strftimedaydatetime', 'langconfig'), $tz)
                : '',
            'nexturl' => $nexturl,
            'nextwhen' => $next ? self::relative_when((int) $next->timestart, $nowdt, $tzobj) : '',
            'nexttitle' => $sessions ? $sessions[0]['title'] : '',
            'nextkind' => $sessions ? $sessions[0]['kind'] : '',
            'nextlabel' => $sessions ? $sessions[0]['label'] : '',
            'reminder' => $reminder,
            'sessions' => $sessions,
            'latersessions' => array_slice($sessions, 1),
            'haslater' => count($sessions) > 1,
            'passedsessions' => $passed,
            'progresspct' => $total > 0 ? (int) round(100 * $passed / $total) : 0,
            'plans' => $plans,
            'times' => $times,
        ];
    }

    /**
     * Split a managed calendar event into its type tag, plain title, relative time and link.
     *
     * @param stdClass $event Calendar event created by the planner.
     * @param DateTimeImmutable $now Current time in the user's timezone.
     * @param \DateTimeZone $tz User timezone.
     * @param string $fallbackurl Course URL used when the event has no lesson link.
     * @return array Template data for one session.
     */
    private static function session_summary(
        stdClass $event,
        DateTimeImmutable $now,
        \DateTimeZone $tz,
        string $fallbackurl
    ): array {
        $name = trim((string) $event->name);
        $kind = 'theory';
        $label = '';
        $title = $name;
        if (preg_match('/^\[([^\]]+)\]\s*(.*)$/u', $name, $matches)) {
            $label = $matches[1];
            $title = $matches[2];
            foreach (['exam', 'practice', 'theory'] as $candidate) {
                foreach (['vi', 'en'] as $lang) {
                    $tag = get_string_manager()->get_string('planner_tag_' . $candidate, 'local_aitutor', null, $lang);
                    if (trim($tag, '[] ') === $label) {
                        $kind = $candidate;
                        break 2;
                    }
                }
            }
        }
        $location = (string) ($event->location ?? '');
        return [
            'kind' => $kind,
            'label' => $label,
            'title' => $title,
            'when' => self::relative_when((int) $event->timestart, $now, $tz),
            'url' => str_starts_with($location, 'http') ? $location : $fallbackurl,
        ];
    }

    /**
     * Describe a timestamp as "today", "tomorrow" or a short weekday date, followed by the time.
     *
     * @param int $timestamp Unix timestamp.
     * @param DateTimeImmutable $now Current time in the user's timezone.
     * @param \DateTimeZone $tz User timezone.
     * @return string Localised label such as "Hôm nay, 19:30".
     */
    private static function relative_when(int $timestamp, DateTimeImmutable $now, \DateTimeZone $tz): string {
        $moment = (new DateTimeImmutable('@' . $timestamp))->setTimezone($tz);
        $days = (int) $now->setTime(0, 0)->diff($moment->setTime(0, 0))->format('%r%a');
        $clock = $moment->format('H:i');
        if ($days === 0) {
            return get_string('planner_when_today', 'local_aitutor', $clock);
        }
        if ($days === 1) {
            return get_string('planner_when_tomorrow', 'local_aitutor', $clock);
        }
        return get_string('planner_when_date', 'local_aitutor', (object) [
            'date' => $moment->format('d/m'),
            'time' => $clock,
        ]);
    }

    /**
     * Check whether a user can view or is enrolled in a course.
     *
     * @param int $userid Moodle user ID.
     * @param stdClass $course Moodle course record.
     * @return bool True when accessible.
     */
    private static function can_access_course(int $userid, stdClass $course): bool {
        if ((int) $course->id === (int) SITEID) {
            return false;
        }
        if (is_siteadmin($userid)) {
            return true;
        }
        $context = context_course::instance($course->id);
        return is_enrolled($context, $userid, '', true)
            || has_capability('moodle/course:view', $context, $userid);
    }

    /**
     * Extract visible study topics and the final comprehensive exam from a course.
     *
     * @param stdClass $course Moodle course record.
     * @param int $userid Target user ID for visibility checks.
     * @return array Study topics list and optional exam item.
     */
    private static function extract_course_topics(stdClass $course, int $userid): array {
        $modinfo = get_fast_modinfo($course, $userid);
        $topics = [];
        $exam = null;

        foreach ($modinfo->get_section_info_all() as $section) {
            if ((int) $section->section === 0 || !$section->visible) {
                continue;
            }
            $cmids = $modinfo->sections[$section->section] ?? [];
            $firsturl = null;
            $hasstudy = false;

            foreach ($cmids as $cmid) {
                $cm = $modinfo->cms[$cmid] ?? null;
                if (!$cm || !$cm->visible) {
                    continue;
                }
                if ($cm->modname === 'quiz' && exam_access::is_exam((int) $cm->id)) {
                    if ($exam === null) {
                        $exam = [
                            'title' => format_string($cm->name),
                            'url' => (new moodle_url('/mod/quiz/view.php', ['id' => $cm->id]))->out(false),
                        ];
                    }
                    continue;
                }
                if (in_array($cm->modname, ['book', 'quiz'], true)) {
                    $hasstudy = true;
                    if ($firsturl === null) {
                        $firsturl = (new moodle_url('/mod/' . $cm->modname . '/view.php', ['id' => $cm->id]))->out(false);
                    }
                }
            }

            if ($hasstudy) {
                $secname = trim((string) $section->name);
                if ($secname === '') {
                    $secname = get_section_name($course, $section);
                }
                $topics[] = [
                    'title' => format_string($secname),
                    'url' => $firsturl ?? (new moodle_url('/course/view.php', [
                        'id' => $course->id,
                        'section' => $section->section,
                    ]))->out(false),
                ];
            }
        }

        return [$topics, $exam];
    }

    /**
     * Partition ordered topics evenly into N contiguous study groups.
     *
     * @param array $topics Ordered topics.
     * @param int $buckets Number of target groups.
     * @return array Grouped topics.
     */
    private static function partition_topics(array $topics, int $buckets): array {
        $total = count($topics);
        $buckets = max(1, min($buckets, $total));
        $base = intdiv($total, $buckets);
        $extra = $total % $buckets;

        $groups = [];
        $offset = 0;
        for ($i = 0; $i < $buckets; $i++) {
            $length = $base + ($i < $extra ? 1 : 0);
            $groups[] = array_slice($topics, $offset, $length);
            $offset += $length;
        }
        return $groups;
    }

    /**
     * Format rich HTML guidance inside each calendar milestone popup.
     *
     * @param stdClass $course Moodle course record.
     * @param array $items Topics in this milestone.
     * @param string $url Primary destination URL.
     * @param bool $isexam Whether this milestone is the comprehensive exam.
     * @return string Sanitized HTML description.
     */
    private static function format_session_description(
        stdClass $course,
        array $items,
        string $url,
        bool $isexam
    ): string {
        $escapedurl = s($url);
        $coursename = s(format_string($course->fullname));
        $bullets = '';
        foreach ($items as $item) {
            $itemurl = s($item['url']);
            $itemtitle = s($item['title']);
            $bullets .= "<li><a href=\"{$itemurl}\">{$itemtitle}</a></li>";
        }
        $guidekey = $isexam ? 'planner_event_exam_guide' : 'planner_event_study_guide';
        $guide = s(get_string($guidekey, 'local_aitutor'));
        $cta = s(get_string('planner_open_lesson', 'local_aitutor'));

        return "<p><strong>{$coursename}</strong> — {$guide}</p>"
            . "<ul>{$bullets}</ul>"
            . "<p><a href=\"{$escapedurl}\"><strong>{$cta} →</strong></a></p>";
    }

    /**
     * Delete all calendar milestones previously created by the VCS study planner for a user.
     *
     * @param int $userid Moodle user ID.
     */
    private static function clear_user_events(int $userid): void {
        global $CFG, $DB;
        require_once($CFG->dirroot . '/calendar/lib.php');

        $like = $DB->sql_like('uuid', ':prefix');
        $existing = $DB->get_records_select(
            'event',
            "userid = :userid AND eventtype = 'user' AND {$like}",
            ['userid' => $userid, 'prefix' => self::UUID_PREFIX . '%'],
            'id ASC',
            'id'
        );
        foreach ($existing as $record) {
            $cal = calendar_event::load($record->id);
            $cal->delete(false);
        }
    }

    /**
     * Send an immediate Moodle bell notification confirming the applied schedule.
     *
     * @param stdClass $user Recipient user record.
     * @param stdClass $course Target course record.
     * @param string $plan Selected plan identifier.
     * @param string $studytime Preferred study time (HH:MM).
     * @param int $count Number of scheduled milestones.
     */
    private static function send_confirmation_notification(
        stdClass $user,
        stdClass $course,
        string $plan,
        string $studytime,
        int $count
    ): void {
        global $CFG;

        $dashboardurl = (new moodle_url('/my/'))->out(false);
        $previouslang = force_current_language($user->lang ?: ($CFG->lang ?? 'vi'));
        try {
            $planname = get_string('planner_plan_' . $plan, 'local_aitutor');
            $subject = get_string('planner_confirm_subject', 'local_aitutor', $planname);
            $body = get_string('planner_confirm_body', 'local_aitutor', (object) [
                'course' => format_string($course->fullname),
                'plan' => $planname,
                'count' => $count,
                'time' => $studytime,
            ]);
            $urlname = get_string('planner_view_calendar', 'local_aitutor');
        } finally {
            force_current_language($previouslang);
        }

        $msg = new message();
        $msg->component = 'local_aitutor';
        $msg->name = 'study_reminder';
        $msg->userfrom = core_user::get_noreply_user();
        $msg->userto = $user;
        $msg->subject = $subject;
        $msg->fullmessage = $body;
        $msg->fullmessageformat = FORMAT_PLAIN;
        $msg->fullmessagehtml = '';
        $msg->smallmessage = $subject;
        $msg->notification = 1;
        $msg->contexturl = $dashboardurl;
        $msg->contexturlname = $urlname;
        $msg->courseid = SITEID;

        message_send($msg);
    }
}
