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
 * Tests for the get_course_activity external function.
 *
 * @package    local_aitutor
 * @category   test
 * @copyright  2026 LMS
 * @license    https://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

namespace local_aitutor\external;

use core_external\external_api;

/**
 * Tests course scoping and the analytics snapshot contract.
 *
 * @package    local_aitutor
 * @category   test
 * @copyright  2026 LMS
 * @license    https://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 * @covers     \local_aitutor\external\get_course_activity
 */
final class get_course_activity_test extends \advanced_testcase {
    /**
     * Verify enrolments, quiz grades, Book views, completion and lower time bound.
     */
    public function test_snapshot_contains_only_course_student_activity(): void {
        global $CFG, $DB;
        require_once($CFG->dirroot . '/mod/quiz/locallib.php');
        $this->resetAfterTest();
        $this->setAdminUser();
        set_config('enabled_stores', 'logstore_standard', 'tool_log');

        $generator = $this->getDataGenerator();
        $course = $generator->create_course(['enablecompletion' => 1]);
        $student = $generator->create_and_enrol($course, 'student');
        $teacher = $generator->create_and_enrol($course, 'teacher');
        $othercourse = $generator->create_course();
        $generator->create_and_enrol($othercourse, 'student');
        $book = $generator->create_module('book', ['course' => $course->id, 'completion' => 1]);
        $chapter = $generator->get_plugin_generator('mod_book')->create_chapter(['bookid' => $book->id]);
        $quizgenerator = $generator->get_plugin_generator('mod_quiz');
        $quiz = $quizgenerator->create_instance(['course' => $course->id, 'grade' => 1, 'sumgrades' => 1]);
        $qgen = $generator->get_plugin_generator('core_question');
        $category = $qgen->create_question_category();
        $question = $qgen->create_question('shortanswer', 'frogtoad', ['category' => $category->id]);
        quiz_add_quiz_question($question->id, $quiz);

        $since = time() - 60;
        $this->setUser($student);
        $finished = $quizgenerator->create_attempt($quiz->id, $student->id);
        $quizgenerator->submit_responses($finished->id, [1 => 'frog'], false, false);
        \mod_quiz\quiz_attempt::create($finished->id)->process_finish(time(), false);
        $unfinished = $quizgenerator->create_attempt($quiz->id, $student->id);
        $this->setAdminUser();

        $context = \context_module::instance($book->cmid);
        $log = [
            'eventname' => '\mod_book\event\chapter_viewed',
            'component' => 'mod_book',
            'action' => 'viewed',
            'target' => 'chapter',
            'objecttable' => 'book_chapters',
            'objectid' => $chapter->id,
            'crud' => 'r',
            'edulevel' => 2,
            'contextid' => $context->id,
            'contextlevel' => CONTEXT_MODULE,
            'contextinstanceid' => $book->cmid,
            'userid' => $student->id,
            'courseid' => $course->id,
            'anonymous' => 0,
            'timecreated' => $since + 1,
        ];
        $DB->insert_record('logstore_standard_log', $log);
        $DB->insert_record('logstore_standard_log', ['timecreated' => $since - 1] + $log);
        $DB->insert_record('logstore_standard_log', ['userid' => $teacher->id] + $log);
        $DB->insert_record('logstore_standard_log', ['courseid' => $othercourse->id] + $log);
        $DB->insert_record('course_modules_completion', [
            'coursemoduleid' => $book->cmid,
            'userid' => $student->id,
            'completionstate' => COMPLETION_COMPLETE,
            'timemodified' => $since - 1,
        ]);

        $result = get_course_activity::execute((int) $course->id, $since);
        $result = external_api::clean_returnvalue(get_course_activity::execute_returns(), $result);
        $this->assertSame(1, $result['enrolled_count']);
        $this->assertSame([(int) $student->id], array_column($result['enrolments'], 'userid'));
        $this->assertArrayNotHasKey('email', $result['enrolments'][0]);
        $this->assertSame([(int) $finished->id, (int) $unfinished->id], array_column($result['quiz_attempts'], 'id'));
        $this->assertSame([[
            'questionid' => (int) $question->id,
            'fraction' => 1.0,
            'kc_codes' => [],
        ]], $result['quiz_attempts'][0]['questions']);
        $this->assertSame([], $result['quiz_attempts'][1]['questions']);
        $this->assertSame([(int) $chapter->id], array_column($result['book_views'], 'chapter_id'));
        $this->assertSame([(int) $book->cmid], array_column($result['completions'], 'cmid'));
    }

    /**
     * Reject a student who lacks the service capability.
     */
    public function test_requires_manage_capability(): void {
        $this->resetAfterTest();
        $generator = $this->getDataGenerator();
        $course = $generator->create_course();
        $this->setUser($generator->create_and_enrol($course, 'student'));
        $this->expectException(\required_capability_exception::class);
        get_course_activity::execute((int) $course->id, 0);
    }

    /**
     * Reject an invalid time bound.
     */
    public function test_rejects_negative_since(): void {
        $this->resetAfterTest();
        $this->setAdminUser();
        $this->expectException(\invalid_parameter_exception::class);
        get_course_activity::execute(2, -1);
    }

    /**
     * Reject a snapshot if standard logging is disabled.
     */
    public function test_fails_when_standard_logging_is_unavailable(): void {
        $this->resetAfterTest();
        $this->setAdminUser();
        set_config('enabled_stores', '', 'tool_log');
        $course = $this->getDataGenerator()->create_course();
        $this->expectException(\moodle_exception::class);
        get_course_activity::execute((int) $course->id, 0);
    }
}
