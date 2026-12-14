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
 * Read and validate an approved course export.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

namespace local_aitutor\local\import;

use DOMDocument;
use DOMElement;
use InvalidArgumentException;

/**
 * Read the lesson packs, images and question metadata before importing.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
class export_bundle {
    /**
     * Read a directory containing the export for one book.
     *
     * @param string $directory Export directory.
     * @return array Lesson plans indexed by lesson ID.
     */
    public static function read(string $directory): array {
        $paths = glob($directory . '/lesson_packs/*.json');
        if (!$paths) {
            throw new InvalidArgumentException("Không tìm thấy lesson pack trong {$directory}/lesson_packs.");
        }
        natsort($paths);
        $plans = [];
        $bookid = null;
        $questionids = [];
        foreach ($paths as $path) {
            $lessonid = basename($path, '.json');
            $pack = json_decode(self::read_file($path), true, 512, JSON_THROW_ON_ERROR);
            if (
                !self::is_identifier($lessonid) || ($pack['lesson_id'] ?? '') !== $lessonid
                || !self::is_identifier($pack['book_id'] ?? null)
                || ($pack['schema_version'] ?? '1.0') !== '1.0'
                || !self::is_text($pack['title'] ?? null)
                || empty($pack['approved_by']) || empty($pack['approved_at'])
                || ($bookid !== null && $bookid !== $pack['book_id'])
            ) {
                throw new InvalidArgumentException("Lesson pack không hợp lệ: {$path}.");
            }
            $bookid = $pack['book_id'];
            $chapters = [];
            foreach (self::read_list($pack, 'sections') as $section) {
                $anchor = $section['anchor'] ?? null;
                if (
                    !self::is_identifier($anchor) || isset($chapters[$anchor])
                    || !self::is_text($section['title'] ?? null)
                    || !is_string($section['content_md'] ?? null)
                ) {
                    throw new InvalidArgumentException("Chapter hoặc anchor không hợp lệ trong bài {$lessonid}.");
                }
                $assets = self::chapter_assets($directory, self::read_list($section, 'assets'));
                $chapters[$anchor] = [
                    'title' => $section['title'],
                    'html' => self::chapter_html($anchor, $section['content_md'], $assets),
                    'assets' => $assets,
                ];
            }
            $kcs = [];
            foreach (self::read_list($pack, 'kcs') as $kc) {
                $code = $kc['code'] ?? null;
                if (
                    !self::is_identifier($code) || isset($kcs[$code]) || !self::is_text($kc['name'] ?? null)
                    || !is_string($kc['description'] ?? null)
                ) {
                    throw new InvalidArgumentException("KC không hợp lệ trong bài {$lessonid}.");
                }
                $kc['prerequisites'] = self::read_list($kc, 'prerequisites');
                foreach ($kc['prerequisites'] as $prerequisite) {
                    if (!self::is_identifier($prerequisite) || $prerequisite === $code) {
                        throw new InvalidArgumentException("KC tiên quyết không hợp lệ cho {$code}.");
                    }
                }
                $kcs[$code] = $kc;
            }
            $questions = self::read_questions($directory . "/moodle/{$lessonid}.xml");
            foreach (array_keys($questions) as $qid) {
                if (isset($questionids[$qid])) {
                    throw new InvalidArgumentException("Mã câu hỏi bị trùng: {$qid}.");
                }
                $questionids[$qid] = true;
            }
            $plans[$lessonid] = [
                'bookid' => $bookid,
                'title' => $pack['title'],
                'chapters' => $chapters,
                'kcs' => $kcs,
                'questions' => $questions,
            ];
        }
        if (array_intersect_key($plans, $questionids)) {
            throw new InvalidArgumentException('Mã bài và mã câu hỏi phải khác nhau trong moodle_map.json.');
        }
        return $plans;
    }

    /**
     * Validate an ID used in Moodle mappings and export filenames.
     *
     * @param mixed $value Candidate ID.
     * @return bool Whether the value is an ID of at most 100 characters.
     */
    private static function is_identifier(mixed $value): bool {
        return is_string($value) && preg_match('/\A[A-Za-z0-9_-][A-Za-z0-9_.-]{0,99}\z/', $value);
    }

    /**
     * Check a nonempty title or name before storing it.
     *
     * @param mixed $value Candidate text.
     * @return bool Whether the value fits the relevant Moodle field.
     */
    private static function is_text(mixed $value): bool {
        return is_string($value) && trim($value) !== '' && \core_text::strlen($value) <= 255;
    }

    /**
     * Read an optional list in a LessonPack object.
     *
     * @param array $record LessonPack object.
     * @param string $key Field name.
     * @return array List of field values.
     */
    private static function read_list(array $record, string $key): array {
        $value = $record[$key] ?? [];
        if (!is_array($value) || !array_is_list($value)) {
            throw new InvalidArgumentException("Trường {$key} phải là danh sách.");
        }
        return $value;
    }

    /**
     * Read a required export file.
     *
     * @param string $path File path.
     * @return string File contents.
     */
    private static function read_file(string $path): string {
        if (!is_file($path) || !is_readable($path)) {
            throw new InvalidArgumentException("Không đọc được tệp {$path}.");
        }
        $contents = file_get_contents($path);
        if ($contents === false) {
            throw new InvalidArgumentException("Không đọc được tệp {$path}.");
        }
        return $contents;
    }

    /**
     * Resolve a chapter's images inside the assets directory.
     *
     * @param string $directory Export directory.
     * @param array $references Relative image paths from the lesson pack.
     * @return array Image filenames mapped to absolute paths.
     */
    private static function chapter_assets(string $directory, array $references): array {
        $assets = [];
        foreach ($references as $reference) {
            if (!is_string($reference)) {
                throw new InvalidArgumentException('Đường dẫn hình phải là chuỗi.');
            }
            $filename = preg_replace('~\A(?:\./)?assets/~', '', $reference);
            if (
                $filename === '' || $filename !== clean_param($filename, PARAM_FILE)
                || in_array($filename, ['.', '..'], true)
            ) {
                throw new InvalidArgumentException("Đường dẫn hình không hợp lệ: {$reference}.");
            }
            $assetroot = $directory . DIRECTORY_SEPARATOR . 'assets';
            $path = realpath($assetroot . DIRECTORY_SEPARATOR . $filename);
            if ($path === false || dirname($path) !== $assetroot || !is_file($path) || !is_readable($path)) {
                throw new InvalidArgumentException("Không đọc được hình {$reference}.");
            }
            $assets[$filename] = $path;
        }
        return $assets;
    }

    /**
     * Convert Markdown to safe Book HTML while preserving MathJax delimiters.
     *
     * @param string $anchor Section anchor.
     * @param string $markdown Section Markdown.
     * @param array $assets Images available in the chapter's file area.
     * @return string Chapter HTML.
     */
    private static function chapter_html(string $anchor, string $markdown, array $assets): string {
        $math = [];
        $prefix = 'lmsmath' . hash('sha256', $markdown);
        $pattern = '~(?<!\\\\)(?:\\\\\(.*?\\\\\)|\\\\\[.*?\\\\\]|\$\$.*?(?<!\\\\)\$\$|\$(?!\$)[^\r\n]*?(?<!\\\\)\$)~s';
        $masked = preg_replace_callback($pattern, static function (array $match) use (&$math, $prefix): string {
            $value = $match[0];
            if (str_starts_with($value, '$$')) {
                $value = '\[' . substr($value, 2, -2) . '\]';
            } else if (str_starts_with($value, '$')) {
                $value = '\(' . substr($value, 1, -1) . '\)';
            }
            $token = $prefix . count($math) . 'mathend';
            $math[$token] = s($value);
            return $token;
        }, $markdown);
        $html = clean_text(markdown_to_html($masked), FORMAT_HTML);
        $imagesrc = '~(<img\b[^>]*?\ssrc=")([^"]*)(")~i';
        $html = preg_replace_callback($imagesrc, static function (array $match) use ($assets): string {
            $source = rawurldecode(html_entity_decode($match[2], ENT_QUOTES, 'UTF-8'));
            $filename = preg_replace('~\A(?:\./)?assets/~', '', $source);
            if (isset($assets[$filename])) {
                return $match[1] . '@@PLUGINFILE@@/' . rawurlencode($filename) . $match[3];
            }
            if (preg_match('~\A(?:\./)?assets/~', $source)) {
                throw new InvalidArgumentException("Hình {$source} thiếu trong danh sách assets của chapter.");
            }
            return $match[0];
        }, $html);
        return \html_writer::div(strtr($html, $math), '', ['id' => $anchor]);
    }

    /**
     * Read exported Moodle XML and normalize idnumbers from the LMS tags.
     *
     * @param string $path Moodle XML file.
     * @return array Ordered question XML fragments and metadata indexed by LMS question ID.
     */
    private static function read_questions(string $path): array {
        $document = new DOMDocument();
        $document->preserveWhiteSpace = false;
        $xml = self::read_file($path);
        if (
            trim($xml) === '' || !$document->loadXML($xml, LIBXML_NONET | LIBXML_NOERROR | LIBXML_NOWARNING)
            || $document->doctype !== null || $document->documentElement->tagName !== 'quiz'
        ) {
            throw new InvalidArgumentException("Moodle XML không hợp lệ: {$path}.");
        }
        $questions = [];
        $difficultyorder = ['easy' => 0, 'medium' => 1, 'hard' => 2];
        foreach ($document->documentElement->childNodes as $node) {
            if (
                !$node instanceof DOMElement || $node->tagName !== 'question'
                || $node->getAttribute('type') === 'category'
            ) {
                continue;
            }
            $type = $node->getAttribute('type');
            if (!in_array($type, ['multichoice', 'numerical', 'shortanswer', 'essay'], true)) {
                throw new InvalidArgumentException("Loại câu hỏi không được hỗ trợ trong {$path}.");
            }
            $ids = [];
            $codes = [];
            $difficulty = null;
            foreach ($node->getElementsByTagName('tag') as $tag) {
                $value = trim($tag->textContent);
                if (str_starts_with($value, 'lms_qid:')) {
                    $ids[] = substr($value, 8);
                } else if (str_starts_with($value, 'kc:')) {
                    $codes[] = substr($value, 3);
                } else if (str_starts_with($value, 'lms_difficulty:')) {
                    $label = substr($value, strlen('lms_difficulty:'));
                    if ($difficulty !== null || !isset($difficultyorder[$label])) {
                        throw new InvalidArgumentException("Tag độ khó không hợp lệ trong {$path}.");
                    }
                    $difficulty = $difficultyorder[$label];
                }
            }
            $qid = $ids[0] ?? null;
            $idnumber = $node->getElementsByTagName('idnumber')->item(0);
            if (
                count($ids) !== 1 || !self::is_identifier($qid) || isset($questions[$qid])
                || ($idnumber && trim($idnumber->textContent) !== '' && trim($idnumber->textContent) !== $qid)
            ) {
                throw new InvalidArgumentException("Tag lms_qid hoặc idnumber không hợp lệ trong {$path}.");
            }
            foreach ($codes as $code) {
                if (!self::is_identifier($code)) {
                    throw new InvalidArgumentException("Tag KC không hợp lệ cho câu {$qid}.");
                }
            }
            if ($idnumber === null) {
                $node->appendChild($document->createElement('idnumber', $qid));
            } else {
                $idnumber->textContent = $qid;
            }
            if ($type === 'essay') {
                $feedback = $node->getElementsByTagName('generalfeedback')->item(0);
                $grader = $node->getElementsByTagName('graderinfo')->item(0);
                if ($feedback !== null && $grader === null) {
                    $grader = $document->createElement('graderinfo');
                    $grader->setAttribute('format', $feedback->getAttribute('format') ?: 'html');
                    while ($feedback->firstChild !== null) {
                        $grader->appendChild($feedback->firstChild);
                    }
                    $node->appendChild($grader);
                }
                if ($feedback !== null) {
                    $node->removeChild($feedback);
                }
            }
            $fragment = $document->saveXML($node);
            // Difficulty changes quiz order without changing the question content.
            $content = new DOMDocument();
            $content->appendChild($content->importNode($node, true));
            foreach (iterator_to_array($content->getElementsByTagName('tag')) as $tag) {
                if (str_starts_with(trim($tag->textContent), 'lms_difficulty:')) {
                    $tag->parentNode->removeChild($tag);
                }
            }
            $canonical = $content->C14N();
            if ($canonical === false) {
                throw new InvalidArgumentException("Không chuẩn hoá được câu hỏi {$qid} trong {$path}.");
            }
            $questions[$qid] = [
                'xml' => $fragment,
                'sourcehash' => hash('sha256', $canonical),
                'kcs' => array_unique($codes),
                'difficulty' => $difficulty ?? count($difficultyorder),
            ];
        }
        if (!$questions) {
            throw new InvalidArgumentException("Không có câu hỏi trong {$path}.");
        }
        uasort($questions, static fn(array $left, array $right): int => $left['difficulty'] <=> $right['difficulty']);
        return $questions;
    }
}
