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
 * AI-assisted worksheet/exam extraction client and Moodle Quiz publisher for course teachers.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    https://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

namespace local_aitutor\local;

use context_course;
use core\lock\lock_config;
use core_text;
use curl;
use DOMDocument;
use InvalidArgumentException;
use local_aitutor\local\import\question_importer;
use moodle_exception;
use RuntimeException;
use stdClass;
use Throwable;

/**
 * Extract questions from uploaded PDF/DOCX/text files via the Agent and publish course Quizzes.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    https://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
final class teacher_quiz_creator {
    /** @var string Domain-separated HMAC prefix shared with Agent /quiz/extract. */
    private const SIGNATURE_PREFIX = "aitutor:quiz_extract:v1\n";

    /** @var int Maximum uploaded worksheet size in bytes (15 MB). */
    public const MAX_FILE_BYTES = 15728640;

    /**
     * Check whether the current user may create AI-generated quizzes in this course.
     *
     * @param context_course $context Course context.
     * @return bool Whether quiz creation is permitted.
     */
    public static function can_create(context_course $context): bool {
        if (!has_capability('local/aitutor:createquiz', $context)) {
            return false;
        }
        return is_enrolled($context, null, '', true) || has_capability('moodle/course:view', $context);
    }

    /**
     * Enforce quiz creation permissions for the current user.
     *
     * @param context_course $context Course context.
     */
    public static function require_create(context_course $context): void {
        require_capability('local/aitutor:createquiz', $context);
        if (!self::can_create($context)) {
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
     * Resolve the internal Agent endpoint for worksheet/exam extraction.
     *
     * @return string|null Full endpoint URL, or null when unconfigured.
     */
    public static function configured_endpoint(): ?string {
        $baseurl = rtrim(trim((string) (
            getenv('AITUTOR_AGENT_INTERNAL_URL') ?: get_config('local_aitutor', 'agent_url')
        )), '/');
        return $baseurl === '' ? null : $baseurl . '/quiz/extract';
    }

    /**
     * Return course KC options for prompt grounding and teacher dropdown selection.
     *
     * @param int $courseid Course ID.
     * @return array Ordered list of KC code and localized name pairs.
     */
    public static function course_kcs(int $courseid): array {
        global $DB;

        $records = $DB->get_records('local_aitutor_kc', ['courseid' => $courseid], 'sortorder ASC, code ASC');
        $items = [];
        foreach ($records as $rec) {
            $items[] = [
                'id' => (int) $rec->id,
                'code' => (string) $rec->code,
                'name' => (string) $rec->name,
            ];
        }
        return $items;
    }

    /**
     * Return selectable target sections for placing a newly created quiz in the course.
     *
     * @param int $courseid Course ID.
     * @return array Map of section number (or -1 for end-of-course assessment section) to label.
     */
    public static function course_sections(int $courseid): array {
        global $DB;

        $options = [
            -1 => get_string('quizgen_section_exam_end', 'local_aitutor'),
        ];
        $sections = $DB->get_records(
            'course_sections',
            ['course' => $courseid, 'component' => null],
            'section ASC',
            'id, section, name'
        );
        foreach ($sections as $sec) {
            $num = (int) $sec->section;
            $rawname = trim((string) ($sec->name ?? ''));
            if ($rawname !== '') {
                $label = format_string($rawname);
            } else if ($num === 0) {
                $label = get_string('general');
            } else {
                $label = get_string('topic') . ' ' . $num;
            }
            $options[$num] = $label;
        }
        return $options;
    }

    /**
     * Request AI question extraction from the FastAPI Agent service.
     *
     * @param int $courseid Course ID.
     * @param int $userid Teacher user ID.
     * @param string|null $filename Original uploaded filename, if any.
     * @param string|null $rawbytes Raw uploaded file bytes, if any.
     * @param string $pastedtext Optional pasted worksheet text.
     * @param string $note Optional teacher scope instructions.
     * @param callable|null $transport Optional HTTP transport override for unit tests.
     * @return array Decoded draft with suggested_title and questions list.
     */
    public static function extract_from_agent(
        int $courseid,
        int $userid,
        ?string $filename,
        ?string $rawbytes,
        string $pastedtext = '',
        string $note = '',
        ?callable $transport = null
    ): array {
        global $CFG;
        require_once($CFG->libdir . '/filelib.php');

        $hasfile = $rawbytes !== null && $rawbytes !== '';
        $hastext = trim($pastedtext) !== '';
        if (!$hasfile && !$hastext) {
            throw new InvalidArgumentException(get_string('quizgen_err_empty_input', 'local_aitutor'));
        }
        if ($hasfile && strlen($rawbytes) > self::MAX_FILE_BYTES) {
            throw new InvalidArgumentException(get_string('quizgen_err_file_too_large', 'local_aitutor'));
        }

        $kcs = array_map(
            static fn(array $item): array => ['code' => $item['code'], 'name' => $item['name']],
            self::course_kcs($courseid)
        );
        $payload = [
            'courseid' => $courseid,
            'userid' => $userid,
            'timestamp' => time(),
            'filename' => $hasfile ? (string) $filename : null,
            'file_b64' => $hasfile ? base64_encode($rawbytes) : null,
            'pasted_text' => $hastext ? trim($pastedtext) : null,
            'teacher_note' => trim($note) !== '' ? trim($note) : null,
            'course_kcs' => $kcs,
        ];
        $body = json_encode($payload, JSON_UNESCAPED_UNICODE | JSON_THROW_ON_ERROR);

        if ($transport !== null) {
            [$status, $raw] = $transport($body);
        } else {
            $secret = (string) get_config('local_aitutor', 'jwt_secret');
            $url = self::configured_endpoint();
            if ($secret === '' || $url === null) {
                throw new RuntimeException(get_string('quizgen_err_agent_unconfigured', 'local_aitutor'));
            }
            $client = new curl(['ignoresecurity' => true]);
            $client->setHeader([
                'Content-Type: application/json',
                'X-AITutor-Signature: ' . self::signature($body, $secret),
            ]);
            $raw = $client->post($url, $body, [
                'CURLOPT_CONNECTTIMEOUT' => 5,
                'CURLOPT_TIMEOUT' => 180,
                'CURLOPT_FOLLOWLOCATION' => false,
            ]);
            $status = (int) ($client->get_info()['http_code'] ?? 0);
            if ((string) $client->error !== '' || !is_string($raw)) {
                throw new RuntimeException(get_string('quizgen_err_agent_unreachable', 'local_aitutor'));
            }
        }

        $decoded = is_string($raw) ? json_decode($raw, true) : null;
        if ($status !== 200) {
            $detail = is_array($decoded) && isset($decoded['detail']) && is_string($decoded['detail'])
                ? $decoded['detail']
                : get_string('quizgen_err_agent_failed', 'local_aitutor');
            throw new RuntimeException($detail);
        }
        if (
            !is_array($decoded)
            || !isset($decoded['questions'])
            || !is_array($decoded['questions'])
            || !$decoded['questions']
        ) {
            throw new RuntimeException(get_string('quizgen_err_no_questions', 'local_aitutor'));
        }

        return [
            'suggested_title' => trim((string) ($decoded['suggested_title'] ?? '')),
            'questions' => $decoded['questions'],
        ];
    }

    /**
     * Convert Markdown/LaTeX math delimiters ($...$, $$...$$) into safe MathJax HTML.
     *
     * @param string $text Raw question or choice text.
     * @return string Escaped HTML preserving MathJax delimiters.
     */
    public static function to_mathjax_html(string $text): string {
        $text = str_replace(["\r\n", "\r"], "\n", trim($text));
        if ($text === '') {
            return '';
        }
        $pattern = '/\$\$(.+?)\$\$|\$([^\$\n]+?)\$|\\\\\((.+?)\\\\\)|\\\\\[(.+?)\\\\\]/s';
        $parts = [];
        $offset = 0;
        if (preg_match_all($pattern, $text, $matches, PREG_OFFSET_CAPTURE)) {
            foreach ($matches[0] as $idx => $full) {
                $start = $full[1];
                if ($start > $offset) {
                    $prose = htmlspecialchars(substr($text, $offset, $start - $offset), ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
                    $parts[] = str_replace("\n", "<br />\n", $prose);
                }
                if ($matches[1][$idx][1] !== -1) {
                    $inner = $matches[1][$idx][0];
                    $math = '\[' . $inner . '\]';
                } else if ($matches[2][$idx][1] !== -1) {
                    $inner = $matches[2][$idx][0];
                    $math = '\(' . $inner . '\)';
                } else {
                    $math = $full[0];
                }
                $parts[] = htmlspecialchars($math, ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
                $offset = $start + strlen($full[0]);
            }
        }
        if ($offset < strlen($text)) {
            $prose = htmlspecialchars(substr($text, $offset), ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
            $parts[] = str_replace("\n", "<br />\n", $prose);
        }
        return implode('', $parts);
    }

    /**
     * Build a single Moodle Question XML fragment from a validated teacher-reviewed question item.
     *
     * @param string $qid Unique LMS question identifier.
     * @param array $item Question fields (type, stem, choices, answer, tolerance, solution, kc_code, difficulty).
     * @return string Moodle XML <question> element string.
     */
    public static function build_question_xml(string $qid, array $item): string {
        $type = (string) ($item['type'] ?? 'mcq');
        $qtypes = [
            'mcq' => 'multichoice',
            'numeric' => 'numerical',
            'short' => 'shortanswer',
            'essay' => 'essay',
        ];
        if (!isset($qtypes[$type])) {
            throw new InvalidArgumentException(get_string('quizgen_err_invalid_qtype', 'local_aitutor'));
        }

        $stem = trim((string) ($item['stem'] ?? ''));
        if ($stem === '') {
            throw new InvalidArgumentException(get_string('quizgen_err_empty_stem', 'local_aitutor'));
        }
        $solution = trim((string) ($item['solution'] ?? ''));
        $difficulty = in_array($item['difficulty'] ?? '', ['easy', 'medium', 'hard'], true)
            ? (string) $item['difficulty']
            : 'medium';
        $kccode = trim((string) ($item['kc_code'] ?? ''));

        $dom = new DOMDocument('1.0', 'UTF-8');
        $qnode = $dom->createElement('question');
        $qnode->setAttribute('type', $qtypes[$type]);
        $dom->appendChild($qnode);

        $namenode = $dom->createElement('name');
        $namenode->appendChild($dom->createElement('text', $qid));
        $qnode->appendChild($namenode);

        $qtext = $dom->createElement('questiontext');
        $qtext->setAttribute('format', 'html');
        $qtextval = $dom->createElement('text');
        $qtextval->appendChild($dom->createTextNode(self::to_mathjax_html($stem)));
        $qtext->appendChild($qtextval);
        $qnode->appendChild($qtext);

        if ($type !== 'essay') {
            $fb = $dom->createElement('generalfeedback');
            $fb->setAttribute('format', 'html');
            $fbval = $dom->createElement('text');
            $fbval->appendChild($dom->createTextNode(self::to_mathjax_html($solution)));
            $fb->appendChild($fbval);
            $qnode->appendChild($fb);
        }

        $qnode->appendChild($dom->createElement('idnumber', $qid));
        $qnode->appendChild($dom->createElement('defaultgrade', '1'));
        $qnode->appendChild($dom->createElement('penalty', '0.3333333'));

        $rawanswer = trim((string) ($item['answer'] ?? ''));
        if ($type === 'mcq') {
            $rawchoices = is_array($item['choices'] ?? null) ? $item['choices'] : [];
            $validchoices = [];
            foreach (['A', 'B', 'C', 'D'] as $ckey) {
                $ctext = trim((string) ($rawchoices[$ckey] ?? ''));
                if ($ctext !== '') {
                    $validchoices[$ckey] = $ctext;
                }
            }
            if (count($validchoices) < 2) {
                throw new InvalidArgumentException(get_string('quizgen_err_mcq_choices', 'local_aitutor'));
            }
            $anskey = strtoupper(trim($rawanswer, " .)"));
            if (!isset($validchoices[$anskey])) {
                throw new InvalidArgumentException(get_string('quizgen_err_mcq_answer', 'local_aitutor'));
            }
            $qnode->appendChild($dom->createElement('single', 'true'));
            $qnode->appendChild($dom->createElement('shuffleanswers', 'true'));
            $qnode->appendChild($dom->createElement('answernumbering', 'ABCD'));
            foreach ($validchoices as $ckey => $ctext) {
                $ans = $dom->createElement('answer');
                $ans->setAttribute('fraction', $ckey === $anskey ? '100' : '0');
                $ans->setAttribute('format', 'html');
                $atext = $dom->createElement('text');
                $atext->appendChild($dom->createTextNode(self::to_mathjax_html($ctext)));
                $ans->appendChild($atext);
                $qnode->appendChild($ans);
            }
        } else if ($type === 'numeric') {
            $normalized = str_replace(',', '.', $rawanswer);
            if ($normalized === '' || !is_numeric($normalized)) {
                throw new InvalidArgumentException(get_string('quizgen_err_numeric_answer', 'local_aitutor'));
            }
            $tolraw = str_replace(',', '.', trim((string) ($item['tolerance'] ?? '0')));
            $tol = ($tolraw !== '' && is_numeric($tolraw) && (float) $tolraw >= 0.0)
                ? (string) (float) $tolraw
                : '0';
            $ans = $dom->createElement('answer');
            $ans->setAttribute('fraction', '100');
            $ans->setAttribute('format', 'moodle_auto_format');
            $ans->appendChild($dom->createElement('text', (string) (float) $normalized));
            $ans->appendChild($dom->createElement('tolerance', $tol));
            $qnode->appendChild($ans);
        } else if ($type === 'short') {
            if ($rawanswer === '') {
                throw new InvalidArgumentException(get_string('quizgen_err_short_answer', 'local_aitutor'));
            }
            $qnode->appendChild($dom->createElement('usecase', '0'));
            $variants = [$rawanswer];
            if (preg_match('/^\s*-?\d+[.,]\d+\s*$/', $rawanswer)) {
                $variants[] = str_replace(',', '.', $rawanswer);
                $variants[] = str_replace('.', ',', $rawanswer);
            }
            foreach (array_values(array_unique($variants)) as $variant) {
                $ans = $dom->createElement('answer');
                $ans->setAttribute('fraction', '100');
                $ans->setAttribute('format', 'plain_text');
                $atext = $dom->createElement('text');
                $atext->appendChild($dom->createTextNode($variant));
                $ans->appendChild($atext);
                $qnode->appendChild($ans);
            }
        } else {
            $qnode->appendChild($dom->createElement('responseformat', 'editor'));
            $qnode->appendChild($dom->createElement('responserequired', '1'));
            $qnode->appendChild($dom->createElement('responsefieldlines', '10'));
            $qnode->appendChild($dom->createElement('attachments', '1'));
            $qnode->appendChild($dom->createElement('attachmentsrequired', '0'));
            $gi = $dom->createElement('graderinfo');
            $gi->setAttribute('format', 'html');
            $gival = $dom->createElement('text');
            $gival->appendChild($dom->createTextNode(self::to_mathjax_html($solution)));
            $gi->appendChild($gival);
            $qnode->appendChild($gi);
        }

        $tagsnode = $dom->createElement('tags');
        $tags = [];
        if ($kccode !== '') {
            $tags[] = 'kc:' . $kccode;
        }
        $tags[] = 'lms_qid:' . $qid;
        $tags[] = 'lms_difficulty:' . $difficulty;
        if ($solution !== '') {
            $tags[] = 'lms_solution_approved';
        }
        if (in_array($type, ['short', 'numeric'], true)) {
            $tags[] = 'lms_leak_judge';
        }
        foreach (array_values(array_unique($tags)) as $tagval) {
            $tagel = $dom->createElement('tag');
            $tagtxt = $dom->createElement('text');
            $tagtxt->appendChild($dom->createTextNode($tagval));
            $tagel->appendChild($tagtxt);
            $tagsnode->appendChild($tagel);
        }
        $qnode->appendChild($tagsnode);

        return (string) $dom->saveXML($qnode);
    }

    /**
     * Import reviewed questions into the course bank and create a ready-to-take Moodle Quiz.
     *
     * @param int $courseid Course ID.
     * @param array $spec Quiz name, mode ('exam'|'practice'), section, timelimit_minutes, attempts, questions.
     * @return array Created cmid, quizid, question_count, mode, and name.
     */
    public static function publish_quiz(int $courseid, array $spec): array {
        global $CFG, $DB;

        require_once($CFG->dirroot . '/course/lib.php');
        require_once($CFG->dirroot . '/course/modlib.php');
        require_once($CFG->dirroot . '/mod/quiz/lib.php');
        require_once($CFG->dirroot . '/mod/quiz/locallib.php');

        $course = $DB->get_record('course', ['id' => $courseid]);
        $name = trim((string) ($spec['name'] ?? ''));
        if (!$course || $courseid === (int) SITEID || $name === '' || core_text::strlen($name) > 255) {
            throw new InvalidArgumentException(get_string('quizgen_err_invalid_name', 'local_aitutor'));
        }
        $context = context_course::instance($courseid);
        self::require_create($context);
        $mode = in_array($spec['mode'] ?? '', ['exam', 'practice'], true) ? (string) $spec['mode'] : 'exam';
        $timelimitmin = max(0, min(240, (int) ($spec['timelimit_minutes'] ?? 0)));
        $attempts = max(0, min(20, (int) ($spec['attempts'] ?? ($mode === 'exam' ? 1 : 0))));
        $sectionno = (int) ($spec['section'] ?? -1);

        $rawquestions = is_array($spec['questions'] ?? null) ? $spec['questions'] : [];
        $included = [];
        foreach ($rawquestions as $q) {
            if (!empty($q['include'])) {
                $included[] = $q;
            }
        }
        if (!$included) {
            throw new InvalidArgumentException(get_string('quizgen_err_none_selected', 'local_aitutor'));
        }

        $knownkcs = [];
        foreach ($DB->get_records('local_aitutor_kc', ['courseid' => $courseid], '', 'id, code') as $kcrec) {
            $knownkcs[(string) $kcrec->code] = (int) $kcrec->id;
        }

        $slug = 'aiq_' . date('Ymd_His') . '_' . substr(bin2hex(random_bytes(3)), 0, 6);
        $xmlquestions = [];
        $questionkcs = [];
        foreach ($included as $idx => $qitem) {
            $kccode = trim((string) ($qitem['kc_code'] ?? ''));
            if (!isset($knownkcs[$kccode])) {
                $kccode = '';
            }
            $qitem['kc_code'] = $kccode;
            $qid = sprintf('%s.Q%02d', $slug, $idx + 1);
            $xml = self::build_question_xml($qid, $qitem);
            $xmlquestions[$qid] = [
                'xml' => $xml,
                'sourcehash' => hash('sha256', $xml),
            ];
            $questionkcs[$qid] = $kccode !== '' ? [$knownkcs[$kccode]] : [];
        }

        $lock = lock_config::get_lock_factory('local_aitutor_import')->get_lock("course:{$courseid}", 10);
        if (!$lock) {
            throw new RuntimeException(get_string('quizgen_err_course_locked', 'local_aitutor'));
        }

        try {
            $ownstransaction = !$DB->is_transaction_started();
            $transaction = $DB->start_delegated_transaction();
            try {
                $section = self::resolve_target_section($course, $sectionno);
                self::ensure_question_categories($context, 'ai_uploads', $slug);
                $imported = question_importer::import($course, 'ai_uploads', $slug, $xmlquestions);

                foreach ($imported as $qid => $qver) {
                    $qdbid = (int) $qver->questionid;
                    foreach ($questionkcs[$qid] ?? [] as $kcid) {
                        if (!$DB->record_exists('local_aitutor_kc_question', ['kcid' => $kcid, 'questionid' => $qdbid])) {
                            $DB->insert_record('local_aitutor_kc_question', [
                                'kcid' => $kcid,
                                'questionid' => $qdbid,
                            ]);
                        }
                    }
                }

                $quizmoduleid = (int) $DB->get_field('modules', 'id', ['name' => 'quiz'], MUST_EXIST);
                $isexam = $mode === 'exam';
                $reviewafter = $isexam ? 0 : 1;
                $moduleinfo = (object) [
                    'modulename' => 'quiz',
                    'module' => $quizmoduleid,
                    'course' => $courseid,
                    'section' => (int) $section->section,
                    'visible' => 1,
                    'visibleoncoursepage' => 1,
                    'name' => $name,
                    'cmidnumber' => 'aitutor-' . $slug,
                    'introeditor' => [
                        'text' => '',
                        'format' => FORMAT_HTML,
                        'itemid' => 0,
                    ],
                    'preferredbehaviour' => 'deferredfeedback',
                    'attempts' => $attempts,
                    'timeopen' => 0,
                    'timeclose' => 0,
                    'timelimit' => $timelimitmin * 60,
                    'grade' => 10,
                    'sumgrades' => 0,
                    'decimalpoints' => 2,
                    'questiondecimalpoints' => -1,
                    'grademethod' => QUIZ_GRADEHIGHEST,
                    'overduehandling' => 'autosubmit',
                    'graceperiod' => 0,
                    'navmethod' => 'free',
                    'canredoquestions' => 0,
                    'attemptonlast' => 0,
                    'showuserpicture' => 0,
                    'showblocks' => 0,
                    'completion' => 0,
                    'completionattemptsexhausted' => 0,
                    'completionminattempts' => 0,
                    'allowofflineattempts' => 0,
                    'quizpassword' => '',
                    'subnet' => '',
                    'browsersecurity' => '',
                    'questionsperpage' => 1,
                    'shuffleanswers' => 1,
                    'attemptduring' => 1,
                    'attemptimmediately' => 1,
                    'attemptopen' => 1,
                    'attemptclosed' => 1,
                    'correctnessduring' => 0,
                    'correctnessimmediately' => 1,
                    'correctnessopen' => 1,
                    'correctnessclosed' => 1,
                    'marksduring' => 0,
                    'marksimmediately' => 1,
                    'marksopen' => 1,
                    'marksclosed' => 1,
                    'specificfeedbackduring' => 0,
                    'specificfeedbackimmediately' => $reviewafter,
                    'specificfeedbackopen' => $reviewafter,
                    'specificfeedbackclosed' => 1,
                    'generalfeedbackduring' => 0,
                    'generalfeedbackimmediately' => $reviewafter,
                    'generalfeedbackopen' => $reviewafter,
                    'generalfeedbackclosed' => 1,
                    'rightanswerduring' => 0,
                    'rightanswerimmediately' => $reviewafter,
                    'rightansweropen' => $reviewafter,
                    'rightanswerclosed' => 1,
                    'overallfeedbackimmediately' => 1,
                    'overallfeedbackopen' => 1,
                    'overallfeedbackclosed' => 1,
                ];

                $created = add_moduleinfo($moduleinfo, $course, null);
                $cmid = (int) $created->coursemodule;
                $quizid = (int) $created->instance;

                question_importer::sync_quiz($quizid, $imported);
                $quiz = $DB->get_record('quiz', ['id' => $quizid], '*', MUST_EXIST);
                quiz_grade_item_update($quiz);

                if ($isexam) {
                    $DB->insert_record('local_aitutor_exam', [
                        'cmid' => $cmid,
                        'courseid' => $courseid,
                        'created' => time(),
                    ]);
                } else {
                    $lessonid = self::resolve_section_lesson_id($courseid, (int) $section->id) ?? ('ai-upload.' . $slug);
                    $DB->insert_record('local_aitutor_lesson_map', [
                        'courseid' => $courseid,
                        'cmid' => $cmid,
                        'lessonid' => $lessonid,
                        'anchor' => '',
                        'title' => $name,
                    ]);
                }

                $transaction->allow_commit();
            } catch (Throwable $error) {
                try {
                    if (!$transaction->is_disposed() && $DB->is_transaction_started()) {
                        $transaction->rollback($error);
                    }
                } finally {
                    if ($ownstransaction && $DB->is_transaction_started()) {
                        abort_all_db_transactions();
                    }
                    rebuild_course_cache($courseid, true);
                }
                throw $error;
            }

            rebuild_course_cache($courseid, true);
            return [
                'cmid' => $cmid,
                'quizid' => $quizid,
                'question_count' => count($imported),
                'mode' => $mode,
                'name' => $name,
            ];
        } finally {
            $lock->release();
        }
    }

    /**
     * Ensure the course question bank hierarchy exists for AI-uploaded quizzes.
     *
     * @param context_course $context Course context.
     * @param string $parentname Top-level upload category name.
     * @param string $childname Quiz-specific category name.
     */
    private static function ensure_question_categories(
        context_course $context,
        string $parentname,
        string $childname
    ): void {
        global $CFG;
        require_once($CFG->libdir . '/questionlib.php');

        $root = question_get_top_category($context->id, true);
        $parent = self::ensure_category($context, (int) $root->id, $parentname);
        self::ensure_category($context, (int) $parent->id, $childname);
    }

    /**
     * Match or insert a single question category under a parent category.
     *
     * @param context_course $context Course context.
     * @param int $parentid Parent question category ID.
     * @param string $name Category name.
     * @return stdClass Question category record.
     */
    private static function ensure_category(context_course $context, int $parentid, string $name): stdClass {
        global $DB;

        $conditions = ['contextid' => $context->id, 'parent' => $parentid, 'name' => $name];
        $existing = $DB->get_record('question_categories', $conditions);
        if ($existing) {
            return $existing;
        }
        $maxsort = (int) $DB->get_field_sql(
            'SELECT COALESCE(MAX(sortorder), 0) FROM {question_categories} WHERE contextid = ? AND parent = ?',
            [$context->id, $parentid]
        );
        $record = (object) [
            'name' => $name,
            'contextid' => $context->id,
            'info' => '',
            'infoformat' => FORMAT_HTML,
            'stamp' => make_unique_id_code(),
            'parent' => $parentid,
            'sortorder' => $maxsort + 1,
            'idnumber' => null,
        ];
        $record->id = (int) $DB->insert_record('question_categories', $record);
        return $record;
    }

    /**
     * Resolve an existing course section or create/reuse the end-of-course exam section.
     *
     * @param stdClass $course Course record.
     * @param int $sectionno Requested section number, or -1 for end-of-course assessment section.
     * @return stdClass Course section record.
     */
    private static function resolve_target_section(stdClass $course, int $sectionno): stdClass {
        global $DB;

        if ($sectionno >= 0) {
            $existing = $DB->get_record('course_sections', [
                'course' => $course->id,
                'section' => $sectionno,
                'component' => null,
            ]);
            if ($existing) {
                return $existing;
            }
        }

        $sectionname = get_string_manager()->get_string('exam_section', 'local_aitutor', null, 'vi');
        $sections = $DB->get_records(
            'course_sections',
            ['course' => $course->id, 'name' => $sectionname, 'component' => null],
            'id ASC',
            '*',
            0,
            1
        );
        $section = reset($sections);
        if (!$section) {
            $section = course_create_section($course);
            course_update_section($course, $section, ['name' => $sectionname]);
        }
        rebuild_course_cache($course->id, true);
        return $section;
    }

    /**
     * Find an existing lesson ID mapped to a Book in the same course section, if any.
     *
     * @param int $courseid Course ID.
     * @param int $sectionid Course section DB ID.
     * @return string|null Mapped lesson identifier or null.
     */
    private static function resolve_section_lesson_id(int $courseid, int $sectionid): ?string {
        global $DB;

        $sql = "SELECT lm.lessonid
                  FROM {local_aitutor_lesson_map} lm
                  JOIN {course_modules} cm ON cm.id = lm.cmid
                  JOIN {modules} m ON m.id = cm.module
                 WHERE lm.courseid = :courseid AND cm.section = :sectionid
                   AND lm.anchor = :root AND m.name = 'book'
              ORDER BY lm.id ASC";
        $records = $DB->get_records_sql($sql, ['courseid' => $courseid, 'sectionid' => $sectionid, 'root' => ''], 0, 1);
        $first = reset($records);
        return $first ? (string) $first->lessonid : null;
    }
}
