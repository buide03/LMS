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
 * Mounts the VCS study schedule planner and real-time clock inside the Moodle Calendar card.
 *
 * @module     local_aitutor/study_planner
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

/**
 * Tag weekend header cells dynamically based on displayed weekday shortnames.
 */
const highlightWeekendHeaders = () => {
    const weekendLabels = new Set(['cn', 't7', 'sun', 'sat', 'chủ nhật', 'thứ 7', 'thứ bảy']);
    document.querySelectorAll('.maincalendar .calendarmonth thead th.header').forEach(th => {
        const visible = th.querySelector('[aria-hidden="true"]');
        const label = (visible ? visible.textContent : th.textContent).trim().toLowerCase();
        th.classList.toggle('is-weekend-header', weekendLabels.has(label));
    });
};

/**
 * Start a 1-second real-time date and clock ticker synced to the configured timezone.
 *
 * @param {HTMLElement} planner Study planner root element.
 */
const startLiveClock = planner => {
    const tz = planner.dataset.timezone || 'Asia/Ho_Chi_Minh';
    const dayEl = planner.querySelector('[data-region="live-day"]');
    const monthEl = planner.querySelector('[data-region="live-month"]');
    const dateEl = planner.querySelector('[data-region="live-date"]');
    const clockEl = planner.querySelector('[data-region="live-clock"]');
    if (!clockEl) {
        return;
    }

    const locale = document.documentElement.lang || 'vi-VN';
    const tick = () => {
        try {
            const now = new Date();
            clockEl.textContent = new Intl.DateTimeFormat('vi-VN', {
                timeZone: tz,
                hour: '2-digit',
                minute: '2-digit',
                second: '2-digit',
                hour12: false,
            }).format(now);
            if (dayEl) {
                dayEl.textContent = new Intl.DateTimeFormat('en-GB', {
                    timeZone: tz,
                    day: '2-digit',
                }).format(now);
            }
            if (monthEl) {
                monthEl.textContent = new Intl.DateTimeFormat('en-GB', {
                    timeZone: tz,
                    month: '2-digit',
                    year: 'numeric',
                }).format(now);
            }
            if (dateEl) {
                dateEl.textContent = new Intl.DateTimeFormat(locale, {
                    timeZone: tz,
                    weekday: 'long',
                    day: 'numeric',
                    month: 'long',
                    year: 'numeric',
                }).format(now);
            }
        } catch (err) {
            // Keep server-rendered date and time if Intl timezone formatting is unsupported.
        }
    };

    tick();
    window.setInterval(tick, 1000);
};

/**
 * Attach the rendered study planner above the monthly calendar view.
 */
export const init = () => {
    highlightWeekendHeaders();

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

    startLiveClock(planner);
    planner.hidden = false;
};
