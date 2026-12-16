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
 * Unified 3-tab course report center: Student Results, AI Knowledge Gaps, and AI Tutor Alerts.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    https://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

use local_aitutor\local\course_report;
use local_aitutor\local\escalation;
use local_aitutor\local\teacher_quiz_creator;

require_once(__DIR__ . '/../../config.php');

$id = required_param('id', PARAM_INT);
$tab = optional_param('tab', 'results', PARAM_ALPHA);
$userid = optional_param('userid', 0, PARAM_INT);
$download = optional_param('download', '', PARAM_ALPHA);

if (!in_array($tab, ['results', 'gaps', 'alerts'], true)) {
    $tab = 'results';
}

$course = get_course($id);
require_login($course, false);
$context = context_course::instance($id);

$canreports = course_report::can_view($context);
$canalerts = escalation::can_review($context);
if ($tab === 'alerts') {
    escalation::require_review($context);
} else {
    course_report::require_view($context);
}

$basehuburl = new moodle_url('/local/aitutor/reports.php', ['id' => $id]);
$taburl = $tab === 'results' ? $basehuburl : new moodle_url($basehuburl, ['tab' => $tab]);

if ($tab === 'alerts' && data_submitted() && optional_param('acknowledge', 0, PARAM_INT) > 0) {
    require_sesskey();
    escalation::acknowledge(
        $context,
        required_param('acknowledge', PARAM_INT),
        required_param('event', PARAM_INT)
    );
    redirect($taburl);
}

if (in_array($download, ['csv', 'xlsx'], true)) {
    require_sesskey();
    $exportpayload = match ($tab) {
        'gaps' => course_report::build_knowledge_gaps((int) $course->id),
        'alerts' => course_report::build_escalations((int) $course->id),
        default => course_report::build((int) $course->id),
    };
    course_report::send_export($download, $tab, (int) $course->id, $exportpayload);
}

$pageurl = $userid > 0 ? new moodle_url($basehuburl, ['userid' => $userid]) : $taburl;
$tabtitles = [
    'results' => get_string('report_tab_results', 'local_aitutor'),
    'gaps' => get_string('report_tab_gaps', 'local_aitutor'),
    'alerts' => get_string('report_tab_alerts', 'local_aitutor'),
];
$title = $tabtitles[$tab];

$PAGE->set_url($pageurl);
navigation_node::override_active_url($basehuburl);
$PAGE->set_title($title);
$PAGE->set_heading(format_string($course->fullname));
$PAGE->set_pagelayout('incourse');
$PAGE->set_cacheable(false);

$fmtpct = static function (?float $value): string {
    return $value !== null ? str_replace('.', ',', number_format($value, 1)) . '%' : '—';
};
$fmtscore = static function (?float $value): string {
    return $value !== null ? str_replace('.', ',', number_format($value, 2)) . ' / 10' : '—';
};

$renderkpis = static function (array $cards): void {
    echo html_writer::start_div('row my-3');
    foreach ($cards as [$label, $metric, $sub, $accent]) {
        echo html_writer::start_div('col-md-3 mb-2');
        echo html_writer::start_div('aitutor-kpi-card ' . $accent);
        echo html_writer::tag('div', s($label), ['class' => 'text-muted small font-weight-bold']);
        echo html_writer::tag('div', s($metric), ['class' => 'h4 my-1 font-weight-bold']);
        echo html_writer::tag('div', s($sub), ['class' => 'small text-muted']);
        echo html_writer::end_div();
        echo html_writer::end_div();
    }
    echo html_writer::end_div();
};

