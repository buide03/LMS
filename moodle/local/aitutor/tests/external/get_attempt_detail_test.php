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
 * Tests for the get_attempt_detail external function.
 *
 * @package    local_aitutor
 * @category   test
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

namespace local_aitutor\external;

use context_system;
use core_external\external_api;
use core_tag_tag;
use mod_quiz\quiz_attempt;

defined('MOODLE_INTERNAL') || die();

global $CFG;
require_once($CFG->dirroot . '/mod/quiz/locallib.php');

/**
 * Tests for {@see \local_aitutor\external\get_attempt_detail}.
 *
 * The central guardrail (G3): correct_answer and solution must be null unless
 * the attempt is finished.
 *
 * @package    local_aitutor
 * @category   test
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 * @covers     \local_aitutor\external\get_attempt_detail
 */
final class get_attempt_detail_test extends \advanced_testcase {
    /** @var string Correct answer of the synthetic question. */
    private const RIGHT = 'frog';

    /** @var string Worked solution text of the synthetic question. */
    private const SOLUTION = 'Because a frog is an amphibian.';

    /**
     * Create a course, a student, and an in-progress attempt on a one-question quiz.
     *
     * @param bool $usejudge Whether the export marked the question for semantic checking.
     * @return array Fixture: course, student, question, attemptid.
     */
    private function create_fixture(bool $usejudge = false): array {
        $generator = $this->getDataGenerator();
        $course = $generator->create_course();
        $student = $generator->create_and_enrol($course, 'student');

        $quizgenerator = $generator->get_plugin_generator('mod_quiz');
        $quiz = $quizgenerator->create_instance([
            'course' => $course->id,
            'grade' => 100.0,
            'sumgrades' => 1.0,
        ]);

        $qgen = $generator->get_plugin_generator('core_question');
        $category = $qgen->create_question_category();
        $question = $qgen->create_question('shortanswer', 'frogtoad', [
            'category' => $category->id,
            'questiontext' => ['text' => 'Name an amphibian that croaks.', 'format' => FORMAT_PLAIN],
            'generalfeedback' => ['text' => self::SOLUTION, 'format' => FORMAT_PLAIN],
        ]);
        if ($usejudge) {
            core_tag_tag::set_item_tags(
                'core_question',
                'question',
                $question->id,
                \context::instance_by_id($category->contextid),
                ['lms_leak_judge']
            );
        }
        quiz_add_quiz_question($question->id, $quiz);

        $this->setUser($student);
        $attempt = $quizgenerator->create_attempt($quiz->id, $student->id);
        $this->setAdminUser();

        return [$course, $student, $question, (int) $attempt->id];
    }

    /**
     * Submit an answer into slot 1 without finishing the attempt.
     *
     * @param int $attemptid Attempt id.
     * @param int $userid Attempt owner.
     * @param string $answer Student's answer text.
     */
    private function save_answer(int $attemptid, int $userid, string $answer): void {
        $quizgenerator = $this->getDataGenerator()->get_plugin_generator('mod_quiz');
        $this->setUser($userid);
        $quizgenerator->submit_responses($attemptid, [1 => $answer], false, false);
        $this->setAdminUser();
    }

    /**
     * Finish the attempt.
     *
     * @param int $attemptid Attempt id.
     */
    private function finish(int $attemptid): void {
        $attemptobj = quiz_attempt::create($attemptid);
        $attemptobj->process_finish(time(), false);
    }

    /**
     * Call the web service function and validate the return structure like Moodle does.
     *
     * @param int $attemptid Attempt id.
     * @param int $slot Slot.
     * @param int $userid User id claimed as owner.
     * @return array Cleaned return value.
     */
    private function call(int $attemptid, int $slot, int $userid): array {
        $result = get_attempt_detail::execute($attemptid, $slot, $userid);
        return external_api::clean_returnvalue(get_attempt_detail::execute_returns(), $result);
    }

