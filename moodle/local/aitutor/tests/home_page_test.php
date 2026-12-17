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
 * Tests for the site home introduction, "My courses" progress cards and learner progress.
 *
 * @package    local_aitutor
 * @category   test
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

namespace local_aitutor;

use context_module;
use core\hook\output\after_http_headers;
use local_aitutor\local\course_report;
use local_aitutor\local\home_page;
use moodle_url;
use stdClass;

/**
 * Verifies home page data, per-learner progress and where the after-header hook renders content.
 *
 * @package    local_aitutor
 * @category   test
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 * @covers     \local_aitutor\local\home_page
 * @covers     \local_aitutor\local\course_report::learner_progress
 * @covers     \local_aitutor\hook_callbacks::after_headers
 */
final class home_page_test extends \advanced_testcase {
    /**
     * Build a course with two lessons (book + practice quiz, then book only) and a registered exam.
     *
     * @return array Course, modules and chapters.
     */
    private function create_course_fixture(): array {
        global $CFG, $DB;
        require_once($CFG->dirroot . '/mod/quiz/locallib.php');

        $generator = $this->getDataGenerator();
        $course = $generator->create_course(['fullname' => 'Toán ôn tập']);
        $bookgen = $generator->get_plugin_generator('mod_book');
        $quizgen = $generator->get_plugin_generator('mod_quiz');
        $qgen = $generator->get_plugin_generator('core_question');
        $category = $qgen->create_question_category();
        $question = $qgen->create_question('shortanswer', 'frogtoad', ['category' => $category->id]);

        $book1 = $generator->create_module('book', ['course' => $course->id, 'name' => 'Số nguyên tố']);
        $chapters = [
            $bookgen->create_chapter(['bookid' => $book1->id, 'title' => 'Định nghĩa']),
            $bookgen->create_chapter(['bookid' => $book1->id, 'title' => 'Ví dụ']),
        ];
        $practice = $quizgen->create_instance([
            'course' => $course->id,
            'name' => 'Luyện tập 1',
            'grade' => 10,
            'sumgrades' => 1,
        ]);
        quiz_add_quiz_question($question->id, $practice, 0, 1);
        $book2 = $generator->create_module('book', ['course' => $course->id, 'name' => 'Phân số']);
        $bookgen->create_chapter(['bookid' => $book2->id, 'title' => 'Phân số bằng nhau']);
        $exam = $quizgen->create_instance([
            'course' => $course->id,
            'name' => 'Kiểm tra tổng hợp',
            'grade' => 10,
            'sumgrades' => 1,
        ]);
        quiz_add_quiz_question($question->id, $exam, 0, 1);
        $DB->insert_record('local_aitutor_exam', ['cmid' => $exam->cmid, 'courseid' => $course->id, 'created' => time()]);

        foreach ([[$book1, 'L1'], [$practice, 'L1'], [$book2, 'L2']] as [$module, $lesson]) {
            $DB->insert_record('local_aitutor_lesson_map', [
                'courseid' => $course->id,
                'cmid' => $module->cmid,
                'lessonid' => 'ontap.C1.' . $lesson,
                'anchor' => '',
                'title' => $module->name,
                'timecreated' => time(),
                'timemodified' => time(),
            ]);
        }
        return [$course, $book1, $chapters, $practice, $book2, $exam];
    }

    /**
     * Record that a user opened a book chapter.
     *
     * @param stdClass $course Course record.
     * @param stdClass $book Book module.
     * @param stdClass $chapter Chapter record.
     * @param int $userid Reader.
     */
    private function log_chapter_view(stdClass $course, stdClass $book, stdClass $chapter, int $userid): void {
        global $DB;
        $DB->insert_record('logstore_standard_log', [
            'eventname' => '\mod_book\event\chapter_viewed',
            'component' => 'mod_book',
            'action' => 'viewed',
            'target' => 'chapter',
            'objecttable' => 'book_chapters',
            'objectid' => $chapter->id,
            'crud' => 'r',
            'edulevel' => 2,
            'contextid' => context_module::instance($book->cmid)->id,
            'contextlevel' => CONTEXT_MODULE,
            'contextinstanceid' => $book->cmid,
            'userid' => $userid,
            'courseid' => $course->id,
            'anonymous' => 0,
            'timecreated' => time() - 60,
        ]);
    }