if ($userid > 0 && $canreports) {
    $detail = course_report::student_detail((int) $course->id, $userid);
    $student = $detail['student'];
    $agentok = $detail['agent_available'];

    echo $OUTPUT->header();
    echo html_writer::tag('p', html_writer::link($basehuburl, '← ' . get_string('report_back_to_class', 'local_aitutor')));
    echo $OUTPUT->heading(s($student['fullname']) . ' (' . s($student['code']) . ')');

    if (!$agentok) {
        echo $OUTPUT->notification(get_string('report_agent_offline', 'local_aitutor'), 'warning');
    }

    $renderkpis([
        [
            get_string('report_card_reading', 'local_aitutor'),
            $fmtpct($student['read_pct']),
            $student['chapters_read'] . '/' . $student['total_chapters'] . ' '
                . get_string('report_unit_chapters', 'local_aitutor') . ' · '
                . course_report::format_duration((int) ($student['reading_seconds'] ?? 0)),
            'aitutor-kpi--reading',
        ],
        [
            get_string('report_card_practice', 'local_aitutor'),
            $fmtpct($student['practice_accuracy_pct']),
            $student['practice_quizzes_done'] . '/' . $student['total_practice_quizzes'] . ' '
                . get_string('report_unit_quizzes', 'local_aitutor') . ' · '
                . $student['practice_attempts'] . ' ' . get_string('report_unit_attempts', 'local_aitutor'),
            'aitutor-kpi--practice',
        ],
        [
            get_string('report_card_exams', 'local_aitutor'),
            $fmtscore($student['exam_score_10']),
            get_string('report_exam_' . $student['exam_status'], 'local_aitutor'),
            'aitutor-kpi--exams',
        ],
        [
            get_string('report_card_tutor', 'local_aitutor'),
            $agentok ? (string) $student['tutor_turns'] . ' ' . get_string('report_unit_turns', 'local_aitutor') : '—',
            $agentok
                ? ($student['tutor_sessions'] . ' ' . get_string('report_unit_sessions', 'local_aitutor')
                    . ' · KC: ' . $fmtpct($student['avg_mastery_pct']))
                : '—',
            'aitutor-kpi--students',
        ],
    ]);

    echo $OUTPUT->heading(get_string('report_section_exams', 'local_aitutor'), 3);
    if (!$student['exams']) {
        echo $OUTPUT->notification(get_string('report_empty_exams', 'local_aitutor'), 'info');
    } else {
        $examtable = new html_table();
        $examtable->head = [
            get_string('report_col_exam', 'local_aitutor'),
            get_string('report_col_exam_status', 'local_aitutor'),
            get_string('report_col_exam_score', 'local_aitutor'),
            get_string('report_col_questions', 'local_aitutor'),
            get_string('report_col_duration', 'local_aitutor'),
            get_string('report_col_finished_at', 'local_aitutor'),
            get_string('report_col_review', 'local_aitutor'),
        ];
        foreach ($student['exams'] as $exam) {
            $qtext = $exam['questions_total'] > 0
                ? ($exam['questions_correct'] . ' / ' . $exam['questions_total'])
                : '—';
            $durtext = $exam['duration_s'] !== null
                ? (max(1, (int) round($exam['duration_s'] / 60)) . ' '
                    . get_string('report_unit_minutes', 'local_aitutor'))
                : '—';
            $fintext = $exam['finished_at'] > 0 ? userdate($exam['finished_at']) : '—';
            $revlink = $exam['attempt_id']
                ? html_writer::link(
                    new moodle_url('/mod/quiz/review.php', ['attempt' => $exam['attempt_id']]),
                    get_string('report_review_attempt', 'local_aitutor')
                )
                : '—';
            $examtable->data[] = [
                s($exam['name']),
                s(get_string('report_exam_' . $exam['status'], 'local_aitutor')),
                s($fmtscore($exam['score_10'])),
                s($qtext),
                s($durtext),
                s($fintext),
                $revlink,
            ];
        }
        echo html_writer::table($examtable);
    }

    echo $OUTPUT->heading(get_string('report_section_lessons', 'local_aitutor'), 3);
    if (!$student['lessons']) {
        echo $OUTPUT->notification(get_string('report_empty_lessons', 'local_aitutor'), 'info');
    } else {
        $lessontable = new html_table();
        $lessontable->head = [
            get_string('report_col_lesson', 'local_aitutor'),
            get_string('report_col_reading', 'local_aitutor'),
            get_string('report_col_duration', 'local_aitutor'),
            get_string('report_col_attempts', 'local_aitutor'),
            get_string('report_col_best_score', 'local_aitutor'),
            get_string('gaps_col_recommendation', 'local_aitutor'),
        ];
        foreach ($student['lessons'] as $lesson) {
            $readcell = $lesson['total_chapters'] > 0
                ? ($lesson['chapters_read'] . ' / ' . $lesson['total_chapters'] . ' '
                    . get_string('report_unit_chapters', 'local_aitutor'))
                : '—';
            $ldur = course_report::format_duration((int) ($lesson['reading_seconds'] ?? 0));
            $theorydone = $lesson['total_chapters'] === 0 || $lesson['chapters_read'] >= $lesson['total_chapters'];
            $hasquiz = $lesson['quiz_cmid'] !== null;
            $qdone = $lesson['quiz_attempts'] > 0;
            $low = $qdone && $lesson['quiz_best_pct'] !== null && $lesson['quiz_best_pct'] < 70.0;
            $targetcmid = (!$theorydone && $lesson['book_cmid'])
                ? $lesson['book_cmid']
                : ($lesson['quiz_cmid'] ?? $lesson['book_cmid']);
            $targetmod = ($targetcmid === $lesson['book_cmid']) ? 'book' : 'quiz';

            if ($low) {
                $statuslabel = get_string('gaps_lesson_relearn', 'local_aitutor');
                $pillcls = 'aitutor-gap-pill--urgent';
            } else if ($theorydone && (!$hasquiz || ($qdone && $lesson['quiz_best_pct'] >= 70.0))) {
                $statuslabel = get_string('gaps_level_mastered', 'local_aitutor');
                $pillcls = 'aitutor-gap-pill--mastered';
            } else if ($lesson['book_viewed'] || $lesson['chapters_read'] > 0 || $qdone) {
                $statuslabel = !$theorydone
                    ? get_string('gaps_lesson_finish_theory', 'local_aitutor')
                    : get_string('gaps_todo_quiz', 'local_aitutor');
                $pillcls = 'aitutor-gap-pill--incomplete';
            } else {
                $statuslabel = get_string('gaps_lesson_unstarted', 'local_aitutor');
                $pillcls = 'aitutor-gap-pill--no_data';
            }
            $actionhtml = html_writer::tag('span', s($statuslabel), ['class' => 'aitutor-status-pill ' . $pillcls]);
            if ($targetcmid && $pillcls !== 'aitutor-gap-pill--mastered') {
                $actionhtml .= ' · ' . html_writer::link(
                    new moodle_url('/mod/' . $targetmod . '/view.php', ['id' => $targetcmid]),
                    s(get_string('planner_open_lesson', 'local_aitutor')) . ' →'
                );
            }

            $lessontable->data[] = [
                s($lesson['title']),
                s($readcell),
                s($ldur),
                $lesson['quiz_cmid'] ? (string) $lesson['quiz_attempts'] : '—',
                $lesson['quiz_cmid'] ? s($fmtpct($lesson['quiz_best_pct'])) : '—',
                $actionhtml,
            ];
        }
        echo html_writer::table($lessontable);
    }

    echo $OUTPUT->heading(get_string('report_section_kc', 'local_aitutor'), 3);
    if (!$student['mastery_items']) {
        echo $OUTPUT->notification(get_string('report_empty_kc', 'local_aitutor'), 'info');
    } else {
        $kctable = new html_table();
        $kctable->head = [
            get_string('report_col_kc', 'local_aitutor'),
            get_string('report_col_mastery', 'local_aitutor'),
            get_string('report_col_questions', 'local_aitutor'),
            get_string('report_col_trend', 'local_aitutor'),
        ];
        foreach ($student['mastery_items'] as $kc) {
            $trend = (float) ($kc['trend_7d'] ?? 0);
            $trendprefix = $trend > 0 ? '+' : '';
            $kctable->data[] = [
                s((string) $kc['kc_code']),
                s($fmtpct((float) $kc['mastery_pct'])),
                s($kc['correct'] . ' / ' . $kc['attempts']),
                s($trendprefix . str_replace('.', ',', number_format($trend, 1)) . '%'),
            ];
        }
        echo html_writer::table($kctable);
    }

    echo $OUTPUT->heading(get_string('report_section_misconceptions', 'local_aitutor'), 3);
    if (!$student['open_misconceptions']) {
        echo $OUTPUT->notification(get_string('report_empty_misconceptions', 'local_aitutor'), 'info');
    } else {
        echo html_writer::start_tag('ul');
        foreach ($student['open_misconceptions'] as $item) {
            $prefix = !empty($item['kc_code']) ? ($item['kc_code'] . ': ') : '';
            echo html_writer::tag('li', s($prefix . $item['content']));
        }
        echo html_writer::end_tag('ul');
    }

    echo $OUTPUT->heading(get_string('report_section_sessions', 'local_aitutor'), 3);
    if (!$student['recent_sessions']) {
        echo $OUTPUT->notification(get_string('report_empty_sessions', 'local_aitutor'), 'info');
    } else {
        foreach ($student['recent_sessions'] as $sess) {
            echo html_writer::start_div('border rounded p-3 my-2 bg-white');
            $meta = (object) [
                'time' => !empty($sess['ended_at']) ? userdate((int) $sess['ended_at']) : '—',
                'turns' => (int) ($sess['turns'] ?? 0),
                'hint' => (int) ($sess['max_hint_level'] ?? 0),
            ];
            echo html_writer::tag('div', s(get_string('report_session_meta', 'local_aitutor', $meta)), [
                'class' => 'text-muted small mb-1',
            ]);
            if (!empty($sess['summary'])) {
                echo html_writer::tag('p', s((string) $sess['summary']), ['class' => 'mb-1']);
            }
            if (!empty($sess['topics']) && is_array($sess['topics'])) {
                $topiclines = [];
                foreach ($sess['topics'] as $topic) {
                    $levelkey = 'report_level_' . ($topic['understanding'] ?? 'unknown');
                    $levelname = get_string_manager()->string_exists($levelkey, 'local_aitutor')
                        ? get_string($levelkey, 'local_aitutor')
                        : get_string('report_level_unknown', 'local_aitutor');
                    $line = ($topic['kc_code'] ?? '') . ' (' . $levelname . ')';
                    if (!empty($topic['asked_about'])) {
                        $line .= ' — ' . $topic['asked_about'];
                    }
                    $topiclines[] = html_writer::tag('li', s($line));
                }
                if ($topiclines) {
                    echo html_writer::tag('ul', implode('', $topiclines), ['class' => 'small mb-0']);
                }
            }
            echo html_writer::end_div();
        }
    }

    echo $OUTPUT->footer();
    exit;
}

