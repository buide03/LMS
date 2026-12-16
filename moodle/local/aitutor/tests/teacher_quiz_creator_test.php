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
 * Tests for teacher AI worksheet/exam extraction and Moodle Quiz publishing.
 *
 * @package    local_aitutor
 * @category   test
 * @copyright  2026 LMS
 * @license    https://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

namespace local_aitutor;

use context_course;
use InvalidArgumentException;
use local_aitutor\local\course_report;
use local_aitutor\local\exam_access;
use local_aitutor\local\teacher_quiz_creator;
use required_capability_exception;
use RuntimeException;

/**
 * Verify permissions, Agent payload signing, question XML generation, and exam/practice Quiz publishing.
 *
 * @package    local_aitutor
 * @category   test
 * @copyright  2026 LMS
 * @license    https://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 * @covers     \local_aitutor\local\teacher_quiz_creator
 */
final class teacher_quiz_creator_test extends \advanced_testcase {
    /**
     * Both non-editing teachers and editing teachers can create AI quizzes, while students are blocked.
     */
    public function test_permissions_and_agent_extraction(): void {
        global $DB;

        $this->resetAfterTest();
        $generator = $this->getDataGenerator();
        $course = $generator->create_course();
        $othercourse = $generator->create_course();
        $teacher = $generator->create_and_enrol($course, 'teacher');
        $editing = $generator->create_and_enrol($course, 'editingteacher');
        $student = $generator->create_and_enrol($course, 'student');
        $otherteacher = $generator->create_and_enrol($othercourse, 'teacher');
        $context = context_course::instance($course->id);

        $DB->insert_record('local_aitutor_kc', [
            'courseid' => $course->id,
            'code' => 'G9.C1.L1.K1',
            'name' => 'Căn bậc hai',
            'lessonid' => 'ontap-lt.C1.L1',
            'sortorder' => 1,
        ]);

        foreach ([$teacher, $editing] as $staff) {
            $this->setUser($staff);
            teacher_quiz_creator::require_create($context);
            $this->assertTrue(teacher_quiz_creator::can_create($context));
        }

        $this->setUser($otherteacher);
        $this->assertFalse(teacher_quiz_creator::can_create($context));

        $this->setUser($student);
        $this->assertFalse(teacher_quiz_creator::can_create($context));
        try {
            teacher_quiz_creator::require_create($context);
            $this->fail('Expected student to be denied quiz creation.');
        } catch (required_capability_exception $expected) {
            $this->assertNotEmpty($expected->getMessage());
        }

        $this->setUser($teacher);
        $captured = '';
        $draft = teacher_quiz_creator::extract_from_agent(
            (int) $course->id,
            (int) $teacher->id,
            'de_giua_ky.docx',
            'fake-docx-bytes',
            '',
            'Lấy 2 câu đầu',
            static function (string $body) use (&$captured): array {
                $captured = $body;
                return [
                    200,
                    json_encode([
                        'courseid' => 1,
                        'suggested_title' => 'Kiểm tra giữa kỳ Toán 9',
                        'questions' => [
                            [
                                'type' => 'mcq',
                                'stem_md' => 'Tính $\sqrt{9}$:',
                                'choices' => [
                                    ['key' => 'A', 'text_md' => '3'],
                                    ['key' => 'B', 'text_md' => '-3'],
                                ],
                                'answer' => 'A',
                                'tolerance' => null,
                                'solution_md' => '$\sqrt{9} = 3$.',
                                'kc_code' => 'G9.C1.L1.K1',
                                'difficulty' => 'easy',
                            ],
                        ],
                    ]),
                ];
            }
        );

        $this->assertSame('Kiểm tra giữa kỳ Toán 9', $draft['suggested_title']);
        $this->assertCount(1, $draft['questions']);
        $sent = json_decode($captured, true);
        $this->assertSame('de_giua_ky.docx', $sent['filename']);
        $this->assertSame('G9.C1.L1.K1', $sent['course_kcs'][0]['code']);

        $sig = teacher_quiz_creator::signature('{"courseid":2}', 'secret');
        $this->assertSame(hash_hmac('sha256', "aitutor:quiz_extract:v1\n{\"courseid\":2}", 'secret'), $sig);

        try {
            teacher_quiz_creator::extract_from_agent((int) $course->id, (int) $teacher->id, null, null, '   ');
            $this->fail('Expected empty input error.');
        } catch (InvalidArgumentException $expected) {
            $this->assertNotEmpty($expected->getMessage());
        }

        try {
            teacher_quiz_creator::extract_from_agent(
                (int) $course->id,
                (int) $teacher->id,
                'bad.pdf',
                'pdf-bytes',
                '',
                '',
                static fn(): array => [400, json_encode(['detail' => 'Tệp PDF bị lỗi'])]
            );
            $this->fail('Expected upstream detail error.');
        } catch (RuntimeException $expected) {
            $this->assertSame('Tệp PDF bị lỗi', $expected->getMessage());
        }
    }

