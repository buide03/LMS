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
use core\dataformat;
use curl;
use moodle_exception;
use moodle_url;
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
        $readingsecs = [];
        $accuracypcts = [];
        $examscores = [];
        $examsubmitted = 0;
        $practiceattempts = 0;
        $tutorturns = 0;
        $openescalations = 0;
        $activestudents = 0;

        foreach ($students as $uid => $student) {
            $bookinfo = $views[$uid] ?? ['books' => [], 'chapters' => [], 'reading_seconds' => 0, 'by_book_seconds' => []];
            $chaptersread = count($bookinfo['chapters']);
            $booksviewed = count($bookinfo['books']);
            $readseconds = (int) ($bookinfo['reading_seconds'] ?? 0);
            $readingsecs[] = $readseconds;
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
                'code' => $student['code'],
                'fullname' => $student['fullname'],
                'username' => $student['username'],
                'last_activity' => $lastactivity,
                'books_viewed' => $booksviewed,
                'total_books' => $totalbooks,
                'chapters_read' => $chaptersread,
                'total_chapters' => $totalchapters,
                'read_pct' => $readpct,
                'reading_seconds' => $readseconds,
                'reading_minutes' => round($readseconds / 60.0, 1),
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
                'avg_reading_minutes' => $readingsecs
                    ? round((array_sum($readingsecs) / count($readingsecs)) / 60.0, 1)
                    : 0.0,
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
     * Summarise one learner's own progress in a course without contacting the AI agent.
     *
     * Used on the learner's "My courses" page, so it only reads Moodle logs and quiz attempts for that user.
     *
     * @param int $courseid Course ID.
     * @param int $userid Learner user ID.
     * @return array Lesson, theory, practice and exam progress plus the next activity to study.
     */
    public static function learner_progress(int $courseid, int $userid): array {
        $catalog = self::course_modules($courseid);
        $students = [$userid => ['userid' => $userid]];
        $views = self::book_progress($courseid, $students, $catalog['books']);
        $quizstats = self::quiz_progress($courseid, $students, $catalog['practice'], $catalog['exams']);
        $bookinfo = $views[$userid] ?? ['books' => [], 'chapters' => [], 'by_book' => [], 'by_book_seconds' => []];
        $practice = $quizstats['practice'][$userid] ?? [];
        $lessons = self::student_lessons($catalog, $bookinfo, $practice['by_cmid'] ?? []);

        $done = 0;
        $next = null;
        foreach ($lessons as $lesson) {
            $theorydone = $lesson['total_chapters'] === 0 || $lesson['chapters_read'] >= $lesson['total_chapters'];
            $practicedone = $lesson['quiz_cmid'] === null || $lesson['quiz_attempts'] > 0;
            if ($theorydone && $practicedone) {
                $done++;
                continue;
            }
            if ($next === null) {
                $usebook = !$theorydone && $lesson['book_cmid'] !== null;
                $cmid = $usebook ? $lesson['book_cmid'] : $lesson['quiz_cmid'];
                $next = [
                    'title' => $lesson['title'],
                    'url' => (new moodle_url('/mod/' . ($usebook ? 'book' : 'quiz') . '/view.php', ['id' => $cmid]))->out(false),
                    'kind' => $usebook ? 'theory' : 'practice',
                ];
            }
        }

        $exam = null;
        foreach ($catalog['exams'] as $examcmid => $exammeta) {
            $record = $quizstats['exams'][$userid][$examcmid] ?? ['status' => 'not_started', 'score_10' => null];
            if ($exam === null || $record['status'] === 'finished') {
                $exam = [
                    'name' => $exammeta['name'],
                    'status' => $record['status'],
                    'score_10' => $record['score_10'],
                    'url' => (new moodle_url('/mod/quiz/view.php', ['id' => $examcmid]))->out(false),
                ];
            }
        }
        if ($next === null && $exam !== null && $exam['status'] !== 'finished') {
            $next = ['title' => $exam['name'], 'url' => $exam['url'], 'kind' => 'exam'];
        }

        $total = count($lessons);
        return [
            'lessons_done' => $done,
            'lessons_total' => $total,
            'percent' => $total > 0 ? (int) round(100 * $done / $total) : 0,
            'chapters_read' => count($bookinfo['chapters'] ?? []),
            'chapters_total' => array_sum(array_map(fn($book) => count($book['chapter_ids']), $catalog['books'])),
            'practice_done' => (int) ($practice['quizzes_done'] ?? 0),
            'practice_total' => count($catalog['practice']),
            'exam' => $exam,
            'next' => $next,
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
                ? $student['chapters_read'] . '/' . $student['total_chapters'] . ' (' . $student['read_pct'] . '%) · '
                    . self::format_duration((int) ($student['reading_seconds'] ?? 0))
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
     * Synthesize per-student knowledge gaps across AI Tutor KC mastery, misconceptions, and quiz mistakes.
     *
     * @param int $courseid Course ID.
     * @param callable|null $agentfetcher Optional custom fetcher for tests.
     * @return array Knowledge-gap summary, class hotspots, and per-student rows.
     */
    public static function build_knowledge_gaps(int $courseid, ?callable $agentfetcher = null): array {
        $base = self::build($courseid, $agentfetcher);
        $kcmeta = self::kc_catalog($courseid);
        $quizgaps = self::quiz_question_gaps($courseid, array_keys($base['students']), $kcmeta);

        $classcounts = [];
        $studentrows = [];
        $withgaps = 0;
        $urgentcount = 0;
        $totalgaps = 0;

        foreach ($base['students'] as $uid => $student) {
            $weakmap = [];
            $reasons = [];
            $lessons = [];

            foreach ($student['mastery_items'] as $item) {
                $pct = (float) ($item['mastery_pct'] ?? 0.0);
                if ($pct >= 70.0) {
                    continue;
                }
                $code = (string) ($item['kc_code'] ?? '');
                if ($code === '') {
                    continue;
                }
                $info = $kcmeta['by_code'][$code] ?? null;
                $label = $info ? $info['name'] : $code;
                $weakmap[$code] = [
                    'code' => $code,
                    'name' => $label,
                    'lesson' => $info['lesson_title'] ?? '',
                    'detail' => $label . ' (' . $code . ': ' . str_replace('.', ',', number_format($pct, 0)) . '%)',
                    'critical' => $pct < 50.0,
                ];
                if (!empty($info['lesson_title'])) {
                    $lessons[$info['lesson_title']] = true;
                }
            }

            foreach ($student['open_misconceptions'] as $mis) {
                $code = trim((string) ($mis['kc_code'] ?? ''));
                $text = trim((string) ($mis['content'] ?? ''));
                if ($text !== '') {
                    $info = $code !== '' ? ($kcmeta['by_code'][$code] ?? null) : null;
                    $prefix = $info ? ($info['name'] . ': ') : ($code !== '' ? ($code . ': ') : '');
                    $reasons[] = $prefix . $text;
                    if (!empty($info['lesson_title'])) {
                        $lessons[$info['lesson_title']] = true;
                    }
                }
                if ($code !== '' && !isset($weakmap[$code])) {
                    $info = $kcmeta['by_code'][$code] ?? null;
                    $label = $info ? $info['name'] : $code;
                    $weakmap[$code] = [
                        'code' => $code,
                        'name' => $label,
                        'lesson' => $info['lesson_title'] ?? '',
                        'detail' => $label . ' (' . $code . ')',
                        'critical' => true,
                    ];
                }
            }

            foreach ($student['recent_sessions'] as $sess) {
                foreach (($sess['topics'] ?? []) as $topic) {
                    $level = (string) ($topic['understanding'] ?? '');
                    $code = trim((string) ($topic['kc_code'] ?? ''));
                    if (!in_array($level, ['not_yet', 'partial'], true) || $code === '') {
                        continue;
                    }
                    $info = $kcmeta['by_code'][$code] ?? null;
                    $label = $info ? $info['name'] : $code;
                    if (!isset($weakmap[$code])) {
                        $weakmap[$code] = [
                            'code' => $code,
                            'name' => $label,
                            'lesson' => $info['lesson_title'] ?? '',
                            'detail' => $label . ' (' . $code . ')',
                            'critical' => $level === 'not_yet',
                        ];
                    }
                    if (!empty($topic['asked_about'])) {
                        $reasons[] = $label . ' — ' . $topic['asked_about'];
                    }
                    if (!empty($info['lesson_title'])) {
                        $lessons[$info['lesson_title']] = true;
                    }
                }
            }

            foreach (($quizgaps[$uid] ?? []) as $qkey => $qgap) {
                if (!isset($weakmap[$qkey])) {
                    $weakmap[$qkey] = [
                        'code' => $qgap['code'],
                        'name' => $qgap['name'],
                        'lesson' => $qgap['lesson'],
                        'detail' => $qgap['name'] . ' ('
                            . get_string('gaps_wrong_count', 'local_aitutor', $qgap['wrong']) . ')',
                        'critical' => $qgap['wrong'] >= 2,
                    ];
                }
                if ($qgap['lesson'] !== '') {
                    $lessons[$qgap['lesson']] = true;
                }
            }

            foreach ($student['lessons'] as $ls) {
                if ($ls['quiz_attempts'] > 0 && $ls['quiz_best_pct'] !== null && $ls['quiz_best_pct'] < 70.0) {
                    $lkey = 'lesson_' . ($ls['quiz_cmid'] ?? $ls['book_cmid']);
                    $score10 = str_replace('.', ',', number_format($ls['quiz_best_pct'] / 10.0, 1));
                    if (!isset($weakmap[$lkey])) {
                        $weakmap[$lkey] = [
                            'code' => '',
                            'name' => $ls['title'],
                            'lesson' => $ls['title'],
                            'detail' => $ls['title'] . ' (' . $score10 . '/10)',
                            'critical' => $ls['quiz_best_pct'] < 50.0,
                        ];
                    }
                    $lessons[$ls['title']] = true;
                }
            }

            $reasons = array_values(array_unique($reasons));
            if (!$reasons && $weakmap) {
                $first = reset($weakmap);
                $reasons[] = get_string('gaps_reason_quiz_fallback', 'local_aitutor', $first['name']);
            }

            $hascritical = !empty($student['open_misconceptions'])
                || ($student['practice_accuracy_pct'] !== null && $student['practice_accuracy_pct'] < 50.0)
                || ($student['exam_score_10'] !== null && $student['exam_score_10'] < 5.0);
            foreach ($weakmap as $witem) {
                if ($witem['critical']) {
                    $hascritical = true;
                }
                $ckey = $witem['code'] !== '' ? $witem['code'] : $witem['name'];
                if (!isset($classcounts[$ckey])) {
                    $classcounts[$ckey] = [
                        'code' => $witem['code'],
                        'name' => $witem['name'],
                        'lesson' => $witem['lesson'],
                        'student_count' => 0,
                    ];
                }
                $classcounts[$ckey]['student_count']++;
            }

            $readsecs = (int) ($student['reading_seconds'] ?? 0);
            $durlabel = self::format_duration($readsecs);
            $readpct = $student['read_pct'] ?? 0.0;
            $minexpectedsecs = $student['chapters_read'] > 0 ? max(45, $student['chapters_read'] * 15) : 0;
            $skimmed = $student['chapters_read'] >= 2 && $readsecs < $minexpectedsecs;

            $theoryready = $student['total_chapters'] === 0 || ($readpct >= 70.0 && !$skimmed);
            $practicepct = $student['total_practice_quizzes'] > 0
                ? (100.0 * $student['practice_quizzes_done'] / $student['total_practice_quizzes'])
                : 0.0;
            $examready = $student['exam_status'] === 'finished'
                && $student['exam_score_10'] !== null
                && $student['exam_score_10'] >= 7.0;
            $scoreready = ($student['total_practice_quizzes'] > 0
                    && $practicepct >= 70.0
                    && $student['practice_accuracy_pct'] !== null
                    && $student['practice_accuracy_pct'] >= 70.0
                    && ($student['exam_status'] !== 'finished' || $examready))
                || ($student['total_practice_quizzes'] === 0 && $examready);

            $anyengagement = $student['chapters_read'] > 0
                || $student['books_viewed'] > 0
                || $student['practice_attempts'] > 0
                || $student['exam_status'] !== 'not_started'
                || $student['tutor_turns'] > 0
                || !empty($student['mastery_items']);

            $haslowoverall = ($student['practice_accuracy_pct'] !== null && $student['practice_accuracy_pct'] < 70.0)
                || ($student['exam_score_10'] !== null && $student['exam_score_10'] < 7.0);

            if ($weakmap || $haslowoverall) {
                $level = $hascritical ? 'urgent' : 'reinforce';
                $withgaps++;
                if ($level === 'urgent') {
                    $urgentcount++;
                }
                $totalgaps += max(1, count($weakmap));
            } else if (!$anyengagement) {
                $level = 'no_data';
            } else if ($theoryready && $scoreready) {
                $level = 'mastered';
            } else {
                $level = 'incomplete';
                if ($student['total_chapters'] > 0 && $readpct < 70.0) {
                    $reasons[] = get_string('gaps_reason_low_theory', 'local_aitutor', (object) [
                        'read' => $student['chapters_read'],
                        'total' => $student['total_chapters'],
                        'duration' => $durlabel,
                    ]);
                } else if ($skimmed) {
                    $reasons[] = get_string('gaps_reason_skimmed', 'local_aitutor', (object) [
                        'read' => $student['chapters_read'],
                        'duration' => $durlabel,
                    ]);
                }
                if ($student['practice_quizzes_done'] === 0 && $student['exam_status'] !== 'finished') {
                    $reasons[] = get_string('gaps_reason_no_scores', 'local_aitutor');
                } else if ($student['total_practice_quizzes'] > 0 && $practicepct < 70.0) {
                    $reasons[] = get_string('gaps_reason_few_quizzes', 'local_aitutor', (object) [
                        'done' => $student['practice_quizzes_done'],
                        'total' => $student['total_practice_quizzes'],
                    ]);
                }
            }

            $roadmap = self::student_roadmap($student, $lessons);
            $theorysummary = $student['total_chapters'] > 0
                ? ($student['chapters_read'] . '/' . $student['total_chapters']
                    . ' (' . str_replace('.', ',', number_format((float) $readpct, 1)) . '%) · ' . $durlabel)
                : $durlabel;
            $scoresummary = self::format_score_summary($student);

            $studentrows[$uid] = [
                'userid' => $uid,
                'code' => $student['code'],
                'fullname' => $student['fullname'],
                'username' => $student['username'],
                'level' => $level,
                'theory_summary' => $theorysummary,
                'reading_seconds' => $readsecs,
                'reading_duration' => $durlabel,
                'score_summary' => $scoresummary,
                'gap_count' => count($weakmap),
                'weak_items' => array_values(array_map(fn($w) => $w['detail'], $weakmap)),
                'misconceptions' => $reasons,
                'roadmap_items' => $roadmap['items'],
                'recommendation' => $roadmap['plain'],
            ];
        }

        $incompletecount = 0;
        $nodatacount = 0;
        foreach ($studentrows as $sr) {
            if ($sr['level'] === 'incomplete') {
                $incompletecount++;
            } else if ($sr['level'] === 'no_data') {
                $nodatacount++;
            }
        }

        usort($classcounts, static function (array $a, array $b): int {
            return ($b['student_count'] <=> $a['student_count']) ?: strcmp($a['name'], $b['name']);
        });
        $top = $classcounts[0] ?? null;
        $toplabel = $top
            ? ($top['name'] . ' (' . $top['student_count'] . ' HS)')
            : get_string('gaps_top_start_ch1', 'local_aitutor');

        return [
            'courseid' => $base['courseid'],
            'coursename' => $base['coursename'],
            'agent_available' => $base['agent_available'],
            'summary' => [
                'student_count' => $base['summary']['student_count'],
                'students_with_gaps' => $withgaps,
                'urgent_count' => $urgentcount,
                'incomplete_count' => $incompletecount,
                'no_data_count' => $nodatacount,
                'avg_read_pct' => $base['summary']['avg_read_pct'],
                'avg_reading_minutes' => $base['summary']['avg_reading_minutes'],
                'total_gaps' => $totalgaps,
                'top_gap_label' => $toplabel,
            ],
            'class_gaps' => array_slice($classcounts, 0, 8),
            'students' => $studentrows,
        ];
    }

    /**
     * Build structured AI Tutor escalation rows and summary metrics for a course.
     *
     * @param int $courseid Course ID.
     * @return array Escalation KPI summary and ordered records.
     */
    public static function build_escalations(int $courseid): array {
        global $DB;

        $course = get_course($courseid);
        $modinfo = get_fast_modinfo($course);
        $records = $DB->get_records(
            'local_aitutor_escalation',
            ['courseid' => $courseid],
            'timemodified DESC, id DESC'
        );

        $opencount = 0;
        $highopen = 0;
        $ackcount = 0;
        $items = [];

        foreach ($records as $record) {
            if ($record->status === 'open') {
                $opencount++;
                if ($record->urgency === 'high') {
                    $highopen++;
                }
            } else {
                $ackcount++;
            }

            $user = $DB->get_record('user', ['id' => $record->userid]);
            $code = $user
                ? strtoupper(trim((string) ($user->idnumber !== '' ? $user->idnumber : $user->username)))
                : '—';
            $studentname = $user ? fullname($user) : get_string('unknownuser');
            $activity = $modinfo->get_cms()[$record->cmid]->name ?? '';
            $events = $DB->get_records(
                'local_aitutor_escalation_event',
                ['escalationid' => $record->id],
                'timecreated ASC, id ASC'
            );
            $timeline = [];
            foreach ($events as $ev) {
                $timeline[] = [
                    'id' => (int) $ev->id,
                    'timecreated' => (int) $ev->timecreated,
                    'excerpt' => (string) $ev->excerpt,
                ];
            }

            $reasonkey = 'escalation_reason_' . $record->reason;
            $reasonlabel = get_string_manager()->string_exists($reasonkey, 'local_aitutor')
                ? get_string($reasonkey, 'local_aitutor')
                : (string) $record->reason;

            $items[] = [
                'id' => (int) $record->id,
                'userid' => (int) $record->userid,
                'code' => $code,
                'student' => $studentname,
                'activity' => $activity !== '' ? format_string($activity) : get_string('escalation_noactivity', 'local_aitutor'),
                'reason' => (string) $record->reason,
                'reason_label' => $reasonlabel,
                'urgency' => (string) $record->urgency,
                'urgency_label' => get_string('escalation_urgency_' . $record->urgency, 'local_aitutor'),
                'status' => (string) $record->status,
                'status_label' => get_string('escalation_status_' . $record->status, 'local_aitutor'),
                'summary' => (string) $record->summary,
                'timemodified' => (int) $record->timemodified,
                'latest_event_id' => $events ? (int) max(array_keys($events)) : 0,
                'events' => $timeline,
            ];
        }

        return [
            'courseid' => (int) $course->id,
            'coursename' => format_string($course->fullname),
            'summary' => [
                'open_count' => $opencount,
                'high_open_count' => $highopen,
                'acknowledged_count' => $ackcount,
                'total_count' => count($items),
            ],
            'items' => $items,
        ];
    }

    /**
     * Build sanitized spreadsheet columns and rows for any of the 3 peer report tabs.
     *
     * @param string $tab Report tab identifier (results, gaps, alerts).
     * @param array $payload Tab report payload.
     * @return array Associative columns map and list of associative row maps.
     */
    public static function export_table(string $tab, array $payload): array {
        if ($tab === 'gaps') {
            $columns = [
                'code' => get_string('report_col_code', 'local_aitutor'),
                'student' => get_string('report_col_student', 'local_aitutor'),
                'theory' => get_string('gaps_col_theory', 'local_aitutor'),
                'scores' => get_string('gaps_col_scores', 'local_aitutor'),
                'level' => get_string('gaps_col_level', 'local_aitutor'),
                'gaps' => get_string('gaps_col_topics', 'local_aitutor'),
                'misconceptions' => get_string('gaps_col_misconceptions', 'local_aitutor'),
                'recommendation' => get_string('gaps_col_recommendation', 'local_aitutor'),
            ];
            $rows = [];
            foreach ($payload['students'] as $st) {
                $rows[] = [
                    'code' => self::safe_csv_cell($st['code']),
                    'student' => self::safe_csv_cell($st['fullname']),
                    'theory' => self::safe_csv_cell($st['theory_summary']),
                    'scores' => self::safe_csv_cell($st['score_summary']),
                    'level' => self::safe_csv_cell(get_string('gaps_level_' . $st['level'], 'local_aitutor')),
                    'gaps' => self::safe_csv_cell($st['weak_items'] ? implode('; ', $st['weak_items']) : '—'),
                    'misconceptions' => self::safe_csv_cell($st['misconceptions'] ? implode('; ', $st['misconceptions']) : '—'),
                    'recommendation' => self::safe_csv_cell($st['recommendation']),
                ];
            }
            return ['columns' => $columns, 'rows' => $rows];
        }

        if ($tab === 'alerts') {
            $columns = [
                'time' => get_string('alerts_col_time', 'local_aitutor'),
                'code' => get_string('report_col_code', 'local_aitutor'),
                'student' => get_string('report_col_student', 'local_aitutor'),
                'activity' => get_string('alerts_col_activity', 'local_aitutor'),
                'urgency' => get_string('alerts_col_urgency', 'local_aitutor'),
                'reason' => get_string('alerts_col_reason', 'local_aitutor'),
                'summary' => get_string('alerts_col_summary', 'local_aitutor'),
                'status' => get_string('alerts_col_status', 'local_aitutor'),
            ];
            $rows = [];
            foreach ($payload['items'] as $item) {
                $rows[] = [
                    'time' => self::safe_csv_cell(userdate($item['timemodified'])),
                    'code' => self::safe_csv_cell($item['code']),
                    'student' => self::safe_csv_cell($item['student']),
                    'activity' => self::safe_csv_cell($item['activity']),
                    'urgency' => self::safe_csv_cell($item['urgency_label']),
                    'reason' => self::safe_csv_cell($item['reason_label']),
                    'summary' => self::safe_csv_cell($item['summary']),
                    'status' => self::safe_csv_cell($item['status_label']),
                ];
            }
            return ['columns' => $columns, 'rows' => $rows];
        }

        $multiexams = isset($payload['exams']) && is_array($payload['exams']) && count($payload['exams']) > 1
            ? $payload['exams']
            : [];
        $columns = [
            'code' => get_string('report_col_code', 'local_aitutor'),
            'student' => get_string('report_col_student', 'local_aitutor'),
            'reading' => get_string('report_col_reading', 'local_aitutor'),
            'practice_done' => get_string('report_col_practice_done', 'local_aitutor'),
            'practice_attempts' => get_string('report_col_practice_attempts', 'local_aitutor'),
            'practice_accuracy' => get_string('report_col_practice_accuracy', 'local_aitutor'),
            'exam_status' => get_string('report_col_exam_status', 'local_aitutor'),
            'exam_score' => get_string('report_col_exam_score', 'local_aitutor'),
        ];
        foreach ($multiexams as $exmeta) {
            $columns['exam_' . $exmeta['cmid']] = self::safe_csv_cell((string) $exmeta['name']) . ' (/10)';
        }
        $columns += [
            'tutor_turns' => get_string('report_col_tutor_turns', 'local_aitutor'),
            'mastery' => get_string('report_col_mastery', 'local_aitutor'),
            'alerts' => get_string('report_col_alerts', 'local_aitutor'),
        ];
        $rows = [];
        foreach ($payload['students'] as $st) {
            $reading = $st['read_pct'] !== null
                ? $st['chapters_read'] . '/' . $st['total_chapters'] . ' (' . $st['read_pct'] . '%) · '
                    . self::format_duration((int) ($st['reading_seconds'] ?? 0))
                : '0/0';
            $accuracy = $st['practice_accuracy_pct'] !== null ? ($st['practice_accuracy_pct'] . '%') : '-';
            $examscore = $st['exam_score_10'] !== null
                ? number_format((float) $st['exam_score_10'], 2, '.', '')
                : '-';
            $tutor = $payload['agent_available'] ? (string) $st['tutor_turns'] : '-';
            $mastery = ($payload['agent_available'] && $st['avg_mastery_pct'] !== null)
                ? ($st['avg_mastery_pct'] . '%')
                : '-';

            $row = [
                'code' => self::safe_csv_cell($st['code']),
                'student' => self::safe_csv_cell($st['fullname']),
                'reading' => $reading,
                'practice_done' => $st['practice_quizzes_done'] . '/' . $st['total_practice_quizzes'],
                'practice_attempts' => (string) $st['practice_attempts'],
                'practice_accuracy' => $accuracy,
                'exam_status' => self::safe_csv_cell(get_string('report_exam_' . $st['exam_status'], 'local_aitutor')),
                'exam_score' => $examscore,
            ];
            if ($multiexams) {
                $bycmid = [];
                foreach (($st['exams'] ?? []) as $stex) {
                    $bycmid[(int) $stex['cmid']] = $stex;
                }
                foreach ($multiexams as $exmeta) {
                    $ecmid = (int) $exmeta['cmid'];
                    $stex = $bycmid[$ecmid] ?? null;
                    if ($stex && $stex['score_10'] !== null) {
                        $row['exam_' . $ecmid] = number_format((float) $stex['score_10'], 2, '.', '');
                    } else if ($stex) {
                        $row['exam_' . $ecmid] = self::safe_csv_cell(
                            get_string('report_exam_' . $stex['status'], 'local_aitutor')
                        );
                    } else {
                        $row['exam_' . $ecmid] = '-';
                    }
                }
            }
            $row += [
                'tutor_turns' => $tutor,
                'mastery' => $mastery,
                'alerts' => (string) $st['escalations_open'],
            ];
            $rows[] = $row;
        }
        return ['columns' => $columns, 'rows' => $rows];
    }

    /**
     * Format any report tab table as a UTF-8 BOM CSV string.
     *
     * @param string $tab Report tab identifier.
     * @param array $payload Tab report payload.
     * @return string UTF-8 BOM CSV bytes.
     */
    public static function export_tab_csv(string $tab, array $payload): string {
        $table = self::export_table($tab, $payload);
        $handle = fopen('php://temp', 'r+');
        fwrite($handle, "\xEF\xBB\xBF");
        fputcsv($handle, array_map([self::class, 'safe_csv_cell'], array_values($table['columns'])));
        foreach ($table['rows'] as $row) {
            fputcsv($handle, array_values($row));
        }
        rewind($handle);
        $csv = (string) stream_get_contents($handle);
        fclose($handle);
        return $csv;
    }

    /**
     * Stream a report tab download as either UTF-8 BOM CSV or native Excel (.xlsx).
     *
     * @param string $format Export format ('csv' or 'xlsx').
     * @param string $tab Report tab identifier.
     * @param int $courseid Course ID.
     * @param array $payload Tab report payload.
     */
    public static function send_export(string $format, string $tab, int $courseid, array $payload): void {
        $basename = 'vcs-' . $tab . '-course-' . $courseid . '-' . date('Ymd-His');
        if ($format === 'xlsx') {
            $table = self::export_table($tab, $payload);
            dataformat::download_data($basename, 'excel', $table['columns'], $table['rows']);
            exit;
        }
        header('Content-Type: text/csv; charset=utf-8');
        header('Content-Disposition: attachment; filename="' . $basename . '.csv"');
        echo self::export_tab_csv($tab, $payload);
        exit;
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
                    $idnum = trim((string) ($user->idnumber ?? ''));
                    $students[(int) $user->id] = [
                        'userid' => (int) $user->id,
                        'code' => strtoupper($idnum !== '' ? $idnum : (string) $user->username),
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
     * Collect viewed Books, distinct chapters, and active reading dwell time per student.
     *
     * @param int $courseid Course ID.
     * @param array $students Active students indexed by user ID.
     * @param array $books Book metadata indexed by course module ID.
     * @return array Per-student viewed book sets, chapter sets, and reading seconds.
     */
    private static function book_progress(int $courseid, array $students, array $books): array {
        global $DB;

        if (!$students || !$books) {
            return [];
        }
        $where = 'courseid = :courseid';
        $params = ['courseid' => $courseid];
        if (count($students) === 1) {
            $where .= ' AND userid = :userid';
            $params['userid'] = (int) array_key_first($students);
        }
        $rows = $DB->get_records_select(
            'logstore_standard_log',
            $where,
            $params,
            'timecreated ASC, id ASC',
            'id, userid, eventname, contextinstanceid, objectid, objecttable, timecreated'
        );
        $chaptersets = [];
        foreach ($books as $cmid => $book) {
            $chaptersets[$cmid] = array_fill_keys($book['chapter_ids'], true);
        }
        $bookevents = [
            '\mod_book\event\course_module_viewed' => true,
            '\mod_book\event\chapter_viewed' => true,
        ];

        $byuser = [];
        foreach ($rows as $row) {
            $uid = (int) $row->userid;
            if (isset($students[$uid])) {
                $byuser[$uid][] = $row;
            }
        }

        $progress = [];
        foreach ($byuser as $uid => $urows) {
            $count = count($urows);
            for ($i = 0; $i < $count; $i++) {
                $row = $urows[$i];
                if (!isset($bookevents[$row->eventname])) {
                    continue;
                }
                $cmid = (int) $row->contextinstanceid;
                if (!isset($books[$cmid])) {
                    continue;
                }
                $curtime = (int) $row->timecreated;
                $progress[$uid]['books'][$cmid] = true;
                $progress[$uid]['last_at'] = max($progress[$uid]['last_at'] ?? 0, $curtime);
                if ($row->objecttable === 'book_chapters') {
                    $chapterid = (int) $row->objectid;
                    if (isset($chaptersets[$cmid][$chapterid])) {
                        $progress[$uid]['chapters'][$chapterid] = true;
                        $progress[$uid]['by_book'][$cmid][$chapterid] = true;
                    }
                }

                $next = $urows[$i + 1] ?? null;
                if ($next !== null) {
                    $delta = max(0, (int) $next->timecreated - $curtime);
                    $dwell = $delta === 0 ? 0 : ($delta <= 900 ? $delta : 45);
                } else {
                    $dwell = 45;
                }
                $progress[$uid]['reading_seconds'] = ($progress[$uid]['reading_seconds'] ?? 0) + $dwell;
                $progress[$uid]['by_book_seconds'][$cmid] = ($progress[$uid]['by_book_seconds'][$cmid] ?? 0) + $dwell;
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

        $params = ['courseid' => $courseid];
        $userfilter = '';
        if (count($students) === 1) {
            $userfilter = ' AND a.userid = :userid';
            $params['userid'] = (int) array_key_first($students);
        }
        $sql = "SELECT a.id, a.userid, a.quiz, a.state, a.timestart, a.timefinish, a.timemodified,
                       a.sumgrades, a.uniqueid
                  FROM {quiz_attempts} a
                  JOIN {quiz} q ON q.id = a.quiz
                 WHERE q.course = :courseid AND a.preview = 0{$userfilter}
              ORDER BY a.id ASC";
        $attempts = $DB->get_records_sql($sql, $params);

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
            $lid = (string) ($book['lesson_id'] ?? ($match['lesson_id'] ?? ''));
            $items[] = [
                'title' => $book['name'],
                'lesson_id' => $lid,
                'chapter_num' => self::extract_chapter_number($lid),
                'book_cmid' => $bookcmid,
                'chapters_read' => count($bookinfo['by_book'][$bookcmid] ?? []),
                'total_chapters' => count($book['chapter_ids']),
                'reading_seconds' => (int) ($bookinfo['by_book_seconds'][$bookcmid] ?? 0),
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
            $lid = (string) ($quiz['lesson_id'] ?? '');
            $items[] = [
                'title' => $quiz['name'],
                'lesson_id' => $lid,
                'chapter_num' => self::extract_chapter_number($lid),
                'book_cmid' => null,
                'chapters_read' => 0,
                'total_chapters' => 0,
                'reading_seconds' => 0,
                'book_viewed' => false,
                'quiz_cmid' => $quizcmid,
                'quiz_name' => $quiz['name'],
                'quiz_attempts' => (int) ($qstats['attempts'] ?? 0),
                'quiz_best_pct' => $qstats['best_pct'] ?? null,
            ];
        }
        return $items;
    }

    /**
     * Format active reading duration in seconds into localized minutes text.
     *
     * @param int $seconds Total active reading seconds.
     * @return string Human-readable duration label.
     */
    public static function format_duration(int $seconds): string {
        $unit = get_string('report_unit_minutes', 'local_aitutor');
        if ($seconds <= 0) {
            return '0 ' . $unit;
        }
        if ($seconds < 60) {
            return '< 1 ' . $unit;
        }
        return max(1, (int) round($seconds / 60)) . ' ' . $unit;
    }

    /**
     * Extract a 1-based chapter number from a lesson ID such as ontap-lt.C3.L2.
     *
     * @param string $lessonid Lesson identifier.
     * @return int Chapter number, or 0 when unmapped.
     */
    private static function extract_chapter_number(string $lessonid): int {
        if (preg_match('/\.C(\d+)\./i', $lessonid, $m)) {
            return (int) $m[1];
        }
        return 0;
    }

    /**
     * Format a compact summary of practice quiz and final exam scores for a student.
     *
     * @param array $student Student report row.
     * @return string Localized score summary.
     */
    private static function format_score_summary(array $student): string {
        $unit = get_string('report_unit_quizzes', 'local_aitutor');
        $practice = $student['practice_quizzes_done'] . '/' . $student['total_practice_quizzes'] . ' ' . $unit;
        if ($student['practice_accuracy_pct'] !== null) {
            $p10 = str_replace('.', ',', number_format($student['practice_accuracy_pct'] / 10.0, 1));
            $practice .= ' (TB ' . $p10 . '/10)';
        } else {
            $practice .= ' (' . get_string('gaps_no_score_yet', 'local_aitutor') . ')';
        }

        if ($student['exam_status'] === 'finished' && $student['exam_score_10'] !== null) {
            $e10 = str_replace('.', ',', number_format((float) $student['exam_score_10'], 2));
            $exam = get_string('gaps_exam_short', 'local_aitutor') . ': ' . $e10 . '/10';
        } else {
            $exam = get_string('gaps_exam_short', 'local_aitutor') . ': '
                . get_string('report_exam_' . $student['exam_status'], 'local_aitutor');
        }

        return $practice . ' · ' . $exam;
    }

    /**
     * Determine the exact course lessons and chapters a student needs to review, finish, or study next.
     *
     * @param array $student Student report row with per-lesson progress.
     * @param array $weaklessons Map of lesson titles flagged by AI Tutor or missed quiz KCs.
     * @return array Structured roadmap items with direct URLs and plain-text summary.
     */
    private static function student_roadmap(array $student, array $weaklessons): array {
        $relearn = [];
        $finish = [];
        $unstarted = [];
        $missingbychapter = [];

        foreach ($student['lessons'] as $ls) {
            $title = $ls['title'];
            $bookurl = $ls['book_cmid']
                ? (new moodle_url('/mod/book/view.php', ['id' => $ls['book_cmid']]))->out(false)
                : null;
            $quizurl = $ls['quiz_cmid']
                ? (new moodle_url('/mod/quiz/view.php', ['id' => $ls['quiz_cmid']]))->out(false)
                : null;
            $primaryurl = $bookurl ?? $quizurl;

            $theorydone = $ls['total_chapters'] === 0 || $ls['chapters_read'] >= $ls['total_chapters'];
            $hasquiz = $ls['quiz_cmid'] !== null;
            $quizattempted = $ls['quiz_attempts'] > 0;
            $lowscore = $quizattempted && $ls['quiz_best_pct'] !== null && $ls['quiz_best_pct'] < 70.0;
            $isweak = $lowscore || isset($weaklessons[$title]);

            if ($isweak) {
                $suffix = '';
                if ($lowscore) {
                    $s10 = str_replace('.', ',', number_format($ls['quiz_best_pct'] / 10.0, 1));
                    $suffix = ' (' . $s10 . '/10)';
                }
                $relearn[] = [
                    'text' => $title . $suffix,
                    'url' => $quizurl ?? $primaryurl,
                ];
                continue;
            }

            $started = $ls['book_viewed'] || $ls['chapters_read'] > 0 || $quizattempted;
            if ($started && (!$theorydone || ($hasquiz && !$quizattempted))) {
                $notes = [];
                if (!$theorydone) {
                    $notes[] = $ls['chapters_read'] . '/' . $ls['total_chapters'] . ' '
                        . get_string('report_unit_chapters', 'local_aitutor');
                }
                if ($hasquiz && !$quizattempted) {
                    $notes[] = get_string('gaps_todo_quiz', 'local_aitutor');
                }
                $targeturl = !$theorydone ? ($bookurl ?? $primaryurl) : ($quizurl ?? $primaryurl);
                $finish[] = [
                    'text' => $title . ' (' . implode(', ', $notes) . ')',
                    'url' => $targeturl,
                ];
                continue;
            }

            if (!$started) {
                $unstarted[] = [
                    'text' => $title,
                    'url' => $primaryurl,
                    'chapter_num' => $ls['chapter_num'],
                ];
                $cnum = (int) $ls['chapter_num'];
                $ckey = $cnum > 0 ? $cnum : 0;
                $missingbychapter[$ckey] = ($missingbychapter[$ckey] ?? 0) + 1;
            }
        }

        $items = [];
        $plainparts = [];

        if ($relearn) {
            $slice = array_slice($relearn, 0, 3);
            $extra = count($relearn) - count($slice);
            $prefix = get_string('gaps_step_relearn', 'local_aitutor');
            $names = implode(', ', array_map(fn($x) => $x['text'], $slice));
            if ($extra > 0) {
                $names .= ' (+' . $extra . ')';
            }
            $items[] = [
                'kind' => 'relearn',
                'prefix' => $prefix,
                'links' => $slice,
                'extra' => $extra,
            ];
            $plainparts[] = $prefix . ' ' . $names;
        }

        if ($finish) {
            $slice = array_slice($finish, 0, 2);
            $extra = count($finish) - count($slice);
            $prefix = get_string('gaps_step_finish', 'local_aitutor');
            $names = implode(', ', array_map(fn($x) => $x['text'], $slice));
            if ($extra > 0) {
                $names .= ' (+' . $extra . ')';
            }
            $items[] = [
                'kind' => 'finish',
                'prefix' => $prefix,
                'links' => $slice,
                'extra' => $extra,
            ];
            $plainparts[] = $prefix . ' ' . $names;
        }

        if ($unstarted) {
            $slice = array_slice($unstarted, 0, 2);
            $prefix = get_string('gaps_step_next', 'local_aitutor');
            $names = implode(', ', array_map(fn($x) => $x['text'], $slice));
            $items[] = [
                'kind' => 'next',
                'prefix' => $prefix,
                'links' => $slice,
                'extra' => 0,
            ];
            $plainparts[] = $prefix . ' ' . $names;

            if (count($unstarted) > count($slice)) {
                $chchunks = [];
                ksort($missingbychapter);
                foreach ($missingbychapter as $cnum => $cnt) {
                    if ($cnum > 0) {
                        $chchunks[] = get_string('gaps_chapter_short', 'local_aitutor', (object) [
                            'num' => $cnum,
                            'count' => $cnt,
                        ]);
                    } else {
                        $chchunks[] = $cnt . ' ' . get_string('gaps_unit_lessons', 'local_aitutor');
                    }
                }
                $chprefix = get_string('gaps_step_remaining', 'local_aitutor');
                $chtext = implode(', ', $chchunks);
                $items[] = [
                    'kind' => 'chapters',
                    'prefix' => $chprefix,
                    'links' => [],
                    'text' => $chtext,
                    'extra' => 0,
                ];
                $plainparts[] = $chprefix . ' ' . $chtext;
            }
        }

        if (!$relearn && !$finish && !$unstarted) {
            if ($student['exam_status'] !== 'finished' && !empty($student['exams'])) {
                $ex = $student['exams'][0];
                $exurl = (new moodle_url('/mod/quiz/view.php', ['id' => $ex['cmid']]))->out(false);
                $prefix = get_string('gaps_step_exam', 'local_aitutor');
                $items[] = [
                    'kind' => 'exam',
                    'prefix' => $prefix,
                    'links' => [['text' => $ex['name'], 'url' => $exurl]],
                    'extra' => 0,
                ];
                $plainparts[] = $prefix . ' ' . $ex['name'];
            } else {
                $done = get_string('gaps_rec_mastered', 'local_aitutor');
                $items[] = [
                    'kind' => 'done',
                    'prefix' => '',
                    'links' => [],
                    'text' => $done,
                    'extra' => 0,
                ];
                $plainparts[] = $done;
            }
        }

        return [
            'items' => $items,
            'plain' => implode(' | ', $plainparts),
        ];
    }

    /**
     * Load Vietnamese KC names, lesson titles, and question-to-KC links for a course.
     *
     * @param int $courseid Course ID.
     * @return array Maps keyed by KC code and Moodle question ID.
     */
    private static function kc_catalog(int $courseid): array {
        global $DB;

        $lessontitles = [];
        $lrows = $DB->get_records(
            'local_aitutor_lesson_map',
            ['courseid' => $courseid, 'anchor' => ''],
            'id ASC',
            'id, lessonid, title'
        );
        foreach ($lrows as $lr) {
            if ($lr->lessonid !== '' && !isset($lessontitles[$lr->lessonid])) {
                $lessontitles[$lr->lessonid] = format_string($lr->title);
            }
        }

        $bycode = [];
        $byid = [];
        $kcrows = $DB->get_records('local_aitutor_kc', ['courseid' => $courseid], 'sortorder ASC, id ASC');
        foreach ($kcrows as $kc) {
            $lesson = ($kc->lessonid && isset($lessontitles[$kc->lessonid]))
                ? $lessontitles[$kc->lessonid]
                : '';
            $meta = [
                'id' => (int) $kc->id,
                'code' => (string) $kc->code,
                'name' => format_string($kc->name),
                'lesson_title' => $lesson,
            ];
            $bycode[$kc->code] = $meta;
            $byid[(int) $kc->id] = $meta;
        }

        $byquestion = [];
        if ($byid) {
            [$insql, $params] = $DB->get_in_or_equal(array_keys($byid), SQL_PARAMS_NAMED);
            $qlinks = $DB->get_records_select('local_aitutor_kc_question', "kcid {$insql}", $params);
            foreach ($qlinks as $ql) {
                $kcid = (int) $ql->kcid;
                $qid = (int) $ql->questionid;
                if (isset($byid[$kcid])) {
                    $byquestion[$qid][] = $byid[$kcid];
                }
            }
        }

        return [
            'by_code' => $bycode,
            'by_question' => $byquestion,
        ];
    }

    /**
     * Collect missed quiz and exam questions per student and map them to KCs or quiz topics.
     *
     * @param int $courseid Course ID.
     * @param array $studentids Enrolled student user IDs.
     * @param array $kcmeta Output of kc_catalog().
     * @return array Map of userid => gap key => missed count and label metadata.
     */
    private static function quiz_question_gaps(int $courseid, array $studentids, array $kcmeta): array {
        global $DB;

        if (!$studentids) {
            return [];
        }
        $studentset = array_fill_keys(array_map('intval', $studentids), true);
        $sql = "SELECT qa.id, a.userid, q.id AS quizid, q.name AS quizname, qa.questionid, s.fraction
                  FROM {quiz_attempts} a
                  JOIN {quiz} q ON q.id = a.quiz
                  JOIN {question_attempts} qa ON qa.questionusageid = a.uniqueid
                  JOIN {question_attempt_steps} s ON s.questionattemptid = qa.id
                 WHERE q.course = :courseid AND a.preview = 0 AND a.state = 'finished'
                   AND s.fraction IS NOT NULL
                   AND NOT EXISTS (
                       SELECT 1
                         FROM {question_attempt_steps} newer
                        WHERE newer.questionattemptid = qa.id AND newer.fraction IS NOT NULL
                          AND newer.sequencenumber > s.sequencenumber
                   )";

        $gaps = [];
        foreach ($DB->get_records_sql($sql, ['courseid' => $courseid]) as $row) {
            $uid = (int) $row->userid;
            if (!isset($studentset[$uid]) || (float) $row->fraction >= 0.999) {
                continue;
            }
            $qid = (int) $row->questionid;
            $linked = $kcmeta['by_question'][$qid] ?? [];
            if ($linked) {
                foreach ($linked as $kc) {
                    $key = $kc['code'];
                    $gaps[$uid][$key]['code'] = $kc['code'];
                    $gaps[$uid][$key]['name'] = $kc['name'];
                    $gaps[$uid][$key]['lesson'] = $kc['lesson_title'] !== ''
                        ? $kc['lesson_title']
                        : format_string($row->quizname);
                    $gaps[$uid][$key]['wrong'] = ($gaps[$uid][$key]['wrong'] ?? 0) + 1;
                }
            } else {
                $topic = preg_replace('/^Luyện tập\s*[–-]\s*/u', '', format_string($row->quizname));
                $key = 'quiz_' . (int) $row->quizid;
                $gaps[$uid][$key]['code'] = '';
                $gaps[$uid][$key]['name'] = $topic;
                $gaps[$uid][$key]['lesson'] = $topic;
                $gaps[$uid][$key]['wrong'] = ($gaps[$uid][$key]['wrong'] ?? 0) + 1;
            }
        }

        return $gaps;
    }
}