$openalertsbadge = $DB->count_records('local_aitutor_escalation', ['courseid' => $id, 'status' => 'open']);
$PAGE->requires->js_call_amd('local_aitutor/report_search', 'init');

echo $OUTPUT->header();

echo html_writer::start_tag('nav', [
    'class' => 'aitutor-report-tabs',
    'aria-label' => get_string('reports'),
]);
if ($canreports) {
    echo html_writer::link(
        $basehuburl,
        s(get_string('report_tab_results', 'local_aitutor')),
        ['class' => 'aitutor-report-tab' . ($tab === 'results' ? ' is-active' : '')]
    );
    echo html_writer::link(
        new moodle_url($basehuburl, ['tab' => 'gaps']),
        s(get_string('report_tab_gaps', 'local_aitutor')),
        ['class' => 'aitutor-report-tab' . ($tab === 'gaps' ? ' is-active' : '')]
    );
}
if ($canalerts) {
    $alertlabel = s(get_string('report_tab_alerts', 'local_aitutor'));
    if ($openalertsbadge > 0) {
        $alertlabel .= ' ' . html_writer::tag('span', (string) $openalertsbadge, ['class' => 'aitutor-tab-badge']);
    }
    echo html_writer::link(
        new moodle_url($basehuburl, ['tab' => 'alerts']),
        $alertlabel,
        ['class' => 'aitutor-report-tab' . ($tab === 'alerts' ? ' is-active' : '')]
    );
}
echo html_writer::end_tag('nav');

