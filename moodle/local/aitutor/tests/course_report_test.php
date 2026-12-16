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
use core\hook\navigation\secondary_extend;
use core\navigation\views\secondary;
use local_aitutor\local\course_report;
use local_aitutor\local\escalation;
use moodle_exception;
use moodle_page;
use moodle_url;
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

    /**
     * Knowledge gaps, escalations, and exports across all three peer tabs work and neutralize formulas.
     */
    public function test_knowledge_gaps_escalations_and_tab_exports(): void {
        global $CFG, $DB;
        require_once($CFG->dirroot . '/mod/quiz/locallib.php');

        $this->resetAfterTest();
        $this->setAdminUser();

        $generator = $this->getDataGenerator();
        $course = $generator->create_course();
        $alice = $generator->create_and_enrol($course, 'student', [
            'firstname' => 'Khanh',
            'lastname' => 'Do Huy',
            'username' => 'vs083819',
            'idnumber' => 'VS083819',
        ]);
        $bob = $generator->create_and_enrol($course, 'student', [
            'firstname' => '=EVIL',
            'lastname' => 'Tran',
            'username' => 'vs084413',
            'idnumber' => 'VS084413',
        ]);

        $book = $generator->create_module('book', ['course' => $course->id, 'name' => 'Số nguyên tố']);
        $DB->insert_record('local_aitutor_lesson_map', [
            'courseid' => $course->id,
            'cmid' => $book->cmid,
            'lessonid' => 'ontap-lt.C1.L3',
            'anchor' => '',
            'title' => 'Số nguyên tố',
        ]);

        $kcid = $DB->insert_record('local_aitutor_kc', [
            'courseid' => $course->id,
            'code' => 'G9.C1.L3.K1',
            'name' => 'Nhận biết số nguyên tố',
            'lessonid' => 'ontap-lt.C1.L3',
            'sortorder' => 1,
        ]);

        $quizgen = $generator->get_plugin_generator('mod_quiz');
        $qgen = $generator->get_plugin_generator('core_question');
        $cat = $qgen->create_question_category();
        $q1 = $qgen->create_question('shortanswer', 'frogtoad', ['category' => $cat->id]);
        $DB->insert_record('local_aitutor_kc_question', [
            'kcid' => $kcid,
            'questionid' => $q1->id,
        ]);

        $practice = $quizgen->create_instance([
            'course' => $course->id,
            'name' => 'Luyện tập – Số nguyên tố',
            'grade' => 10,
            'sumgrades' => 1,
        ]);
        quiz_add_quiz_question($q1->id, $practice, 0, 1);

        $now = time();
        $this->setUser($alice);
        $attempt = $quizgen->create_attempt($practice->id, $alice->id);
        $quizgen->submit_responses($attempt->id, [1 => 'wrong'], false, false);
        \mod_quiz\quiz_attempt::create($attempt->id)->process_finish($now - 30, false);
        $this->setAdminUser();

        $agentpayload = [
            (string) $alice->id => [
                'tutor_turns' => 3,
                'tutor_sessions' => 1,
                'max_hint_level' => 3,
                'answer_seeking_blocked' => 0,
                'last_tutor_at' => $now,
                'avg_mastery_pct' => 42.0,
                'weak_kc_count' => 1,
                'mastery_items' => [
                    [
                        'kc_code' => 'G9.C1.L3.K1',
                        'mastery_pct' => 42.0,
                        'attempts' => 3,
                        'correct' => 1,
                        'trend_7d' => -8.0,
                    ],
                ],
                'open_misconceptions' => [
                    ['kc_code' => 'G9.C1.L3.K1', 'content' => 'Cho rằng số 1 là số nguyên tố'],
                ],
                'recent_sessions' => [],
            ],
        ];

        $gaps = course_report::build_knowledge_gaps((int) $course->id, static fn(): array => $agentpayload);
        $this->assertSame(1, $gaps['summary']['students_with_gaps']);
        $this->assertSame(1, $gaps['summary']['urgent_count']);
        $alicegap = $gaps['students'][(int) $alice->id];
        $this->assertSame('VS083819', $alicegap['code']);
        $this->assertSame('urgent', $alicegap['level']);
        $this->assertStringContainsString('Nhận biết số nguyên tố', implode(' ', $alicegap['weak_items']));
        $this->assertStringContainsString('Số nguyên tố', $alicegap['recommendation']);
        $this->assertSame('no_data', $gaps['students'][(int) $bob->id]['level']);

        escalation::record(
            ['courseid' => (int) $course->id, 'userid' => (int) $bob->id, 'reason' => 'persistent_struggle'],
            'high',
            '=CMD Cần hỗ trợ bài số nguyên tố',
            'Em không hiểu vì sao sai',
            (int) $practice->cmid,
            'req_report_tab_test_01',
            $now,
            'tool',
            $now
        );
        $alerts = course_report::build_escalations((int) $course->id);
        $this->assertSame(1, $alerts['summary']['open_count']);
        $this->assertSame(1, $alerts['summary']['high_open_count']);
        $this->assertSame('VS084413', $alerts['items'][0]['code']);

        $gapscsv = course_report::export_tab_csv('gaps', $gaps);
        $this->assertStringStartsWith("\xEF\xBB\xBF", $gapscsv);
        $this->assertStringContainsString('VS083819', $gapscsv);
        $this->assertStringNotContainsString(",=EVIL", $gapscsv);

        $alertstable = course_report::export_table('alerts', $alerts);
        $this->assertCount(1, $alertstable['rows']);
        $this->assertStringStartsWith("'=CMD", $alertstable['rows'][0]['summary']);
    }

    /**
     * Course secondary navigation points Reports to reports.php and removes overflow clutter tabs.
     */
    public function test_secondary_navigation_points_to_report_hub_without_overflow(): void {
        $this->resetAfterTest();
        $generator = $this->getDataGenerator();
        $course = $generator->create_course();
        $teacher = $generator->create_and_enrol($course, 'teacher');
        $student = $generator->create_and_enrol($course, 'student');

        $buildsecondary = static function () use ($course): secondary {
            $page = new moodle_page();
            $page->set_course($course);
            $page->set_context(context_course::instance($course->id));
            $page->set_url(new moodle_url('/course/view.php', ['id' => $course->id]));
            $sec = new secondary($page);
            $sec->add_node(navigation_node::create(
                'Course',
                new moodle_url('/course/view.php', ['id' => $course->id]),
                navigation_node::TYPE_COURSE,
                null,
                'coursehome'
            ));
            $sec->add_node(navigation_node::create(
                'Participants',
                new moodle_url('/user/index.php', ['id' => $course->id]),
                navigation_node::TYPE_CONTAINER,
                null,
                'participants'
            ));
            $sec->add_node(navigation_node::create(
                'Grades',
                new moodle_url('/grade/report/index.php', ['id' => $course->id]),
                navigation_node::TYPE_SETTING,
                null,
                'grades'
            ));
            $sec->add_node(navigation_node::create(
                'Reports',
                new moodle_url('/report/view.php', ['courseid' => $course->id]),
                navigation_node::TYPE_CONTAINER,
                null,
                'coursereports'
            ));
            $sec->add_node(navigation_node::create(
                'Badges',
                new moodle_url('/badges/view.php', ['type' => 2, 'id' => $course->id]),
                navigation_node::TYPE_SETTING,
                null,
                'badgesview'
            ));
            $sec->add_node(navigation_node::create(
                'Competencies',
                new moodle_url('/admin/tool/lp/coursecompetencies.php', ['courseid' => $course->id]),
                navigation_node::TYPE_SETTING,
                null,
                'competencies'
            ));
            return $sec;
        };

        $this->setUser($teacher);
        $sec = $buildsecondary();
        hook_callbacks::secondary_extend(new secondary_extend($sec));
        $reportsnode = $sec->get('coursereports');
        $this->assertNotNull($reportsnode);
        $this->assertStringContainsString('/local/aitutor/reports.php', $reportsnode->action->out(false));
        $this->assertFalse($sec->get('badgesview'));
        $this->assertFalse($sec->get('competencies'));
        $this->assertSame(4, $sec->children->count());

        $this->setUser($student);
        $ssec = $buildsecondary();
        hook_callbacks::secondary_extend(new secondary_extend($ssec));
        $this->assertFalse($ssec->get('coursereports'));
        $this->assertFalse($ssec->get('badgesview'));
    }

    /**
     * Students with brief reading and zero quiz scores are marked incomplete with an actionable course roadmap.
     */
    public function test_knowledge_gaps_requires_reading_duration_and_scores_before_mastered(): void {
        global $CFG, $DB;
        require_once($CFG->dirroot . '/mod/quiz/locallib.php');

        $this->resetAfterTest();
        $this->setAdminUser();

        $generator = $this->getDataGenerator();
        $course = $generator->create_course();
        $khanh = $generator->create_and_enrol($course, 'student', [
            'firstname' => 'Khanh',
            'lastname' => 'Do Huy',
            'username' => 'vs083819',
            'idnumber' => 'VS083819',
        ]);
        $skimmer = $generator->create_and_enrol($course, 'student', [
            'firstname' => 'Minh',
            'lastname' => 'Le',
            'username' => 'vs090001',
            'idnumber' => 'VS090001',
        ]);

        $bookgen = $generator->get_plugin_generator('mod_book');
        $book1 = $generator->create_module('book', ['course' => $course->id, 'name' => 'Các loại số khác nhau']);
        $ch1a = $bookgen->create_chapter(['bookid' => $book1->id, 'title' => 'Số tự nhiên']);
        $ch1b = $bookgen->create_chapter(['bookid' => $book1->id, 'title' => 'Số hữu tỉ']);

        $book2 = $generator->create_module('book', ['course' => $course->id, 'name' => 'Biểu thức đại số']);
        $ch2a = $bookgen->create_chapter(['bookid' => $book2->id, 'title' => 'Đơn thức']);

        $quizgen = $generator->get_plugin_generator('mod_quiz');
        $qgen = $generator->get_plugin_generator('core_question');
        $cat = $qgen->create_question_category();
        $q1 = $qgen->create_question('shortanswer', 'frogtoad', ['category' => $cat->id]);
        $q2 = $qgen->create_question('shortanswer', 'frogtoad', ['category' => $cat->id]);

        $quiz1 = $quizgen->create_instance([
            'course' => $course->id,
            'name' => 'Luyện tập – Các loại số khác nhau',
            'grade' => 10,
            'sumgrades' => 1,
        ]);
        quiz_add_quiz_question($q1->id, $quiz1, 0, 1);

        $quiz2 = $quizgen->create_instance([
            'course' => $course->id,
            'name' => 'Luyện tập – Biểu thức đại số',
            'grade' => 10,
            'sumgrades' => 1,
        ]);
        quiz_add_quiz_question($q2->id, $quiz2, 0, 1);

        $exam = $quizgen->create_instance([
            'course' => $course->id,
            'name' => 'Kiểm tra tổng hợp cuối buổi',
            'grade' => 10,
            'sumgrades' => 1,
        ]);
        quiz_add_quiz_question($q1->id, $exam, 0, 1);
        $DB->insert_record('local_aitutor_exam', [
            'cmid' => $exam->cmid,
            'courseid' => $course->id,
            'created' => time(),
        ]);

        foreach (
            [
                [$book1->cmid, 'ontap-lt.C1.L1', 'Các loại số khác nhau'],
                [$quiz1->cmid, 'ontap-lt.C1.L1', 'Luyện tập – Các loại số khác nhau'],
                [$book2->cmid, 'ontap-lt.C2.L1', 'Biểu thức đại số'],
                [$quiz2->cmid, 'ontap-lt.C2.L1', 'Luyện tập – Biểu thức đại số'],
            ] as [$cmid, $lid, $title]
        ) {
            $DB->insert_record('local_aitutor_lesson_map', [
                'courseid' => $course->id,
                'cmid' => $cmid,
                'lessonid' => $lid,
                'anchor' => '',
                'title' => $title,
            ]);
        }

        $now = time();
        $courseid = (int) $course->id;
        $insertlog = static function (
            int $userid,
            string $eventname,
            int $ctxid,
            int $ctxlevel,
            int $ctxinstance,
            int $timecreated,
            ?string $table = null,
            int $objid = 0
        ) use ($courseid): void {
            global $DB;
            $DB->insert_record('logstore_standard_log', [
                'eventname' => $eventname,
                'component' => $table ? 'mod_book' : 'core',
                'action' => 'viewed',
                'target' => $table ? 'chapter' : 'course',
                'objecttable' => $table,
                'objectid' => $objid,
                'crud' => 'r',
                'edulevel' => 2,
                'contextid' => $ctxid,
                'contextlevel' => $ctxlevel,
                'contextinstanceid' => $ctxinstance,
                'userid' => $userid,
                'courseid' => $courseid,
                'anonymous' => 0,
                'timecreated' => $timecreated,
            ]);
        };

        $b1ctx = context_module::instance($book1->cmid);
        $b2ctx = context_module::instance($book2->cmid);
        $cctx = context_course::instance($course->id);

        // Khanh opened Book 1 and read only 1/3 chapters for 180s, completed 0 quizzes, and asked 2 AI Tutor turns.
        $insertlog($khanh->id, '\mod_book\event\course_module_viewed', $b1ctx->id, CONTEXT_MODULE, $book1->cmid, $now - 600);
        $insertlog(
            $khanh->id,
            '\mod_book\event\chapter_viewed',
            $b1ctx->id,
            CONTEXT_MODULE,
            $book1->cmid,
            $now - 600,
            'book_chapters',
            (int) $ch1a->id
        );
        $insertlog($khanh->id, '\core\event\course_viewed', $cctx->id, CONTEXT_COURSE, $course->id, $now - 420);

        $agentpayload = [
            (string) $khanh->id => [
                'tutor_turns' => 2,
                'tutor_sessions' => 1,
                'max_hint_level' => 1,
                'answer_seeking_blocked' => 0,
                'last_tutor_at' => $now - 400,
                'avg_mastery_pct' => null,
                'weak_kc_count' => 0,
                'mastery_items' => [],
                'open_misconceptions' => [],
                'recent_sessions' => [],
            ],
        ];

        $gaps = course_report::build_knowledge_gaps((int) $course->id, static fn(): array => $agentpayload);
        $kgap = $gaps['students'][(int) $khanh->id];
        $this->assertSame('incomplete', $kgap['level']);
        $this->assertSame(180, $kgap['reading_seconds']);
        $this->assertStringContainsString('1/3', $kgap['theory_summary']);
        $this->assertNotEmpty($kgap['misconceptions']);
        $kinds = array_column($kgap['roadmap_items'], 'kind');
        $this->assertContains('finish', $kinds);
        $this->assertContains('next', $kinds);
        $this->assertStringContainsString('Các loại số khác nhau', $kgap['recommendation']);
        $this->assertStringContainsString('Biểu thức đại số', $kgap['recommendation']);

        $table = course_report::export_table('gaps', $gaps);
        $this->assertArrayHasKey('theory', $table['columns']);
        $this->assertArrayHasKey('scores', $table['columns']);

        // Skimmer clicked through all 3 chapters in 6 seconds total (< 45s) and finished both quizzes cleanly.
        $insertlog(
            $skimmer->id,
            '\mod_book\event\chapter_viewed',
            $b1ctx->id,
            CONTEXT_MODULE,
            $book1->cmid,
            $now - 500,
            'book_chapters',
            (int) $ch1a->id
        );
        $insertlog(
            $skimmer->id,
            '\mod_book\event\chapter_viewed',
            $b1ctx->id,
            CONTEXT_MODULE,
            $book1->cmid,
            $now - 498,
            'book_chapters',
            (int) $ch1b->id
        );
        $insertlog(
            $skimmer->id,
            '\mod_book\event\chapter_viewed',
            $b2ctx->id,
            CONTEXT_MODULE,
            $book2->cmid,
            $now - 496,
            'book_chapters',
            (int) $ch2a->id
        );
        $insertlog($skimmer->id, '\core\event\course_viewed', $cctx->id, CONTEXT_COURSE, $course->id, $now - 494);

        $this->setUser($skimmer);
        foreach ([$quiz1, $quiz2] as $qz) {
            $att = $quizgen->create_attempt($qz->id, $skimmer->id);
            $quizgen->submit_responses($att->id, [1 => 'frog'], false, false);
            \mod_quiz\quiz_attempt::create($att->id)->process_finish($now - 480, false);
        }

        // Khanh now reads the remaining chapters with real dwell time and passes both practice quizzes.
        $insertlog(
            $khanh->id,
            '\mod_book\event\chapter_viewed',
            $b1ctx->id,
            CONTEXT_MODULE,
            $book1->cmid,
            $now - 300,
            'book_chapters',
            (int) $ch1b->id
        );
        $insertlog(
            $khanh->id,
            '\mod_book\event\chapter_viewed',
            $b2ctx->id,
            CONTEXT_MODULE,
            $book2->cmid,
            $now - 200,
            'book_chapters',
            (int) $ch2a->id
        );
        $insertlog($khanh->id, '\core\event\course_viewed', $cctx->id, CONTEXT_COURSE, $course->id, $now - 90);

        $this->setUser($khanh);
        foreach ([$quiz1, $quiz2] as $qz) {
            $att = $quizgen->create_attempt($qz->id, $khanh->id);
            $quizgen->submit_responses($att->id, [1 => 'frog'], false, false);
            \mod_quiz\quiz_attempt::create($att->id)->process_finish($now - 60, false);
        }
        $this->setAdminUser();

        $after = course_report::build_knowledge_gaps((int) $course->id, static fn(): array => $agentpayload);
        $this->assertSame('incomplete', $after['students'][(int) $skimmer->id]['level']);
        $this->assertSame('mastered', $after['students'][(int) $khanh->id]['level']);
        $this->assertSame('exam', $after['students'][(int) $khanh->id]['roadmap_items'][0]['kind']);
    }
}
