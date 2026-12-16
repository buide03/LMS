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
 * Filters the Participants table by name or student code without diacritics.
 *
 * @module     local_aitutor/participant_search
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

/**
 * Lower-case text and strip Vietnamese diacritics so "khanh" matches "Khánh".
 *
 * @param {string} text Raw text.
 * @returns {string} Normalised text.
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
 * Apply the current query to every participant row.
 *
 * @param {HTMLElement} root Search box root.
 * @param {HTMLInputElement} input Search input.
 */
const applyFilter = (root, input) => {
    const query = normalise(input.value);
    const rows = document.querySelectorAll('[data-region="core_table/dynamic"] table tbody tr[id]:not(.emptyrow)');
    let shown = 0;
    rows.forEach(row => {
        const name = row.querySelector('th.c1');
        const identity = row.querySelector('td.c2');
        const haystack = normalise((name ? name.textContent : '') + ' ' + (identity ? identity.textContent : ''));
        const match = query === '' || haystack.includes(query);
        row.classList.toggle('aitutor-row-hidden', !match);
        if (match) {
            shown++;
        }
    });

    const result = root.querySelector('[data-region="search-result"]');
    const empty = root.querySelector('[data-region="search-empty"]');
    if (result) {
        result.textContent = query === ''
            ? ''
            : (root.dataset.resultTemplate || '')
                .replace('__SHOWN__', String(shown))
                .replace('__TOTAL__', String(rows.length));
    }
    if (empty) {
        empty.hidden = !(query !== '' && shown === 0);
    }
};

/**
 * Mount the search box above the Participants table.
 */
export const init = () => {
    const root = document.getElementById('local-aitutor-participant-search');
    const list = document.querySelector('#participantsform, .userlist');
    if (!root || !list) {
        return;
    }
    list.parentNode.insertBefore(root, list);

    const input = root.querySelector('input[type="search"]');
    input.addEventListener('input', () => applyFilter(root, input));
    input.addEventListener('keydown', event => {
        if (event.key === 'Enter') {
            event.preventDefault();
        }
    });

    // The dynamic table re-renders on sort; keep the current query applied.
    new MutationObserver(() => {
        if (input.value !== '') {
            applyFilter(root, input);
        }
    }).observe(list, {childList: true, subtree: true});

    root.hidden = false;
};