$csvurl = new moodle_url($taburl, ['download' => 'csv', 'sesskey' => sesskey()]);
$xlsxurl = new moodle_url($taburl, ['download' => 'xlsx', 'sesskey' => sesskey()]);

echo html_writer::start_div('aitutor-report-toolbar');
echo html_writer::start_div('aitutor-report-search-wrap');
echo html_writer::tag('span', '🔍', ['class' => 'aitutor-report-search-icon', 'aria-hidden' => 'true']);
echo html_writer::empty_tag('input', [
    'type' => 'search',
    'id' => 'local-aitutor-report-search-input',
    'class' => 'form-control',
    'autocomplete' => 'off',
    'placeholder' => get_string('report_search_placeholder', 'local_aitutor'),
]);
echo html_writer::end_div();

echo html_writer::start_div('aitutor-report-export-group');
if (teacher_quiz_creator::can_create($context)) {
    $createquizurl = new moodle_url('/local/aitutor/create_quiz.php', ['id' => $course->id]);
    echo html_writer::link($createquizurl, '✨ ' . s(get_string('quizgen_toolbar_btn', 'local_aitutor')), [
        'class' => 'btn btn-primary aitutor-export-btn font-weight-bold',
    ]);
}
echo html_writer::link($csvurl, '⬇ ' . s(get_string('report_download_csv', 'local_aitutor')), [
    'class' => 'btn btn-outline-primary aitutor-export-btn',
]);
echo html_writer::link($xlsxurl, '📊 ' . s(get_string('report_download_xlsx', 'local_aitutor')), [
    'class' => 'btn btn-success aitutor-export-btn aitutor-export-btn--xlsx',
]);
echo html_writer::end_div();
echo html_writer::end_div();