    /**
     * REQUIRED: no answer or solution is returned while the attempt is in progress.
     */
    public function test_inprogress_hides_answer_and_solution(): void {
        $this->resetAfterTest();
        $this->setAdminUser();
        [, $student, , $attemptid] = $this->create_fixture();
        $this->save_answer($attemptid, (int) $student->id, 'toad');

        $generator = $this->getDataGenerator();
        $serviceuser = $generator->create_user();
        $servicerole = $generator->create_role();
        $systemcontext = context_system::instance();
        assign_capability('local/aitutor:manage', CAP_ALLOW, $servicerole, $systemcontext->id);
        role_assign($servicerole, $serviceuser->id, $systemcontext->id);
        $this->setUser($serviceuser);

        $result = $this->call($attemptid, 1, (int) $student->id);

        $this->assertSame('inprogress', $result['attempt_state']);
        $this->assertNull($result['correct_answer']);
        $this->assertNull($result['solution']);
        $this->assertStringContainsString('toad', $result['student_response']);
        $this->assertStringContainsString('amphibian', $result['question_text']);
        $this->assertSame(1, $result['attempts_count']);

        // Nothing in the serialised payload may carry the answer or the worked solution.
        $encoded = json_encode($result);
        $this->assertStringNotContainsStringIgnoringCase(self::RIGHT, $encoded);
        $this->assertStringNotContainsString(self::SOLUTION, $encoded);
    }

    /**
     * The guardrail also holds before the student has answered anything.
     */
    public function test_inprogress_without_response_hides_answer(): void {
        $this->resetAfterTest();
        $this->setAdminUser();
        [, $student, , $attemptid] = $this->create_fixture();

        $result = $this->call($attemptid, 1, (int) $student->id);

        $this->assertSame('inprogress', $result['attempt_state']);
        $this->assertSame('', $result['student_response']);
        $this->assertSame(0, $result['attempts_count']);
        $this->assertNull($result['correct_answer']);
        $this->assertNull($result['solution']);
    }

    /**
     * The privileged reply check returns a boolean while the answer remains hidden.
     */
    public function test_reply_check_normalises_text_for_the_verified_slot(): void {
        $this->resetAfterTest();
        [, $student, , $attemptid] = $this->create_fixture();
        $cmid = (int) quiz_attempt::create($attemptid)->get_cmid();
        $detail = get_attempt_detail::execute($attemptid, 1, (int) $student->id, $cmid, 'Try **ＦＲＯＧ**.');
        $detail = external_api::clean_returnvalue(get_attempt_detail::execute_returns(), $detail);
        $this->assertTrue($detail['answer_leak']);
        $this->assertNull($detail['correct_answer']);
        $this->assertNull($detail['solution']);

        $safe = get_attempt_detail::execute($attemptid, 1, (int) $student->id, $cmid, 'What sound does it make?');
        $this->assertFalse($safe['answer_leak']);
    }

    /**
     * A short answer marked for semantic checking delegates to G4.
     */
    public function test_marked_short_answer_requests_semantic_check(): void {
        $this->resetAfterTest();
        [, $student, , $attemptid] = $this->create_fixture(true);
        $cmid = (int) quiz_attempt::create($attemptid)->get_cmid();
        $result = get_attempt_detail::execute($attemptid, 1, (int) $student->id, $cmid, 'A toad is an amphibian.');
        $this->assertNull($result['answer_leak']);
    }

    /**
     * The owner cannot use an attempt from a different quiz activity.
     */
    public function test_rejects_attempt_from_another_activity(): void {
        $this->resetAfterTest();
        [, $student, , $attemptid] = $this->create_fixture();
        $cmid = (int) quiz_attempt::create($attemptid)->get_cmid();
        $this->expectException(\moodle_exception::class);
        $this->expectExceptionMessage(get_string('error_tutor_scope', 'local_aitutor'));
        get_attempt_detail::execute($attemptid, 1, (int) $student->id, $cmid + 1);
    }

    /**
     * The guardrail holds for every state other than finished.
     *
     * @dataProvider unfinished_state_provider
     * @param string $state Quiz attempt state written directly to the database.
     */
    public function test_non_finished_states_hide_answer(string $state): void {
        global $DB;
        $this->resetAfterTest();
        $this->setAdminUser();
        [, $student, , $attemptid] = $this->create_fixture();
        $this->save_answer($attemptid, (int) $student->id, 'toad');
        $DB->set_field('quiz_attempts', 'state', $state, ['id' => $attemptid]);

        $result = $this->call($attemptid, 1, (int) $student->id);

        $this->assertSame($state, $result['attempt_state']);
        $this->assertNull($result['correct_answer']);
        $this->assertNull($result['solution']);
    }

