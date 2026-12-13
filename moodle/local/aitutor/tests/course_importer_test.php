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
 * Tests for importing an approved course export.
 *
 * @package    local_aitutor
 * @category   test
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

namespace local_aitutor;

use context_course;
use context_module;
use InvalidArgumentException;
use local_aitutor\local\import\course_importer;
use RuntimeException;

/**
 * Exercise the importer against a real Moodle course and question bank.
 *
 * @package    local_aitutor
 * @category   test
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 * @covers     \local_aitutor\local\import\course_importer
 * @covers     \local_aitutor\local\import\book_importer
 * @covers     \local_aitutor\local\import\export_bundle
 * @covers     \local_aitutor\local\import\question_importer
 */
final class course_importer_test extends \advanced_testcase {
    /**
     * Copy the export to a writable request directory.
     *
     * @return string Export path.
     */
    private function copy_fixture(): string {
        $source = __DIR__ . '/fixtures/import_export';
        $target = make_request_directory();
        foreach (['lesson_packs', 'moodle', 'assets'] as $folder) {
            mkdir($target . '/' . $folder);
            foreach (glob($source . '/' . $folder . '/*') as $path) {
                copy($path, $target . '/' . $folder . '/' . basename($path));
            }
        }
        copy($source . '/solutions.json', $target . '/solutions.json');
        return $target;
    }

    /**
     * Keep all grading levels and the essay in one quiz through reordering and reimport.
     */
    public function test_quiz_difficulty_order_and_manual_grading(): void {
        global $DB;

        $this->resetAfterTest();
        $this->setAdminUser();
        $course = $this->getDataGenerator()->create_course();
        $directory = $this->copy_fixture();
        $lessonid = 'demo9.C1.L2';
        $path = "{$directory}/moodle/{$lessonid}.xml";
        $document = new \DOMDocument();
        $this->assertTrue($document->load($path));
        $medium = $document->getElementsByTagName('question')->item(1);
        $essay = $document->getElementsByTagName('question')->item(2);
        $hard = $medium->cloneNode(true);
        $subitemid = "{$lessonid}.Q001a";
        foreach ($hard->getElementsByTagName('text') as $text) {
            $text->textContent = str_replace("{$lessonid}.Q001", $subitemid, $text->textContent);
        }
        $hard->getElementsByTagName('idnumber')->item(0)->textContent = $subitemid;
        $document->documentElement->insertBefore($hard, $medium);
        $difficultytags = [];
        foreach (['medium' => $medium, 'easy' => $essay, 'hard' => $hard] as $difficulty => $question) {
            $tag = $document->createElement('tag');
            $text = $document->createElement('text', "lms_difficulty:{$difficulty}");
            $difficultytags[$difficulty] = $tag->appendChild($text);
            $question->getElementsByTagName('tags')->item(0)->appendChild($tag);
        }
        $document->save($path);
        $map = course_importer::run((int) $course->id, $directory);
        $quiz = get_coursemodule_from_id('quiz', $map[$lessonid]['quiz_cmid'], $course->id, false, MUST_EXIST);
        $sql = "SELECT entry.idnumber
                  FROM {quiz_slots} slot
                  JOIN {question_references} ref ON ref.itemid = slot.id
                  JOIN {question_bank_entries} entry ON entry.id = ref.questionbankentryid
                 WHERE slot.quizid = :quizid AND ref.component = 'mod_quiz' AND ref.questionarea = 'slot'
              ORDER BY slot.slot";
        $params = ['quizid' => $quiz->instance];
        $this->assertSame(
            ["{$lessonid}.Q002", "{$lessonid}.Q001", $subitemid],
            $DB->get_fieldset_sql($sql, $params)
        );
        $this->assertNotSame($map["{$lessonid}.Q001"], $map[$subitemid]);
        $this->assertContains("lms_qid:{$subitemid}", array_values(
            \core_tag_tag::get_item_tags_array('core_question', 'question', $map[$subitemid])
        ));
        $essayid = $map["{$lessonid}.Q002"];
        $question = $DB->get_record('question', ['id' => $essayid], '*', MUST_EXIST);
        $this->assertSame('essay', $question->qtype);
        $this->assertSame('', $question->generalfeedback);
        $options = $DB->get_record('qtype_essay_options', ['questionid' => $essayid], '*', MUST_EXIST);
        $this->assertSame('editor', $options->responseformat);
        $this->assertEquals(1, $options->attachments);
        $this->assertStringContainsString('Lời giải tổng hợp.', $options->graderinfo);

        $section = $params + ['firstslot' => 1];
        $DB->set_field('quiz_sections', 'shufflequestions', 1, $section);
        $difficultytags['medium']->textContent = 'lms_difficulty:easy';
        $difficultytags['easy']->textContent = 'lms_difficulty:medium';
        $answer = $medium->getElementsByTagName('answer')->item(0)->cloneNode(true);
        $answer->getElementsByTagName('text')->item(0)->textContent = 'căn thức bậc hai';
        $medium->insertBefore($answer, $medium->getElementsByTagName('tags')->item(0));
        $document->save($path);
        $updated = course_importer::run((int) $course->id, $directory);
        $this->assertSame($map[$lessonid], $updated[$lessonid]);
        $this->assertSame($essayid, $updated["{$lessonid}.Q002"]);
        $this->assertNotSame($map["{$lessonid}.Q001"], $updated["{$lessonid}.Q001"]);
        $this->assertSame($map[$subitemid], $updated[$subitemid]);
        $this->assertSame(
            ["{$lessonid}.Q001", "{$lessonid}.Q002", $subitemid],
            $DB->get_fieldset_sql($sql, $params)
        );
        $this->assertEquals(0, $DB->get_field('quiz_sections', 'shufflequestions', $section));
        $this->assertSame($updated, course_importer::run((int) $course->id, $directory));

        // Keep the first slot while removing and rebuilding the remaining two slots in reverse order.
        $firstslot = $DB->get_field('quiz_slots', 'id', $params + ['slot' => 1], MUST_EXIST);
        $difficultytags['easy']->textContent = 'lms_difficulty:hard';
        $difficultytags['hard']->textContent = 'lms_difficulty:medium';
        $document->save($path);
        $reordered = course_importer::run((int) $course->id, $directory);
        $this->assertEquals($updated, $reordered);
        $this->assertSame(
            ["{$lessonid}.Q001", $subitemid, "{$lessonid}.Q002"],
            $DB->get_fieldset_sql($sql, $params)
        );
        $this->assertEquals($firstslot, $DB->get_field('quiz_slots', 'id', $params + ['slot' => 1], MUST_EXIST));
        $this->assertEquals(3, $DB->get_field('quiz', 'sumgrades', ['id' => $quiz->instance]));
        $this->assertSame($reordered, course_importer::run((int) $course->id, $directory));
        $this->assertEquals(2, $DB->count_records('quiz', ['course' => $course->id]));
    }

