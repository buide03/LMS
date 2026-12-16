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
 * Two-step teacher page to upload PDF/Word worksheets, review AI questions, and publish a course Quiz.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    https://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

use local_aitutor\local\teacher_quiz_creator;

require_once(__DIR__ . '/../../config.php');

$id = required_param('id', PARAM_INT);
$action = optional_param('action', '', PARAM_ALPHA);

$course = get_course($id);
require_login($course, false);
$context = context_course::instance($id);
teacher_quiz_creator::require_create($context);

$pageurl = new moodle_url('/local/aitutor/create_quiz.php', ['id' => $id]);
$courseurl = new moodle_url('/course/view.php', ['id' => $id]);
$reportsurl = new moodle_url('/local/aitutor/reports.php', ['id' => $id]);

$PAGE->set_url($pageurl);
$PAGE->set_title(get_string('quizgen_title', 'local_aitutor'));
$PAGE->set_heading(format_string($course->fullname));
$PAGE->set_pagelayout('incourse');
$PAGE->set_cacheable(false);
$PAGE->requires->js_call_amd('local_aitutor/quiz_generator', 'init');

$kcs = teacher_quiz_creator::course_kcs((int) $course->id);
$sections = teacher_quiz_creator::course_sections((int) $course->id);

$step = 'upload';
$error = '';
$created = null;

$quizname = trim(optional_param('quiz_name', '', PARAM_TEXT));
$mode = optional_param('quiz_mode', 'exam', PARAM_ALPHA);
if (!in_array($mode, ['exam', 'practice'], true)) {
    $mode = 'exam';
}
$sectionno = optional_param('quiz_section', -1, PARAM_INT);
if (!array_key_exists($sectionno, $sections)) {
    $sectionno = -1;
}
$timelimit = optional_param('timelimit_minutes', $mode === 'exam' ? 45 : 0, PARAM_INT);
$attempts = optional_param('max_attempts', $mode === 'exam' ? 1 : 0, PARAM_INT);
$pastedtext = optional_param('pasted_text', '', PARAM_RAW);
$teachernote = optional_param('teacher_note', '', PARAM_TEXT);
$draftquestions = [];

