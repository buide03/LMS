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
 * Apply VCS branding, SVG logos, navigation wording, home page and dashboard layout, course welcome note,
 * cover illustration, and initial study schedules.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    https://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

define('CLI_SCRIPT', true);
define('NO_DEBUG_DISPLAY', true);

require('/var/www/html/config.php');
require_once($CFG->dirroot . '/course/lib.php');
require_once($CFG->libdir . '/clilib.php');

set_config('brandcolor', '#4f46e5', 'theme_boost');

// The platform introduction on the home page replaces Moodle's default course list.
set_config('frontpage', '');
set_config('frontpageloggedin', '');

// Navigation wording, saved with Moodle's language customisation mechanism (same files as tool_customlang).
$overrides = [
    'myhome' => 'Bảng điều khiển',
    'mycourses' => 'Khóa học của tôi',
];
$langdir = $CFG->langlocalroot . '/vi_local';
check_dir_exists($langdir);
$langfile = $langdir . '/moodle.php';
$current = (static function (string $file): array {
    $string = [];
    if (is_readable($file)) {
        include($file);
    }
    return $string;
})($langfile);
$merged = array_merge($current, $overrides);
if ($merged !== $current) {
    $php = "<?php\n\ndefined('MOODLE_INTERNAL') || die();\n\n";
    foreach ($merged as $key => $value) {
        $php .= '$string[' . var_export($key, true) . '] = ' . var_export($value, true) . ";\n";
    }
    file_put_contents($langfile, $php);
    get_string_manager()->reset_caches(true);
}

// The study plan sits at the top of the Dashboard; the empty "Timeline" block only adds noise there.
foreach ($DB->get_records('block_instances', ['blockname' => 'timeline', 'pagetypepattern' => 'my-index']) as $instance) {
    blocks_delete_instance($instance);
}
set_config('calendar_startwday', 0);
$DB->delete_records('user_preferences', ['name' => 'calendar_startwday']);

$site = $DB->get_record('course', ['id' => SITEID], '*', MUST_EXIST);
$legacyfullnames = ['LMS Toán THCS', 'Toán THCS · Học Cùng Trợ Giảng AI'];
$legacyshortnames = ['LMS', 'Toán THCS AI'];
if (
    in_array($site->fullname, $legacyfullnames, true)
    || in_array($site->shortname, $legacyshortnames, true)
) {
    $DB->update_record('course', (object) [
        'id' => $site->id,
        'fullname' => 'VCS',
        'shortname' => 'VCS',
        'timemodified' => time(),
    ]);
}

$logocompactsvg = <<<'SVG'
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 184 48" width="184" height="48" role="img" aria-label="VCS">
  <defs>
    <linearGradient id="vcsGrad" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#4f46e5"/>
      <stop offset="55%" stop-color="#2563eb"/>
      <stop offset="100%" stop-color="#0d9488"/>
    </linearGradient>
    <linearGradient id="vcsSpark" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#fde047"/>
      <stop offset="100%" stop-color="#38bdf8"/>
    </linearGradient>
  </defs>
  <rect x="2" y="3" width="42" height="42" rx="12" fill="url(#vcsGrad)"/>
  <path d="M12.5 16.5L21.5 34.5C22.2 35.8 23.8 35.8 24.5 34.5L33.5 16.5"
        fill="none" stroke="#ffffff" stroke-width="4.4" stroke-linecap="round" stroke-linejoin="round"/>
  <path d="M17.5 16.5L23 27.5L28.5 16.5"
        fill="none" stroke="rgba(255,255,255,0.42)" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>
  <circle cx="34.5" cy="12.5" r="3.4" fill="url(#vcsSpark)"/>
  <text x="56" y="33" fill="#1e1b4b" font-family="Inter, Segoe UI, Arial, sans-serif"
        font-size="28" font-weight="900" letter-spacing="0.5">VCS</text>
</svg>
SVG;

