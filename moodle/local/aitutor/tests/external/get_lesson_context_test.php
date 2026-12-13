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
 * Tests for the get_lesson_context external function.
 *
 * @package    local_aitutor
 * @category   test
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

namespace local_aitutor\external;

use core_course\customfield\course_handler;
use core_external\external_api;

defined('MOODLE_INTERNAL') || die();

global $CFG;
require_once($CFG->dirroot . '/mod/quiz/locallib.php');

/**
 * Tests for {@see \local_aitutor\external\get_lesson_context}.
 *
 * @package    local_aitutor
 * @category   test
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 * @covers     \local_aitutor\external\get_lesson_context
 */
final class get_lesson_context_test extends \advanced_testcase {
    /**
     * Insert a lesson_map row.
     *
     * @param int $courseid Course id.
     * @param string $lessonid Lesson id.
     * @param int $cmid Course module id.
     * @param string $anchor Section anchor ('' for the lesson itself).
     * @param string $title Title.
     */
    private function add_map(int $courseid, string $lessonid, int $cmid, string $anchor, string $title): void {
        global $DB;
        $DB->insert_record('local_aitutor_lesson_map', (object) [
            'courseid' => $courseid, 'lessonid' => $lessonid, 'cmid' => $cmid,
            'anchor' => $anchor, 'title' => $title,
        ]);
    }

    /**
     * The lesson, its title and its ordered sections are returned for the cmid.
     */
    public function test_returns_lesson_context(): void {
        $this->resetAfterTest();
        $this->setAdminUser();
        $course = $this->getDataGenerator()->create_course();
        $book = $this->getDataGenerator()->create_module('book', ['course' => $course->id]);
        $other = $this->getDataGenerator()->create_module('book', ['course' => $course->id]);

        $this->add_map($course->id, 'toan7-t1.C2.L5', $book->cmid, '', 'Bài 5: Số thập phân');
        $this->add_map($course->id, 'toan7-t1.C2.L5', $book->cmid, 'c2-l5-s1', '1. Số thập phân hữu hạn');
        $this->add_map($course->id, 'toan7-t1.C2.L5', $book->cmid, 'c2-l5-s2', '2. Số thập phân vô hạn');
        $this->add_map($course->id, 'toan7-t1.C2.L6', $other->cmid, 'c2-l6-s1', 'Mục khác');

        $result = get_lesson_context::execute((int) $book->cmid);
        $result = external_api::clean_returnvalue(get_lesson_context::execute_returns(), $result);

        $this->assertSame((int) $course->id, $result['courseid']);
        $this->assertSame((int) $book->cmid, $result['cmid']);
        $this->assertSame('toan7-t1.C2.L5', $result['lesson_id']);
        $this->assertSame('Bài 5: Số thập phân', $result['title']);
        $this->assertSame([
            ['anchor' => 'c2-l5-s1', 'title' => '1. Số thập phân hữu hạn'],
            ['anchor' => 'c2-l5-s2', 'title' => '2. Số thập phân vô hạn'],
        ], $result['sections']);
    }

    /**
     * Without an explicit lesson title row the course module name is used.
     */
    public function test_title_falls_back_to_module_name(): void {
        $this->resetAfterTest();
        $this->setAdminUser();
        $course = $this->getDataGenerator()->create_course();
        $book = $this->getDataGenerator()->create_module('book', ['course' => $course->id, 'name' => 'Sách Toán 7']);
        $this->add_map($course->id, 'toan7.C1.L1', $book->cmid, 'c1-l1-s1', 'Mục 1');

        $result = get_lesson_context::execute((int) $book->cmid);

        $this->assertSame('Sách Toán 7', $result['title']);
        $this->assertCount(1, $result['sections']);
    }

    /**
     * An unmapped cmid is an error.
     */
    public function test_unmapped_cmid_fails(): void {
        $this->resetAfterTest();
        $this->setAdminUser();
        try {
            get_lesson_context::execute(987654);
            $this->fail('Unmapped cmid must fail.');
        } catch (\moodle_exception $e) {
            $this->assertSame('error_lesson_not_found', $e->errorcode);
        }
    }

    /**
     * Invalid cmid values are rejected.
     */
    public function test_invalid_cmid_fails(): void {
        $this->resetAfterTest();
        $this->setAdminUser();
        $this->expectException(\invalid_parameter_exception::class);
        get_lesson_context::execute(0);
    }

