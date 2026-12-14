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

namespace local_aitutor;

use core\task\manager;
use local_aitutor\local\question_kcs;
use local_aitutor\task\publish_quiz_attempt;
use mod_quiz\event\attempt_submitted;
use question_engine;

/**
 * Queue mastery outcomes from completed Moodle quiz attempts.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
final class observer {
    /**
     * Collect the final grade per mapped slot without including text or answers.
     *
     * @param attempt_submitted $event Moodle quiz submission event.
     */
    public static function quiz_attempt_submitted(attempt_submitted $event): void {
        if (!get_config('local_aitutor', 'enabled')) {
            return;
        }

        $attempt = $event->get_record_snapshot('quiz_attempts', $event->objectid);
        if ($attempt->preview || !$attempt->timefinish) {
            return;
        }

        $quba = question_engine::load_questions_usage_by_activity($attempt->uniqueid);
        $questions = [];
        foreach ($quba->get_slots() as $slot) {
            $qa = $quba->get_question_attempt($slot);
            if (!$qa->get_state()->is_graded() || $qa->get_max_mark() <= 0) {
                continue;
            }
            $codes = question_kcs::for_question($event->courseid, $qa->get_question()->id);
            if ($codes) {
                $questions[] = [
                    'slot' => (int) $slot,
                    'kc_codes' => $codes,
                    'correct' => $qa->get_fraction() >= 1.0 - 0.0000001,
                ];
            }
        }
        if (!$questions) {
            return;
        }

        $task = new publish_quiz_attempt();
        $task->set_custom_data([
            'attempt_id' => (int) $attempt->id,
            'userid' => (int) $attempt->userid,
            'courseid' => (int) $event->courseid,
            'submitted_at' => gmdate(DATE_ATOM, $attempt->timefinish),
            'questions' => $questions,
        ]);
        manager::queue_adhoc_task($task, true);
    }
}
