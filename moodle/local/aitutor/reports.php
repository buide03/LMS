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
 * Course teacher dashboard for per-student learning, exam, and AI Tutor statistics.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    https://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

use local_aitutor\local\course_report;
use local_aitutor\local\escalation;

require_once(__DIR__ . '/../../config.php');

$id = required_param('id', PARAM_INT);
$userid = optional_param('userid', 0, PARAM_INT);
$download = optional_param('download', '', PARAM_ALPHA);

$course = get_course($id);
require_login($course, false);
$context = context_course::instance($id);
course_report::require_view($context);

if ($download === 'csv') {
    require_sesskey();
    $report = course_report::build((int) $course->id);
    $filename = 'aitutor-course-' . $course->id . '-' . date('Ymd-His') . '.csv';
    header('Content-Type: text/csv; charset=utf-8');
    header('Content-Disposition: attachment; filename="' . $filename . '"');
    echo course_report::export_csv($report);
    exit;
}

$classurl = new moodle_url('/local/aitutor/reports.php', ['id' => $id]);
$pageurl = $userid > 0 ? new moodle_url($classurl, ['userid' => $userid]) : $classurl;
$title = get_string('report_title', 'local_aitutor');

$PAGE->set_url($pageurl);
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

if ($userid > 0) {
    $detail = course_report::student_detail((int) $course->id, $userid);
    $student = $detail['student'];
    $agentok = $detail['agent_available'];

    echo $OUTPUT->header();
    echo html_writer::tag('p', html_writer::link($classurl, '← ' . get_string('report_back_to_class', 'local_aitutor')));
    echo $OUTPUT->heading(s($student['fullname']) . ' (' . s($student['username']) . ')');

    if (!$agentok) {
        echo $OUTPUT->notification(get_string('report_agent_offline', 'local_aitutor'), 'warning');
    }

    $cards = [
        [
            get_string('report_card_reading', 'local_aitutor'),
            $fmtpct($student['read_pct']),
            $student['chapters_read'] . '/' . $student['total_chapters'] . ' '
                . get_string('report_unit_chapters', 'local_aitutor'),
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
    ];
    echo html_writer::start_div('row my-3');
    foreach ($cards as [$label, $metric, $sub, $accent]) {
        echo html_writer::start_div('col-md-3 mb-2');
        echo html_writer::start_div('aitutor-kpi-card ' . $accent);
        echo html_writer::tag('div', s($label), ['class' => 'text-muted small']);
        echo html_writer::tag('div', s($metric), ['class' => 'h4 my-1']);
        echo html_writer::tag('div', s($sub), ['class' => 'small']);
        echo html_writer::end_div();
        echo html_writer::end_div();
    }
    echo html_writer::end_div();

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
            get_string('report_col_attempts', 'local_aitutor'),
            get_string('report_col_best_score', 'local_aitutor'),
        ];
        foreach ($student['lessons'] as $lesson) {
            $readcell = $lesson['total_chapters'] > 0
                ? ($lesson['chapters_read'] . ' / ' . $lesson['total_chapters'] . ' '
                    . get_string('report_unit_chapters', 'local_aitutor'))
                : '—';
            $lessontable->data[] = [
                s($lesson['title']),
                s($readcell),
                $lesson['quiz_cmid'] ? (string) $lesson['quiz_attempts'] : '—',
                $lesson['quiz_cmid'] ? s($fmtpct($lesson['quiz_best_pct'])) : '—',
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
            echo html_writer::start_div('border rounded p-3 my-2');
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

$report = course_report::build((int) $course->id);
$summary = $report['summary'];
$agentok = $report['agent_available'];

echo $OUTPUT->header();
echo $OUTPUT->heading($title);

if (!$agentok) {
    echo $OUTPUT->notification(get_string('report_agent_offline', 'local_aitutor'), 'warning');
}

$csvurl = new moodle_url($classurl, ['download' => 'csv', 'sesskey' => sesskey()]);
echo html_writer::start_div('my-3 d-flex gap-2');
echo html_writer::link($csvurl, get_string('report_download_csv', 'local_aitutor'), [
    'class' => 'btn btn-secondary mr-2',
]);
if (escalation::can_review($context)) {
    echo html_writer::link(
        new moodle_url('/local/aitutor/escalations.php', ['id' => $id]),
        get_string('escalation_list', 'local_aitutor'),
        ['class' => 'btn btn-outline-primary']
    );
}
echo html_writer::end_div();

$overviewcards = [
    [
        get_string('report_card_students', 'local_aitutor'),
        $summary['active_students'] . ' / ' . $summary['student_count'],
        $summary['total_books'] . ' Book · ' . $summary['total_practice_quizzes'] . ' Quiz',
        'aitutor-kpi--students',
    ],
    [
        get_string('report_card_reading', 'local_aitutor'),
        $fmtpct($summary['avg_read_pct']),
        $summary['total_chapters'] . ' ' . get_string('report_unit_chapters', 'local_aitutor'),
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
];
echo html_writer::start_div('row my-3');
foreach ($overviewcards as [$label, $metric, $sub, $accent]) {
    echo html_writer::start_div('col-md-3 mb-2');
    echo html_writer::start_div('aitutor-kpi-card ' . $accent);
    echo html_writer::tag('div', s($label), ['class' => 'text-muted small']);
    echo html_writer::tag('div', s($metric), ['class' => 'h4 my-1']);
    echo html_writer::tag('div', s($sub), ['class' => 'small']);
    echo html_writer::end_div();
    echo html_writer::end_div();
}
echo html_writer::end_div();

if (!$report['students']) {
    echo $OUTPUT->notification(get_string('report_empty_students', 'local_aitutor'), 'info');
    echo $OUTPUT->footer();
    exit;
}

$table = new html_table();
$table->head = [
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
        new moodle_url($classurl, ['userid' => $uid]),
        s($student['fullname'])
    );
    $readcell = $student['total_chapters'] > 0
        ? ($student['chapters_read'] . '/' . $student['total_chapters'] . ' (' . $fmtpct($student['read_pct']) . ')')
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
    $alertcell = (string) $student['escalations_open'];
    $lastcell = $student['last_activity'] > 0 ? userdate($student['last_activity']) : '—';

    $table->data[] = [
        $studentlink,
        s($readcell),
        s($practicecell),
        s($fmtpct($student['practice_accuracy_pct'])),
        $examstatus,
        $examscorecell,
        s($tutorcell),
        s($masterycell),
        s($alertcell),
        s($lastcell),
    ];
}

echo html_writer::table($table);
echo $OUTPUT->footer();
