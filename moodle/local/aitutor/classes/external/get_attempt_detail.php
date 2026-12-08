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
 * External function local_aitutor_get_attempt_detail.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

namespace local_aitutor\external;

use context_system;
use core_external\external_api;
use core_external\external_function_parameters;
use core_external\external_multiple_structure;
use core_external\external_single_structure;
use core_external\external_value;
use invalid_parameter_exception;
use mod_quiz\quiz_attempt;
use moodle_exception;
use question_attempt;
use question_utils;

/**
 * Read-only web service returning a question slot inside a student's quiz attempt.
 *
 * Enforces a hard PHP-layer guardrail: correct_answer and solution are always null
 * whenever attempt_state is anything other than finished.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
class get_attempt_detail extends external_api {
    /**
     * Define input parameters for get_attempt_detail.
     *
     * @return external_function_parameters Parameter specification.
     */
    public static function execute_parameters(): external_function_parameters {
        return new external_function_parameters([
            'attemptid' => new external_value(PARAM_INT, 'Quiz attempt ID'),
            'slot' => new external_value(PARAM_INT, 'Question slot number within the attempt'),
            'userid' => new external_value(PARAM_INT, 'Expected owner user ID of the attempt'),
        ]);
    }

    /**
     * Retrieve question attempt details while enforcing attempt ownership and answer hiding.
     *
     * @param int $attemptid Quiz attempt ID.
     * @param int $slot Question slot number (1-based).
     * @param int $userid User ID that must own the attempt.
     * @return array Question attempt detail payload.
     */
    public static function execute(int $attemptid, int $slot, int $userid): array {
        global $CFG;
        require_once($CFG->dirroot . '/mod/quiz/locallib.php');

        $params = self::validate_parameters(self::execute_parameters(), [
            'attemptid' => $attemptid,
            'slot' => $slot,
            'userid' => $userid,
        ]);

        $systemcontext = context_system::instance();
        self::validate_context($systemcontext);
        require_capability('local/aitutor:manage', $systemcontext);

        if ($params['attemptid'] <= 0 || $params['slot'] <= 0 || $params['userid'] <= 0) {
            throw new invalid_parameter_exception('Invalid attemptid, slot, or userid.');
        }

        $attemptobj = quiz_attempt::create($params['attemptid']);
        if ((int) $attemptobj->get_userid() !== (int) $params['userid']) {
            throw new moodle_exception('error_attempt_not_owned', 'local_aitutor');
        }

        $slots = array_map('intval', $attemptobj->get_slots());
        if (!in_array((int) $params['slot'], $slots, true)) {
            throw new invalid_parameter_exception('Invalid question slot for attempt.');
        }

        $attemptstate = (string) $attemptobj->get_state();
        $qa = $attemptobj->get_question_attempt((int) $params['slot']);
        $question = $qa->get_question();

        $questionsummary = $qa->get_question_summary();
        if ($questionsummary !== null && $questionsummary !== '') {
            $questiontext = (string) $questionsummary;
        } else {
            $rawstem = (string) ($question->questiontext ?? '');
            $stemformat = $question->questiontextformat ?? FORMAT_HTML;
            $questiontext = trim(question_utils::to_plain_text($rawstem, $stemformat));
        }

        $responsesummary = $qa->get_response_summary();
        if ($responsesummary === null || $responsesummary === '') {
            $qtdata = $qa->get_last_qt_data();
            if (!empty($qtdata) && method_exists($question, 'summarise_response')) {
                $responsesummary = $question->summarise_response($qtdata);
            }
        }
        $studentresponse = (string) ($responsesummary ?? '');

        $attemptscount = self::count_slot_attempts($qa);
        $kccodes = self::get_question_kc_codes(
            (int) $attemptobj->get_courseid(),
            (int) $qa->get_question_id()
        );

        $correctanswer = null;
        $solution = null;
        if ($attemptstate === quiz_attempt::FINISHED) {
            $rightanswer = $qa->get_right_answer_summary();
            if ($rightanswer !== null && $rightanswer !== '') {
                $correctanswer = (string) $rightanswer;
            }

            $generalfeedback = (string) ($question->generalfeedback ?? '');
            if (trim($generalfeedback) !== '') {
                $feedbackformat = $question->generalfeedbackformat ?? FORMAT_HTML;
                $plainfeedback = trim(question_utils::to_plain_text($generalfeedback, $feedbackformat));
                if ($plainfeedback !== '') {
                    $solution = $plainfeedback;
                }
            }
        }

        return [
            'attempt_state' => $attemptstate,
            'question_text' => $questiontext,
            'student_response' => $studentresponse,
            'attempts_count' => $attemptscount,
            'kc_codes' => $kccodes,
            'correct_answer' => $correctanswer,
            'solution' => $solution,
        ];
    }

    /**
     * Define return structure for get_attempt_detail.
     *
     * @return external_single_structure Return specification.
     */
    public static function execute_returns(): external_single_structure {
        return new external_single_structure([
            'attempt_state' => new external_value(
                PARAM_ALPHANUMEXT,
                'Quiz attempt state',
                VALUE_REQUIRED,
                null,
                NULL_NOT_ALLOWED
            ),
            'question_text' => new external_value(
                PARAM_RAW,
                'Question text summary',
                VALUE_REQUIRED,
                null,
                NULL_NOT_ALLOWED
            ),
            'student_response' => new external_value(
                PARAM_RAW,
                'Student response summary',
                VALUE_REQUIRED,
                null,
                NULL_NOT_ALLOWED
            ),
            'attempts_count' => new external_value(
                PARAM_INT,
                'Number of student response attempts on the slot',
                VALUE_REQUIRED,
                null,
                NULL_NOT_ALLOWED
            ),
            'kc_codes' => new external_multiple_structure(
                new external_value(
                    PARAM_TEXT,
                    'Knowledge component code',
                    VALUE_REQUIRED,
                    null,
                    NULL_NOT_ALLOWED
                ),
                'Knowledge component codes mapped to the question'
            ),
            'correct_answer' => new external_value(
                PARAM_RAW,
                'Correct answer summary when attempt_state is finished, otherwise null',
                VALUE_REQUIRED,
                null,
                NULL_ALLOWED
            ),
            'solution' => new external_value(
                PARAM_RAW,
                'Worked solution when attempt_state is finished, otherwise null',
                VALUE_REQUIRED,
                null,
                NULL_ALLOWED
            ),
        ]);
    }

    /**
     * Count student response submissions or saved answers on a question attempt.
     *
     * @param question_attempt $qa Question attempt object.
     * @return int Number of recorded response tries on this slot.
     */
    private static function count_slot_attempts(question_attempt $qa): int {
        $attemptscount = 0;
        foreach ($qa->get_step_iterator() as $stepindex => $step) {
            if ($stepindex === 0) {
                continue;
            }
            if ($step->has_behaviour_var('submit')) {
                $attemptscount++;
                continue;
            }
            $hasstudentvar = false;
            foreach (array_keys($step->get_qt_data()) as $varname) {
                if ($varname !== '' && $varname[0] !== '_') {
                    $hasstudentvar = true;
                    break;
                }
            }
            if ($hasstudentvar) {
                $attemptscount++;
            }
        }
        return $attemptscount;
    }

    /**
     * Load ordered knowledge component codes linked to a question in the course.
     *
     * @param int $courseid Course ID.
     * @param int $questionid Question ID.
     * @return array List of KC code strings.
     */
    private static function get_question_kc_codes(int $courseid, int $questionid): array {
        global $DB;

        $sql = "SELECT kc.id, kc.code
                  FROM {local_aitutor_kc_question} kq
                  JOIN {local_aitutor_kc} kc ON kc.id = kq.kcid
                 WHERE kq.questionid = :questionid
                   AND kc.courseid = :courseid
              ORDER BY kc.sortorder ASC, kc.code ASC, kc.id ASC";
        $records = $DB->get_records_sql($sql, [
            'questionid' => $questionid,
            'courseid' => $courseid,
        ]);

        $kccodes = [];
        foreach ($records as $record) {
            $code = (string) $record->code;
            if (!in_array($code, $kccodes, true)) {
                $kccodes[] = $code;
            }
        }
        return $kccodes;
    }
}
