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
 * Tests for the per-student teacher course report builder.
 *
 * @package    local_aitutor
 * @category   test
 * @copyright  2026 LMS
 * @license    https://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

namespace local_aitutor;

use context_course;
use context_module;
use local_aitutor\local\course_report;
use moodle_exception;
use navigation_node;
use required_capability_exception;

/**
 * Verify permissions, reading/practice/exam aggregation, Agent merging, and CSV safety.
 *
 * @package    local_aitutor
 * @category   test
 * @copyright  2026 LMS
 * @license    https://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 * @covers     \local_aitutor\local\course_report
 */
final class course_report_test extends \advanced_testcase {
    /**
     * Only enrolled teaching staff and course managers with viewreports may access the report.
     */
    public function test_permissions_and_course_navigation(): void {
        global $CFG;
        require_once($CFG->dirroot . '/local/aitutor/lib.php');

        $this->resetAfterTest();
        $generator = $this->getDataGenerator();
        $course = $generator->create_course();
        $othercourse = $generator->create_course();
        $student = $generator->create_and_enrol($course, 'student');
        $teacher = $generator->create_and_enrol($course, 'teacher');
        $editing = $generator->create_and_enrol($course, 'editingteacher');
        $otherteacher = $generator->create_and_enrol($othercourse, 'teacher');
        $context = context_course::instance($course->id);

        foreach ([$teacher, $editing] as $allowed) {
            $this->setUser($allowed);
            course_report::require_view($context);
            $this->assertTrue(course_report::can_view($context));
            $nav = navigation_node::create('Course');
            local_aitutor_extend_navigation_course($nav, $course, $context);
            $this->assertGreaterThanOrEqual(2, $nav->children->count());
        }

        $this->setUser($student);
        $this->assertFalse(course_report::can_view($context));
        $studentnav = navigation_node::create('Course');
        local_aitutor_extend_navigation_course($studentnav, $course, $context);
        $this->assertSame(0, $studentnav->children->count());

        try {
            course_report::require_view($context);
            $this->fail('Expected student to be denied report access.');
        } catch (required_capability_exception $expected) {
            $this->assertNotEmpty($expected->getMessage());
        }

        $this->setUser($otherteacher);
        $this->assertFalse(course_report::can_view($context));
    }

