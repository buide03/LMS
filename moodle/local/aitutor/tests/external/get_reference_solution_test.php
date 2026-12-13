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
 * Tests for the get_reference_solution external function.
 *
 * @package    local_aitutor
 * @category   test
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

namespace local_aitutor\external;

use context;
use context_system;
use core_external\external_api;
use core_tag_tag;
use invalid_parameter_exception;
use moodle_exception;
use required_capability_exception;

defined('MOODLE_INTERNAL') || die();

global $CFG;
require_once($CFG->dirroot . '/mod/quiz/locallib.php');

/**
 * Access and approval tests for the output guard's reference lookup.
 *
 * @package    local_aitutor
 * @category   test
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 * @covers     \local_aitutor\external\get_reference_solution
 */
final class get_reference_solution_test extends \advanced_testcase {
    /** @var string Synthetic solution in the essay's grading information. */
    private const SOLUTION = 'Group the first two and last two terms.';

    /**
     * Create an essay attempt and a system user with the service role.
     *
     * @param bool $approved Whether to add the approval tag.
     * @param bool $listed Whether to authorise the user for the restricted service.
     * @param bool $legacyfeedback Whether the solution is stored as general feedback.
     * @return int[] Quiz attempt ID, student ID, and quiz course module ID.
     */
    private function create_fixture(bool $approved, bool $listed = true, bool $legacyfeedback = false): array {
        global $DB;
        $this->resetAfterTest();
        $this->setAdminUser();
        $generator = $this->getDataGenerator();
        $course = $generator->create_course();
        $student = $generator->create_and_enrol($course, 'student');
        $quizgenerator = $generator->get_plugin_generator('mod_quiz');
        $quiz = $quizgenerator->create_instance(['course' => $course->id, 'sumgrades' => 1, 'grade' => 10]);
        $qgen = $generator->get_plugin_generator('core_question');
        $category = $qgen->create_question_category();
        $question = $qgen->create_question('essay', null, [
            'category' => $category->id,
            'questiontext' => ['text' => 'Prove that four consecutive integers have an even sum.', 'format' => FORMAT_PLAIN],
            'generalfeedback' => ['text' => $legacyfeedback ? self::SOLUTION : '', 'format' => FORMAT_PLAIN],
            'graderinfo' => ['text' => $legacyfeedback ? '' : self::SOLUTION, 'format' => FORMAT_PLAIN],
        ]);
        $tags = ['lms_qid:lesson-1.Q001'];
        if ($approved) {
            $tags[] = 'lms_solution_approved';
        }
        core_tag_tag::set_item_tags(
            'core_question',
            'question',
            $question->id,
            context::instance_by_id($category->contextid),
            $tags
        );
        quiz_add_quiz_question($question->id, $quiz);
        $this->setUser($student);
        $attempt = $quizgenerator->create_attempt($quiz->id, $student->id);

        $this->setAdminUser();
        $account = $generator->create_user();
        $role = $generator->create_role();
        $context = context_system::instance();
        assign_capability('local/aitutor:manage', CAP_ALLOW, $role, $context->id);
        role_assign($role, $account->id, $context->id);
        if ($listed) {
            $service = $DB->get_record('external_services', ['shortname' => 'local_aitutor_service'], '*', MUST_EXIST);
            $DB->insert_record('external_services_users', (object) [
                'externalserviceid' => $service->id,
                'userid' => $account->id,
                'timecreated' => time(),
            ]);
        }
        $this->setUser($account);
        return [(int) $attempt->id, (int) $student->id, (int) $quiz->cmid];
    }

    /**
     * An approved essay reference goes to the guard while the normal detail hides it.
     */
    public function test_returns_approved_reference_for_inprogress_essay(): void {
        [$attemptid, $userid, $cmid] = $this->create_fixture(true);
        $result = get_reference_solution::execute($attemptid, 1, $userid, $cmid);
        $result = external_api::clean_returnvalue(get_reference_solution::execute_returns(), $result);
        $this->assertSame(self::SOLUTION, $result['solution']);
        $detail = get_attempt_detail::execute($attemptid, 1, $userid, $cmid, 'Try pairing terms.');
        $this->assertNull($detail['answer_leak']);
        $this->assertNull($detail['solution']);
    }

    /**
     * The guard also reads approved general feedback from earlier exports.
     */
    public function test_returns_approved_legacy_feedback(): void {
        [$attemptid, $userid, $cmid] = $this->create_fixture(true, legacyfeedback: true);
        $this->assertSame(self::SOLUTION, get_reference_solution::execute($attemptid, 1, $userid, $cmid)['solution']);
    }

    /**
     * Grading information without the approval tag cannot be used by the guard.
     */
    public function test_hides_unapproved_graderinfo(): void {
        [$attemptid, $userid, $cmid] = $this->create_fixture(false);
        $this->assertNull(get_reference_solution::execute($attemptid, 1, $userid, $cmid)['solution']);
    }

    /**
     * Learners cannot fetch the reference even for their own attempt.
     */
    public function test_rejects_student(): void {
        [$attemptid, $userid, $cmid] = $this->create_fixture(true);
        $this->setUser($userid);
        $this->expectException(required_capability_exception::class);
        get_reference_solution::execute($attemptid, 1, $userid, $cmid);
    }

    /**
     * The management capability alone does not authorise access.
     */
    public function test_rejects_unlisted_service_user(): void {
        [$attemptid, $userid, $cmid] = $this->create_fixture(true, false);
        $this->expectException(moodle_exception::class);
        $this->expectExceptionMessage(get_string('error_tutor_scope', 'local_aitutor'));
        get_reference_solution::execute($attemptid, 1, $userid, $cmid);
    }

    /**
     * The service may only read the question for the claimed learner.
     */
    public function test_rejects_non_owner(): void {
        [$attemptid, $userid, $cmid] = $this->create_fixture(true);
        $this->expectException(moodle_exception::class);
        $this->expectExceptionMessage(get_string('error_attempt_not_owned', 'local_aitutor'));
        get_reference_solution::execute($attemptid, 1, $userid + 1, $cmid);
    }

    /**
     * An attempt from another quiz cannot be used to get its reference.
     */
    public function test_rejects_wrong_module(): void {
        [$attemptid, $userid, $cmid] = $this->create_fixture(true);
        $this->expectException(moodle_exception::class);
        $this->expectExceptionMessage(get_string('error_tutor_scope', 'local_aitutor'));
        get_reference_solution::execute($attemptid, 1, $userid, $cmid + 1);
    }

    /**
     * The slot must be present in the verified quiz attempt.
     */
    public function test_rejects_unknown_slot(): void {
        [$attemptid, $userid, $cmid] = $this->create_fixture(true);
        $this->expectException(invalid_parameter_exception::class);
        get_reference_solution::execute($attemptid, 2, $userid, $cmid);
    }
}