    /**
     * Import the two lessons, verify Moodle records and repeat with amended content.
     */
    public function test_import_and_update(): void {
        global $DB;

        $this->resetAfterTest();
        $this->setAdminUser();
        $course = $this->getDataGenerator()->create_course(['format' => 'topics', 'numsections' => 0]);
        $directory = $this->copy_fixture();
        $sectionsbefore = $DB->count_records('course_sections', ['course' => $course->id]);

        $map = course_importer::run((int) $course->id, $directory);
        $expectedtypes = [
            'demo9.C1.L1.Q001' => 'multichoice',
            'demo9.C1.L1.Q002' => 'numerical',
            'demo9.C1.L2.Q001' => 'shortanswer',
            'demo9.C1.L2.Q002' => 'essay',
        ];
        $expected = [
            'demo9.C1.L1' => ['title' => 'Căn bậc hai', 'anchors' => ['c1-l1-s1', 'c1-l1-s2']],
            'demo9.C1.L2' => ['title' => 'Tính chất căn bậc hai', 'anchors' => ['c1-l2-s1']],
        ];
        $coursecontext = context_course::instance($course->id);
        $bookcategory = $DB->get_record('question_categories', [
            'name' => 'demo9',
            'contextid' => $coursecontext->id,
        ], '*', MUST_EXIST);
        $chapterids = [];
        foreach ($expected as $lessonid => $lesson) {
            $book = get_coursemodule_from_id('book', $map[$lessonid]['book_cmid'], $course->id, false, MUST_EXIST);
            $quiz = get_coursemodule_from_id('quiz', $map[$lessonid]['quiz_cmid'], $course->id, false, MUST_EXIST);
            $this->assertSame($lessonid, $book->idnumber);
            $this->assertSame($lessonid, $quiz->idnumber);
            $this->assertEquals($book->section, $quiz->section);
            $this->assertSame($lesson['title'], $DB->get_field('course_sections', 'name', ['id' => $book->section]));
            $this->assertSame($lesson['title'], $book->name);
            $this->assertSame('Luyện tập – ' . $lesson['title'], $quiz->name);

            $settings = $DB->get_record('quiz', ['id' => $quiz->instance], '*', MUST_EXIST);
            $this->assertSame('interactive', $settings->preferredbehaviour);
            $this->assertEquals(0, $settings->attempts);
            $this->assertEquals(2, $settings->sumgrades);
            $this->assertEquals(0, $settings->reviewrightanswer & \mod_quiz\question\display_options::DURING);

            $sql = "SELECT entry.idnumber
                      FROM {quiz_slots} slot
                      JOIN {question_references} ref ON ref.itemid = slot.id
                      JOIN {question_bank_entries} entry ON entry.id = ref.questionbankentryid
                     WHERE slot.quizid = :quizid AND ref.component = 'mod_quiz' AND ref.questionarea = 'slot'
                  ORDER BY slot.slot";
            $this->assertSame(
                ["{$lessonid}.Q001", "{$lessonid}.Q002"],
                $DB->get_fieldset_sql($sql, ['quizid' => $quiz->instance])
            );

            $category = $DB->get_record('question_categories', [
                'name' => $lessonid,
                'contextid' => $coursecontext->id,
                'parent' => $bookcategory->id,
            ], '*', MUST_EXIST);
            $this->assertCount(2, $DB->get_records('question_bank_entries', ['questioncategoryid' => $category->id]));
            foreach (["{$lessonid}.Q001", "{$lessonid}.Q002"] as $qid) {
                $question = $DB->get_record('question', ['id' => $map[$qid]], '*', MUST_EXIST);
                $this->assertSame($expectedtypes[$qid], $question->qtype);
                $entry = $DB->get_record('question_bank_entries', [
                    'questioncategoryid' => $category->id,
                    'idnumber' => $qid,
                ], '*', MUST_EXIST);
                $this->assertTrue($DB->record_exists('question_versions', [
                    'questionid' => $map[$qid],
                    'questionbankentryid' => $entry->id,
                ]));
                $this->assertContains("lms_qid:{$qid}", array_values(
                    \core_tag_tag::get_item_tags_array('core_question', 'question', $question->id)
                ));
                $kcid = $DB->get_field('local_aitutor_kc', 'id', ['courseid' => $course->id, 'lessonid' => $lessonid]);
                $this->assertTrue($DB->record_exists('local_aitutor_kc_question', [
                    'questionid' => $question->id,
                    'kcid' => $kcid,
                ]));
            }

            $quizrow = $DB->get_record('local_aitutor_lesson_map', [
                'courseid' => $course->id,
                'cmid' => $map[$lessonid]['quiz_cmid'],
            ], '*', MUST_EXIST);
            $this->assertSame($lessonid, $quizrow->lessonid);
            $this->assertSame('', $quizrow->anchor);
            $rows = $DB->get_records('local_aitutor_lesson_map', [
                'courseid' => $course->id,
                'lessonid' => $lessonid,
                'cmid' => $map[$lessonid]['book_cmid'],
            ], 'id');
            $rows = array_column($rows, null, 'anchor');
            $this->assertCount(count($lesson['anchors']) + 1, $rows);
            $this->assertNull($rows['']->chapterid);
            $this->assertSame($lesson['title'], $rows['']->title);
            foreach ($lesson['anchors'] as $index => $anchor) {
                $chapter = $DB->get_record('book_chapters', ['id' => $rows[$anchor]->chapterid], '*', MUST_EXIST);
                $chapterids[$anchor] = $chapter->id;
                $this->assertEquals($book->id, $rows[$anchor]->cmid);
                $this->assertEquals($book->instance, $chapter->bookid);
                $this->assertEquals($index + 1, $chapter->pagenum);
                $this->assertSame($chapter->title, $rows[$anchor]->title);
                $this->assertStringContainsString('id="' . $anchor . '"', $chapter->content);
            }
        }
        $chapter = $DB->get_record('book_chapters', ['id' => $chapterids['c1-l1-s1']], '*', MUST_EXIST);
        $this->assertStringContainsString('<strong>Định nghĩa.</strong>', $chapter->content);
        $this->assertStringContainsString('\(\sqrt{a}\)', $chapter->content);
        $this->assertStringContainsString('\[\sqrt{a_1} + \{x\}\]', $chapter->content);
        $this->assertStringContainsString('@@PLUGINFILE@@/number-line.svg', $chapter->content);
        $bookcontext = context_module::instance($map['demo9.C1.L1']['book_cmid']);
        $image = get_file_storage()->get_file($bookcontext->id, 'mod_book', 'chapter', $chapter->id, '/', 'number-line.svg');
        $this->assertNotFalse($image);
        $this->assertSame(file_get_contents($directory . '/assets/number-line.svg'), $image->get_content());

        $kcs = $DB->get_records('local_aitutor_kc', ['courseid' => $course->id], 'sortorder, id');
        $kcs = array_column($kcs, null, 'code');
        $this->assertCount(2, $kcs);
        $this->assertTrue($DB->record_exists('local_aitutor_kc_prereq', [
            'kcid' => $kcs['G9.C1.L2.K1']->id,
            'prereqkcid' => $kcs['G9.C1.L1.K1']->id,
        ]));

        $this->assertSame($map, course_importer::run((int) $course->id, $directory));
        $path = $directory . '/lesson_packs/demo9.C1.L1.json';
        $pack = json_decode(file_get_contents($path), true, 512, JSON_THROW_ON_ERROR);
        $pack['sections'][0]['content_md'] .= "\n\nĐịnh nghĩa đã cập nhật.";
        file_put_contents($path, json_encode($pack, JSON_THROW_ON_ERROR));
        $this->assertSame($map, course_importer::run((int) $course->id, $directory));
        $this->assertSame($map, json_decode(file_get_contents($directory . '/moodle_map.json'), true, 512, JSON_THROW_ON_ERROR));
        $this->assertStringContainsString(
            'Định nghĩa đã cập nhật.',
            $DB->get_field('book_chapters', 'content', ['id' => $chapter->id])
        );
        $this->assertEquals($sectionsbefore + 2, $DB->count_records('course_sections', ['course' => $course->id]));
        $this->assertEquals(2, $DB->count_records('book', ['course' => $course->id]));
        $this->assertEquals(2, $DB->count_records('quiz', ['course' => $course->id]));
        $this->assertEquals(3, $DB->count_records('book_chapters'));
        $this->assertEquals(4, $DB->count_records('question'));
        $this->assertEquals(4, $DB->count_records('quiz_slots'));
        // 3 chapter rows + 2 Book lesson rows + 2 Quiz lesson rows.
        $this->assertEquals(7, $DB->count_records('local_aitutor_lesson_map'));
        $this->assertEquals(2, $DB->count_records('local_aitutor_kc'));
        $this->assertEquals(1, $DB->count_records('local_aitutor_kc_prereq'));
        $this->assertEquals(4, $DB->count_records('local_aitutor_kc_question'));
    }