    /**
     * Reading, practice quizzes, final exams, and Agent stats are separated and aggregated per student.
     */
    public function test_build_student_detail_and_csv_export(): void {
        global $CFG, $DB;
        require_once($CFG->dirroot . '/mod/quiz/locallib.php');

        $this->resetAfterTest();
        $this->setAdminUser();
        set_config('enabled_stores', 'logstore_standard', 'tool_log');

        $generator = $this->getDataGenerator();
        $course = $generator->create_course();
        $alice = $generator->create_and_enrol($course, 'student', [
            'firstname' => 'An',
            'lastname' => 'Nguyen',
            'username' => 'hs_an',
        ]);
        $bob = $generator->create_and_enrol($course, 'student', [
            'firstname' => '=CMD',
            'lastname' => 'Pham',
            'username' => 'hs_binh',
        ]);
        $generator->create_and_enrol($course, 'teacher');
        $outsider = $generator->create_user();

        $book = $generator->create_module('book', ['course' => $course->id, 'name' => 'Bài 1.1']);
        $bookgen = $generator->get_plugin_generator('mod_book');
        $ch1 = $bookgen->create_chapter(['bookid' => $book->id, 'title' => 'Mục 1']);
        $bookgen->create_chapter(['bookid' => $book->id, 'title' => 'Mục 2']);

        $quizgen = $generator->get_plugin_generator('mod_quiz');
        $qgen = $generator->get_plugin_generator('core_question');
        $cat = $qgen->create_question_category();
        $q1 = $qgen->create_question('shortanswer', 'frogtoad', ['category' => $cat->id]);
        $q2 = $qgen->create_question('shortanswer', 'frogtoad', ['category' => $cat->id]);

        $practice = $quizgen->create_instance([
            'course' => $course->id,
            'name' => 'Luyện tập 1.1',
            'grade' => 10,
            'sumgrades' => 2,
        ]);
        quiz_add_quiz_question($q1->id, $practice, 0, 1);
        quiz_add_quiz_question($q2->id, $practice, 0, 1);

        $exam = $quizgen->create_instance([
            'course' => $course->id,
            'name' => 'Kiểm tra cuối giờ',
            'grade' => 10,
            'sumgrades' => 2,
        ]);
        quiz_add_quiz_question($q1->id, $exam, 0, 1);
        quiz_add_quiz_question($q2->id, $exam, 0, 1);
        $DB->insert_record('local_aitutor_exam', [
            'cmid' => $exam->cmid,
            'courseid' => $course->id,
            'created' => time(),
        ]);

        $DB->insert_record('local_aitutor_lesson_map', [
            'courseid' => $course->id,
            'cmid' => $book->cmid,
            'lessonid' => 'ontap-lt.C1.L1',
            'anchor' => '',
            'title' => 'Bài 1.1',
            'timecreated' => time(),
            'timemodified' => time(),
        ]);
        $DB->insert_record('local_aitutor_lesson_map', [
            'courseid' => $course->id,
            'cmid' => $practice->cmid,
            'lessonid' => 'ontap-lt.C1.L1',
            'anchor' => '',
            'title' => 'Luyện tập 1.1',
            'timecreated' => time(),
            'timemodified' => time(),
        ]);

        $now = time();
        $bookctx = context_module::instance($book->cmid);
        $DB->insert_record('logstore_standard_log', [
            'eventname' => '\mod_book\event\chapter_viewed',
            'component' => 'mod_book',
            'action' => 'viewed',
            'target' => 'chapter',
            'objecttable' => 'book_chapters',
            'objectid' => $ch1->id,
            'crud' => 'r',
            'edulevel' => 2,
            'contextid' => $bookctx->id,
            'contextlevel' => CONTEXT_MODULE,
            'contextinstanceid' => $book->cmid,
            'userid' => $alice->id,
            'courseid' => $course->id,
            'anonymous' => 0,
            'timecreated' => $now - 120,
        ]);

        $this->setUser($alice);
        $pattempt = $quizgen->create_attempt($practice->id, $alice->id);
        $quizgen->submit_responses($pattempt->id, [1 => 'frog', 2 => 'wrong'], false, false);
        \mod_quiz\quiz_attempt::create($pattempt->id)->process_finish($now - 60, false);

        $eattempt = $quizgen->create_attempt($exam->id, $alice->id);
        $quizgen->submit_responses($eattempt->id, [1 => 'frog', 2 => 'frog'], false, false);
        \mod_quiz\quiz_attempt::create($eattempt->id)->process_finish($now - 10, false);

        $this->setUser($bob);
        $quizgen->create_attempt($exam->id, $bob->id);
        $this->setAdminUser();

        $fetcher = static function (int $cid): array {
            return [
                (string) $cid => [],
            ];
        };
        $agentpayload = [
            (string) $alice->id => [
                'tutor_turns' => 4,
                'tutor_sessions' => 2,
                'max_hint_level' => 3,
                'answer_seeking_blocked' => 1,
                'last_tutor_at' => $now,
                'avg_mastery_pct' => 65.0,
                'weak_kc_count' => 1,
                'mastery_items' => [
                    [
                        'kc_code' => 'G9.C1.L1.K1',
                        'mastery_pct' => 45.0,
                        'attempts' => 4,
                        'correct' => 2,
                        'trend_7d' => -5.0,
                    ],
                ],
                'open_misconceptions' => [
                    ['kc_code' => 'G9.C1.L1.K1', 'content' => 'Nhầm dấu'],
                ],
                'recent_sessions' => [
                    [
                        'ended_at' => $now,
                        'turns' => 3,
                        'max_hint_level' => 2,
                        'summary' => 'Đã ôn lại quy tắc chuyển vế.',
                        'topics' => [],
                    ],
                ],
            ],
        ];
        unset($fetcher);

        $report = course_report::build(
            (int) $course->id,
            static fn(): array => $agentpayload
        );
        $this->assertTrue($report['agent_available']);
        $this->assertSame(2, $report['summary']['student_count']);
        $this->assertSame(1, $report['summary']['exam_submitted_count']);
        $this->assertEqualsWithDelta(10.0, $report['summary']['avg_exam_score_10'], 0.01);

        $arow = $report['students'][(int) $alice->id];
        $this->assertSame(1, $arow['chapters_read']);
        $this->assertSame(2, $arow['total_chapters']);
        $this->assertEqualsWithDelta(50.0, $arow['read_pct'], 0.01);
        $this->assertSame(1, $arow['practice_quizzes_done']);
        $this->assertSame(1, $arow['practice_attempts']);
        $this->assertEqualsWithDelta(50.0, $arow['practice_accuracy_pct'], 0.1);
        $this->assertSame('finished', $arow['exam_status']);
        $this->assertEqualsWithDelta(10.0, $arow['exam_score_10'], 0.01);
        $this->assertSame(4, $arow['tutor_turns']);
        $this->assertEqualsWithDelta(65.0, $arow['avg_mastery_pct'], 0.01);

        $brow = $report['students'][(int) $bob->id];
        $this->assertSame('inprogress', $brow['exam_status']);
        $this->assertNull($brow['exam_score_10']);
        $this->assertSame(0, $brow['practice_attempts']);

        $offline = course_report::build((int) $course->id, static fn(): ?array => null);
        $this->assertFalse($offline['agent_available']);
        $this->assertEqualsWithDelta(10.0, $offline['students'][(int) $alice->id]['exam_score_10'], 0.01);

        $detail = course_report::student_detail(
            (int) $course->id,
            (int) $alice->id,
            static fn(): array => $agentpayload
        );
        $this->assertCount(1, $detail['student']['lessons']);
        $this->assertSame(1, $detail['student']['lessons'][0]['quiz_attempts']);
        $this->assertCount(1, $detail['student']['exams']);
        $this->assertCount(1, $detail['student']['mastery_items']);

        $csv = course_report::export_csv($report);
        $this->assertStringStartsWith("\xEF\xBB\xBF", $csv);
        $this->assertStringContainsString('hs_an', $csv);
        $this->assertStringContainsString('10.00', $csv);
        $this->assertStringNotContainsString("\n=CMD", $csv);
        $this->assertStringNotContainsString(",=CMD", $csv);

        $sig = course_report::signature('{"courseid":7,"timestamp":1}', 'secret');
        $this->assertSame(
            hash_hmac('sha256', "aitutor:course_report:v1\n{\"courseid\":7,\"timestamp\":1}", 'secret'),
            $sig
        );

        $this->expectException(moodle_exception::class);
        course_report::student_detail((int) $course->id, (int) $outsider->id, static fn(): array => []);
    }
}