    /**
     * A non-editing teacher can publish both Midterm/Final Exams and AI-coached Practice Quizzes into the course.
     */
    public function test_publish_exam_and_practice_quiz_and_multi_exam_reporting(): void {
        global $CFG, $DB;
        require_once($CFG->dirroot . '/mod/quiz/locallib.php');

        $this->resetAfterTest();
        $generator = $this->getDataGenerator();
        $course = $generator->create_course();
        $teacher = $generator->create_and_enrol($course, 'teacher');
        $student = $generator->create_and_enrol($course, 'student', [
            'firstname' => 'Khanh',
            'lastname' => 'Do Huy',
            'username' => 'vs083819',
            'idnumber' => 'VS083819',
        ]);

        $kcid = $DB->insert_record('local_aitutor_kc', [
            'courseid' => $course->id,
            'code' => 'G9.C2.L1.K1',
            'name' => 'Giải phương trình bậc nhất',
            'lessonid' => 'ontap-lt.C2.L1',
            'sortorder' => 1,
        ]);

        // Switch to non-editing teacher (same role as GV01 on production) to publish quizzes.
        $this->setUser($teacher);

        $midterm = teacher_quiz_creator::publish_quiz((int) $course->id, [
            'name' => 'Kiểm tra giữa kỳ Toán 9',
            'mode' => 'exam',
            'section' => -1,
            'timelimit_minutes' => 45,
            'attempts' => 1,
            'questions' => [
                [
                    'include' => true,
                    'type' => 'mcq',
                    'stem' => 'Nghiệm của phương trình $2x - 8 = 0$ là:',
                    'choices' => ['A' => '$x = 2$', 'B' => '$x = 4$', 'C' => '$x = -4$', 'D' => '$x = 8$'],
                    'answer' => 'B',
                    'tolerance' => '0',
                    'solution' => '$2x = 8 \Rightarrow x = 4$.',
                    'kc_code' => 'G9.C2.L1.K1',
                    'difficulty' => 'easy',
                ],
                [
                    'include' => true,
                    'type' => 'numeric',
                    'stem' => 'Tính giá trị $3,5 + 1,5$:',
                    'choices' => [],
                    'answer' => '5',
                    'tolerance' => '0',
                    'solution' => '$3{,}5 + 1{,}5 = 5$.',
                    'kc_code' => 'G9.C2.L1.K1',
                    'difficulty' => 'medium',
                ],
                [
                    'include' => false,
                    'type' => 'short',
                    'stem' => 'Câu bị giáo viên bỏ tích chọn',
                    'choices' => [],
                    'answer' => 'skip',
                    'tolerance' => '0',
                    'solution' => '',
                    'kc_code' => '',
                    'difficulty' => 'easy',
                ],
            ],
        ]);

        $this->assertSame(2, $midterm['question_count']);
        $this->assertSame('exam', $midterm['mode']);
        $this->assertTrue(exam_access::is_exam($midterm['cmid']));

        $finalexam = teacher_quiz_creator::publish_quiz((int) $course->id, [
            'name' => 'Kiểm tra cuối khoá Toán 9',
            'mode' => 'exam',
            'section' => -1,
            'timelimit_minutes' => 60,
            'attempts' => 1,
            'questions' => [
                [
                    'include' => true,
                    'type' => 'short',
                    'stem' => 'Điền kết quả của $10 - 3$:',
                    'choices' => [],
                    'answer' => '7',
                    'tolerance' => '0',
                    'solution' => '$10 - 3 = 7$.',
                    'kc_code' => 'G9.C2.L1.K1',
                    'difficulty' => 'easy',
                ],
            ],
        ]);
        $this->assertTrue(exam_access::is_exam($finalexam['cmid']));

        $practice = teacher_quiz_creator::publish_quiz((int) $course->id, [
            'name' => 'Bài tập bổ trợ Chương 2',
            'mode' => 'practice',
            'section' => 1,
            'timelimit_minutes' => 0,
            'attempts' => 0,
            'questions' => [
                [
                    'include' => true,
                    'type' => 'short',
                    'stem' => 'Tìm $x$ biết $x + 5 = 9$:',
                    'choices' => [],
                    'answer' => '4',
                    'tolerance' => '0',
                    'solution' => '$x = 9 - 5 = 4$.',
                    'kc_code' => 'G9.C2.L1.K1',
                    'difficulty' => 'easy',
                ],
            ],
        ]);
        $this->assertFalse(exam_access::is_exam($practice['cmid']));
        $this->assertGreaterThanOrEqual(3, $DB->count_records('local_aitutor_kc_question', ['kcid' => $kcid]));

        // Student completes Final Exam (10/10) and submits a wrong answer on the Practice Quiz.
        $quizgen = $generator->get_plugin_generator('mod_quiz');
        $now = time();
        $this->setUser($student);

        $fatt = $quizgen->create_attempt($finalexam['quizid'], $student->id);
        $quizgen->submit_responses($fatt->id, [1 => '7'], false, false);
        \mod_quiz\quiz_attempt::create($fatt->id)->process_finish($now - 30, false);

        $patt = $quizgen->create_attempt($practice['quizid'], $student->id);
        $quizgen->submit_responses($patt->id, [1 => '999'], false, false);
        \mod_quiz\quiz_attempt::create($patt->id)->process_finish($now - 10, false);
        $this->setAdminUser();

        $report = course_report::build((int) $course->id, static fn(): array => []);
        $this->assertCount(2, $report['exams']);
        $strow = $report['students'][(int) $student->id];
        $this->assertSame('finished', $strow['exam_status']);
        $this->assertEqualsWithDelta(10.0, $strow['exam_score_10'], 0.01);

        // Multi-exam export table includes dedicated columns for both Midterm and Final exams.
        $export = course_report::export_table('results', $report);
        $this->assertArrayHasKey('exam_' . $midterm['cmid'], $export['columns']);
        $this->assertArrayHasKey('exam_' . $finalexam['cmid'], $export['columns']);
        $this->assertSame('10.00', $export['rows'][0]['exam_' . $finalexam['cmid']]);

        // Knowledge-gap synthesis detects the missed KC from the teacher-uploaded practice quiz.
        $gaps = course_report::build_knowledge_gaps((int) $course->id, static fn(): array => []);
        $stgap = $gaps['students'][(int) $student->id];
        $this->assertContains($stgap['level'], ['urgent', 'reinforce']);
        $this->assertStringContainsString('Giải phương trình bậc nhất', implode(' ', $stgap['weak_items']));
    }
}
