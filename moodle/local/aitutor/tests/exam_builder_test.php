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
 * Tests for the comprehensive exam CLI's Moodle implementation.
 *
 * @package    local_aitutor
 * @category   test
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

namespace local_aitutor;

use core\hook\output\before_footer_html_generation;
use core_external\external_api;
use core_question\local\bank\question_version_status;
use core_tag_tag;
use local_aitutor\external\get_attempt_detail;
use local_aitutor\external\get_lesson_context;
use local_aitutor\external\get_token;
use local_aitutor\local\exam_builder;
use local_aitutor\local\exam_question_pool;
use local_aitutor\local\import\course_importer;
use mod_quiz\question\display_options;
use mod_quiz\quiz_attempt;
use moodle_exception;
use moodle_page;

/**
 * Exercise exam setup, actual Moodle random draws and Tutor access checks.
 *
 * @package    local_aitutor
 * @category   test
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 * @covers     \local_aitutor\local\exam_builder
 * @covers     \local_aitutor\local\exam_question_pool
 * @covers     \local_aitutor\local\exam_access
 * @covers     \local_aitutor\external\get_token
 * @covers     \local_aitutor\external\get_lesson_context
 * @covers     \local_aitutor\external\get_attempt_detail
 * @covers     \local_aitutor\hook_callbacks
 */
final class exam_builder_test extends \advanced_testcase {
    /**
     * Import the fixture, with a second chapter cloned from its first lesson.
     *
     * @return array Course ID and imported module/question map.
     */
    private function import_course(): array {
        $this->resetAfterTest();
        $this->setAdminUser();
        $course = $this->getDataGenerator()->create_course();
        $courseid = (int) $course->id;
        $source = __DIR__ . '/fixtures/import_export';
        $target = make_request_directory();
        foreach (['lesson_packs', 'moodle', 'assets'] as $folder) {
            mkdir("{$target}/{$folder}");
            foreach (glob("{$source}/{$folder}/*") as $path) {
                copy($path, "{$target}/{$folder}/" . basename($path));
            }
        }
        foreach (['lesson_packs' => 'json', 'moodle' => 'xml'] as $folder => $extension) {
            $contents = file_get_contents("{$source}/{$folder}/demo9.C1.L1.{$extension}");
            $contents = str_replace(['.C1.', 'c1-l1-', '"no": 1'], ['.C2.', 'c2-l1-', '"no": 2'], $contents);
            file_put_contents("{$target}/{$folder}/demo9.C2.L1.{$extension}", $contents);
        }
        return [$courseid, course_importer::run($courseid, $target)];
    }

