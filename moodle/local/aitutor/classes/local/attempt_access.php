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
 * Shared quiz attempt scope and solution approval checks.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

namespace local_aitutor\local;

use core_tag_tag;
use invalid_parameter_exception;
use mod_quiz\quiz_attempt;
use moodle_exception;
use qtype_essay_question;
use question_attempt;
use question_utils;

/**
 * Scope quiz attempt reads and recognise exported solution approvals.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
final class attempt_access {
    /**
     * Check attempt ownership, course module and slot before reading the question.
     *
     * @param int $attemptid Quiz attempt ID.
     * @param int $slot Question slot.
     * @param int $userid Expected attempt owner.
     * @param int $cmid Expected quiz course module, or zero for the legacy basic detail request.
     * @return quiz_attempt Scoped attempt.
     */
    public static function verify(int $attemptid, int $slot, int $userid, int $cmid): quiz_attempt {
        global $CFG;
        require_once($CFG->dirroot . '/mod/quiz/locallib.php');

        if ($attemptid <= 0 || $slot <= 0 || $userid <= 0 || $cmid < 0) {
            throw new invalid_parameter_exception('Invalid attempt, slot, user, or course module.');
        }
        $attempt = quiz_attempt::create($attemptid);
        if ((int) $attempt->get_userid() !== $userid) {
            throw new moodle_exception('error_attempt_not_owned', 'local_aitutor');
        }
        if ($cmid > 0 && $cmid !== (int) $attempt->get_cmid()) {
            throw new moodle_exception('error_tutor_scope', 'local_aitutor');
        }
        if (!in_array($slot, array_map('intval', $attempt->get_slots()), true)) {
            throw new invalid_parameter_exception('Invalid question slot for attempt.');
        }
        return $attempt;
    }

    /**
     * Return approved feedback for an imported question or native feedback in a finished review.
     *
     * @param question_attempt $qa Verified question attempt.
     * @param bool $allowlocalfeedback Whether to allow feedback authored directly in Moodle.
     * @param bool $allowgraderinfo Whether the private guard may read an approved essay reference.
     * @return string|null Plain text feedback, if allowed and present.
     */
    public static function solution(
        question_attempt $qa,
        bool $allowlocalfeedback = false,
        bool $allowgraderinfo = false,
    ): ?string {
        $question = $qa->get_question();
        $tags = core_tag_tag::get_item_tags_array('core_question', 'question', $qa->get_question_id());
        $approved = in_array('lms_solution_approved', $tags, true);
        if (!$approved) {
            if (!$allowlocalfeedback) {
                return null;
            }
            foreach ($tags as $tag) {
                if (str_starts_with($tag, 'lms_qid:')) {
                    return null;
                }
            }
        }
        $feedback = trim((string) ($question->generalfeedback ?? ''));
        $format = $question->generalfeedbackformat ?? FORMAT_HTML;
        if ($approved && $allowgraderinfo && $question instanceof qtype_essay_question) {
            $graderinfo = trim((string) $question->graderinfo);
            if ($graderinfo !== '') {
                $feedback = $graderinfo;
                $format = $question->graderinfoformat ?? FORMAT_HTML;
            }
        }
        $plain = trim(question_utils::to_plain_text($feedback, $format));
        return $plain !== '' ? $plain : null;
    }
}