    /**
     * Learner progress counts only the learner's own reading and attempts and points to the next activity.
     */
    public function test_learner_progress_counts_own_activity_and_finds_next_step(): void {
        $this->resetAfterTest();
        [$course, $book1, $chapters, $practice, $book2] = $this->create_course_fixture();
        $generator = $this->getDataGenerator();
        $alice = $generator->create_and_enrol($course, 'student');
        $bob = $generator->create_and_enrol($course, 'student');

        $this->log_chapter_view($course, $book1, $chapters[0], $alice->id);
        $this->log_chapter_view($course, $book1, $chapters[1], $bob->id);

        $progress = course_report::learner_progress((int) $course->id, (int) $alice->id);
        $this->assertSame(1, $progress['chapters_read']);
        $this->assertSame(3, $progress['chapters_total']);
        $this->assertSame(0, $progress['practice_done']);
        $this->assertSame(1, $progress['practice_total']);
        $this->assertSame(0, $progress['lessons_done']);
        $this->assertSame(2, $progress['lessons_total']);
        $this->assertSame(0, $progress['percent']);
        $this->assertSame('theory', $progress['next']['kind']);
        $this->assertSame('Số nguyên tố', $progress['next']['title']);
        $this->assertStringContainsString('id=' . $book1->cmid, $progress['next']['url']);
        $this->assertSame('not_started', $progress['exam']['status']);

        $this->log_chapter_view($course, $book1, $chapters[1], $alice->id);
        $quizgen = $generator->get_plugin_generator('mod_quiz');
        $this->setUser($alice);
        $attempt = $quizgen->create_attempt($practice->id, $alice->id);
        $quizgen->submit_responses($attempt->id, [1 => 'frog'], false, false);
        \mod_quiz\quiz_attempt::create($attempt->id)->process_finish(time() - 30, false);
        $this->setAdminUser();

        $progress = course_report::learner_progress((int) $course->id, (int) $alice->id);
        $this->assertSame(1, $progress['lessons_done']);
        $this->assertSame(50, $progress['percent']);
        $this->assertSame(1, $progress['practice_done']);
        $this->assertSame('Phân số', $progress['next']['title']);
        $this->assertStringContainsString('id=' . $book2->cmid, $progress['next']['url']);

        $bobprogress = course_report::learner_progress((int) $course->id, (int) $bob->id);
        $this->assertSame(1, $bobprogress['chapters_read']);
        $this->assertSame(0, $bobprogress['practice_done']);
    }

    /**
     * Once every lesson is done, the next step is the unfinished exam.
     */
    public function test_learner_progress_points_to_exam_after_all_lessons(): void {
        global $DB;

        $this->resetAfterTest();
        [$course, $book1, $chapters, $practice, $book2, $exam] = $this->create_course_fixture();
        $generator = $this->getDataGenerator();
        $student = $generator->create_and_enrol($course, 'student');
        foreach ($chapters as $chapter) {
            $this->log_chapter_view($course, $book1, $chapter, $student->id);
        }
        $book2chapter = $DB->get_record('book_chapters', ['bookid' => $book2->id], '*', MUST_EXIST);
        $this->log_chapter_view($course, $book2, $book2chapter, $student->id);
        $quizgen = $generator->get_plugin_generator('mod_quiz');
        $this->setUser($student);
        $attempt = $quizgen->create_attempt($practice->id, $student->id);
        \mod_quiz\quiz_attempt::create($attempt->id)->process_finish(time() - 30, false);
        $this->setAdminUser();

        $progress = course_report::learner_progress((int) $course->id, (int) $student->id);
        $this->assertSame(100, $progress['percent']);
        $this->assertSame('exam', $progress['next']['kind']);
        $this->assertStringContainsString('id=' . $exam->cmid, $progress['next']['url']);
    }