    /**
     * Use two random slots from each chapter, hide review data and keep the same slots on update.
     */
    public function test_random_slots_and_idempotent_settings(): void {
        global $DB;

        [$courseid, $map] = $this->import_course();
        $legacyid = $map['demo9.C1.L2.Q001'];
        foreach (exam_question_pool::tags($courseid, 'shortanswer') as $tag) {
            core_tag_tag::remove_item_tag('core_question', 'question', $legacyid, $tag);
        }
        $now = time();
        $cmid = exam_builder::run($courseid, 'Kiểm tra tổng hợp', 2, 45, $now - 300, $now + 7200);
        $cm = get_coursemodule_from_id('quiz', $cmid);
        $quizid = (int) $cm->instance;
        $quiz = $DB->get_record('quiz', ['id' => $quizid], '*', MUST_EXIST);
        $slots = $DB->get_fieldset_select('quiz_slots', 'id', 'quizid = ?', [$quizid]);

        $section = $DB->get_record('course_sections', ['id' => $cm->section]);
        $this->assertSame(get_string('exam_section', 'local_aitutor'), $section->name);
        $lastsection = $DB->get_field_sql('SELECT MAX(section) FROM {course_sections} WHERE course = ?', [$courseid]);
        $this->assertEquals($lastsection, $section->section);
        $this->assertTrue($DB->record_exists('local_aitutor_exam', ['cmid' => $cmid, 'courseid' => $courseid]));
        $this->assertCount(4, $slots);
        $this->assertEquals(4, $quiz->sumgrades);
        foreach (exam_question_pool::tags($courseid, 'shortanswer') as $tag) {
            $this->assertContains($tag, core_tag_tag::get_item_tags_array('core_question', 'question', $legacyid));
        }
        $this->assertEquals(1, $quiz->attempts);
        $this->assertEquals(1, $quiz->shuffleanswers);
        $this->assertEquals(1, $DB->get_field('quiz_sections', 'shufflequestions', ['quizid' => $quizid]));
        $this->assertSame('free', $quiz->navmethod);
        $this->assertSame('deferredfeedback', $quiz->preferredbehaviour);
        $this->assertSame('autosubmit', $quiz->overduehandling);
        $gradeitem = ['itemmodule' => 'quiz', 'iteminstance' => $quizid];
        $this->assertEquals($now + 7200, $DB->get_field('grade_items', 'hidden', $gradeitem));

        foreach ([display_options::DURING, display_options::IMMEDIATELY_AFTER, display_options::LATER_WHILE_OPEN] as $when) {
            $options = display_options::make_from_quiz($quiz, $when);
            foreach (['marks', 'correctness', 'feedback', 'generalfeedback', 'rightanswer', 'overallfeedback'] as $field) {
                $this->assertSame(display_options::HIDDEN, $options->$field);
            }
        }
        $options = display_options::make_from_quiz($quiz, display_options::AFTER_CLOSE);
        $this->assertSame(display_options::MARK_AND_MAX, $options->marks);
        $this->assertSame(display_options::VISIBLE, $options->rightanswer);

        $generator = $this->getDataGenerator();
        $student = $generator->create_and_enrol(get_course($courseid), 'student');
        $this->setUser($student);
        $quizgenerator = $generator->get_plugin_generator('mod_quiz');
        $attempt = $quizgenerator->create_attempt($quizid, $student->id);
        $attemptobj = quiz_attempt::create($attempt->id);
        $drawn = [];
        foreach ($attemptobj->get_slots() as $slot) {
            $qa = $attemptobj->get_question_attempt($slot);
            $questionid = $qa->get_question_id();
            $this->assertContains($qa->get_question()->get_type_name(), ['multichoice', 'numerical', 'shortanswer']);
            $qid = array_search((int) $questionid, $map, true);
            $this->assertIsString($qid);
            $chapter = explode('.', $qid)[1];
            $drawn[$chapter][] = $questionid;
        }
        $this->assertCount(2, array_unique($drawn['C1']));
        $this->assertCount(2, array_unique($drawn['C2']));

        $this->setAdminUser();
        $this->assertSame($cmid, exam_builder::run($courseid, 'Kiểm tra tổng hợp', 2, 30, attempts: 2));
        $this->assertEqualsCanonicalizing($slots, $DB->get_fieldset_select('quiz_slots', 'id', 'quizid = ?', [$quizid]));
        $this->assertEquals(1800, $DB->get_field('quiz', 'timelimit', ['id' => $quizid]));
        $this->assertEquals(2, $DB->get_field('quiz', 'attempts', ['id' => $quizid]));
        $this->assertEquals($now + 7200, $DB->get_field('quiz', 'timeclose', ['id' => $quizid]));
        $this->assertEquals(1, $DB->count_records('local_aitutor_exam', ['courseid' => $courseid]));
        $this->expectException(moodle_exception::class);
        $this->expectExceptionMessage(get_string('error_exam_has_attempts', 'local_aitutor'));
        exam_builder::run($courseid, 'Kiểm tra tổng hợp', 1, 30);
    }

