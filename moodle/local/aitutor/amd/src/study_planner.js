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
 * Mounts the VCS study schedule planner directly inside the Moodle Calendar card.
 *
 * @module     local_aitutor/study_planner
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

/**
 * Attach the rendered study planner above the monthly calendar view.
 */
export const init = () => {
    const planner = document.getElementById('local-aitutor-study-planner');
    if (!planner) {
        return;
    }

    const calendar = document.querySelector('.block_calendar_month .maincalendar, #region-main .maincalendar');
    if (calendar && calendar.parentNode) {
        calendar.parentNode.insertBefore(planner, calendar);
    }

    planner.querySelectorAll('.aitutor-track-radio').forEach(radio => {
        radio.addEventListener('change', () => {
            planner.querySelectorAll('.aitutor-track-card').forEach(card => {
                const input = card.querySelector('.aitutor-track-radio');
                card.classList.toggle('is-selected', Boolean(input && input.checked));
            });
        });
    });

    planner.hidden = false;
};