    /**
     * "My courses" lists only courses the user studies as a student; teachers get Moodle's own list.
     */
    public function test_my_courses_context_lists_student_courses_only(): void {
        $this->resetAfterTest();
        [$course] = $this->create_course_fixture();
        $generator = $this->getDataGenerator();
        $other = $generator->create_course(['fullname' => 'Khóa dạy']);
        $user = $generator->create_and_enrol($course, 'student');
        $generator->enrol_user($user->id, $other->id, 'editingteacher');
        $teacher = $generator->create_and_enrol($other, 'editingteacher');

        $context = home_page::my_courses_context((int) $user->id);
        $this->assertCount(1, $context['courses']);
        $card = $context['courses'][0];
        $this->assertSame((int) $course->id, $card['id']);
        $this->assertSame('Toán ôn tập', $card['name']);
        $this->assertSame(0, $card['percent']);
        $this->assertTrue($card['hasnext']);
        $this->assertSame('Số nguyên tố', $card['nexttitle']);
        $this->assertTrue($card['hasexam']);
        $this->assertFalse($card['complete']);

        $this->assertNull(home_page::my_courses_context((int) $teacher->id));
    }

    /**
     * The introduction counts visible lessons and practice quizzes (not exams) and knows who is signed in.
     */
    public function test_intro_context_counts_content_and_login_state(): void {
        $this->resetAfterTest();
        $this->create_course_fixture();
        $user = $this->getDataGenerator()->create_user(['firstname' => 'Minh']);
        $greeting = get_string('home_greeting', 'local_aitutor');

        $visitor = home_page::intro_context(null);
        $this->assertFalse($visitor['loggedin']);
        $this->assertSame($greeting, $visitor['greeting']);
        $values = array_column($visitor['stats'], 'value');
        $this->assertSame([1, 2, 1], $values);

        $member = home_page::intro_context($user);
        $this->assertTrue($member['loggedin']);
        $this->assertSame($greeting, $member['greeting']);
        $this->assertStringContainsString('/my/courses.php', $member['mycoursesurl']);
    }

    /**
     * The after-header hook shows the introduction on site home, the study plan on the Dashboard
     * and progress cards on "My courses".
     */
    public function test_after_headers_places_content_by_page(): void {
        $this->resetAfterTest();
        [$course] = $this->create_course_fixture();
        $student = $this->getDataGenerator()->create_and_enrol($course, 'student');

        $render = function (string $pagetype, string $layout, string $url): string {
            $page = new \moodle_page();
            $page->set_context(\context_system::instance());
            $page->set_url(new moodle_url($url));
            $page->set_pagetype($pagetype);
            $page->set_pagelayout($layout);
            $hook = new after_http_headers($page->get_renderer('core'));
            hook_callbacks::after_headers($hook);
            return $hook->get_output();
        };

        $greeting = '<p class="vcs-home-greeting">' . s(get_string('home_greeting', 'local_aitutor')) . '</p>';
        $this->setGuestUser();
        $home = $render('site-index', 'frontpage', '/');
        $this->assertStringContainsString('id="local-aitutor-home"', $home);
        $this->assertStringContainsString($greeting, $home);
        $this->assertSame('', $render('my-index', 'mydashboard', '/my/'));

        $this->setUser($student);
        $home = $render('site-index', 'frontpage', '/');
        $this->assertStringContainsString('id="local-aitutor-home"', $home);
        $this->assertStringContainsString($greeting, $home);
        $this->assertStringContainsString('/my/courses.php', $home);

        $courses = $render('my-index', 'mycourses', '/my/courses.php');
        $this->assertStringContainsString('id="local-aitutor-my-courses"', $courses);
        $this->assertStringContainsString('Toán ôn tập', $courses);

        $dashboard = $render('my-index', 'mydashboard', '/my/');
        $this->assertStringContainsString('id="local-aitutor-study-dashboard"', $dashboard);
        $this->assertStringContainsString('name="plan"', $dashboard);

        $this->assertSame('', $render('course-view-topics', 'course', '/course/view.php?id=' . $course->id));
    }
}
