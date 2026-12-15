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
 * Per-student learning, exam, and AI Tutor report builder for course teachers.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    https://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

namespace local_aitutor\local;

use context_course;
use curl;
use moodle_exception;
use stdClass;

/**
 * Aggregate course-scoped reading, practice quiz, exam, and AI Tutor metrics per student.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    https://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
final class course_report {
    /** @var string Domain-separated HMAC prefix shared with the Agent service. */
    private const SIGNATURE_PREFIX = "aitutor:course_report:v1\n";

    /**
     * Check whether the current user may view student reports in this course.
     *
     * @param context_course $context Course context.
     * @return bool Whether report access is permitted.
     */
    public static function can_view(context_course $context): bool {
        if (!has_capability('local/aitutor:viewreports', $context)) {
            return false;
        }
        return is_enrolled($context, null, '', true) || has_capability('moodle/course:view', $context);
    }

    /**
     * Enforce course report viewing permissions for the current user.
     *
     * @param context_course $context Course context.
     */
    public static function require_view(context_course $context): void {
        require_capability('local/aitutor:viewreports', $context);
        if (!self::can_view($context)) {
            throw new moodle_exception('error_tutor_scope', 'local_aitutor');
        }
    }

    /**
     * Sign a JSON request payload with the shared HS256 secret.
     *
     * @param string $body Encoded JSON bytes.
     * @param string $secret Shared AITUTOR_JWT_SECRET value.
     * @return string Hexadecimal HMAC-SHA256 digest.
     */
    public static function signature(string $body, string $secret): string {
        return hash_hmac('sha256', self::SIGNATURE_PREFIX . $body, $secret);
    }

    /**
     * Resolve the internal Agent endpoint for course summaries.
     *
     * @return string|null Full endpoint URL, or null when unconfigured.
     */
    public static function configured_endpoint(): ?string {
        $baseurl = rtrim(trim((string) (
            getenv('AITUTOR_AGENT_INTERNAL_URL') ?: get_config('local_aitutor', 'agent_url')
        )), '/');
        return $baseurl === '' ? null : $baseurl . '/reports/course_summary';
    }

    /**
     * Fetch structured AI Tutor metrics from the Agent service, returning null on failure.
     *
     * @param int $courseid Course ID.
     * @param int|null $userid Optional single student user ID.
     * @return array|null Map of student metrics keyed by user ID string, or null when offline.
     */
    public static function fetch_agent_summary(int $courseid, ?int $userid = null): ?array {
        global $CFG;
        require_once($CFG->libdir . '/filelib.php');

        $secret = (string) get_config('local_aitutor', 'jwt_secret');
        $url = self::configured_endpoint();
        if ($secret === '' || $url === null) {
            return null;
        }
        $payload = ['courseid' => $courseid, 'timestamp' => time()];
        if ($userid !== null) {
            $payload['userid'] = $userid;
        }
        $body = json_encode($payload, JSON_THROW_ON_ERROR);
        $client = new curl(['ignoresecurity' => $url === self::configured_endpoint()]);
        $client->setHeader([
            'Content-Type: application/json',
            'X-AITutor-Signature: ' . self::signature($body, $secret),
        ]);
        $raw = $client->post($url, $body, [
            'CURLOPT_CONNECTTIMEOUT' => 2,
            'CURLOPT_TIMEOUT' => 5,
            'CURLOPT_FOLLOWLOCATION' => false,
        ]);
        $status = (int) ($client->get_info()['http_code'] ?? 0);
        if ($status !== 200 || (string) $client->error !== '' || !is_string($raw)) {
            return null;
        }
        $decoded = json_decode($raw, true);
        if (
            !is_array($decoded)
            || (int) ($decoded['courseid'] ?? 0) !== $courseid
            || !isset($decoded['students'])
            || !is_array($decoded['students'])
        ) {
            return null;
        }
        return $decoded['students'];
    }

    /**
     * Build the full class summary and per-student report for a course.
     *
     * @param int $courseid Course ID.
     * @param callable|null $agentfetcher Optional custom fetcher for tests.
     * @return array Course report payload with summary, exams, and students.
     */
    public static function build(int $courseid, ?callable $agentfetcher = null): array {
        $course = get_course($courseid);
        $context = context_course::instance($course->id);
        $students = self::active_students($context);
        $catalog = self::course_modules((int) $course->id);
        $views = self::book_progress((int) $course->id, $students, $catalog['books']);
        $quizstats = self::quiz_progress((int) $course->id, $students, $catalog['practice'], $catalog['exams']);
        $escalations = self::escalation_counts((int) $course->id);
        $fetcher = $agentfetcher ?? [self::class, 'fetch_agent_summary'];
        $agentdata = $fetcher((int) $course->id, null);
        $agentavailable = is_array($agentdata);

        $totalbooks = count($catalog['books']);
        $totalchapters = array_sum(array_map(fn($b) => count($b['chapter_ids']), $catalog['books']));
        $totalpractice = count($catalog['practice']);

        $rows = [];
        $readpcts = [];
        $accuracypcts = [];
        $examscores = [];
        $examsubmitted = 0;
        $practiceattempts = 0;
        $tutorturns = 0;
        $openescalations = 0;
        $activestudents = 0;

        foreach ($students as $uid => $student) {
            $bookinfo = $views[$uid] ?? ['books' => [], 'chapters' => []];
            $chaptersread = count($bookinfo['chapters']);
            $booksviewed = count($bookinfo['books']);
            $readpct = $totalchapters > 0 ? round(100.0 * $chaptersread / $totalchapters, 1) : null;
            if ($readpct !== null) {
                $readpcts[] = $readpct;
            }

            $pinfo = $quizstats['practice'][$uid] ?? [
                'quizzes_done' => 0,
                'attempts' => 0,
                'graded_questions' => 0,
                'earned_fraction' => 0.0,
                'by_cmid' => [],
            ];
            $accuracy = $pinfo['graded_questions'] > 0
                ? round(100.0 * $pinfo['earned_fraction'] / $pinfo['graded_questions'], 1)
                : null;
            if ($accuracy !== null) {
                $accuracypcts[] = $accuracy;
            }
            $practiceattempts += $pinfo['attempts'];

            $studentexams = [];
            $finishedscores = [];
            $hasinprogress = false;
            foreach ($catalog['exams'] as $examcmid => $exammeta) {
                $erecord = $quizstats['exams'][$uid][$examcmid] ?? [
                    'status' => 'not_started',
                    'score_10' => null,
                    'attempt_id' => null,
                    'finished_at' => 0,
                    'duration_s' => null,
                    'questions_total' => 0,
                    'questions_correct' => 0.0,
                ];
                if ($erecord['status'] === 'finished' && $erecord['score_10'] !== null) {
                    $finishedscores[] = $erecord['score_10'];
                } else if ($erecord['status'] === 'inprogress') {
                    $hasinprogress = true;
                }
                $studentexams[] = ['cmid' => $examcmid, 'name' => $exammeta['name']] + $erecord;
            }
            $examstatus = 'not_started';
            $examscore10 = null;
            if ($finishedscores) {
                $examstatus = 'finished';
                $examscore10 = round(array_sum($finishedscores) / count($finishedscores), 2);
                $examsubmitted++;
                $examscores[] = $examscore10;
            } else if ($hasinprogress) {
                $examstatus = 'inprogress';
            }

            $agent = $agentavailable ? ($agentdata[(string) $uid] ?? null) : null;
            $turns = (int) ($agent['tutor_turns'] ?? 0);
            $tutorturns += $turns;
            $esc = $escalations[$uid] ?? ['open' => 0, 'total' => 0];
            $openescalations += $esc['open'];
            $lastactivity = max(
                $student['last_access'],
                (int) ($agent['last_tutor_at'] ?? 0),
                $quizstats['last_at'][$uid] ?? 0,
                $bookinfo['last_at'] ?? 0
            );
            if ($lastactivity > 0 || $chaptersread > 0 || $pinfo['attempts'] > 0 || $turns > 0) {
                $activestudents++;
            }

            $rows[$uid] = [
                'userid' => $uid,
                'fullname' => $student['fullname'],
                'username' => $student['username'],
                'last_activity' => $lastactivity,
                'books_viewed' => $booksviewed,
                'total_books' => $totalbooks,
                'chapters_read' => $chaptersread,
                'total_chapters' => $totalchapters,
                'read_pct' => $readpct,
                'practice_quizzes_done' => $pinfo['quizzes_done'],
                'total_practice_quizzes' => $totalpractice,
                'practice_attempts' => $pinfo['attempts'],
                'practice_accuracy_pct' => $accuracy,
                'exam_status' => $examstatus,
                'exam_score_10' => $examscore10,
                'exams' => $studentexams,
                'tutor_turns' => $turns,
                'tutor_sessions' => (int) ($agent['tutor_sessions'] ?? 0),
                'max_hint_level' => (int) ($agent['max_hint_level'] ?? 0),
                'answer_seeking_blocked' => (int) ($agent['answer_seeking_blocked'] ?? 0),
                'avg_mastery_pct' => isset($agent['avg_mastery_pct']) ? (float) $agent['avg_mastery_pct'] : null,
                'weak_kc_count' => (int) ($agent['weak_kc_count'] ?? 0),
                'mastery_items' => $agent['mastery_items'] ?? [],
                'open_misconceptions' => $agent['open_misconceptions'] ?? [],
                'recent_sessions' => $agent['recent_sessions'] ?? [],
                'escalations_open' => $esc['open'],
                'escalations_total' => $esc['total'],
                'lessons' => self::student_lessons($catalog, $bookinfo, $pinfo['by_cmid']),
            ];
        }

        return [
            'courseid' => (int) $course->id,
            'coursename' => format_string($course->fullname),
            'agent_available' => $agentavailable,
            'exams' => array_values($catalog['exams']),
            'summary' => [
                'student_count' => count($students),
                'active_students' => $activestudents,
                'total_books' => $totalbooks,
                'total_chapters' => $totalchapters,
                'avg_read_pct' => $readpcts ? round(array_sum($readpcts) / count($readpcts), 1) : null,
                'total_practice_quizzes' => $totalpractice,
                'total_practice_attempts' => $practiceattempts,
                'avg_practice_accuracy_pct' => $accuracypcts
                    ? round(array_sum($accuracypcts) / count($accuracypcts), 1)
                    : null,
                'exam_count' => count($catalog['exams']),
                'exam_submitted_count' => $examsubmitted,
                'avg_exam_score_10' => $examscores ? round(array_sum($examscores) / count($examscores), 2) : null,
                'total_tutor_turns' => $tutorturns,
                'open_escalations' => $openescalations,
            ],
            'students' => $rows,
        ];
    }

    /**
     * Return the detailed report for a single active student in the course.
     *
     * @param int $courseid Course ID.
     * @param int $userid Student user ID.
     * @param callable|null $agentfetcher Optional custom fetcher for tests.
     * @return array Detailed report for the requested student.
     */
    public static function student_detail(int $courseid, int $userid, ?callable $agentfetcher = null): array {
        $report = self::build($courseid, $agentfetcher);
        if (!isset($report['students'][$userid])) {
            throw new moodle_exception('error_tutor_scope', 'local_aitutor');
        }
        return [
            'courseid' => $report['courseid'],
            'coursename' => $report['coursename'],
            'agent_available' => $report['agent_available'],
            'student' => $report['students'][$userid],
        ];
    }

    /**
     * Format the course report as a UTF-8 BOM CSV safe for spreadsheet import.
     *
     * @param array $report Output of build().
     * @return string CSV bytes including UTF-8 BOM.
     */
    public static function export_csv(array $report): string {
        $handle = fopen('php://temp', 'r+');
        fwrite($handle, "\xEF\xBB\xBF");
        $headers = [
            get_string('report_col_student', 'local_aitutor'),
            get_string('username'),
            get_string('report_col_reading', 'local_aitutor'),
            get_string('report_col_practice_done', 'local_aitutor'),
            get_string('report_col_practice_attempts', 'local_aitutor'),
            get_string('report_col_practice_accuracy', 'local_aitutor'),
            get_string('report_col_exam_status', 'local_aitutor'),
            get_string('report_col_exam_score', 'local_aitutor'),
            get_string('report_col_tutor_turns', 'local_aitutor'),
            get_string('report_col_mastery', 'local_aitutor'),
            get_string('report_col_alerts', 'local_aitutor'),
        ];
        fputcsv($handle, array_map([self::class, 'safe_csv_cell'], $headers));

        foreach ($report['students'] as $student) {
            $reading = $student['read_pct'] !== null
                ? $student['chapters_read'] . '/' . $student['total_chapters'] . ' (' . $student['read_pct'] . '%)'
                : '0/0';
            $practicedone = $student['practice_quizzes_done'] . '/' . $student['total_practice_quizzes'];
            $accuracy = $student['practice_accuracy_pct'] !== null
                ? $student['practice_accuracy_pct'] . '%'
                : '-';
            $examstatus = get_string('report_exam_' . $student['exam_status'], 'local_aitutor');
            $examscore = $student['exam_score_10'] !== null
                ? number_format((float) $student['exam_score_10'], 2, '.', '')
                : '-';
            $tutor = $report['agent_available'] ? (string) $student['tutor_turns'] : '-';
            $mastery = ($report['agent_available'] && $student['avg_mastery_pct'] !== null)
                ? $student['avg_mastery_pct'] . '%'
                : '-';
            $row = [
                self::safe_csv_cell($student['fullname']),
                self::safe_csv_cell($student['username']),
                $reading,
                $practicedone,
                (string) $student['practice_attempts'],
                $accuracy,
                self::safe_csv_cell($examstatus),
                $examscore,
                $tutor,
                $mastery,
                (string) $student['escalations_open'],
            ];
            fputcsv($handle, $row);
        }
        rewind($handle);
        $csv = (string) stream_get_contents($handle);
        fclose($handle);
        return $csv;
    }

    /**
     * Neutralize spreadsheet formula prefixes in exported text cells.
     *
     * @param string $value Raw cell text.
     * @return string Safe cell text.
     */
    private static function safe_csv_cell(string $value): string {
        $trimmed = ltrim($value, ' ');
        if ($trimmed !== '' && strpbrk($trimmed[0], "=+-@\t\r") !== false) {
            return "'" . $value;
        }
        return $value;
    }

    /**
     * Return active enrolled students in the course ordered by name.
     *
     * @param context_course $context Course context.
     * @return array Map of student rows indexed by user ID.
     */
    private static function active_students(context_course $context): array {
        global $CFG, $DB;
        require_once($CFG->libdir . '/enrollib.php');

        $studentroles = $DB->get_records_select('role', "shortname = 'student' OR archetype = 'student'");
        $users = get_enrolled_users(
            $context,
            '',
            0,
            'u.*',
            'u.lastname ASC, u.firstname ASC, u.id ASC',
            0,
            0,
            true
        );
        $lastaccess = $DB->get_records(
            'user_lastaccess',
            ['courseid' => $context->instanceid],
            '',
            'userid, timeaccess'
        );
        $students = [];
        foreach ($users as $user) {
            if ($user->suspended || $user->deleted) {
                continue;
            }
            foreach (get_user_roles($context, $user->id, false) as $assignment) {
                if (isset($studentroles[$assignment->roleid])) {
                    $students[(int) $user->id] = [
                        'userid' => (int) $user->id,
                        'username' => (string) $user->username,
                        'fullname' => fullname($user),
                        'last_access' => (int) ($lastaccess[$user->id]->timeaccess ?? 0),
                    ];
                    break;
                }
            }
        }
        return $students;
    }

    /**
     * Partition visible course Book, practice Quiz, and registered Exam activities.
     *
     * @param int $courseid Course ID.
     * @return array Grouped books, practice quizzes, exams, and section order.
     */
    private static function course_modules(int $courseid): array {
        global $DB;

        $examcmids = array_fill_keys(
            array_map('intval', $DB->get_fieldset_select('local_aitutor_exam', 'cmid', 'courseid = ?', [$courseid])),
            true
        );
        $sql = "SELECT cm.id, m.name AS modname, cm.instance, cs.section AS sectionno, lm.lessonid
                  FROM {course_modules} cm
                  JOIN {modules} m ON m.id = cm.module
                  JOIN {course_sections} cs ON cs.id = cm.section
             LEFT JOIN {local_aitutor_lesson_map} lm ON lm.cmid = cm.id AND lm.anchor = :root
                 WHERE cm.course = :courseid AND cm.deletioninprogress = 0 AND cm.visible = 1
                   AND m.name IN ('book', 'quiz')
              ORDER BY cs.section ASC, cm.id ASC";
        $rows = $DB->get_records_sql($sql, ['courseid' => $courseid, 'root' => '']);

        $books = [];
        $practice = [];
        $exams = [];
        foreach ($rows as $cm) {
            $cmid = (int) $cm->id;
            $instance = (int) $cm->instance;
            if ($cm->modname === 'book') {
                $book = $DB->get_record('book', ['id' => $instance], 'id, name');
                if (!$book) {
                    continue;
                }
                $chapters = $DB->get_fieldset_select(
                    'book_chapters',
                    'id',
                    'bookid = ? AND hidden = 0',
                    [$instance]
                );
                $books[$cmid] = [
                    'cmid' => $cmid,
                    'instance' => $instance,
                    'name' => format_string($book->name),
                    'lesson_id' => $cm->lessonid,
                    'section' => (int) $cm->sectionno,
                    'chapter_ids' => array_map('intval', $chapters),
                ];
            } else {
                $quiz = $DB->get_record('quiz', ['id' => $instance], 'id, name, grade, sumgrades');
                if (!$quiz) {
                    continue;
                }
                $meta = [
                    'cmid' => $cmid,
                    'instance' => $instance,
                    'name' => format_string($quiz->name),
                    'lesson_id' => $cm->lessonid,
                    'section' => (int) $cm->sectionno,
                    'grade' => (float) $quiz->grade,
                    'sumgrades' => (float) $quiz->sumgrades,
                ];
                if (isset($examcmids[$cmid])) {
                    $exams[$cmid] = $meta;
                } else {
                    $practice[$cmid] = $meta;
                }
            }
        }
        return ['books' => $books, 'practice' => $practice, 'exams' => $exams];
    }

    /**
     * Collect viewed Books and distinct visible chapters per student from standard logs.
     *
     * @param int $courseid Course ID.
     * @param array $students Active students indexed by user ID.
     * @param array $books Book metadata indexed by course module ID.
     * @return array Per-student viewed book and chapter sets.
     */
    private static function book_progress(int $courseid, array $students, array $books): array {
        global $DB;

        if (!$students || !$books) {
            return [];
        }
        $rows = $DB->get_records_select(
            'logstore_standard_log',
            'courseid = :courseid AND eventname IN (:bookview, :chapterview)',
            [
                'courseid' => $courseid,
                'bookview' => '\mod_book\event\course_module_viewed',
                'chapterview' => '\mod_book\event\chapter_viewed',
            ],
            'id ASC',
            'id, userid, contextinstanceid, objectid, objecttable, timecreated'
        );
        $chaptersets = [];
        foreach ($books as $cmid => $book) {
            $chaptersets[$cmid] = array_fill_keys($book['chapter_ids'], true);
        }
        $progress = [];
        foreach ($rows as $row) {
            $uid = (int) $row->userid;
            $cmid = (int) $row->contextinstanceid;
            if (!isset($students[$uid], $books[$cmid])) {
                continue;
            }
            $progress[$uid]['books'][$cmid] = true;
            $progress[$uid]['last_at'] = max($progress[$uid]['last_at'] ?? 0, (int) $row->timecreated);
            if ($row->objecttable === 'book_chapters') {
                $chapterid = (int) $row->objectid;
                if (isset($chaptersets[$cmid][$chapterid])) {
                    $progress[$uid]['chapters'][$chapterid] = true;
                    $progress[$uid]['by_book'][$cmid][$chapterid] = true;
                }
            }
        }
        return $progress;
    }

    /**
     * Compute practice quiz accuracy and exam scores per student.
     *
     * @param int $courseid Course ID.
     * @param array $students Active students indexed by user ID.
     * @param array $practice Practice quizzes indexed by course module ID.
     * @param array $exams Registered exams indexed by course module ID.
     * @return array Practice metrics, exam metrics, and latest attempt timestamps.
     */
    private static function quiz_progress(int $courseid, array $students, array $practice, array $exams): array {
        global $DB;

        $practicebyquiz = array_column($practice, null, 'instance');
        $examsbyquiz = array_column($exams, null, 'instance');
        if (!$students || (!$practicebyquiz && !$examsbyquiz)) {
            return ['practice' => [], 'exams' => [], 'last_at' => []];
        }

        $sql = "SELECT a.id, a.userid, a.quiz, a.state, a.timestart, a.timefinish, a.timemodified,
                       a.sumgrades, a.uniqueid
                  FROM {quiz_attempts} a
                  JOIN {quiz} q ON q.id = a.quiz
                 WHERE q.course = :courseid AND a.preview = 0
              ORDER BY a.id ASC";
        $attempts = $DB->get_records_sql($sql, ['courseid' => $courseid]);

        $practicestats = [];
        $examstats = [];
        $lastat = [];
        $donequizzes = [];

        foreach ($attempts as $attempt) {
            $uid = (int) $attempt->userid;
            $quizid = (int) $attempt->quiz;
            if (!isset($students[$uid])) {
                continue;
            }
            $finished = $attempt->state === 'finished';
            $timestamp = (int) ($finished ? $attempt->timefinish : $attempt->timemodified);
            $lastat[$uid] = max($lastat[$uid] ?? 0, $timestamp);

            if (isset($practicebyquiz[$quizid])) {
                if (!$finished) {
                    continue;
                }
                $meta = $practicebyquiz[$quizid];
                $cmid = $meta['cmid'];
                $donequizzes[$uid][$cmid] = true;
                $slotstats = self::attempt_fractions((int) $attempt->uniqueid);
                $entry = &$practicestats[$uid];
                $entry['attempts'] = ($entry['attempts'] ?? 0) + 1;
                $entry['graded_questions'] = ($entry['graded_questions'] ?? 0) + $slotstats['count'];
                $entry['earned_fraction'] = ($entry['earned_fraction'] ?? 0.0) + $slotstats['earned'];
                $entry['quizzes_done'] = count($donequizzes[$uid]);

                $pct = self::attempt_percent($attempt, $meta, $slotstats);
                $quizentry = &$entry['by_cmid'][$cmid];
                $quizentry['attempts'] = ($quizentry['attempts'] ?? 0) + 1;
                if ($pct !== null) {
                    $quizentry['best_pct'] = max($quizentry['best_pct'] ?? $pct, $pct);
                }
                unset($entry, $quizentry);
            } else if (isset($examsbyquiz[$quizid])) {
                $meta = $examsbyquiz[$quizid];
                $cmid = $meta['cmid'];
                $current = $examstats[$uid][$cmid] ?? [
                    'status' => 'not_started',
                    'score_10' => null,
                    'attempt_id' => null,
                    'finished_at' => 0,
                    'duration_s' => null,
                    'questions_total' => 0,
                    'questions_correct' => 0.0,
                ];
                if ($finished) {
                    $slotstats = self::attempt_fractions((int) $attempt->uniqueid);
                    $pct = self::attempt_percent($attempt, $meta, $slotstats);
                    $score10 = $pct !== null ? round($pct / 10.0, 2) : null;
                    $better = $current['status'] !== 'finished'
                        || $current['score_10'] === null
                        || ($score10 !== null && $score10 >= $current['score_10']);
                    if ($better) {
                        $duration = ($attempt->timefinish > 0 && $attempt->timestart > 0)
                            ? max(0, (int) $attempt->timefinish - (int) $attempt->timestart)
                            : null;
                        $current = [
                            'status' => 'finished',
                            'score_10' => $score10,
                            'attempt_id' => (int) $attempt->id,
                            'finished_at' => (int) $attempt->timefinish,
                            'duration_s' => $duration,
                            'questions_total' => $slotstats['count'],
                            'questions_correct' => round($slotstats['earned'], 2),
                        ];
                    }
                } else if ($current['status'] !== 'finished' && in_array($attempt->state, ['inprogress', 'overdue'], true)) {
                    $current['status'] = 'inprogress';
                    $current['attempt_id'] = (int) $attempt->id;
                }
                $examstats[$uid][$cmid] = $current;
            }
        }

        return ['practice' => $practicestats, 'exams' => $examstats, 'last_at' => $lastat];
    }

    /**
     * Sum latest non-null question fractions for a finished question usage.
     *
     * @param int $usageid Question usage ID.
     * @return array Count of graded slots and sum of clamped non-negative fractions.
     */
    private static function attempt_fractions(int $usageid): array {
        global $DB;

        $sql = "SELECT qa.id, s.fraction
                  FROM {question_attempts} qa
                  JOIN {question_attempt_steps} s ON s.questionattemptid = qa.id
                 WHERE qa.questionusageid = :usageid AND s.fraction IS NOT NULL
                   AND NOT EXISTS (
                       SELECT 1
                         FROM {question_attempt_steps} newer
                        WHERE newer.questionattemptid = qa.id AND newer.fraction IS NOT NULL
                          AND newer.sequencenumber > s.sequencenumber
                   )";
        $count = 0;
        $earned = 0.0;
        foreach ($DB->get_records_sql($sql, ['usageid' => $usageid]) as $row) {
            $count++;
            $earned += max(0.0, min(1.0, (float) $row->fraction));
        }
        return ['count' => $count, 'earned' => $earned];
    }

    /**
     * Convert a finished quiz attempt score into a 0-100 percentage.
     *
     * @param stdClass $attempt Quiz attempt record.
     * @param array $meta Quiz metadata with sumgrades.
     * @param array $slotstats Fallback question fraction totals.
     * @return float|null Percentage in [0, 100], or null when ungraded.
     */
    private static function attempt_percent(stdClass $attempt, array $meta, array $slotstats): ?float {
        if ($meta['sumgrades'] > 0 && $attempt->sumgrades !== null) {
            $ratio = max(0.0, min(1.0, (float) $attempt->sumgrades / $meta['sumgrades']));
            return round(100.0 * $ratio, 1);
        }
        if ($slotstats['count'] > 0) {
            return round(100.0 * $slotstats['earned'] / $slotstats['count'], 1);
        }
        return null;
    }

    /**
     * Count open and total escalations per student in a course.
     *
     * @param int $courseid Course ID.
     * @return array Map of escalation counts keyed by user ID.
     */
    private static function escalation_counts(int $courseid): array {
        global $DB;

        $counts = [];
        $rows = $DB->get_records('local_aitutor_escalation', ['courseid' => $courseid], '', 'id, userid, status');
        foreach ($rows as $row) {
            $uid = (int) $row->userid;
            $counts[$uid]['total'] = ($counts[$uid]['total'] ?? 0) + 1;
            $counts[$uid]['open'] = ($counts[$uid]['open'] ?? 0) + ($row->status === 'open' ? 1 : 0);
        }
        return $counts;
    }

    /**
     * Pair course Books and practice Quizzes by lesson or section for per-student drill-down.
     *
     * @param array $catalog Course modules catalog.
     * @param array $bookinfo Student book view progress.
     * @param array $quizbycmid Student practice quiz stats indexed by course module ID.
     * @return array Ordered per-lesson progress rows.
     */
    private static function student_lessons(array $catalog, array $bookinfo, array $quizbycmid): array {
        $items = [];
        $matchedquizzes = [];

        foreach ($catalog['books'] as $bookcmid => $book) {
            $match = null;
            foreach ($catalog['practice'] as $quizcmid => $quiz) {
                if (isset($matchedquizzes[$quizcmid])) {
                    continue;
                }
                $samelesson = $book['lesson_id'] && $quiz['lesson_id'] === $book['lesson_id'];
                $samesection = !$book['lesson_id'] && !$quiz['lesson_id'] && $quiz['section'] === $book['section'];
                if ($samelesson || $samesection) {
                    $match = $quiz;
                    $matchedquizzes[$quizcmid] = true;
                    break;
                }
            }
            $qstats = $match ? ($quizbycmid[$match['cmid']] ?? []) : [];
            $items[] = [
                'title' => $book['name'],
                'book_cmid' => $bookcmid,
                'chapters_read' => count($bookinfo['by_book'][$bookcmid] ?? []),
                'total_chapters' => count($book['chapter_ids']),
                'book_viewed' => isset($bookinfo['books'][$bookcmid]),
                'quiz_cmid' => $match['cmid'] ?? null,
                'quiz_name' => $match['name'] ?? null,
                'quiz_attempts' => (int) ($qstats['attempts'] ?? 0),
                'quiz_best_pct' => $qstats['best_pct'] ?? null,
            ];
        }

        foreach ($catalog['practice'] as $quizcmid => $quiz) {
            if (isset($matchedquizzes[$quizcmid])) {
                continue;
            }
            $qstats = $quizbycmid[$quizcmid] ?? [];
            $items[] = [
                'title' => $quiz['name'],
                'book_cmid' => null,
                'chapters_read' => 0,
                'total_chapters' => 0,
                'book_viewed' => false,
                'quiz_cmid' => $quizcmid,
                'quiz_name' => $quiz['name'],
                'quiz_attempts' => (int) ($qstats['attempts'] ?? 0),
                'quiz_best_pct' => $qstats['best_pct'] ?? null,
            ];
        }
        return $items;
    }
}