if (data_submitted() && $action === 'extract') {
    require_sesskey();
    $filename = null;
    $rawbytes = null;
    $hasupload = !empty($_FILES['worksheet_file'])
        && (int) ($_FILES['worksheet_file']['error'] ?? UPLOAD_ERR_NO_FILE) !== UPLOAD_ERR_NO_FILE;
    if ($hasupload) {
        $uploaderr = (int) $_FILES['worksheet_file']['error'];
        if ($uploaderr !== UPLOAD_ERR_OK) {
            $error = get_string('quizgen_err_upload_failed', 'local_aitutor');
        } else {
            $filename = clean_param((string) ($_FILES['worksheet_file']['name'] ?? ''), PARAM_FILE);
            $tmpname = (string) ($_FILES['worksheet_file']['tmp_name'] ?? '');
            if ($tmpname === '' || !is_uploaded_file($tmpname)) {
                $error = get_string('quizgen_err_upload_failed', 'local_aitutor');
            } else {
                $content = file_get_contents($tmpname);
                $rawbytes = is_string($content) ? $content : null;
            }
        }
    }

    if ($error === '') {
        try {
            $extracted = teacher_quiz_creator::extract_from_agent(
                (int) $course->id,
                (int) $USER->id,
                $filename,
                $rawbytes,
                $pastedtext,
                $teachernote
            );
            if ($quizname === '' && $extracted['suggested_title'] !== '') {
                $quizname = $extracted['suggested_title'];
            }
            foreach ($extracted['questions'] as $q) {
                $choicemap = ['A' => '', 'B' => '', 'C' => '', 'D' => ''];
                foreach (($q['choices'] ?? []) as $ch) {
                    $ck = strtoupper((string) ($ch['key'] ?? ''));
                    if (isset($choicemap[$ck])) {
                        $choicemap[$ck] = (string) ($ch['text_md'] ?? '');
                    }
                }
                $draftquestions[] = [
                    'include' => true,
                    'type' => (string) ($q['type'] ?? 'mcq'),
                    'stem' => (string) ($q['stem_md'] ?? ''),
                    'choices' => $choicemap,
                    'answer' => (string) ($q['answer'] ?? ''),
                    'tolerance' => isset($q['tolerance']) && $q['tolerance'] !== null ? (string) $q['tolerance'] : '0',
                    'solution' => (string) ($q['solution_md'] ?? ''),
                    'kc_code' => (string) ($q['kc_code'] ?? ''),
                    'difficulty' => (string) ($q['difficulty'] ?? 'medium'),
                ];
            }
            $step = 'review';
        } catch (Throwable $ex) {
            $error = $ex->getMessage();
        }
    }
} else if (data_submitted() && $action === 'publish') {
    require_sesskey();
    $rawpost = $_POST['questions'] ?? [];
    if (is_array($rawpost)) {
        foreach (array_values($rawpost) as $qrow) {
            if (!is_array($qrow)) {
                continue;
            }
            $choicemap = [
                'A' => trim((string) ($qrow['choice_A'] ?? '')),
                'B' => trim((string) ($qrow['choice_B'] ?? '')),
                'C' => trim((string) ($qrow['choice_C'] ?? '')),
                'D' => trim((string) ($qrow['choice_D'] ?? '')),
            ];
            $draftquestions[] = [
                'include' => !empty($qrow['include']),
                'type' => clean_param((string) ($qrow['type'] ?? 'mcq'), PARAM_ALPHA),
                'stem' => (string) ($qrow['stem'] ?? ''),
                'choices' => $choicemap,
                'answer' => trim((string) ($qrow['answer'] ?? '')),
                'tolerance' => trim((string) ($qrow['tolerance'] ?? '0')),
                'solution' => (string) ($qrow['solution'] ?? ''),
                'kc_code' => trim(clean_param((string) ($qrow['kc_code'] ?? ''), PARAM_NOTAGS)),
                'difficulty' => clean_param((string) ($qrow['difficulty'] ?? 'medium'), PARAM_ALPHA),
            ];
        }
    }

    try {
        $created = teacher_quiz_creator::publish_quiz((int) $course->id, [
            'name' => $quizname,
            'mode' => $mode,
            'section' => $sectionno,
            'timelimit_minutes' => $timelimit,
            'attempts' => $attempts,
            'questions' => $draftquestions,
        ]);
        $step = 'done';
    } catch (Throwable $ex) {
        $error = $ex->getMessage();
        $step = 'review';
    }
}

echo $OUTPUT->header();

echo html_writer::start_div('aitutor-quizgen-wrap');
echo html_writer::start_div('d-flex flex-wrap justify-content-between align-items-center mb-3 gap-2');
echo html_writer::div(
    html_writer::link($courseurl, '← ' . s(get_string('quizgen_back_course', 'local_aitutor')), ['class' => 'mr-3'])
    . ' · '
    . html_writer::link($reportsurl, '📊 ' . s(get_string('report_title', 'local_aitutor')), ['class' => 'ml-2']),
    'small font-weight-bold'
);
echo html_writer::end_div();

echo $OUTPUT->heading(get_string('quizgen_heading', 'local_aitutor'), 2);
echo html_writer::tag('p', s(get_string('quizgen_subheading', 'local_aitutor')), ['class' => 'text-muted mb-4']);

if ($error !== '') {
    echo $OUTPUT->notification($error, 'error');
}

