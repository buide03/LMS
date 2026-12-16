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
 * Live diacritic-insensitive filter for the 3-tab Teacher Report Center.
 *
 * @module     local_aitutor/report_search
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

/**
 * Normalise Vietnamese text for accent-insensitive substring search.
 *
 * @param {string} text Raw text.
 * @returns {string} Lower-cased ASCII-folded text.
 */
const normalise = text => (text || '')
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .replace(/đ/g, 'd')
    .replace(/Đ/g, 'D')
    .toLowerCase()
    .replace(/\s+/g, ' ')
    .trim();

/**
 * Attach live filtering to the active report tab table or alert cards.
 */
export const init = () => {
    const input = document.getElementById('local-aitutor-report-search-input');
    if (!input) {
        return;
    }
    const empty = document.getElementById('local-aitutor-report-search-empty');

    input.addEventListener('input', () => {
        const query = normalise(input.value);
        const targets = document.querySelectorAll(
            '[data-region="report-filterable"] table tbody tr, [data-region="report-alert-card"]'
        );
        if (!targets.length) {
            return;
        }
        let shown = 0;
        targets.forEach(item => {
            const match = query === '' || normalise(item.textContent).includes(query);
            item.classList.toggle('aitutor-row-hidden', !match);
            if (match) {
                shown++;
            }
        });
        if (empty) {
            empty.hidden = !(query !== '' && shown === 0);
        }
    });
};