    /**
     * Callers without the manage capability are denied.
     */
    public function test_requires_manage_capability(): void {
        $this->resetAfterTest();
        $course = $this->getDataGenerator()->create_course();
        $student = $this->getDataGenerator()->create_and_enrol($course, 'student');
        $this->setUser($student);
        $this->expectException(\required_capability_exception::class);
        get_lesson_context::execute(1);
    }

    /**
     * Quiz context uses the visible Book and submissions of the specified student.
     */
    public function test_tutor_scope_includes_book_and_finished_question_ids(): void {
        $this->resetAfterTest();
        $this->setAdminUser();
        $generator = $this->getDataGenerator();
        $course = $generator->create_course();
        $student = $generator->create_and_enrol($course, 'student');
        $other = $generator->create_and_enrol($course, 'student');
        $book = $generator->create_module('book', ['course' => $course->id]);
        $hidden = $generator->create_module('book', ['course' => $course->id, 'visible' => 0]);
        $quizgenerator = $generator->get_plugin_generator('mod_quiz');
        $quiz = $quizgenerator->create_instance(['course' => $course->id, 'sumgrades' => 1, 'grade' => 10]);
        $retake = $quizgenerator->create_instance(['course' => $course->id, 'sumgrades' => 1, 'grade' => 10]);
        $this->add_map($course->id, 'lesson-1', $book->cmid, 'theory-1', 'Theory');
        $this->add_map($course->id, 'hidden', $hidden->cmid, 'theory-2', 'Hidden theory');
        $this->add_map($course->id, 'lesson-1', $quiz->cmid, '', 'Quiz');

        $qgen = $generator->get_plugin_generator('core_question');
        $category = $qgen->create_question_category();
        $question = $qgen->create_question('shortanswer', 'frogtoad', [
            'category' => $category->id,
            'idnumber' => 'lesson-1.Q001',
        ]);
        quiz_add_quiz_question($question->id, $quiz);
        quiz_add_quiz_question($question->id, $retake);
        $this->setUser($student);
        $attempt = $quizgenerator->create_attempt($quiz->id, $student->id);
        $this->setUser($other);
        $otherattempt = $quizgenerator->create_attempt($quiz->id, $other->id);
        \mod_quiz\quiz_attempt::create($otherattempt->id)->process_finish(time(), false);
        $this->setAdminUser();

        $result = get_lesson_context::execute((int) $quiz->cmid, (int) $student->id);
        $result = external_api::clean_returnvalue(get_lesson_context::execute_returns(), $result);
        $this->assertSame('quiz', $result['module']);
        $this->assertSame($course->fullname, $result['course_name']);
        $this->assertSame([['cmid' => (int) $book->cmid, 'lesson_id' => 'lesson-1']], $result['books']);
        $this->assertSame([['anchor' => 'theory-1', 'title' => 'Theory']], $result['sections']);
        $this->assertNull($result['grade_level']);
        $this->assertSame([], $result['finished_question_ids']);

        $this->setUser($student);
        \mod_quiz\quiz_attempt::create($attempt->id)->process_finish(time(), false);
        $this->setAdminUser();
        $result = get_lesson_context::execute((int) $quiz->cmid, (int) $student->id);
        $this->assertEqualsCanonicalizing([(string) $question->id, 'lesson-1.Q001'], $result['finished_question_ids']);

        $this->setUser($student);
        $quizgenerator->create_attempt($retake->id, $student->id);
        $this->setAdminUser();
        $result = get_lesson_context::execute((int) $quiz->cmid, (int) $student->id);
        $this->assertSame([], $result['finished_question_ids']);
    }

    /**
     * The course's explicit grade is independent of the lesson identifier.
     */
    public function test_lesson_context_returns_configured_course_grade(): void {
        $this->resetAfterTest();
        $this->setAdminUser();
        $generator = $this->getDataGenerator();
        $fields = $generator->get_plugin_generator('core_customfield');
        $category = $fields->create_category();
        $fields->create_field(['categoryid' => $category->get('id'), 'shortname' => 'grade_level', 'type' => 'text']);
        $course = $generator->create_course();
        course_handler::create()->instance_form_save((object) ['id' => $course->id, 'customfield_grade_level' => '8']);
        $student = $generator->create_and_enrol($course, 'student');
        $book = $generator->create_module('book', ['course' => $course->id]);
        $this->add_map($course->id, 'toan7.C1.L1', $book->cmid, '', 'Bài học');

        $result = get_lesson_context::execute((int) $book->cmid, (int) $student->id);
        $this->assertSame('8', $result['grade_level']);
        $this->assertSame([], $result['finished_question_ids']);
    }
}
