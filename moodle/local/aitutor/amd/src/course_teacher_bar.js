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
 * Mounts the teacher AI Quiz creation quick-action banner at the top of the course main content.
 *
 * @module     local_aitutor/course_teacher_bar
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

/**
 * Move the rendered banner into the top of the course content region.
 */
export const init = () => {
    const bar = document.getElementById('local-aitutor-course-teacher-bar');
    const target = document.querySelector('#region-main .course-content, #region-main [role="main"], #region-main');
    if (!bar || !target) {
        return;
    }
    target.insertBefore(bar, target.firstChild);
    bar.hidden = false;
};