$logosvg = <<<'SVG'
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 330 82" width="330" height="82" role="img" aria-label="VCS">
  <defs>
    <linearGradient id="vcsFullGrad" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#4f46e5"/>
      <stop offset="55%" stop-color="#2563eb"/>
      <stop offset="100%" stop-color="#0d9488"/>
    </linearGradient>
    <linearGradient id="vcsFullSpark" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#fde047"/>
      <stop offset="100%" stop-color="#38bdf8"/>
    </linearGradient>
  </defs>
  <rect x="4" y="9" width="64" height="64" rx="18" fill="url(#vcsFullGrad)"/>
  <path d="M20 28L34 55C35.1 57 36.9 57 38 55L52 28"
        fill="none" stroke="#ffffff" stroke-width="6.5" stroke-linecap="round" stroke-linejoin="round"/>
  <path d="M27.5 28L36 44.5L44.5 28"
        fill="none" stroke="rgba(255,255,255,0.42)" stroke-width="3.4" stroke-linecap="round" stroke-linejoin="round"/>
  <circle cx="53" cy="22" r="5" fill="url(#vcsFullSpark)"/>
  <text x="84" y="47" fill="#1e1b4b" font-family="Inter, Segoe UI, Arial, sans-serif"
        font-size="38" font-weight="900" letter-spacing="1">VCS</text>
  <text x="85" y="67" fill="#4f46e5" font-family="Inter, Segoe UI, Arial, sans-serif"
        font-size="12.5" font-weight="700" letter-spacing="1.4">HỆ THỐNG HỌC TẬP THÔNG MINH</text>
</svg>
SVG;

$faviconsvg = <<<'SVG'
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" width="64" height="64">
  <defs>
    <linearGradient id="vcsFavGrad" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#4f46e5"/>
      <stop offset="55%" stop-color="#2563eb"/>
      <stop offset="100%" stop-color="#0d9488"/>
    </linearGradient>
  </defs>
  <rect x="2" y="2" width="60" height="60" rx="16" fill="url(#vcsFavGrad)"/>
  <path d="M17 21L30 47C31 49 33 49 34 47L47 21"
        fill="none" stroke="#ffffff" stroke-width="6.5" stroke-linecap="round" stroke-linejoin="round"/>
  <circle cx="48" cy="16" r="4.8" fill="#fde047"/>
</svg>
SVG;

$fs = get_file_storage();
$sysctx = context_system::instance();
$brandfiles = [
    'logocompact' => ['vcs-logo-compact.svg', $logocompactsvg],
    'logo' => ['vcs-logo.svg', $logosvg],
    'favicon' => ['vcs-favicon.svg', $faviconsvg],
];
foreach ($brandfiles as $area => [$filename, $svgcontent]) {
    $existing = $fs->get_file($sysctx->id, 'core_admin', $area, 0, '/', $filename);
    if (!$existing || $existing->get_content() !== $svgcontent) {
        $fs->delete_area_files($sysctx->id, 'core_admin', $area);
        $fs->create_file_from_string([
            'contextid' => $sysctx->id,
            'component' => 'core_admin',
            'filearea' => $area,
            'itemid' => 0,
            'filepath' => '/',
            'filename' => $filename,
        ], $svgcontent);
    }
    set_config($area, '/' . $filename, 'core_admin');
}

$shortname = trim((string) (getenv('LMS_COURSE_SHORTNAME') ?: getenv('DEMO_COURSE_SHORTNAME') ?: 'TOAN-ONTAP'));
$course = $shortname !== '' ? $DB->get_record('course', ['shortname' => $shortname]) : false;