    /**
     * A failed preflight leaves the course intact and allows an essay exam to be created next.
     */
    public function test_essay_option_and_insufficient_questions(): void {
        global $DB;

        [$courseid, $map] = $this->import_course();
        $course = ['course' => $courseid];
        $sections = $DB->get_records('course_sections', $course, 'id ASC');
        $modules = $DB->get_records('course_modules', $course, 'id ASC');
        $quizzes = $DB->get_records('quiz', $course, 'id ASC');
        $legacyid = $map['demo9.C1.L2.Q001'];
        [$pooltag] = exam_question_pool::tags($courseid, 'shortanswer');
        core_tag_tag::remove_item_tag('core_question', 'question', $legacyid, $pooltag);
        try {
            exam_builder::run($courseid, 'Quá nhiều câu', 3, 45);
            $this->fail('A chapter with fewer than three eligible questions must fail.');
        } catch (moodle_exception $error) {
            $this->assertSame('error_exam_insufficient_questions', $error->errorcode);
            $expected = get_string('error_exam_insufficient_questions', 'local_aitutor', (object) [
                'chapter' => 'demo9.C2',
                'eligible' => 2,
                'required' => 3,
            ]);
            $this->assertSame($expected, $error->getMessage());
        }
        $this->assertEquals($sections, $DB->get_records('course_sections', $course, 'id ASC'));
        $this->assertEquals($modules, $DB->get_records('course_modules', $course, 'id ASC'));
        $this->assertEquals($quizzes, $DB->get_records('quiz', $course, 'id ASC'));
        $this->assertFalse($DB->record_exists('local_aitutor_exam', ['courseid' => $courseid]));
        $this->assertNotContains($pooltag, core_tag_tag::get_item_tags_array('core_question', 'question', $legacyid));

        foreach (['demo9.C1.L1.Q001', 'demo9.C1.L1.Q002', 'demo9.C1.L2.Q001'] as $qid) {
            $DB->set_field(
                'question_versions',
                'status',
                question_version_status::QUESTION_STATUS_DRAFT,
                ['questionid' => $map[$qid]]
            );
        }
        $cmid = exam_builder::run($courseid, 'Có tự luận', 1, 45, includeessay: true);
        $quiz = get_coursemodule_from_id('quiz', $cmid);
        $generator = $this->getDataGenerator();
        $student = $generator->create_and_enrol(get_course($courseid), 'student');
        $this->setUser($student);
        $quizgenerator = $generator->get_plugin_generator('mod_quiz');
        $attempt = $quizgenerator->create_attempt($quiz->instance, $student->id);
        $qa = quiz_attempt::create($attempt->id)->get_question_attempt(1);
        $this->assertSame('essay', $qa->get_question()->get_type_name());
    }

    /**
     * A Moodle module creation error rolls back the exam section and leaves no partial quiz.
     */
    public function test_module_creation_failure_rolls_back(): void {
        global $DB;

        // The builder needs to own the database transaction for its rollback to reach the database.
        $this->preventResetByRollback();
        [$courseid] = $this->import_course();
        $student = $this->getDataGenerator()->create_and_enrol(get_course($courseid), 'student');
        $this->setUser($student);

        $course = ['course' => $courseid];
        $sections = $DB->get_records('course_sections', $course, 'id ASC');
        $modules = $DB->get_records('course_modules', $course, 'id ASC');
        $quizzes = $DB->get_records('quiz', $course, 'id ASC');
        $this->expectException(moodle_exception::class);
        $this->expectExceptionMessage(get_string('error_exam_build', 'local_aitutor'));
        try {
            exam_builder::run($courseid, 'Kiểm tra tổng hợp', 1, 45);
        } finally {
            $this->assertFalse($DB->is_transaction_started());
            $this->assertEquals($sections, $DB->get_records('course_sections', $course, 'id ASC'));
            $this->assertEquals($modules, $DB->get_records('course_modules', $course, 'id ASC'));
            $this->assertEquals($quizzes, $DB->get_records('quiz', $course, 'id ASC'));
            $this->assertFalse($DB->record_exists('local_aitutor_exam', ['courseid' => $courseid]));
        }
    }