    /**
     * States that are not "finished".
     *
     * @return array Test cases.
     */
    public static function unfinished_state_provider(): array {
        return [
            'overdue' => ['overdue'],
            'abandoned' => ['abandoned'],
        ];
    }

    /**
     * Once finished, the correct answer and solution are returned.
     */
    public function test_finished_returns_answer_and_solution(): void {
        $this->resetAfterTest();
        $this->setAdminUser();
        [, $student, , $attemptid] = $this->create_fixture();
        $this->save_answer($attemptid, (int) $student->id, 'toad');
        $this->finish($attemptid);

        $result = $this->call($attemptid, 1, (int) $student->id);

        $this->assertSame('finished', $result['attempt_state']);
        $this->assertStringContainsString(self::RIGHT, $result['correct_answer']);
        $this->assertSame(self::SOLUTION, $result['solution']);
        $this->assertStringContainsString('toad', $result['student_response']);
        $this->assertGreaterThanOrEqual(1, $result['attempts_count']);
    }

    /**
     * A user who does not own the attempt is rejected, even for a finished attempt.
     */
    public function test_rejects_non_owner(): void {
        $this->resetAfterTest();
        $this->setAdminUser();
        [$course, $student, , $attemptid] = $this->create_fixture();
        $other = $this->getDataGenerator()->create_and_enrol($course, 'student');

        try {
            get_attempt_detail::execute($attemptid, 1, (int) $other->id);
            $this->fail('A non-owner userid must be rejected.');
        } catch (\moodle_exception $e) {
            $this->assertSame('error_attempt_not_owned', $e->errorcode);
        }

        $this->finish($attemptid);
        try {
            get_attempt_detail::execute($attemptid, 1, (int) $other->id);
            $this->fail('A non-owner userid must be rejected after finish too.');
        } catch (\moodle_exception $e) {
            $this->assertSame('error_attempt_not_owned', $e->errorcode);
        }

        // The real owner still works.
        $result = $this->call($attemptid, 1, (int) $student->id);
        $this->assertSame('finished', $result['attempt_state']);
    }

    /**
     * An unknown slot is an invalid parameter.
     */
    public function test_rejects_invalid_slot(): void {
        $this->resetAfterTest();
        $this->setAdminUser();
        [, $student, , $attemptid] = $this->create_fixture();

        $this->expectException(\invalid_parameter_exception::class);
        get_attempt_detail::execute($attemptid, 5, (int) $student->id);
    }

    /**
     * Non-positive identifiers are rejected.
     */
    public function test_rejects_non_positive_ids(): void {
        $this->resetAfterTest();
        $this->setAdminUser();
        $this->expectException(\invalid_parameter_exception::class);
        get_attempt_detail::execute(0, 1, 2);
    }

    /**
     * Callers without the manage capability (for example students) are denied.
     */
    public function test_requires_manage_capability(): void {
        $this->resetAfterTest();
        $this->setAdminUser();
        [, $student, , $attemptid] = $this->create_fixture();
        $this->setUser($student);

        $this->expectException(\required_capability_exception::class);
        get_attempt_detail::execute($attemptid, 1, (int) $student->id);
    }

    /**
     * Knowledge component codes mapped to the question are returned in sort order.
     */
    public function test_returns_kc_codes(): void {
        global $DB;
        $this->resetAfterTest();
        $this->setAdminUser();
        [$course, $student, $question, $attemptid] = $this->create_fixture();

        $kc2 = $DB->insert_record('local_aitutor_kc', (object) [
            'courseid' => $course->id, 'code' => 'G7.C1.L1.K2', 'name' => 'Second',
            'description' => null, 'lessonid' => 'toan7.C1.L1', 'sortorder' => 2,
        ]);
        $kc1 = $DB->insert_record('local_aitutor_kc', (object) [
            'courseid' => $course->id, 'code' => 'G7.C1.L1.K1', 'name' => 'First',
            'description' => null, 'lessonid' => 'toan7.C1.L1', 'sortorder' => 1,
        ]);
        $DB->insert_record('local_aitutor_kc_question', (object) ['kcid' => $kc2, 'questionid' => $question->id]);
        $DB->insert_record('local_aitutor_kc_question', (object) ['kcid' => $kc1, 'questionid' => $question->id]);

        $result = $this->call($attemptid, 1, (int) $student->id);

        $this->assertSame(['G7.C1.L1.K1', 'G7.C1.L1.K2'], $result['kc_codes']);
    }
}