if ($course) {
    $hero = <<<'HTML'
<div class="aitutor-course-hero" data-vcs-hero="3">
    <p class="aitutor-course-hero__title">Chào các em!</p>
    <p>Mỗi chủ đề có một bài đọc và một bài luyện tập. Khi học, vướng ở đâu thì bấm <strong>Trợ giảng AI</strong> ở góc phải dưới.
    Đề kiểm tra nằm ở cuối khóa.</p>
</div>
HTML;

    // Replace only an empty summary or a welcome note generated by an earlier version of this script,
    // so a summary written by a teacher is never overwritten.
    $section0 = $DB->get_record('course_sections', ['course' => $course->id, 'section' => 0]);
    $summary = $section0 ? (string) $section0->summary : '';
    $generated = trim(strip_tags($summary)) === '' || strpos($summary, 'aitutor-course-hero') !== false;
    if ($section0 && $generated && strpos($summary, 'data-vcs-hero="3"') === false) {
        course_update_section($course, $section0, [
            'name' => 'Hướng dẫn học tập',
            'summary' => $hero,
            'summaryformat' => FORMAT_HTML,
        ]);
    }

    $DB->set_field('forum', 'name', 'Thông báo', ['course' => $course->id, 'type' => 'news', 'name' => 'Announcements']);

    $coversvg = <<<'SVG'
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 420" width="800" height="420">
  <defs>
    <linearGradient id="bg" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#4f46e5"/>
      <stop offset="55%" stop-color="#2563eb"/>
      <stop offset="100%" stop-color="#0d9488"/>
    </linearGradient>
  </defs>
  <rect width="800" height="420" fill="url(#bg)"/>
  <g stroke="rgba(255,255,255,0.12)" stroke-width="1">
    <line x1="0" y1="70" x2="800" y2="70"/><line x1="0" y1="140" x2="800" y2="140"/>
    <line x1="0" y1="210" x2="800" y2="210"/><line x1="0" y1="280" x2="800" y2="280"/>
    <line x1="0" y1="350" x2="800" y2="350"/><line x1="160" y1="0" x2="160" y2="420"/>
    <line x1="320" y1="0" x2="320" y2="420"/><line x1="480" y1="0" x2="480" y2="420"/>
    <line x1="640" y1="0" x2="640" y2="420"/>
  </g>
  <circle cx="670" cy="110" r="78" fill="rgba(255,255,255,0.14)"/>
  <polygon points="110,320 230,130 310,320" fill="none" stroke="rgba(255,255,255,0.35)" stroke-width="6" stroke-linejoin="round"/>
  <rect x="490" y="210" width="170" height="110" rx="18" fill="rgba(255,255,255,0.16)" stroke="rgba(255,255,255,0.35)" stroke-width="3"/>
  <text x="575" y="278" text-anchor="middle" fill="#ffffff" font-family="Arial, sans-serif" font-size="44" font-weight="bold">y = ax + b</text>
  <text x="670" y="126" text-anchor="middle" fill="#ffffff" font-family="Georgia, serif" font-size="54" font-weight="bold">π · √x</text>
  <text x="68" y="88" fill="#e0e7ff" font-family="Arial, sans-serif" font-size="28" font-weight="bold">VCS · TOÁN THCS &amp; TRỢ GIẢNG AI</text>
</svg>
SVG;

    $ctx = context_course::instance($course->id);
    $coverfile = $fs->get_file($ctx->id, 'course', 'overviewfiles', 0, '/', 'vcs-toan-ontap-cover.svg');
    if (!$coverfile || $coverfile->get_content() !== $coversvg) {
        $fs->delete_area_files($ctx->id, 'course', 'overviewfiles');
        $fs->create_file_from_string([
            'contextid' => $ctx->id,
            'component' => 'course',
            'filearea' => 'overviewfiles',
            'itemid' => 0,
            'filepath' => '/',
            'filename' => 'vcs-toan-ontap-cover.svg',
        ], $coversvg);
    }

    if (class_exists(\local_aitutor\local\study_planner::class)) {
        \local_aitutor\local\study_planner::seed_active_users($course);
    }

    rebuild_course_cache($course->id, true);
}

// Moodle's shipped onboarding tours pop over the page in English; teachers can re-enable them in Site admin.
foreach ($DB->get_records('tool_usertours_tours', ['enabled' => 1], '', 'id, name') as $tour) {
    if (str_ends_with((string) $tour->name, ',tool_usertours')) {
        $DB->set_field('tool_usertours_tours', 'enabled', 0, ['id' => $tour->id]);
    }
}
\tool_usertours\cache::notify_tour_change();

theme_reset_all_caches();