if ($step === 'done' && $created !== null) {
    $quizviewurl = new moodle_url('/mod/quiz/view.php', ['id' => $created['cmid']]);
    $modelabel = get_string('quizgen_mode_' . $created['mode'] . '_title', 'local_aitutor');

    echo html_writer::start_div('aitutor-quizgen-success p-4 mb-4');
    echo html_writer::tag('div', '✅ ' . s(get_string('quizgen_success_heading', 'local_aitutor')), [
        'class' => 'h4 font-weight-bold text-success mb-2',
    ]);
    echo html_writer::tag(
        'p',
        s(get_string('quizgen_success_body', 'local_aitutor', (object) [
            'name' => $created['name'],
            'count' => $created['question_count'],
            'mode' => $modelabel,
        ])),
        ['class' => 'mb-3']
    );
    echo html_writer::start_div('d-flex flex-wrap gap-2');
    echo html_writer::link($quizviewurl, '👁 ' . s(get_string('quizgen_open_quiz', 'local_aitutor')), [
        'class' => 'btn btn-primary font-weight-bold',
    ]);
    echo html_writer::link($reportsurl, '📊 ' . s(get_string('quizgen_open_reports', 'local_aitutor')), [
        'class' => 'btn btn-outline-primary font-weight-bold',
    ]);
    echo html_writer::link($pageurl, '➕ ' . s(get_string('quizgen_create_another', 'local_aitutor')), [
        'class' => 'btn btn-outline-secondary',
    ]);
    echo html_writer::end_div();
    echo html_writer::end_div();
} else if ($step === 'review') {
    echo html_writer::start_tag('form', [
        'method' => 'post',
        'action' => $pageurl->out(false),
        'id' => 'local-aitutor-quizgen-publish-form',
    ]);
    echo html_writer::empty_tag('input', ['type' => 'hidden', 'name' => 'sesskey', 'value' => sesskey()]);
    echo html_writer::empty_tag('input', ['type' => 'hidden', 'name' => 'action', 'value' => 'publish']);

    echo html_writer::start_div('aitutor-quizgen-card p-4 mb-4');
    echo html_writer::tag('h4', '1. ' . s(get_string('quizgen_settings_heading', 'local_aitutor')), [
        'class' => 'h5 font-weight-bold mb-3',
    ]);

    echo html_writer::start_div('row');
    echo html_writer::start_div('col-md-6 mb-3');
    echo html_writer::tag('label', s(get_string('quizgen_field_name', 'local_aitutor')), [
        'for' => 'id_quiz_name',
        'class' => 'font-weight-bold',
    ]);
    echo html_writer::empty_tag('input', [
        'type' => 'text',
        'id' => 'id_quiz_name',
        'name' => 'quiz_name',
        'value' => $quizname,
        'required' => 'required',
        'maxlength' => '255',
        'class' => 'form-control',
    ]);
    echo html_writer::end_div();

    echo html_writer::start_div('col-md-6 mb-3');
    echo html_writer::tag('label', s(get_string('quizgen_field_mode', 'local_aitutor')), [
        'for' => 'id_quiz_mode',
        'class' => 'font-weight-bold',
    ]);
    echo html_writer::select(
        [
            'exam' => get_string('quizgen_mode_exam_short', 'local_aitutor'),
            'practice' => get_string('quizgen_mode_practice_short', 'local_aitutor'),
        ],
        'quiz_mode',
        $mode,
        false,
        ['id' => 'id_quiz_mode', 'class' => 'form-control custom-select']
    );
    echo html_writer::end_div();
    echo html_writer::end_div();

    echo html_writer::start_div('row');
    echo html_writer::start_div('col-md-6 mb-3');
    echo html_writer::tag('label', s(get_string('quizgen_field_section', 'local_aitutor')), [
        'for' => 'id_quiz_section',
        'class' => 'font-weight-bold',
    ]);
    echo html_writer::select($sections, 'quiz_section', $sectionno, false, [
        'id' => 'id_quiz_section',
        'class' => 'form-control custom-select',
    ]);
    echo html_writer::end_div();

    echo html_writer::start_div('col-md-3 mb-3');
    echo html_writer::tag('label', s(get_string('quizgen_field_timelimit', 'local_aitutor')), [
        'for' => 'id_timelimit_minutes',
        'class' => 'font-weight-bold',
    ]);
    echo html_writer::empty_tag('input', [
        'type' => 'number',
        'id' => 'id_timelimit_minutes',
        'name' => 'timelimit_minutes',
        'value' => (string) $timelimit,
        'min' => '0',
        'max' => '240',
        'class' => 'form-control',
    ]);
    echo html_writer::end_div();

    echo html_writer::start_div('col-md-3 mb-3');
    echo html_writer::tag('label', s(get_string('quizgen_field_attempts', 'local_aitutor')), [
        'for' => 'id_max_attempts',
        'class' => 'font-weight-bold',
    ]);
    echo html_writer::empty_tag('input', [
        'type' => 'number',
        'id' => 'id_max_attempts',
        'name' => 'max_attempts',
        'value' => (string) $attempts,
        'min' => '0',
        'max' => '20',
        'class' => 'form-control',
    ]);
    echo html_writer::end_div();
    echo html_writer::end_div();
    echo html_writer::end_div();

    $kcoptions = ['' => get_string('quizgen_kc_none', 'local_aitutor')];
    foreach ($kcs as $kc) {
        $kcoptions[$kc['code']] = $kc['code'] . ' — ' . $kc['name'];
    }
    $typeoptions = [
        'mcq' => get_string('quizgen_qtype_mcq', 'local_aitutor'),
        'numeric' => get_string('quizgen_qtype_numeric', 'local_aitutor'),
        'short' => get_string('quizgen_qtype_short', 'local_aitutor'),
        'essay' => get_string('quizgen_qtype_essay', 'local_aitutor'),
    ];
    $diffoptions = [
        'easy' => get_string('quizgen_diff_easy', 'local_aitutor'),
        'medium' => get_string('quizgen_diff_medium', 'local_aitutor'),
        'hard' => get_string('quizgen_diff_hard', 'local_aitutor'),
    ];

    echo html_writer::start_div('d-flex flex-wrap justify-content-between align-items-center mb-3 gap-2');
    echo html_writer::tag(
        'h4',
        '2. ' . s(get_string('quizgen_review_heading', 'local_aitutor', count($draftquestions))),
        ['class' => 'h5 font-weight-bold mb-0']
    );
    echo html_writer::tag('button', '➕ ' . s(get_string('quizgen_add_question', 'local_aitutor')), [
        'type' => 'button',
        'id' => 'local-aitutor-add-question-btn',
        'class' => 'btn btn-outline-primary btn-sm font-weight-bold',
    ]);
    echo html_writer::end_div();

    echo html_writer::start_div('', ['id' => 'local-aitutor-questions-list']);
    foreach ($draftquestions as $idx => $q) {
        $qnum = $idx + 1;
        $qtype = in_array($q['type'], ['mcq', 'numeric', 'short', 'essay'], true) ? $q['type'] : 'mcq';
        $previewhtml = format_text(
            teacher_quiz_creator::to_mathjax_html($q['stem']),
            FORMAT_HTML,
            ['context' => $context, 'noclean' => false]
        );

        echo html_writer::start_div('aitutor-quizgen-qcard p-3 mb-3', [
            'data-region' => 'quizgen-qcard',
            'data-index' => (string) $idx,
        ]);

        echo html_writer::start_div('d-flex flex-wrap justify-content-between align-items-center mb-2 gap-2');
        $chkattrs = [
            'type' => 'checkbox',
            'name' => "questions[{$idx}][include]",
            'value' => '1',
            'id' => "id_q_{$idx}_inc",
            'class' => 'mr-2',
        ];
        if (!empty($q['include'])) {
            $chkattrs['checked'] = 'checked';
        }
        echo html_writer::div(
            html_writer::empty_tag('input', $chkattrs)
            . html_writer::tag(
                'label',
                s(get_string('quizgen_question_num', 'local_aitutor', $qnum)),
                ['for' => "id_q_{$idx}_inc", 'class' => 'font-weight-bold mb-0 h6']
            ),
            'd-flex align-items-center'
        );

        echo html_writer::start_div('d-flex flex-wrap gap-2 align-items-center');
        echo html_writer::select($typeoptions, "questions[{$idx}][type]", $qtype, false, [
            'class' => 'form-control form-control-sm custom-select aitutor-qtype-select',
            'style' => 'width:auto;',
        ]);
        echo html_writer::select($diffoptions, "questions[{$idx}][difficulty]", $q['difficulty'], false, [
            'class' => 'form-control form-control-sm custom-select',
            'style' => 'width:auto;',
        ]);
        echo html_writer::end_div();
        echo html_writer::end_div();

        if (trim($q['stem']) !== '') {
            echo html_writer::div($previewhtml, 'aitutor-quizgen-preview mb-2');
        }

        echo html_writer::start_div('mb-2');
        echo html_writer::tag('label', s(get_string('quizgen_field_stem', 'local_aitutor')), [
            'class' => 'small font-weight-bold text-muted mb-1',
        ]);
        echo html_writer::tag('textarea', s($q['stem']), [
            'name' => "questions[{$idx}][stem]",
            'rows' => '3',
            'class' => 'form-control',
        ]);
        echo html_writer::end_div();

        $mcqattrs = ['class' => 'row aitutor-qsection-mcq'];
        if ($qtype !== 'mcq') {
            $mcqattrs['hidden'] = 'hidden';
        }
        echo html_writer::start_div('', $mcqattrs);
        echo html_writer::start_div('row w-100 mx-0');
        foreach (['A', 'B', 'C', 'D'] as $ckey) {
            echo html_writer::start_div('col-md-6 mb-2');
            echo html_writer::tag('label', s($ckey . '.'), ['class' => 'small font-weight-bold mb-1']);
            echo html_writer::empty_tag('input', [
                'type' => 'text',
                'name' => "questions[{$idx}][choice_{$ckey}]",
                'value' => $q['choices'][$ckey] ?? '',
                'class' => 'form-control form-control-sm',
            ]);
            echo html_writer::end_div();
        }
        echo html_writer::end_div();
        echo html_writer::end_div();

        echo html_writer::start_div('row mt-1');
        $answrapattrs = ['class' => 'col-md-4 mb-2 aitutor-qsection-answer'];
        if ($qtype === 'essay') {
            $answrapattrs['hidden'] = 'hidden';
        }
        echo html_writer::start_div('', $answrapattrs);
        echo html_writer::tag('label', s(get_string('quizgen_field_answer', 'local_aitutor')), [
            'class' => 'small font-weight-bold mb-1',
        ]);
        echo html_writer::empty_tag('input', [
            'type' => 'text',
            'name' => "questions[{$idx}][answer]",
            'value' => $q['answer'],
            'class' => 'form-control form-control-sm',
            'placeholder' => 'A / B / C / D / -3.5',
        ]);
        echo html_writer::end_div();

        $tolwrapattrs = ['class' => 'col-md-3 mb-2 aitutor-qsection-tolerance'];
        if ($qtype !== 'numeric') {
            $tolwrapattrs['hidden'] = 'hidden';
        }
        echo html_writer::start_div('', $tolwrapattrs);
        echo html_writer::tag('label', s(get_string('quizgen_field_tolerance', 'local_aitutor')), [
            'class' => 'small font-weight-bold mb-1',
        ]);
        echo html_writer::empty_tag('input', [
            'type' => 'text',
            'name' => "questions[{$idx}][tolerance]",
            'value' => $q['tolerance'],
            'class' => 'form-control form-control-sm',
        ]);
        echo html_writer::end_div();

        echo html_writer::start_div('col-md-5 mb-2');
        echo html_writer::tag('label', s(get_string('quizgen_field_kc', 'local_aitutor')), [
            'class' => 'small font-weight-bold mb-1',
        ]);
        echo html_writer::select($kcoptions, "questions[{$idx}][kc_code]", $q['kc_code'], false, [
            'class' => 'form-control form-control-sm custom-select',
        ]);
        echo html_writer::end_div();
        echo html_writer::end_div();

        echo html_writer::start_div('mb-1');
        echo html_writer::tag('label', s(get_string('quizgen_field_solution', 'local_aitutor')), [
            'class' => 'small font-weight-bold text-muted mb-1',
        ]);
        echo html_writer::tag('textarea', s($q['solution']), [
            'name' => "questions[{$idx}][solution]",
            'rows' => '2',
            'class' => 'form-control form-control-sm',
        ]);
        echo html_writer::end_div();

        echo html_writer::end_div();
    }
    echo html_writer::end_div();

    echo html_writer::start_div('d-flex flex-wrap gap-2 mt-3 mb-5');
    echo html_writer::tag('button', '✅ ' . s(get_string('quizgen_btn_publish', 'local_aitutor')), [
        'type' => 'submit',
        'class' => 'btn btn-success btn-lg font-weight-bold',
    ]);
    echo html_writer::link($pageurl, s(get_string('quizgen_btn_reupload', 'local_aitutor')), [
        'class' => 'btn btn-outline-secondary btn-lg',
    ]);
    echo html_writer::end_div();
    echo html_writer::end_tag('form');
} else {
    echo html_writer::start_tag('form', [
        'method' => 'post',
        'action' => $pageurl->out(false),
        'enctype' => 'multipart/form-data',
        'id' => 'local-aitutor-quizgen-upload-form',
        'class' => 'aitutor-quizgen-card p-4 mb-4',
    ]);
    echo html_writer::empty_tag('input', ['type' => 'hidden', 'name' => 'sesskey', 'value' => sesskey()]);
    echo html_writer::empty_tag('input', ['type' => 'hidden', 'name' => 'action', 'value' => 'extract']);

    echo html_writer::start_div('mb-4');
    echo html_writer::tag('label', '1. ' . s(get_string('quizgen_field_mode', 'local_aitutor')), [
        'class' => 'font-weight-bold h6 d-block mb-2',
    ]);
    echo html_writer::start_div('row');

    $examchecked = $mode === 'exam' ? ['checked' => 'checked'] : [];
    echo html_writer::start_div('col-md-6 mb-2');
    echo html_writer::start_tag('label', ['class' => 'aitutor-mode-option d-block p-3 mb-0']);
    echo html_writer::empty_tag('input', [
        'type' => 'radio',
        'name' => 'quiz_mode',
        'value' => 'exam',
        'class' => 'mr-2 aitutor-mode-radio',
    ] + $examchecked);
    echo html_writer::tag('strong', '🏆 ' . s(get_string('quizgen_mode_exam_title', 'local_aitutor')));
    echo html_writer::tag('div', s(get_string('quizgen_mode_exam_desc', 'local_aitutor')), [
        'class' => 'small text-muted mt-1',
    ]);
    echo html_writer::end_tag('label');
    echo html_writer::end_div();

    $pracchecked = $mode === 'practice' ? ['checked' => 'checked'] : [];
    echo html_writer::start_div('col-md-6 mb-2');
    echo html_writer::start_tag('label', ['class' => 'aitutor-mode-option d-block p-3 mb-0']);
    echo html_writer::empty_tag('input', [
        'type' => 'radio',
        'name' => 'quiz_mode',
        'value' => 'practice',
        'class' => 'mr-2 aitutor-mode-radio',
    ] + $pracchecked);
    echo html_writer::tag('strong', '📘 ' . s(get_string('quizgen_mode_practice_title', 'local_aitutor')));
    echo html_writer::tag('div', s(get_string('quizgen_mode_practice_desc', 'local_aitutor')), [
        'class' => 'small text-muted mt-1',
    ]);
    echo html_writer::end_tag('label');
    echo html_writer::end_div();
    echo html_writer::end_div();
    echo html_writer::end_div();

    echo html_writer::start_div('row');
    echo html_writer::start_div('col-md-6 mb-3');
    echo html_writer::tag('label', '2. ' . s(get_string('quizgen_field_file', 'local_aitutor')), [
        'for' => 'id_worksheet_file',
        'class' => 'font-weight-bold',
    ]);
    echo html_writer::empty_tag('input', [
        'type' => 'file',
        'id' => 'id_worksheet_file',
        'name' => 'worksheet_file',
        'accept' => '.pdf,.docx,.txt,.md',
        'class' => 'form-control',
    ]);
    echo html_writer::tag('div', s(get_string('quizgen_file_help', 'local_aitutor')), [
        'class' => 'small text-muted mt-1',
    ]);
    echo html_writer::end_div();

    echo html_writer::start_div('col-md-6 mb-3');
    echo html_writer::tag('label', '3. ' . s(get_string('quizgen_field_name', 'local_aitutor')), [
        'for' => 'id_upload_quiz_name',
        'class' => 'font-weight-bold',
    ]);
    echo html_writer::empty_tag('input', [
        'type' => 'text',
        'id' => 'id_upload_quiz_name',
        'name' => 'quiz_name',
        'value' => $quizname,
        'maxlength' => '255',
        'class' => 'form-control',
        'placeholder' => get_string('quizgen_name_placeholder', 'local_aitutor'),
    ]);
    echo html_writer::end_div();
    echo html_writer::end_div();

    echo html_writer::start_div('row');
    echo html_writer::start_div('col-md-6 mb-3');
    echo html_writer::tag('label', s(get_string('quizgen_field_section', 'local_aitutor')), [
        'for' => 'id_upload_section',
        'class' => 'font-weight-bold',
    ]);
    echo html_writer::select($sections, 'quiz_section', $sectionno, false, [
        'id' => 'id_upload_section',
        'class' => 'form-control custom-select',
    ]);
    echo html_writer::end_div();

    echo html_writer::start_div('col-md-3 mb-3');
    echo html_writer::tag('label', s(get_string('quizgen_field_timelimit', 'local_aitutor')), [
        'for' => 'id_upload_timelimit',
        'class' => 'font-weight-bold',
    ]);
    echo html_writer::empty_tag('input', [
        'type' => 'number',
        'id' => 'id_upload_timelimit',
        'name' => 'timelimit_minutes',
        'value' => (string) $timelimit,
        'min' => '0',
        'max' => '240',
        'class' => 'form-control',
    ]);
    echo html_writer::end_div();

    echo html_writer::start_div('col-md-3 mb-3');
    echo html_writer::tag('label', s(get_string('quizgen_field_attempts', 'local_aitutor')), [
        'for' => 'id_upload_attempts',
        'class' => 'font-weight-bold',
    ]);
    echo html_writer::empty_tag('input', [
        'type' => 'number',
        'id' => 'id_upload_attempts',
        'name' => 'max_attempts',
        'value' => (string) $attempts,
        'min' => '0',
        'max' => '20',
        'class' => 'form-control',
    ]);
    echo html_writer::end_div();
    echo html_writer::end_div();

    echo html_writer::start_div('mb-3');
    echo html_writer::tag('label', s(get_string('quizgen_field_paste', 'local_aitutor')), [
        'for' => 'id_pasted_text',
        'class' => 'font-weight-bold',
    ]);
    echo html_writer::tag('textarea', s($pastedtext), [
        'id' => 'id_pasted_text',
        'name' => 'pasted_text',
        'rows' => '4',
        'class' => 'form-control',
        'placeholder' => get_string('quizgen_paste_placeholder', 'local_aitutor'),
    ]);
    echo html_writer::end_div();

    echo html_writer::start_div('mb-3');
    echo html_writer::tag('label', s(get_string('quizgen_field_note', 'local_aitutor')), [
        'for' => 'id_teacher_note',
        'class' => 'font-weight-bold',
    ]);
    echo html_writer::empty_tag('input', [
        'type' => 'text',
        'id' => 'id_teacher_note',
        'name' => 'teacher_note',
        'value' => $teachernote,
        'maxlength' => '500',
        'class' => 'form-control',
        'placeholder' => get_string('quizgen_note_placeholder', 'local_aitutor'),
    ]);
    echo html_writer::end_div();

    echo html_writer::start_div('d-flex flex-wrap align-items-center gap-3 mt-3');
    echo html_writer::tag('button', '🤖 ' . s(get_string('quizgen_btn_extract', 'local_aitutor')), [
        'type' => 'submit',
        'id' => 'local-aitutor-extract-btn',
        'class' => 'btn btn-primary btn-lg font-weight-bold',
    ]);
    echo html_writer::tag('span', '⏳ ' . s(get_string('quizgen_extracting_wait', 'local_aitutor')), [
        'id' => 'local-aitutor-extract-spinner',
        'class' => 'text-primary font-weight-bold',
        'hidden' => 'hidden',
    ]);
    echo html_writer::end_div();

    echo html_writer::end_tag('form');
}

echo html_writer::end_div();
echo $OUTPUT->footer();