echo html_writer::tag(
    'div',
    s(get_string('participants_search_empty', 'local_aitutor')),
    ['id' => 'local-aitutor-report-search-empty', 'class' => 'aitutor-participant-search-empty mb-3', 'hidden' => 'hidden']
);

if ($tab === 'results') {
    $report = course_report::build((int) $course->id);
    $summary = $report['summary'];
    $agentok = $report['agent_available'];

    echo $OUTPUT->heading(get_string('report_tab_results', 'local_aitutor'), 3);
    if (!$agentok) {
        echo $OUTPUT->notification(get_string('report_agent_offline', 'local_aitutor'), 'warning');
    }

    $renderkpis([
        [
            get_string('report_card_students', 'local_aitutor'),
            $summary['active_students'] . ' / ' . $summary['student_count'],
            $summary['total_books'] . ' Book · ' . $summary['total_practice_quizzes'] . ' Quiz',
            'aitutor-kpi--students',
        ],
        [
            get_string('report_card_reading', 'local_aitutor'),
            $fmtpct($summary['avg_read_pct']),
            $summary['total_chapters'] . ' ' . get_string('report_unit_chapters', 'local_aitutor')
                . ' · TB ' . str_replace('.', ',', number_format((float) ($summary['avg_reading_minutes'] ?? 0), 1))
                . ' ' . get_string('report_unit_minutes', 'local_aitutor'),
            'aitutor-kpi--reading',
        ],
        [
            get_string('report_card_practice', 'local_aitutor'),
            $fmtpct($summary['avg_practice_accuracy_pct']),
            $summary['total_practice_attempts'] . ' ' . get_string('report_unit_attempts', 'local_aitutor'),
            'aitutor-kpi--practice',
        ],
        [
            get_string('report_card_exams', 'local_aitutor'),
            $fmtscore($summary['avg_exam_score_10']),
            $summary['exam_submitted_count'] . '/' . $summary['student_count'] . ' '
                . get_string('report_exam_finished', 'local_aitutor'),
            'aitutor-kpi--exams',
        ],
    ]);

    if (!$report['students']) {
        echo $OUTPUT->notification(get_string('report_empty_students', 'local_aitutor'), 'info');
    } else {
        $table = new html_table();
        $table->head = [
            get_string('report_col_code', 'local_aitutor'),
            get_string('report_col_student', 'local_aitutor'),
            get_string('report_col_reading', 'local_aitutor'),
            get_string('report_col_practice_done', 'local_aitutor'),
            get_string('report_col_accuracy', 'local_aitutor'),
            get_string('report_col_exam_status', 'local_aitutor'),
            get_string('report_col_exam_score', 'local_aitutor'),
            get_string('report_col_tutor_turns', 'local_aitutor'),
            get_string('report_col_mastery', 'local_aitutor'),
            get_string('report_col_alerts', 'local_aitutor'),
            get_string('report_col_activity', 'local_aitutor'),
        ];
        foreach ($report['students'] as $uid => $student) {
            $studentlink = html_writer::link(
                new moodle_url($basehuburl, ['userid' => $uid]),
                s($student['fullname'])
            );
            $readcell = $student['total_chapters'] > 0
                ? ($student['chapters_read'] . '/' . $student['total_chapters']
                    . ' (' . $fmtpct($student['read_pct']) . ') · '
                    . course_report::format_duration((int) ($student['reading_seconds'] ?? 0)))
                : '—';
            $practicecell = $student['practice_quizzes_done'] . '/' . $student['total_practice_quizzes']
                . ' (' . $student['practice_attempts'] . ' ' . get_string('report_unit_attempts', 'local_aitutor') . ')';
            $examstatus = html_writer::tag(
                'span',
                s(get_string('report_exam_' . $student['exam_status'], 'local_aitutor')),
                ['class' => 'aitutor-status-pill aitutor-status--' . $student['exam_status']]
            );
            $examscorecell = s($fmtscore($student['exam_score_10']));
            if (count($student['exams']) === 1 && !empty($student['exams'][0]['attempt_id'])) {
                $examscorecell .= ' · ' . html_writer::link(
                    new moodle_url('/mod/quiz/review.php', ['attempt' => $student['exams'][0]['attempt_id']]),
                    get_string('report_review_attempt', 'local_aitutor')
                );
            } else if (count($student['exams']) > 1) {
                $ebreak = [];
                foreach ($student['exams'] as $exitem) {
                    $exval = $exitem['score_10'] !== null
                        ? (str_replace('.', ',', number_format((float) $exitem['score_10'], 2)) . '/10')
                        : get_string('report_exam_' . $exitem['status'], 'local_aitutor');
                    $exline = s($exitem['name'] . ': ' . $exval);
                    if (!empty($exitem['attempt_id'])) {
                        $exline .= ' (' . html_writer::link(
                            new moodle_url('/mod/quiz/review.php', ['attempt' => $exitem['attempt_id']]),
                            s(get_string('report_review_attempt', 'local_aitutor'))
                        ) . ')';
                    }
                    $ebreak[] = html_writer::div($exline, 'small text-muted');
                }
                $examscorecell .= implode('', $ebreak);
            }
            $tutorcell = $agentok
                ? ($student['tutor_turns'] . ' (' . $student['tutor_sessions'] . ' '
                    . get_string('report_unit_sessions', 'local_aitutor') . ')')
                : '—';
            $masterycell = $agentok ? $fmtpct($student['avg_mastery_pct']) : '—';
            if ($agentok && $student['weak_kc_count'] > 0) {
                $masterycell .= ' (' . $student['weak_kc_count'] . ' '
                    . get_string('report_unit_weak_kc', 'local_aitutor') . ')';
            }
            $lastcell = $student['last_activity'] > 0 ? userdate($student['last_activity']) : '—';

            $table->data[] = [
                html_writer::tag('code', s($student['code']), ['class' => 'aitutor-code-chip']),
                $studentlink,
                s($readcell),
                s($practicecell),
                s($fmtpct($student['practice_accuracy_pct'])),
                $examstatus,
                $examscorecell,
                s($tutorcell),
                s($masterycell),
                s((string) $student['escalations_open']),
                s($lastcell),
            ];
        }
        echo html_writer::div(html_writer::table($table), '', ['data-region' => 'report-filterable']);
    }
} else if ($tab === 'gaps') {
    $gaps = course_report::build_knowledge_gaps((int) $course->id);
    $gsummary = $gaps['summary'];

    echo $OUTPUT->heading(get_string('gaps_heading_full', 'local_aitutor'), 3);
    echo html_writer::tag('p', s(get_string('gaps_subheading', 'local_aitutor')), ['class' => 'text-muted mb-2']);
    if (!$gaps['agent_available']) {
        echo $OUTPUT->notification(get_string('report_agent_offline', 'local_aitutor'), 'warning');
    }

    $incompleteall = $gsummary['incomplete_count'] + $gsummary['no_data_count'];
    $avgmin = str_replace('.', ',', number_format((float) $gsummary['avg_reading_minutes'], 1));
    $renderkpis([
        [
            get_string('gaps_card_students', 'local_aitutor'),
            $gsummary['students_with_gaps'] . ' / ' . $gsummary['student_count'],
            get_string('gaps_level_urgent', 'local_aitutor') . ': ' . $gsummary['urgent_count'],
            'aitutor-kpi--exams',
        ],
        [
            get_string('gaps_card_incomplete', 'local_aitutor'),
            $incompleteall . ' / ' . $gsummary['student_count'],
            get_string('gaps_card_incomplete_sub', 'local_aitutor', (object) [
                'partial' => $gsummary['incomplete_count'],
                'nodata' => $gsummary['no_data_count'],
            ]),
            'aitutor-kpi--students',
        ],
        [
            get_string('gaps_card_theory_avg', 'local_aitutor'),
            $fmtpct($gsummary['avg_read_pct']),
            'TB ' . $avgmin . ' ' . get_string('report_unit_minutes', 'local_aitutor') . ' / HS',
            'aitutor-kpi--reading',
        ],
        [
            get_string('gaps_card_top', 'local_aitutor'),
            $gsummary['top_gap_label'],
            get_string('gaps_card_top_sub', 'local_aitutor'),
            'aitutor-kpi--practice',
        ],
    ]);

    if (!empty($gaps['class_gaps'])) {
        echo html_writer::start_div('aitutor-hotspot-box mb-3');
        echo html_writer::tag('div', s(get_string('gaps_class_hotspots', 'local_aitutor')), [
            'class' => 'font-weight-bold mb-2 text-dark',
        ]);
        echo html_writer::start_div('d-flex flex-wrap gap-2');
        foreach ($gaps['class_gaps'] as $cg) {
            $chip = $cg['name'];
            if ($cg['code'] !== '') {
                $chip .= ' [' . $cg['code'] . ']';
            }
            $chip .= ' · ' . $cg['student_count'] . ' HS';
            echo html_writer::tag('span', s($chip), ['class' => 'aitutor-hotspot-chip']);
        }
        echo html_writer::end_div();
        echo html_writer::end_div();
    }

    if (!$gaps['students']) {
        echo $OUTPUT->notification(get_string('report_empty_students', 'local_aitutor'), 'info');
    } else {
        $gtable = new html_table();
        $gtable->head = [
            get_string('report_col_code', 'local_aitutor'),
            get_string('report_col_student', 'local_aitutor'),
            get_string('gaps_col_theory', 'local_aitutor'),
            get_string('gaps_col_scores', 'local_aitutor'),
            get_string('gaps_col_level', 'local_aitutor'),
            get_string('gaps_col_topics', 'local_aitutor'),
            get_string('gaps_col_misconceptions', 'local_aitutor'),
            get_string('gaps_col_recommendation', 'local_aitutor'),
        ];
        foreach ($gaps['students'] as $uid => $st) {
            $studentlink = html_writer::link(
                new moodle_url($basehuburl, ['userid' => $uid]),
                s($st['fullname'])
            );
            $levelpill = html_writer::tag(
                'span',
                s(get_string('gaps_level_' . $st['level'], 'local_aitutor')),
                ['class' => 'aitutor-status-pill aitutor-gap-pill--' . $st['level']]
            );
            $topicshtml = '—';
            if ($st['weak_items']) {
                $lis = array_map(fn($item) => html_writer::tag('li', s($item)), $st['weak_items']);
                $topicshtml = html_writer::tag('ul', implode('', $lis), ['class' => 'aitutor-gap-list mb-0']);
            }
            $mishtml = '—';
            if ($st['misconceptions']) {
                $mlis = array_map(fn($item) => html_writer::tag('li', s($item)), $st['misconceptions']);
                $mishtml = html_writer::tag('ul', implode('', $mlis), ['class' => 'aitutor-gap-list mb-0']);
            }

            $roadmapparts = [];
            foreach (($st['roadmap_items'] ?? []) as $ritem) {
                $line = '';
                if (!empty($ritem['prefix'])) {
                    $line .= html_writer::tag('strong', s($ritem['prefix']), [
                        'class' => 'aitutor-roadmap-tag aitutor-roadmap-tag--' . $ritem['kind'],
                    ]) . ' ';
                }
                if (!empty($ritem['links'])) {
                    $renderedlinks = [];
                    foreach ($ritem['links'] as $lnk) {
                        $renderedlinks[] = !empty($lnk['url'])
                            ? html_writer::link($lnk['url'], s($lnk['text']))
                            : s($lnk['text']);
                    }
                    $line .= implode(', ', $renderedlinks);
                    if (!empty($ritem['extra'])) {
                        $line .= ' ' . s('(+' . $ritem['extra'] . ')');
                    }
                } else if (!empty($ritem['text'])) {
                    $line .= html_writer::tag('span', s($ritem['text']), ['class' => 'text-muted']);
                }
                if ($line !== '') {
                    $roadmapparts[] = html_writer::div($line, 'aitutor-roadmap-line');
                }
            }
            $roadmaphtml = $roadmapparts ? implode('', $roadmapparts) : s($st['recommendation']);

            $gtable->data[] = [
                html_writer::tag('code', s($st['code']), ['class' => 'aitutor-code-chip']),
                $studentlink,
                s($st['theory_summary']),
                s($st['score_summary']),
                $levelpill,
                $topicshtml,
                $mishtml,
                $roadmaphtml,
            ];
        }
        echo html_writer::div(html_writer::table($gtable), '', ['data-region' => 'report-filterable']);
    }
} else {
    $alerts = course_report::build_escalations((int) $course->id);
    $asummary = $alerts['summary'];

    echo $OUTPUT->heading(get_string('report_tab_alerts', 'local_aitutor'), 3);
    $renderkpis([
        [
            get_string('alerts_card_open', 'local_aitutor'),
            (string) $asummary['open_count'],
            get_string('escalation_status_open', 'local_aitutor'),
            'aitutor-kpi--exams',
        ],
        [
            get_string('alerts_card_high', 'local_aitutor'),
            (string) $asummary['high_open_count'],
            get_string('escalation_urgency_high', 'local_aitutor'),
            'aitutor-kpi--reading',
        ],
        [
            get_string('alerts_card_acknowledged', 'local_aitutor'),
            (string) $asummary['acknowledged_count'],
            get_string('escalation_status_acknowledged', 'local_aitutor'),
            'aitutor-kpi--practice',
        ],
        [
            get_string('alerts_card_total', 'local_aitutor'),
            (string) $asummary['total_count'],
            format_string($course->shortname),
            'aitutor-kpi--students',
        ],
    ]);

    if (!$alerts['items']) {
        echo $OUTPUT->notification(get_string('escalation_empty', 'local_aitutor'), 'info');
    } else {
        foreach ($alerts['items'] as $item) {
            echo html_writer::start_tag('section', [
                'class' => 'aitutor-alert-card my-3',
                'data-region' => 'report-alert-card',
            ]);
            echo html_writer::start_div('d-flex justify-content-between align-items-start flex-wrap gap-2 mb-2');
            echo html_writer::start_div();
            echo html_writer::tag('span', s($item['urgency_label']), [
                'class' => 'aitutor-status-pill '
                    . ($item['urgency'] === 'high' ? 'aitutor-gap-pill--urgent' : 'aitutor-status--inprogress'),
            ]);
            echo ' ';
            echo html_writer::tag('span', s($item['status_label']), [
                'class' => 'aitutor-status-pill '
                    . ($item['status'] === 'open' ? 'aitutor-status--inprogress' : 'aitutor-status--finished'),
            ]);
            echo html_writer::tag('h4', s($item['reason_label']), ['class' => 'h5 mt-2 mb-1 font-weight-bold']);
            $meta = $item['code'] . ' · ' . $item['student'] . ' · '
                . $item['activity'] . ' · ' . userdate($item['timemodified']);
            echo html_writer::tag('div', s($meta), ['class' => 'text-muted small']);
            echo html_writer::end_div();

            if ($item['status'] === 'open' && $item['latest_event_id'] > 0) {
                $ackaction = new moodle_url($taburl, [
                    'acknowledge' => $item['id'],
                    'event' => $item['latest_event_id'],
                ]);
                echo $OUTPUT->single_button(
                    $ackaction,
                    get_string('escalation_acknowledge', 'local_aitutor'),
                    'post'
                );
            }
            echo html_writer::end_div();

            echo html_writer::tag('p', s($item['summary']), ['class' => 'mb-2']);
            if ($item['events']) {
                echo html_writer::start_tag('details', ['class' => 'small']);
                echo html_writer::tag('summary', s(get_string('escalation_timeline', 'local_aitutor')), [
                    'class' => 'font-weight-bold text-primary',
                ]);
                echo html_writer::start_tag('ol', ['class' => 'mt-2 mb-0']);
                foreach ($item['events'] as $ev) {
                    echo html_writer::start_tag('li', ['class' => 'mb-1']);
                    echo userdate_htmltime($ev['timecreated']);
                    echo html_writer::tag('blockquote', nl2br(s($ev['excerpt'])), ['class' => 'mb-1 pl-2 border-left']);
                    echo html_writer::end_tag('li');
                }
                echo html_writer::end_tag('ol');
                echo html_writer::end_tag('details');
            }
            echo html_writer::end_tag('section');
        }
    }
}

echo $OUTPUT->footer();
