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
 * Interactive helpers for the two-step AI Quiz upload and review form.
 *
 * @module     local_aitutor/quiz_generator
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

/**
 * Toggle MCQ choices, answer input, and numeric tolerance fields for a question card.
 *
 * @param {HTMLElement} card Question card element.
 */
const syncCardType = card => {
    const select = card.querySelector('.aitutor-qtype-select');
    if (!select) {
        return;
    }
    const qtype = select.value;
    const mcq = card.querySelector('.aitutor-qsection-mcq');
    const ans = card.querySelector('.aitutor-qsection-answer');
    const tol = card.querySelector('.aitutor-qsection-tolerance');
    if (mcq) {
        mcq.hidden = qtype !== 'mcq';
    }
    if (ans) {
        ans.hidden = qtype === 'essay';
    }
    if (tol) {
        tol.hidden = qtype !== 'numeric';
    }
};

/**
 * Clone the last question card as a fresh blank card appended to the review list.
 *
 * @param {HTMLElement} list Container holding all question cards.
 */
const appendBlankQuestion = list => {
    const cards = list.querySelectorAll('[data-region="quizgen-qcard"]');
    if (!cards.length) {
        return;
    }
    const last = cards[cards.length - 1];
    const nextIdx = cards.length;
    const clone = last.cloneNode(true);
    clone.dataset.index = String(nextIdx);

    const preview = clone.querySelector('.aitutor-quizgen-preview');
    if (preview) {
        preview.remove();
    }

    clone.querySelectorAll('[name]').forEach(field => {
        field.name = field.name.replace(/questions\[\d+\]/, `questions[${nextIdx}]`);
        if (field.type === 'checkbox') {
            field.checked = true;
            field.id = `id_q_${nextIdx}_inc`;
        } else if (field.tagName === 'SELECT') {
            if (field.classList.contains('aitutor-qtype-select')) {
                field.value = 'mcq';
            } else {
                field.selectedIndex = 0;
            }
        } else {
            field.value = field.name.endsWith('[tolerance]') ? '0' : '';
        }
    });

    const lbl = clone.querySelector('label[for^="id_q_"]');
    if (lbl) {
        lbl.setAttribute('for', `id_q_${nextIdx}_inc`);
        lbl.textContent = lbl.textContent.replace(/\d+/, String(nextIdx + 1));
    }

    const sel = clone.querySelector('.aitutor-qtype-select');
    if (sel) {
        sel.addEventListener('change', () => syncCardType(clone));
    }
    syncCardType(clone);
    list.appendChild(clone);
    clone.scrollIntoView({behavior: 'smooth', block: 'center'});
};

/**
 * Bind upload form presets, loading indicator, and review card controls.
 */
export const init = () => {
    const uploadForm = document.getElementById('local-aitutor-quizgen-upload-form');
    if (uploadForm) {
        const fileInput = document.getElementById('id_worksheet_file');
        const nameInput = document.getElementById('id_upload_quiz_name');
        const timeInput = document.getElementById('id_upload_timelimit');
        const attInput = document.getElementById('id_upload_attempts');

        if (fileInput && nameInput) {
            fileInput.addEventListener('change', () => {
                if (nameInput.value.trim() === '' && fileInput.files && fileInput.files[0]) {
                    nameInput.value = fileInput.files[0].name
                        .replace(/\.[^.]+$/, '')
                        .replace(/[_-]+/g, ' ')
                        .trim();
                }
            });
        }

        uploadForm.querySelectorAll('.aitutor-mode-radio').forEach(radio => {
            radio.addEventListener('change', () => {
                if (!radio.checked) {
                    return;
                }
                if (radio.value === 'exam') {
                    if (timeInput) {
                        timeInput.value = '45';
                    }
                    if (attInput) {
                        attInput.value = '1';
                    }
                } else {
                    if (timeInput) {
                        timeInput.value = '0';
                    }
                    if (attInput) {
                        attInput.value = '0';
                    }
                }
            });
        });

        uploadForm.addEventListener('submit', () => {
            const btn = document.getElementById('local-aitutor-extract-btn');
            const spin = document.getElementById('local-aitutor-extract-spinner');
            if (btn) {
                btn.disabled = true;
            }
            if (spin) {
                spin.hidden = false;
            }
        });
    }

    const list = document.getElementById('local-aitutor-questions-list');
    if (list) {
        list.querySelectorAll('[data-region="quizgen-qcard"]').forEach(card => {
            const sel = card.querySelector('.aitutor-qtype-select');
            if (sel) {
                sel.addEventListener('change', () => syncCardType(card));
            }
            syncCardType(card);
        });
        const addBtn = document.getElementById('local-aitutor-add-question-btn');
        if (addBtn) {
            addBtn.addEventListener('click', () => appendBlankQuestion(list));
        }
    }
};