    /**
     * Reject tokens across the course during the exam and keep actual drawn answers embargoed after submission.
     */
    public function test_tutor_lock_and_random_question_allowlist(): void {
        global $DB;

        [$courseid, $map] = $this->import_course();
        $generator = $this->getDataGenerator();
        $course = get_course($courseid);
        $student = $generator->create_and_enrol($course, 'student');
        $classmate = $generator->create_and_enrol($course, 'student');
        $bookid = $map['demo9.C1.L1']['book_cmid'];
        $practiceid = $map['demo9.C1.L1']['quiz_cmid'];
        $examid = exam_builder::run($courseid, 'Kiểm tra tổng hợp', 1, 45, close: time() + 3600);
        $quizid = (int) get_coursemodule_from_id('quiz', $examid)->instance;

        set_config('agent_url', 'http://localhost:8765', 'local_aitutor');
        set_config('enabled', 1, 'local_aitutor');
        set_config('jwt_secret', 'test-signing-key', 'local_aitutor');
        $this->setUser($student);
        $this->assert_token_denied($examid);
        $this->assertArrayHasKey('token', get_token::execute($bookid));

        $quizgenerator = $generator->get_plugin_generator('mod_quiz');
        foreach ([$practiceid, $map['demo9.C1.L2']['quiz_cmid']] as $priorcmid) {
            $priorquizid = get_coursemodule_from_id('quiz', $priorcmid)->instance;
            $practice = $quizgenerator->create_attempt($priorquizid, $student->id);
            quiz_attempt::create($practice->id)->process_finish(time(), false);
        }
        $attempt = $quizgenerator->create_attempt($quizid, $student->id);
        $drawnid = quiz_attempt::create($attempt->id)->get_question_attempt(1)->get_question_id();
        $drawnqid = array_search((int) $drawnid, $map, true);
        $this->assertIsString($drawnqid);
        $otherqid = $drawnqid === 'demo9.C1.L1.Q001' ? 'demo9.C1.L1.Q002' : 'demo9.C1.L1.Q001';
        $otherid = $map[$otherqid];
        $this->assert_token_denied($bookid);
        $this->assert_token_denied($practiceid);
        $this->assertSame('', $this->widget_output($examid, 'quiz', 'attempt', $attempt->id));
        $this->assertMatchesRegularExpression(
            '/data-region="exam-lock" role="status"\s*>/',
            $this->widget_output($bookid, 'book', 'view')
        );

        $this->setUser($classmate);
        $this->assertArrayHasKey('token', get_token::execute($bookid));

        $this->setAdminUser();
        $locked = external_api::clean_returnvalue(get_lesson_context::execute_returns(), get_lesson_context::execute(
            $bookid,
            $student->id
        ));
        $this->assertTrue((bool) $locked['exam_active']);
        $this->assertSame([], $locked['finished_question_ids']);
        $this->assertTrue(get_lesson_context::execute($examid, $student->id)['exam_active']);

        $this->setUser($student);
        quiz_attempt::create($attempt->id)->process_finish(time(), false);
        $this->assertArrayHasKey('token', get_token::execute($bookid));
        $this->assertArrayHasKey('token', get_token::execute($practiceid));
        $this->assert_token_denied($examid);

        $this->setAdminUser();
        $result = get_lesson_context::execute($bookid, $student->id);
        $this->assertFalse($result['exam_active']);
        $this->assertContains((string) $otherid, $result['finished_question_ids']);
        $this->assertNotContains((string) $drawnid, $result['finished_question_ids']);
        $this->assertNotContains($drawnqid, $result['finished_question_ids']);
        $this->assertNull(get_attempt_detail::execute($attempt->id, 1, $student->id, $examid)['correct_answer']);

        $DB->set_field('quiz', 'timeclose', time() - 1, ['id' => $quizid]);
        $result = get_lesson_context::execute($bookid, $student->id);
        $this->assertContains((string) $drawnid, $result['finished_question_ids']);
        $this->assertContains($drawnqid, $result['finished_question_ids']);
        $this->assertNotNull(get_attempt_detail::execute($attempt->id, 1, $student->id, $examid)['correct_answer']);
    }

    /**
     * Assert token issuance is rejected for the exam lock.
     *
     * @param int $cmid Course module ID.
     */
    private function assert_token_denied(int $cmid): void {
        try {
            get_token::execute($cmid);
            $this->fail('Tutor token must be denied.');
        } catch (moodle_exception $error) {
            $this->assertSame('error_exam_active', $error->errorcode);
        }
    }

    /**
     * Render a Moodle activity's Tutor footer.
     *
     * @param int $cmid Course module ID.
     * @param string $module Moodle activity type.
     * @param string $script Page script.
     * @param int|null $attemptid Quiz attempt ID, if applicable.
     * @return string Rendered footer.
     */
    private function widget_output(int $cmid, string $module, string $script, ?int $attemptid = null): string {
        $page = new moodle_page();
        [$course, $cm] = get_course_and_cm_from_cmid($cmid);
        $page->set_cm($cm, $course);
        $page->set_url("/mod/{$module}/{$script}.php", $attemptid ? ['attempt' => $attemptid] : ['id' => $cmid]);
        $page->set_pagetype("mod-{$module}-{$script}");
        $hook = new before_footer_html_generation($page->get_renderer('core'));
        hook_callbacks::before_footer($hook);
        return $hook->get_output();
    }
}