    /**
     * Dry-run returns counts without publishing and detects missing export files.
     */
    public function test_dry_run_and_missing_asset(): void {
        global $DB;

        $this->resetAfterTest();
        $this->setAdminUser();
        $course = $this->getDataGenerator()->create_course();
        $directory = $this->copy_fixture();
        $this->assertSame(['lessons' => 2, 'chapters' => 3, 'questions' => 4], course_importer::run(
            (int) $course->id,
            $directory,
            true
        ));
        $this->assertFalse($DB->record_exists('course_modules', ['course' => $course->id]));
        $this->assertFalse($DB->record_exists('local_aitutor_kc', ['courseid' => $course->id]));
        $this->assertFileDoesNotExist($directory . '/moodle_map.json');

        unlink($directory . '/assets/number-line.svg');
        $this->expectException(InvalidArgumentException::class);
        $this->expectExceptionMessage('assets/number-line.svg');
        course_importer::run((int) $course->id, $directory);
    }

    /**
     * A question XML error rolls back the modules and mappings already written.
     */
    public function test_question_import_failure_rolls_back(): void {
        global $DB;

        $this->resetAfterTest();
        // The importer owns a real transaction; PHPUnit's outer test transaction would turn its rollback into a no-op.
        $this->preventResetByRollback();
        $this->setAdminUser();
        $course = $this->getDataGenerator()->create_course();
        $directory = $this->copy_fixture();
        $path = $directory . '/moodle/demo9.C1.L2.xml';
        $xml = file_get_contents($path);
        file_put_contents($path, str_replace('fraction="100"', 'fraction="87.333"', $xml));

        // Moodle may create course modules on its own (for example the news forum), so compare counts.
        $modulesbefore = $DB->count_records('course_modules', ['course' => $course->id]);

        $this->expectException(RuntimeException::class);
        $this->expectExceptionMessage('demo9.C1.L2');
        try {
            course_importer::run((int) $course->id, $directory);
        } finally {
            $this->assertSame($modulesbefore, $DB->count_records('course_modules', ['course' => $course->id]));
            $this->assertFalse($DB->record_exists('local_aitutor_lesson_map', ['courseid' => $course->id]));
            $this->assertFalse($DB->record_exists('local_aitutor_kc', ['courseid' => $course->id]));
            $this->assertFileDoesNotExist($directory . '/moodle_map.json');
        }
    }
}
